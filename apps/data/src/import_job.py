"""The dataset-version import job, run by the job worker.

Keyed off a `dataset_versions` row: resolve its dataset (slug + importer) and
version number → schema, run the importer's `load` (source → persons_validated),
then the shared geocode DAG, then `finalize_version` (manifest + row_count +
`ready`). Geocode failure classification runs after ready so the wrong-ZIP
join never holds up the version flip; `derived_metadata.geocoding` is patched
once it finishes. Enqueued by the web when an admin imports a dataset — the
only path voter data takes into the lake. The importing org is auto-activated
onto the new version by `finalize_version` when it has nothing active;
otherwise the user promotes it via "Make active".
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

from hamilton import driver
from pydantic import BaseModel

from src import postgres
from src.dags import aggregate, assembly, boundaries, geocode, matching, osm, quickwit, tiger, topology
from src.dags.tiger import GEO_CATALOG, TIGER_SCHEMA
from src.derived import compute_derived_metadata
from src.duckdb import OPERATIONAL_PG_ALIAS, attach_operational_postgres, check_storage_writable, get_connection
from src.import_progress import ImportProgress, JobLog, ProgressNodeHook
from src.importers.base import ImportFilter  # noqa: TC001 — pydantic resolves the payload annotation at runtime
from src.importers.carry import carried_tables
from src.importers.registry import get_importer
from src.job_runner import IN_PROGRESS, INTERRUPTED_REASON, UNSTARTED, JobContext, job
from src.models import TableRef
from src.quickwit import persons_index_id, recreate_index
from src.redact import redact_secrets
from src.settings import get_settings
from src.tables import (
    PERSON_CATALOG,
    dataset_version_schema,
    drop_intermediates,
    drop_schema,
    ensure_schema,
    finalize_version,
    reclaim_dropped_files,
    retained_tables,
    update_derived_metadata,
)
from src.uploads import delete_uploads, name_uploads_in_error, resolve_upload_sources

if TYPE_CHECKING:
    import duckdb
    from src.settings import Settings

logger = logging.getLogger("uvicorn")


class ImportDatasetVersionPayload(BaseModel):
    dataset_version_id: str
    # Path, URL, or uploaded file (`upload:` source) per file the importer reads,
    # keyed by its `SOURCES` keys.
    sources: dict[str, str]
    # Org that initiated the import — auto-activated onto the new version when it
    # has no active one.
    organization_id: str
    # The dataset's fixed row filter (see `ImportFilter`); None imports everything.
    filter: ImportFilter | None = None
    # The version this import builds on, for sources that keep or add on update.
    base_version_number: int | None = None


async def _mark_version_failed(dataset_version_id: str, error: str) -> None:
    """Surface a failure in the UI. Pure Postgres, so it works even when the
    DuckLake attach is what failed. Guarded on `importing` so a late write can't
    clobber a version that already finished."""
    await postgres.execute(
        "UPDATE app.dataset_versions SET status = 'failed', error = left($2, 1000), finished_at = now() "
        "WHERE dataset_version_id = $1::uuid AND status = 'importing'",
        dataset_version_id,
        error,
    )


async def fail_interrupted_versions() -> None:
    """Maintenance sweep: fail versions stuck `importing` with no live import
    job. When a worker dies mid-import the reaper fails the job row, but only
    this moves the version off `importing` — and a version that looks in-flight
    blocks further imports on its dataset. Guarding on "no live job" is what
    makes every re-run safe: a retried import has a fresh job and is skipped."""
    await postgres.execute(
        """
        UPDATE app.dataset_versions
        SET status = 'failed', error = $1, finished_at = now()
        WHERE status = 'importing'
          AND NOT EXISTS (
              SELECT 1 FROM app.jobs
              WHERE task = 'import_dataset_version'
                AND payload->>'dataset_version_id' = dataset_versions.dataset_version_id::text
                AND status = ANY($2::text[])
          )
        """,
        INTERRUPTED_REASON,
        [UNSTARTED, IN_PROGRESS],
    )


@job(task="import_dataset_version")
async def import_dataset_version(payload: ImportDatasetVersionPayload, ctx: JobContext) -> dict[str, Any]:
    await ctx.message("Import started", dataset_version_id=payload.dataset_version_id)
    try:
        # DuckDB + the geocode DAG are blocking (minutes); run off the event loop
        # so the worker keeps serving other jobs / the s3-secret refresh.
        result = await asyncio.to_thread(_run, payload, str(ctx.job_id))
    except Exception as exc:
        # Mark the version failed, then re-raise so the job framework records it
        # on the job row too.
        await _mark_version_failed(payload.dataset_version_id, redact_secrets(str(exc)))
        raise
    await ctx.message("Import complete", **result)
    return result


# Geocode-pipeline outputs, plus `tiger_tabblock_raw` — the census blocks the
# boundary step unions over (not otherwise built during import) — and
# `blockface_relationships`, the walkable blockface graph turf cutting reads.
# `geo_extent` is the counties the boundary step scopes its blocks to.
_FINAL_VARS = [
    "geo_extent",
    "persons_geocoded",
    "geocoding_summary",
    "buildings_geocoded",
    "doors_geocoded",
    "tiger_tabblock_raw",
    "blockface_relationships",
]


def _run(payload: ImportDatasetVersionPayload, job_id: str) -> dict[str, Any]:
    settings = get_settings()
    conn = get_connection(settings)
    try:
        # Before reading any source, so a storage failure can't be mistaken for one.
        check_storage_writable(conn, settings)
        slug, version_number, importer_name = _resolve_version(conn, settings, payload.dataset_version_id)
        log = JobLog(conn, job_id)
        schema = dataset_version_schema(slug, version_number)
        # A retried import reuses its version number, so the schema may still hold
        # whatever the failed attempt wrote. Nothing reads a version that isn't
        # `ready`, so starting empty is always safe.
        drop_schema(conn, schema)
        ensure_schema(conn, schema)
        # The version's Quickwit index (`persons_<schema>`), created up front so
        # an unreachable search node fails the import before the slow geocode.
        index_id = persons_index_id(schema)
        recreate_index(settings, index_id)

        importer = get_importer(importer_name)()
        manifest = importer.manifest()

        # One boundary table per key group the manifest declares (precinct →
        # nyc_eds, zip5 → nyc_zips); the field's `column` is the key expression.
        key_group_sources = [
            {"key_group": fd.key_group, "key_expression": fd.column}
            for section in manifest.fields
            for fd in section
            if fd.key_group is not None and fd.column is not None
        ]

        # Config inputs the DAG receives (provided, not computed nodes).
        dag_inputs = {
            "schema": schema,
            "tiger_year": settings.tiger_year,
            "tiger_data_dir": settings.tiger_data_dir,
            "osm_snapshot": settings.osm_snapshot,
            "osm_data_dir": settings.osm_data_dir,
            "osmium_binary_path": settings.osmium_binary,
            "conn": conn,
        }
        input_keys = set(dag_inputs) | {"persons_validated"}

        # Size progress from the importer's stages + the DAG's computed nodes +
        # one boundary union per key group; the hook reports one step per node.
        progress = ImportProgress(conn, payload.dataset_version_id)
        hook = ProgressNodeHook(progress, input_keys)
        dr = (
            driver.Builder()
            .with_modules(tiger, osm, matching, geocode, assembly, aggregate, boundaries, topology)
            .with_adapters(hook)
            .build()
        )
        # Steps are the computed nodes; inputs and unset optional parameters
        # (which Hamilton also lists upstream) never complete.
        dag_steps = sum(1 for n in dr.graph.get_upstream_nodes(_FINAL_VARS)[0] if not n.user_defined)
        # +2 for the post-DAG passes not in the main graph: the Quickwit index
        # build and the derived-metadata unnest+count — so the bar doesn't sit
        # "stuck" near 100% while they run.
        progress.start(importer.PROGRESS_STEPS + dag_steps + len(key_group_sources) + 2)

        # Source → persons_validated (importer-specific), then the shared pipeline.
        base_schema = (
            dataset_version_schema(slug, payload.base_version_number)
            if payload.base_version_number is not None
            else None
        )
        sources = resolve_upload_sources(payload.sources, payload.organization_id, settings.storage)
        try:
            persons_validated = importer.load(sources, schema, conn, progress, payload.filter, base_schema)
        except Exception as exc:
            name_uploads_in_error(exc, payload.sources, sources)
            raise
        # The sources are in the lake now; uploaded files have served their purpose.
        delete_uploads(payload.sources, payload.organization_id, settings.storage)
        decoded = conn.execute(f"SELECT count(*) FROM {persons_validated.fqn}").fetchone()
        log.write(f"Decoded {decoded[0]:,} people from source" if decoded else "Source decoded")
        if decoded is not None and decoded[0] == 0 and payload.filter is not None:
            # A slice that matches nothing is almost always a wrong value; fail
            # loudly rather than land an empty version.
            raise ValueError(f"The import filter on {payload.filter.column} matched no rows in the source.")
        result = dr.execute(final_vars=_FINAL_VARS, inputs={"persons_validated": persons_validated, **dag_inputs})
        log.write("Geocoding pipeline complete")

        # Build each key group's polygons before finalize, so a `ready` version
        # is always zonable and the map's boundary fetch never 404s. Override the
        # inputs with what the main run just built so each group runs only the
        # union.
        for source in key_group_sources:
            dr.execute(
                final_vars=["boundary_from_blocks"],
                inputs={
                    "schema": schema,
                    "conn": conn,
                    "key_group": source["key_group"],
                    "key_expression": source["key_expression"],
                },
                overrides={
                    "geo_extent": result["geo_extent"],
                    "persons_geocoded": result["persons_geocoded"],
                    "tiger_tabblock_raw": result["tiger_tabblock_raw"],
                },
            )
        if key_group_sources:
            groups = len(key_group_sources)
            log.write(f"Built boundaries for {groups} key group{'s' if groups != 1 else ''}")

        # Index persons into Quickwit for the search / Lookup feature: the DAG
        # node bulk-loads via CLI local-ingest into the index created above,
        # publishing to the shared Postgres metastore the searcher reads.
        # Hook-less driver: this is one progress unit (the explicit advance
        # below). Running it through the shared `dr` (with ProgressNodeHook)
        # would advance once per Quickwit node and blow past 100%.
        driver.Builder().with_modules(quickwit).build().execute(
            final_vars=["quickwit_build_manifest_stub"],
            inputs={
                "persons_table_ref": result["persons_geocoded"],
                "quickwit_binary_path": settings.quickwit_binary,
                "quickwit_config_path": settings.quickwit_config_path,
                "quickwit_index_id": index_id,
                "quickwit_batch_size": settings.quickwit_batch_size,
                "manifest": manifest,
                "conn": conn,
            },
        )
        log.write("Search index built")
        progress.advance()

        geocoded_fqn = result["persons_geocoded"].fqn
        derived = compute_derived_metadata(conn, geocoded_fqn, manifest)
        progress.advance()
        # Mark ready before failure classification: the wrong-ZIP join can take
        # a while and must not block boundaries/search or the version flip.
        # `geocoding.byReason` lands empty until the patch below; unmatched
        # counts already come from `geocoding_summary`.
        finalize_version(
            conn,
            settings,
            payload.dataset_version_id,
            manifest,
            derived,
            activate_for_organization_id=payload.organization_id,
        )
        assembly.geocode_failures(
            persons_geocoded=result["persons_geocoded"],
            persons_validated=persons_validated,
            persons_decomposed=TableRef(catalog=PERSON_CATALOG, schema=schema, table="persons_decomposed", version=0),
            blockface_final=TableRef(catalog=GEO_CATALOG, schema=TIGER_SCHEMA, table="blockface_final", version=0),
            schema=schema,
            conn=conn,
            geo_extent=result["geo_extent"],
        )
        derived = compute_derived_metadata(conn, geocoded_fqn, manifest)
        update_derived_metadata(conn, settings, payload.dataset_version_id, derived)
        log.write("Geocode failures classified")
        if not settings.keep_import_intermediates:
            _prune_intermediates(conn, schema, retained_tables(manifest, carried_tables(importer)), log)
        return {"row_count": derived["rowCount"], "schema": schema}
    finally:
        # A failed import doesn't keep its uploads either: importing again means
        # uploading again.
        delete_uploads(payload.sources, payload.organization_id, settings.storage)
        conn.close()


def _prune_intermediates(conn: duckdb.DuckDBPyConnection, schema: str, keep: frozenset[str], log: JobLog) -> None:
    """Drop the version's pipeline tables outside `keep` and reclaim disk. The
    version is already ready, so an error here only leaves extra tables behind:
    log it and keep the import successful."""
    try:
        dropped = drop_intermediates(conn, schema, keep)
        reclaim_dropped_files(conn)
    except Exception:
        logger.exception("Pruning intermediates in %s failed", schema)
        log.write("Couldn't remove the import's intermediate tables", level="warning")
        return
    log.write(f"Removed {len(dropped)} intermediate tables")


def _resolve_version(
    conn: duckdb.DuckDBPyConnection, settings: Settings, dataset_version_id: str
) -> tuple[str, int, str]:
    """Look up the version's dataset slug, version number, and importer name."""
    attach_operational_postgres(conn, settings)
    row = conn.execute(
        f"""
        SELECT d.slug, v.version_number, d.importer
        FROM {OPERATIONAL_PG_ALIAS}.app.dataset_versions v
        JOIN {OPERATIONAL_PG_ALIAS}.app.datasets d ON d.dataset_id = v.dataset_id
        WHERE v.dataset_version_id = ?
        """,
        [dataset_version_id],
    ).fetchone()
    if row is None:
        raise ValueError(f"dataset_version {dataset_version_id!r} not found")
    return row[0], row[1], row[2]
