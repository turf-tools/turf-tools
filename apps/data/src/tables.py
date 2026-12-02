"""Dataset-version schema layout + endpoint-facing table allowlist.

DuckLake is laid out one schema per dataset version: a version's tables live in
`ducklake.<slug>_v<n>.<table>` (e.g. `ducklake.ny_voter_file_v1.persons_geocoded`).
Schemas are created on demand by `ensure_schema(conn, schema)` before any DAG
node writes; FQNs are built with `table_fqn(schema, table)`. An org's data is
resolved *through* its active dataset version — see `resolve_version`.

Endpoint SQL templates reference logical table names like `{persons_geocoded}`
instead of hard-coded FQNs, and `resolve(sql, schema)` substitutes them at
execution time. `QUERYABLE_TABLES` is the allowlist of placeholder names valid
in those templates — a typo (`{persons_typoed}`) raises loudly instead of
producing bad SQL.

DAG writers (`matching.py`, `assembly.py`, `aggregate.py`, etc.) call
`table_fqn` directly with bare string literals; they write many internal
intermediate tables (`persons_decomposed`, `persons_scored`, etc.) that
intentionally aren't in `QUERYABLE_TABLES` because the HTTP API
shouldn't reach into them.
"""

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from src.dsl.elections import ELECTIONS_TABLE
from src.duckdb import OPERATIONAL_PG_ALIAS, attach_operational_postgres, heal_stale_attach
from src.importers.base import Manifest
from src.models import quote_ident
from src.timing import timed

if TYPE_CHECKING:
    import duckdb
    from src.settings import Settings

# Operational catalog hosting all per-org tenant data. Geo data lives in
# its own catalog (`ducklake_geo`) and is shared across orgs, so it stays
# outside this module's concern.
PERSON_CATALOG = "ducklake"

# Allowlist of placeholder names that endpoints may reference in SQL
# templates via `{name}`. The name doubles as the bare table name inside
# the dataset-version schema, so resolution is `table_fqn(schema, name)`.
QUERYABLE_TABLES: frozenset[str] = frozenset(
    {
        "persons_geocoded",
        "buildings_geocoded",
        "doors_geocoded",
    }
)

# Matches `{abstract_name}` where `abstract_name` is lowercase letters
# and underscores. Anchored on `{...}` so it can't accidentally match
# bare column names or string literals.
_PLACEHOLDER_RE = re.compile(r"\{([a-z_]+)\}")


class UnknownAbstractTableError(KeyError):
    """A placeholder referenced a name not in `QUERYABLE_TABLES`."""


def schema_fqn(schema: str) -> str:
    """Fully-qualified name for a DuckLake `schema` (no table).

    Quoted only when necessary (see `models.quote_ident`), so plain names
    (`ny_voter_file_v1`) stay readable and any with hyphens still produce
    valid SQL.
    """
    return f"{PERSON_CATALOG}.{quote_ident(schema)}"


def table_fqn(schema: str, table: str) -> str:
    """Fully-qualified name for `table` in `schema`."""
    return f"{schema_fqn(schema)}.{table}"


def ensure_schema(conn: "duckdb.DuckDBPyConnection", schema: str) -> None:
    """Idempotently create `schema`. Call once before any DAG node writes
    a dataset version's tables into it."""
    conn.execute(f"CREATE SCHEMA IF NOT EXISTS {schema_fqn(schema)}")


def drop_schema(conn: "duckdb.DuckDBPyConnection", schema: str) -> None:
    """Drop `schema` and every table in it. Use after a pipeline schema
    change forces a rebuild from scratch."""
    conn.execute(f"DROP SCHEMA IF EXISTS {schema_fqn(schema)} CASCADE")


def retained_tables(manifest: Manifest, carried: frozenset[str] = frozenset()) -> frozenset[str]:
    """The tables a version keeps once imported: the queryable tables, one
    boundary table per key group (zone perimeters and boundary tiles read them),
    two small per-version records, the election registry, the geocoding
    summary and categorized failures, and the raw tables the next
    Update carries forward (`carried`)."""
    key_groups = {fd.key_group for section in manifest.fields for fd in section if fd.key_group is not None}
    return QUERYABLE_TABLES | key_groups | {ELECTIONS_TABLE, "geocoding_summary", "geocode_failures"} | carried


def drop_intermediates(conn: "duckdb.DuckDBPyConnection", schema: str, keep: frozenset[str]) -> list[str]:
    """Drop every table in `schema` outside `keep`, in one transaction. Returns
    the dropped names."""
    names = conn.execute(
        "SELECT table_name FROM duckdb_tables() WHERE database_name = ? AND schema_name = ?",
        [PERSON_CATALOG, schema],
    ).fetchall()
    dropped = sorted(name for (name,) in names if name not in keep)
    if not dropped:
        return []
    conn.execute("BEGIN")
    try:
        for name in dropped:
            conn.execute(f"DROP TABLE {table_fqn(schema, name)}")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return dropped


def reclaim_dropped_files(conn: "duckdb.DuckDBPyConnection") -> None:
    """Delete the data files of dropped and replaced tables, which DuckLake keeps
    until the snapshots referencing them expire. Nothing reads past snapshots,
    so all of them expire; files are deleted an hour after they're scheduled, so
    a query still scanning one finishes first. Files this call schedules are
    deleted by the next call."""
    conn.execute(f"CALL ducklake_expire_snapshots('{PERSON_CATALOG}', older_than => now())")
    conn.execute(f"CALL ducklake_cleanup_old_files('{PERSON_CATALOG}', older_than => now() - INTERVAL 1 HOUR)")


def resolve(sql: str, schema: str) -> str:
    """Replace `{name}` placeholders in `sql` with the FQN for that table in
    `schema` (a dataset-version schema, e.g. `ny_voter_file_v1`). Raises
    `UnknownAbstractTableError` if any placeholder isn't in `QUERYABLE_TABLES`
    — fail loud rather than silently leave a `{...}` token in the executed SQL.
    """

    def _replace(m: re.Match[str]) -> str:
        name = m.group(1)
        if name not in QUERYABLE_TABLES:
            raise UnknownAbstractTableError(name)
        return table_fqn(schema, name)

    return _PLACEHOLDER_RE.sub(_replace, sql)


# ---------------------------------------------------------------------------
# Dataset-version schema resolution. Each dataset version's tables live in
# their own DuckLake schema `<dataset_slug>_v<versionNumber>` (e.g.
# `ny_voter_file_v1`). An org's data is resolved *through* its active dataset
# version.
# ---------------------------------------------------------------------------


def dataset_version_schema(dataset_slug: str, version_number: int) -> str:
    """Schema holding one dataset version's tables, e.g. `ny_voter_file_v1`."""
    return f"{dataset_slug}_v{version_number}"


@dataclass(frozen=True)
class ResolvedVersion:
    """A resolved dataset version. The DuckLake `schema`, the field `manifest`,
    and the `derived_metadata` blob are all just properties of the version — a
    live segment resolves the active version, a published turf its pinned one,
    and each then derives the schema it queries and the metadata it compiles
    against from the same place.
    """

    dataset_version_id: str
    dataset_slug: str
    version_number: int
    manifest: Manifest
    derived_metadata: dict | None = None

    @property
    def schema(self) -> str:
        return dataset_version_schema(self.dataset_slug, self.version_number)


def _parse_manifest(manifest: object) -> Manifest:
    """Parse a `dataset_versions.manifest` value into a `Manifest`. The Postgres
    jsonb comes back over the DuckDB attach as a JSON string (or an
    already-decoded container); reject NULL — an active/pinned version must
    carry its manifest."""
    if manifest is None:
        raise MissingManifestError()
    data = json.loads(manifest) if isinstance(manifest, str) else manifest
    return Manifest.model_validate(data)


# Resolved versions are immutable once queryable (a version's slug, number,
# and manifest never change after import; only the org's *active pointer*
# moves), so they cache forever by id. Bounded by version count.
_resolved_versions: dict[str, ResolvedVersion] = {}


def resolve_version(
    conn: "duckdb.DuckDBPyConnection",
    settings: "Settings",
    org_slug: str,
) -> ResolvedVersion:
    """Resolve an org to its active dataset version.

    Raises `NoActiveDatasetError` when the org has no active dataset (the
    empty state — the web app gates data-dependent views until an import
    completes). The active *pointer* is read fresh on every call (one indexed
    row via the Postgres attach) so activation takes effect on the next
    request; the version payload itself — the expensive part, manifest
    transfer + validation — comes from the immutable cache.
    """
    with timed("resolve"):
        attach_operational_postgres(conn, settings)
        row = heal_stale_attach(
            conn,
            lambda: conn.execute(
                f"SELECT active_dataset_version_id FROM {OPERATIONAL_PG_ALIAS}.app.organizations WHERE slug = ?",
                [org_slug],
            ).fetchone(),
        )
        if row is None or row[0] is None:
            raise NoActiveDatasetError(org_slug)
        return resolve_version_by_id(conn, str(row[0]))


def resolve_version_by_id(conn: "duckdb.DuckDBPyConnection", dataset_version_id: str) -> ResolvedVersion:
    """The immutable half of resolution: version id → cached payload."""
    cached = _resolved_versions.get(dataset_version_id)
    if cached is not None:
        return cached
    row = conn.execute(
        f"""
        SELECT d.slug, v.version_number, v.manifest, v.derived_metadata
        FROM {OPERATIONAL_PG_ALIAS}.app.dataset_versions v
        JOIN {OPERATIONAL_PG_ALIAS}.app.datasets d ON d.dataset_id = v.dataset_id
        WHERE v.dataset_version_id = ?::UUID
        """,
        [dataset_version_id],
    ).fetchone()
    if row is None:
        raise ValueError(f"dataset_version {dataset_version_id!r} not found")
    dataset_slug, version_number, manifest, derived_metadata = row
    resolved = ResolvedVersion(
        dataset_version_id=dataset_version_id,
        dataset_slug=dataset_slug,
        version_number=version_number,
        manifest=_parse_manifest(manifest),
        derived_metadata=json.loads(derived_metadata) if isinstance(derived_metadata, str) else derived_metadata,
    )
    _resolved_versions[dataset_version_id] = resolved
    return resolved


def load_manifest(
    conn: "duckdb.DuckDBPyConnection",
    settings: "Settings",
    dataset_version_id: str,
) -> Manifest:
    """Load one version's field manifest by id — the single manifest path. A
    live segment feeds the dataset's active version id, a published turf its
    pinned id; both land here."""
    attach_operational_postgres(conn, settings)
    row = conn.execute(
        f"""
        SELECT manifest
        FROM {OPERATIONAL_PG_ALIAS}.app.dataset_versions
        WHERE dataset_version_id = ?
        """,
        [dataset_version_id],
    ).fetchone()
    if row is None:
        raise MissingManifestError(dataset_version_id)
    return _parse_manifest(row[0])


def finalize_version(
    conn: "duckdb.DuckDBPyConnection",
    settings: "Settings",
    dataset_version_id: str,
    manifest: Manifest,
    derived_metadata: dict,
    activate_for_organization_id: str | None = None,
) -> None:
    """Land a version's `manifest` + `derived_metadata` and mark it `ready`, once
    its DuckLake tables are built. Called by the `import_dataset_version` job. The
    importer *derives* the manifest and the DuckDB connection already has the
    Postgres attach, so writing it here — rather than handing it back for the web
    to persist — keeps the version's data and its manifest landed in one place.
    `derived_metadata` is the caller's `compute_derived_metadata` result
    (`rowCount`, `elections`, …), cached so reads never recompute over the
    immutable version. `activate_for_organization_id` is the org that initiated
    the import: if it has no active version, it's auto-activated onto this one
    (an org's first working import is always wanted live). Only that org — an
    import must never flip another org's active version, shared dataset or not.
    Orgs already on a version keep it until an explicit "Make active". The web
    tolerates this server-side flip: its manifest cache treats a null result as
    always-stale, so the no-dataset gate lifts on the next navigation.

    Postgres implicit-casts json→jsonb on INSERT but not on UPDATE, and DuckDB
    (no native jsonb type) sends the value as varchar — so a bound-param UPDATE
    into a jsonb column fails. The maintainer-blessed workaround is to run the
    UPDATE natively on Postgres via `postgres_execute` with an explicit `::jsonb`
    cast (duckdb/duckdb#16195). The values are our own serialized models, not user
    input; single quotes are doubled for the Postgres string literal and the
    statement is dollar-quoted for DuckDB.
    """
    attach_operational_postgres(conn, settings)
    manifest_literal = manifest.model_dump_json(by_alias=True).replace("'", "''")
    derived_literal = json.dumps(derived_metadata).replace("'", "''")
    conn.execute(
        f"CALL postgres_execute('{OPERATIONAL_PG_ALIAS}', $ft$"
        f"UPDATE app.dataset_versions "
        f"SET manifest = '{manifest_literal}'::jsonb, "
        f"derived_metadata = '{derived_literal}'::jsonb, status = 'ready', finished_at = now() "
        f"WHERE dataset_version_id = '{dataset_version_id}'"
        f"$ft$)"
    )
    if activate_for_organization_id is not None:
        conn.execute(
            f"CALL postgres_execute('{OPERATIONAL_PG_ALIAS}', $ft$"
            f"UPDATE app.organizations "
            f"SET active_dataset_version_id = '{dataset_version_id}' "
            f"WHERE organization_id = '{activate_for_organization_id}' "
            f"AND active_dataset_version_id IS NULL"
            f"$ft$)"
        )


def update_derived_metadata(
    conn: "duckdb.DuckDBPyConnection",
    settings: "Settings",
    dataset_version_id: str,
    derived_metadata: dict,
) -> None:
    """Replace `derived_metadata` on an already-`ready` version.

    Used after post-finalize work (geocode failure classification) lands
    fields that weren't ready at `finalize_version`. Same jsonb cast
    workaround as `finalize_version`.
    """
    attach_operational_postgres(conn, settings)
    derived_literal = json.dumps(derived_metadata).replace("'", "''")
    conn.execute(
        f"CALL postgres_execute('{OPERATIONAL_PG_ALIAS}', $ft$"
        f"UPDATE app.dataset_versions "
        f"SET derived_metadata = '{derived_literal}'::jsonb "
        f"WHERE dataset_version_id = '{dataset_version_id}'"
        f"$ft$)"
    )
    # Drop the immutable cache entry so a later resolve_version_by_id sees
    # the patched blob (download / query paths that go through it).
    _resolved_versions.pop(dataset_version_id, None)


class NoActiveDatasetError(RuntimeError):
    """An org has no active dataset (no import has completed for it)."""

    def __init__(self, org_slug: str) -> None:
        super().__init__(f"org {org_slug!r} has no active dataset")
        self.org_slug = org_slug


class MissingManifestError(RuntimeError):
    """A dataset version has no `manifest` (should be impossible for an
    active/pinned version — a data-integrity failure, not an empty state)."""

    def __init__(self, dataset_version_id: str | None = None) -> None:
        super().__init__(f"dataset version {dataset_version_id!r} has no manifest")
        self.dataset_version_id = dataset_version_id
