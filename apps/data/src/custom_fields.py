"""Custom-field lake storage.

One long-format table per dataset, beside (not inside) the version schemas —
`ducklake.main.<slug>_custom_fields (external_id, field_id, value, upload_id)`
— which is what makes floating-across-versions visible in the layout itself.
One row per (person, field) that has a value — one per (person, field,
value) for Multi Category fields. Mutated directly
(insert/upsert/delete) — history comes from DuckLake snapshots, not a
hand-rolled journal.

The long table is the source of truth; queries run against a derived wide
companion `ducklake.main.<slug>_custom_wide` — one row per person with values,
one typed column per field, keyed by `person_h` (see `rebuild_custom_wide`).
Rebuilt wholesale after every append/clear, so filters compile to typed column
predicates behind a single integer semi-join.

Used by the synchronous append and clear endpoints and the person detail
endpoint in `main.py`, and by the turf publish (`publish_turfs.py`), which
carries each person's values into the canvasser payload.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

from src.dsl.criteria import FieldCatalog, build_field_catalog, person_h_sql, wide_column
from src.dsl.elections import election_registry
from src.duckdb import OPERATIONAL_PG_ALIAS, attach_operational_postgres, heal_stale_attach
from src.models import quote_ident
from src.settings import get_settings
from src.tables import (
    NoActiveDatasetError,
    ResolvedVersion,
    dataset_version_schema,
    resolve_version_by_id,
    table_fqn,
)
from src.timing import timed

if TYPE_CHECKING:
    import duckdb


class CustomColumnMapping(BaseModel):
    """One unmatched source column → custom field, as the import form sends it."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    # Normalized column name as stored on `persons_raw` (`raw_column_name`).
    source_column: str
    label: str
    field_type: str


# Dataset-scoped custom-field tables live in the catalog's default schema.
_SCHEMA = "main"

# Enum option sets above this are almost certainly not pickable — fail loudly
# rather than silently building a 5,000-toggle picker. The error names both
# escalations since only the caller knows whether the values are identifiers
# (Code) or free text (Text).
_ENUM_VALUES_CAP = 100

_FIELD_TYPES = ("number", "date", "text", "text_multi", "enum", "enum_multi")

# Field types whose option set is enumerated into a picker.
_PICKER_TYPES = ("enum", "enum_multi")


def custom_fields_fqn(dataset_slug: str) -> str:
    return table_fqn(_SCHEMA, f"{dataset_slug}_custom_fields")


def custom_wide_fqn(dataset_slug: str) -> str:
    return table_fqn(_SCHEMA, f"{dataset_slug}_custom_wide")


# Wide-table column types per field type; everything else stays VARCHAR.
# Cast with try_cast at rebuild so an unparseable value becomes NULL (never
# matches) — the same arbiter the ingest validation applies.
_WIDE_CASTS = {"number": "DOUBLE", "date": "DATE"}


def rebuild_custom_wide(conn: duckdb.DuckDBPyConnection, dataset_slug: str) -> None:
    """Rebuild the wide companion from the long table: one row per person with
    any value, one typed column per registered field (archived included —
    saved segments referencing them must still compile), keyed by the same
    `person_h` expression assembly materializes on persons_geocoded
    (`person_h_sql`). CREATE OR REPLACE is transactional in DuckLake, so
    readers see the old table until the swap."""
    attach_operational_postgres(conn, get_settings())
    fields = conn.execute(
        f"""
        SELECT f.custom_field_id::VARCHAR, f.field_type
        FROM {OPERATIONAL_PG_ALIAS}.app.custom_fields f
        JOIN {OPERATIONAL_PG_ALIAS}.app.datasets d ON d.dataset_id = f.dataset_id
        WHERE d.slug = ?
        """,
        [dataset_slug],
    ).fetchall()
    values_table = custom_fields_table_for(conn, dataset_slug)
    if not fields or values_table is None:
        return
    distinct_ids, distinct_hashes = conn.execute(
        f"SELECT count(DISTINCT external_id), count(DISTINCT {person_h_sql()}) FROM {values_table}"
    ).fetchone()
    if distinct_ids != distinct_hashes:
        raise RuntimeError(f"person_h collision in {values_table}: {distinct_ids} ids, {distinct_hashes} hashes")
    cols = ", ".join(
        f"{_wide_value_sql(field_id, field_type)} AS {wide_column(field_id)}" for field_id, field_type in fields
    )
    conn.execute(f"""
        CREATE OR REPLACE TABLE {custom_wide_fqn(dataset_slug)} AS
        SELECT {person_h_sql()} AS person_h, {cols}
        FROM {values_table}
        GROUP BY external_id
    """)
    _wide_table_cache[dataset_slug] = custom_wide_fqn(dataset_slug)


def _wide_value_sql(field_id: str, field_type: str) -> str:
    """Per-field aggregate for the rebuild's pivot: a scalar cell for every
    type but Multi Category, which collects the person's values into a list
    (NULL when they have none). `field_id` is a registry UUID
    (server-issued), safe to inline."""
    if field_type == "enum_multi":
        return f"list(value) FILTER (WHERE field_id = '{field_id}')"
    value = f"CASE WHEN field_id = '{field_id}' THEN value END"
    cast = _WIDE_CASTS.get(field_type)
    return f"any_value(try_cast({value} AS {cast}))" if cast else f"any_value({value})"


# Wide-table existence probes, cached like `_values_table_cache`: the table is
# created by the first rebuild and never dropped, so only the None→exists
# transition invalidates — and `rebuild_custom_wide` writes the cache directly.
_wide_table_cache: dict[str, str | None] = {}


def custom_wide_table_for(conn: duckdb.DuckDBPyConnection, dataset_slug: str) -> str | None:
    """FQN of the dataset's wide companion, or None before any append — custom
    filters then compile to match-nothing rather than erroring."""
    if dataset_slug in _wide_table_cache:
        return _wide_table_cache[dataset_slug]
    fqn = custom_wide_fqn(dataset_slug)
    try:
        conn.execute(f"SELECT 1 FROM {fqn} LIMIT 0")
    except Exception:  # noqa: BLE001 — missing table is the expected miss
        _wide_table_cache[dataset_slug] = None
        return None
    _wide_table_cache[dataset_slug] = fqn
    return fqn


def ensure_custom_fields_table(conn: duckdb.DuckDBPyConnection, dataset_slug: str) -> None:
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {custom_fields_fqn(dataset_slug)} (
            external_id VARCHAR, field_id VARCHAR, value VARCHAR, upload_id VARCHAR
        )
        """
    )


# Existence probes cached per dataset — the answer is monotonic (the values
# table is created by `append_custom_fields` and never dropped; `clear` only
# deletes rows), so only the None→exists transition invalidates, on append.
# Saves a catalog round trip — or a raised-and-swallowed exception — per
# criteria request.
_values_table_cache: dict[str, str | None] = {}


def custom_fields_table_for(conn: duckdb.DuckDBPyConnection, dataset_slug: str) -> str | None:
    """FQN of the dataset's values table, or None before any append — custom
    filters then compile to match-nothing rather than erroring."""
    if dataset_slug in _values_table_cache:
        return _values_table_cache[dataset_slug]
    fqn = custom_fields_fqn(dataset_slug)
    try:
        conn.execute(f"SELECT 1 FROM {fqn} LIMIT 0")
    except Exception:  # noqa: BLE001 — missing table is the expected miss
        _values_table_cache[dataset_slug] = None
        return None
    _values_table_cache[dataset_slug] = fqn
    return fqn


def custom_fields_json_sql(values_table: str, scope: str) -> str:
    """SELECT of ``(external_id, custom_fields)`` — one row per person with a
    value on a live field, `custom_fields` a JSON array of
    ``{label, fieldType, values}`` in label order: raw stored strings, sorted,
    several only for Multi Category. Archived fields are left out, as they are
    from the card and picker. The one definition of the wire shape, so the
    Lookup pane and the canvasser payload can't drift.

    `scope` is a predicate on the values row `v` naming the people wanted,
    applied before aggregation so a dense field (a value for most of the
    file) is only ever aggregated for them."""
    return f"""
        SELECT
            external_id,
            to_json(list(
                json_object('label', label, 'fieldType', field_type, 'values', to_json(vals))
                ORDER BY label
            )) AS custom_fields
        FROM (
            SELECT v.external_id, f.label, f.field_type, list(v.value ORDER BY v.value) AS vals
            FROM {values_table} v
            JOIN {OPERATIONAL_PG_ALIAS}.app.custom_fields f ON f.custom_field_id::VARCHAR = v.field_id
            WHERE f.archived_at IS NULL AND ({scope})
            GROUP BY v.external_id, f.custom_field_id, f.label, f.field_type
        )
        GROUP BY external_id
    """


def person_custom_fields(conn: duckdb.DuckDBPyConnection, values_table: str, external_id: str) -> list[dict[str, Any]]:
    """One person's custom-field values for the Lookup detail pane (see
    `custom_fields_json_sql` for the shape)."""
    row = conn.execute(
        f"SELECT custom_fields FROM ({custom_fields_json_sql(values_table, 'v.external_id = ?')})",
        [external_id],
    ).fetchone()
    return json.loads(row[0]) if row else []


def sync_registry(conn: duckdb.DuckDBPyConnection, dataset_slug: str, *, include_values: bool = True) -> None:
    """Mirror per-field coverage (and enum option sets) onto the Postgres
    registry. Safe as a cache: values only change through the two callers
    (append ingest, clear) — no third writer to drift against. Simple
    per-row statements: the postgres ATTACH doesn't reliably support
    UPDATE...FROM joined against lake tables, and the registry is small."""
    attach_operational_postgres(conn, get_settings())
    counts = conn.execute(
        f"SELECT field_id, count(DISTINCT external_id) FROM {custom_fields_fqn(dataset_slug)} GROUP BY field_id"
    ).fetchall()
    conn.execute(
        f"""
        UPDATE {OPERATIONAL_PG_ALIAS}.app.custom_fields SET person_count = 0
        WHERE dataset_id = (SELECT dataset_id FROM {OPERATIONAL_PG_ALIAS}.app.datasets WHERE slug = ?)
        """,
        [dataset_slug],
    )
    for field_id, n in counts:
        conn.execute(
            f"UPDATE {OPERATIONAL_PG_ALIAS}.app.custom_fields SET person_count = ? WHERE custom_field_id = ?::UUID",
            [n, field_id],
        )
    # Enum option sets are owned by APPEND (derived from the data at ingest)
    # and never touched by clear — a cleared field keeps its last-known
    # options so open filter cards stay renderable (matching no one) instead
    # of stranding selections against an empty picker.
    if not include_values:
        return
    enum_fields = conn.execute(
        f"""
        SELECT f.custom_field_id::VARCHAR FROM {OPERATIONAL_PG_ALIAS}.app.custom_fields f
        JOIN {OPERATIONAL_PG_ALIAS}.app.datasets d ON d.dataset_id = f.dataset_id
        WHERE d.slug = ? AND f.field_type IN (SELECT unnest(?))
        """,
        [dataset_slug, list(_PICKER_TYPES)],
    ).fetchall()
    for (field_id,) in enum_fields:
        values = [
            r[0]
            for r in conn.execute(
                f"SELECT DISTINCT value FROM {custom_fields_fqn(dataset_slug)} WHERE field_id = ? ORDER BY value",
                [field_id],
            ).fetchall()
        ]
        conn.execute(
            f"UPDATE {OPERATIONAL_PG_ALIAS}.app.custom_fields SET values = ? WHERE custom_field_id = ?::UUID",
            [values, field_id],
        )


def query_context(conn: duckdb.DuckDBPyConnection, org_slug: str) -> tuple[ResolvedVersion, FieldCatalog]:
    """The active version + compiler catalog for an org, in one operational-PG
    round trip. Everything that can change between requests — the active
    pointer, the custom-field registry (fields are created/renamed by web-side
    writes this process never sees; archived included, saved segments must
    still compile) — is read fresh together; the version payload and the
    values-table probe come from caches (immutable / monotonic)."""
    with timed("resolve"):
        attach_operational_postgres(conn, get_settings())
        rows = heal_stale_attach(
            conn,
            lambda: conn.execute(
                f"""
                SELECT o.active_dataset_version_id, f.custom_field_id::VARCHAR, f.field_type
                FROM {OPERATIONAL_PG_ALIAS}.app.organizations o
                LEFT JOIN {OPERATIONAL_PG_ALIAS}.app.dataset_versions v
                    ON v.dataset_version_id = o.active_dataset_version_id
                LEFT JOIN {OPERATIONAL_PG_ALIAS}.app.custom_fields f ON f.dataset_id = v.dataset_id
                WHERE o.slug = ?
                """,
                [org_slug],
            ).fetchall(),
        )
        if not rows or rows[0][0] is None:
            raise NoActiveDatasetError(org_slug)
        version = resolve_version_by_id(conn, str(rows[0][0]))
    with timed("catalog"):
        custom_fields = {fid: ftype for (_vid, fid, ftype) in rows if fid is not None}
        if not custom_fields:
            return version, build_field_catalog(version.manifest, elections=election_registry(version.derived_metadata))
        return version, build_field_catalog(
            version.manifest,
            custom_table=custom_wide_table_for(conn, version.dataset_slug),
            custom_fields=custom_fields,
            elections=election_registry(version.derived_metadata),
        )


def catalog_for(conn: duckdb.DuckDBPyConnection, version: ResolvedVersion) -> FieldCatalog:
    """The compiler catalog for a resolved version: manifest fields plus the
    dataset's custom fields (archived included — saved segments referencing an
    archived field must still compile). One small PG read + one table probe
    per request."""
    with timed("catalog"):
        return _catalog_for(conn, version)


def _catalog_for(conn: duckdb.DuckDBPyConnection, version: ResolvedVersion) -> FieldCatalog:
    attach_operational_postgres(conn, get_settings())
    rows = conn.execute(
        f"""
        SELECT f.custom_field_id::VARCHAR, f.field_type
        FROM {OPERATIONAL_PG_ALIAS}.app.custom_fields f
        JOIN {OPERATIONAL_PG_ALIAS}.app.datasets d ON d.dataset_id = f.dataset_id
        WHERE d.slug = ?
        """,
        [version.dataset_slug],
    ).fetchall()
    return build_field_catalog(
        version.manifest,
        custom_table=custom_wide_table_for(conn, version.dataset_slug),
        custom_fields={r[0]: r[1] for r in rows},
        elections=election_registry(version.derived_metadata),
    )


def list_upload_columns(conn: duckdb.DuckDBPyConnection, path: str) -> list[str]:
    """Load a tabular upload into `_upload` and return its column names.
    Format by magic bytes: parquet ("PAR1") or CSV (header row required,
    all_varchar so ids keep leading zeros). Shared by append inspect (two
    columns) and import inspect (any width)."""
    with open(path, "rb") as f:
        magic = f.read(4)
    if magic == b"PAR1":
        conn.execute("CREATE OR REPLACE TEMP TABLE _upload AS SELECT * FROM read_parquet(?)", [path])
    else:
        conn.execute(
            "CREATE OR REPLACE TEMP TABLE _upload AS SELECT * FROM read_csv(?, all_varchar = true, header = true)",
            [path],
        )
    cols = [r[0] for r in conn.execute("DESCRIBE _upload").fetchall()]
    if not cols:
        raise ValueError("Uploaded file has no columns.")
    return cols


def load_upload_table(conn: duckdb.DuckDBPyConnection, path: str) -> list[str]:
    """Load an append file into `_upload` and return its two column names."""
    cols = list_upload_columns(conn, path)
    if len(cols) != 2:
        raise ValueError(f"File has {len(cols)} column{'' if len(cols) == 1 else 's'}, must have two (IDs and values).")
    return cols


def parse_upload(
    conn: duckdb.DuckDBPyConnection,
    source: str,
    field_type: str,
    label_arg: str | None,
) -> tuple[str, int, int]:
    """Load → normalize → validate one upload file. Leaves the normalized
    rows in the `_rows` temp table for the caller and returns
    (label, row_count, skipped_count). Pure DuckDB — tests run it against an
    in-memory connection with fixture CSVs."""
    if field_type not in _FIELD_TYPES:
        raise ValueError(f"Unknown field type {field_type!r}.")
    cols = load_upload_table(conn, source)
    # The field name is the dialog's override, else the value column's header.
    label = (label_arg or "").strip() or cols[1].strip()
    if not label:
        raise ValueError("The value column needs a header name.")
    id_col = f'CAST("{cols[0]}" AS VARCHAR)'

    # Normalize to (external_id, label, value); trim, drop empties, dedupe.
    # One value per person: on in-file duplicates, keep max() — deterministic,
    # and dup ids in a scalar file are a data smell rather than a supported
    # feature. Multi Category joins duplicates into one comma list instead,
    # so repeated ids union their values.
    agg = "string_agg({0}, ',')" if field_type == "enum_multi" else "max({0})"
    conn.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE _rows AS
        SELECT trim({id_col}) AS external_id, ? AS label,
            {agg.format(f'trim(CAST("{cols[1]}" AS VARCHAR))')} AS value
        FROM _upload
        WHERE trim({id_col}) <> '' AND trim(CAST("{cols[1]}" AS VARCHAR)) <> ''
        GROUP BY trim({id_col})
        """,
        [label],
    )
    # Multi Category cells are comma lists: one row per distinct value, so a
    # person carries several rows for the field.
    if field_type == "enum_multi":
        conn.execute(
            """
            CREATE OR REPLACE TEMP TABLE _rows AS
            SELECT DISTINCT r.external_id, r.label, trim(part) AS value
            FROM _rows r, unnest(string_split(r.value, ',')) AS t(part)
            WHERE trim(part) <> ''
            """
        )
    row = conn.execute("SELECT count(DISTINCT external_id) FROM _rows").fetchone()
    row_count = row[0] if row else 0
    if row_count == 0:
        raise ValueError("No usable rows in the uploaded file.")
    # Rows with an id but a blank value are ignored entirely (not written;
    # a merge keeps their prior values) — counted so the dialog can say so.
    # Blank CSV cells arrive as NULL (not '') — count both shapes.
    skipped = conn.execute(
        f"""SELECT count(*) FROM _upload
        WHERE trim({id_col}) <> ''
            AND ("{cols[1]}" IS NULL OR trim(CAST("{cols[1]}" AS VARCHAR)) = '')"""
    ).fetchone()
    skipped_count = skipped[0] if skipped else 0

    # Typed values are validated at ingest — fail loudly with an example
    # rather than storing values that silently never match at query time
    # (query-side try_cast is the same arbiter: plain or scientific
    # notation for numbers, ISO YYYY-MM-DD for dates).
    if field_type in ("number", "date"):
        cast = "DOUBLE" if field_type == "number" else "DATE"
        bad = conn.execute(
            f"SELECT count(*), any_value(value) FROM _rows WHERE try_cast(value AS {cast}) IS NULL"
        ).fetchone()
        if bad and bad[0] > 0:
            kind = "numbers" if field_type == "number" else "dates (expected YYYY-MM-DD)"
            raise ValueError(f'{bad[0]} of {row_count} values aren\'t {kind} — e.g. "{bad[1]}".')

    if field_type in _PICKER_TYPES:
        distinct = conn.execute("SELECT count(DISTINCT value) FROM _rows").fetchone()[0]
        if distinct > _ENUM_VALUES_CAP:
            raise ValueError(
                f"{distinct} distinct values is too many for a Category field "
                f"(max {_ENUM_VALUES_CAP}). Use Code to match whole values "
                f"(like districts), or Text to search within them (like names)."
            )

    return label, row_count, skipped_count


def append_custom_fields(
    conn: duckdb.DuckDBPyConnection,
    *,
    dataset_id: str,
    dataset_slug: str,
    upload_id: str,
    source: str,
    field_type: str,
    label: str | None,
    custom_field_id: str | None = None,
    replace: bool = False,
) -> dict[str, Any]:
    """One synchronous append: parse the file at `source`, upsert the registry,
    write values into the lake, sync coverage/enum options, and return
    `{fields, rowCount, skippedCount, matchedCount}` for the dialog.
    `custom_field_id` targets an existing field (its label and type win):
    a merge replaces values only for people in the file, `replace` clears
    the field first. Without it the append creates a new field and rejects
    a taken name.
    Raises ValueError with a user-facing message on any parse/validation
    failure — nothing is written in that case."""
    attach_operational_postgres(conn, get_settings())
    if custom_field_id is not None:
        target = conn.execute(
            f"""
            SELECT label, field_type FROM {OPERATIONAL_PG_ALIAS}.app.custom_fields
            WHERE custom_field_id = ?::UUID AND dataset_id = ?::UUID
            """,
            [custom_field_id, dataset_id],
        ).fetchone()
        if target is None:
            raise ValueError("Field not found.")
        label, field_type = target
    label, row_count, skipped_count = parse_upload(conn, source, field_type, label)
    if custom_field_id is None:
        taken = conn.execute(
            f"""
            SELECT label FROM {OPERATIONAL_PG_ALIAS}.app.custom_fields
            WHERE dataset_id = ?::UUID AND lower(label) = lower(?)
            """,
            [dataset_id, label],
        ).fetchone()
        if taken is not None:
            raise ValueError(f'A field named "{taken[0]}" already exists. Use Merge or Replace to update it.')

    _upsert_registry(conn, dataset_id, field_type)
    conn.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE _rows_ids AS
        SELECT r.external_id, f.custom_field_id::VARCHAR AS field_id, r.value
        FROM _rows r
        JOIN {OPERATIONAL_PG_ALIAS}.app.custom_fields f
            ON f.label = r.label AND f.dataset_id = ?::UUID
        """,
        [dataset_id],
    )
    matched_count = _matched_count(conn, dataset_slug)

    ensure_custom_fields_table(conn, dataset_slug)
    # The table now exists — drop any cached "no values table" miss.
    _values_table_cache.pop(dataset_slug, None)
    values_table = custom_fields_fqn(dataset_slug)
    conn.execute("BEGIN TRANSACTION")
    try:
        # Replace clears the whole field; a merge only the listed people.
        scope = "" if replace else "AND external_id IN (SELECT external_id FROM _rows_ids)"
        conn.execute(
            f"""
            DELETE FROM {values_table}
            WHERE field_id IN (SELECT DISTINCT field_id FROM _rows_ids) {scope}
            """
        )
        conn.execute(
            f"INSERT INTO {values_table} SELECT external_id, field_id, value, ? FROM _rows_ids",
            [upload_id],
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise

    sync_registry(conn, dataset_slug)
    rebuild_custom_wide(conn, dataset_slug)
    labels = [r[0] for r in conn.execute("SELECT DISTINCT label FROM _rows ORDER BY label").fetchall()]
    # The label is for the dialog's success message; the id keys the
    # provenance row (labels are display-only and renameable).
    field_id = conn.execute("SELECT DISTINCT field_id FROM _rows_ids").fetchone()
    return {
        "fields": labels,
        "customFieldId": field_id[0] if field_id else None,
        "rowCount": row_count,
        "skippedCount": skipped_count,
        "matchedCount": matched_count,
    }


def _upsert_registry(conn: duckdb.DuckDBPyConnection, dataset_id: str, field_type: str) -> None:
    """Ensure a registry row per label in `_rows`: insert missing (typed) and
    revive archived. Type conflicts can't reach here — a new field's label is
    free, and an update takes its type from the registry."""
    conn.execute(
        f"""
        INSERT INTO {OPERATIONAL_PG_ALIAS}.app.custom_fields (custom_field_id, dataset_id, label, field_type)
        SELECT uuid(), ?::UUID, label, ? FROM (SELECT DISTINCT label FROM _rows)
        WHERE label NOT IN (
            SELECT label FROM {OPERATIONAL_PG_ALIAS}.app.custom_fields WHERE dataset_id = ?::UUID
        )
        """,
        [dataset_id, field_type, dataset_id],
    )
    conn.execute(
        f"""
        UPDATE {OPERATIONAL_PG_ALIAS}.app.custom_fields SET archived_at = NULL
        WHERE dataset_id = ?::UUID AND archived_at IS NOT NULL
            AND label IN (SELECT DISTINCT label FROM _rows)
        """,
        [dataset_id],
    )


def _matched_count(conn: duckdb.DuckDBPyConnection, dataset_slug: str) -> int | None:
    """Distinct uploaded ids present in the dataset's latest ready version, or
    None when the dataset has no ready version yet. Informational — unmatched
    ids are kept; they may match a later version."""
    row = conn.execute(
        f"""
        SELECT max(v.version_number)
        FROM {OPERATIONAL_PG_ALIAS}.app.dataset_versions v
        JOIN {OPERATIONAL_PG_ALIAS}.app.datasets d ON d.dataset_id = v.dataset_id
        WHERE d.slug = ? AND v.status = 'ready'
        """,
        [dataset_slug],
    ).fetchone()
    if row is None or row[0] is None:
        return None
    persons = table_fqn(dataset_version_schema(dataset_slug, row[0]), "persons_geocoded")
    matched = conn.execute(
        f"""
        SELECT count(DISTINCT r.external_id) FROM _rows r
        WHERE r.external_id IN (SELECT external_id FROM {persons})
        """
    ).fetchone()
    return matched[0] if matched else 0


def ingest_custom_columns(
    conn: duckdb.DuckDBPyConnection,
    *,
    dataset_id: str,
    dataset_slug: str,
    upload_id: str,
    table: str,
    mappings: list[CustomColumnMapping],
    persons_table: str | None = None,
) -> list[str]:
    """Turn mapped columns on `table` (a persons_raw with extras) into custom
    fields. Each mapping is validated and written like a single-field append
    (merge into an existing same-label field). When `persons_table` is set,
    only ids present there are written (the import filter's survivors).
    Returns the labels written. Raises ValueError with a user-facing message
    on validation failure."""
    if not mappings:
        return []
    attach_operational_postgres(conn, get_settings())
    table_columns = {row[0] for row in conn.execute(f"DESCRIBE {table}").fetchall()}
    if "external_id" not in table_columns:
        raise ValueError("The import table is missing external_id.")

    seen_labels: set[str] = set()
    resolved: list[tuple[str, str, str]] = []  # source_column, label, field_type
    for mapping in mappings:
        source = mapping.source_column.strip()
        if not source or source not in table_columns:
            raise ValueError(f"Custom column {mapping.source_column!r} is not in the import file.")
        if mapping.field_type not in _FIELD_TYPES:
            raise ValueError(f"Unknown field type {mapping.field_type!r}.")
        label = mapping.label.strip() or source
        if not label:
            raise ValueError("Each custom column needs a field name.")
        key = label.lower()
        if key in seen_labels:
            raise ValueError(f'Custom column label "{label}" is used more than once.')
        seen_labels.add(key)
        existing = conn.execute(
            f"""
            SELECT field_type FROM {OPERATIONAL_PG_ALIAS}.app.custom_fields
            WHERE dataset_id = ?::UUID AND lower(label) = lower(?)
            """,
            [dataset_id, label],
        ).fetchone()
        if existing is not None and existing[0] != mapping.field_type:
            raise ValueError(
                f'A field named "{label}" already exists with a different type. '
                "Rename this column's field name, or clear the existing field first."
            )
        resolved.append((source, label, mapping.field_type))

    labels_written: list[str] = []
    for source, label, field_type in resolved:
        _rows_from_table_column(conn, table, source, label, field_type, persons_table)
        row = conn.execute("SELECT count(DISTINCT external_id) FROM _rows").fetchone()
        if not row or row[0] == 0:
            # Column present but entirely blank — skip rather than fail the import.
            continue
        _validate_rows_type(conn, field_type, row[0])
        _upsert_registry(conn, dataset_id, field_type)
        conn.execute(
            f"""
            CREATE OR REPLACE TEMP TABLE _rows_ids AS
            SELECT r.external_id, f.custom_field_id::VARCHAR AS field_id, r.value
            FROM _rows r
            JOIN {OPERATIONAL_PG_ALIAS}.app.custom_fields f
                ON f.label = r.label AND f.dataset_id = ?::UUID
            """,
            [dataset_id],
        )
        ensure_custom_fields_table(conn, dataset_slug)
        _values_table_cache.pop(dataset_slug, None)
        values_table = custom_fields_fqn(dataset_slug)
        conn.execute("BEGIN TRANSACTION")
        try:
            conn.execute(
                f"""
                DELETE FROM {values_table}
                WHERE field_id IN (SELECT DISTINCT field_id FROM _rows_ids)
                  AND external_id IN (SELECT external_id FROM _rows_ids)
                """
            )
            conn.execute(
                f"INSERT INTO {values_table} SELECT external_id, field_id, value, ? FROM _rows_ids",
                [upload_id],
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        labels_written.append(label)

    if labels_written:
        sync_registry(conn, dataset_slug)
        rebuild_custom_wide(conn, dataset_slug)
    return labels_written


def _rows_from_table_column(
    conn: duckdb.DuckDBPyConnection,
    table: str,
    source_column: str,
    label: str,
    field_type: str,
    persons_table: str | None,
) -> None:
    """Normalize one persons_raw column into `_rows` (external_id, label, value)."""
    col = quote_ident(source_column)
    agg = "string_agg({0}, ',')" if field_type == "enum_multi" else "max({0})"
    value_expr = f"trim(CAST({col} AS VARCHAR))"
    scope = (
        f"AND trim(CAST(external_id AS VARCHAR)) IN (SELECT external_id FROM {persons_table})" if persons_table else ""
    )
    conn.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE _rows AS
        SELECT trim(CAST(external_id AS VARCHAR)) AS external_id, ? AS label,
            {agg.format(value_expr)} AS value
        FROM {table}
        WHERE trim(CAST(external_id AS VARCHAR)) <> ''
          AND {col} IS NOT NULL AND {value_expr} <> ''
          {scope}
        GROUP BY trim(CAST(external_id AS VARCHAR))
        """,
        [label],
    )
    if field_type == "enum_multi":
        conn.execute(
            """
            CREATE OR REPLACE TEMP TABLE _rows AS
            SELECT DISTINCT r.external_id, r.label, trim(part) AS value
            FROM _rows r, unnest(string_split(r.value, ',')) AS t(part)
            WHERE trim(part) <> ''
            """
        )


def _validate_rows_type(conn: duckdb.DuckDBPyConnection, field_type: str, row_count: int) -> None:
    """Same typed-value checks `parse_upload` applies after normalizing `_rows`."""
    if field_type in ("number", "date"):
        cast = "DOUBLE" if field_type == "number" else "DATE"
        bad = conn.execute(
            f"SELECT count(*), any_value(value) FROM _rows WHERE try_cast(value AS {cast}) IS NULL"
        ).fetchone()
        if bad and bad[0] > 0:
            kind = "numbers" if field_type == "number" else "dates (expected YYYY-MM-DD)"
            raise ValueError(f'{bad[0]} of {row_count} values aren\'t {kind} — e.g. "{bad[1]}".')
    if field_type in _PICKER_TYPES:
        distinct = conn.execute("SELECT count(DISTINCT value) FROM _rows").fetchone()[0]
        if distinct > _ENUM_VALUES_CAP:
            raise ValueError(
                f"{distinct} distinct values is too many for a Category field "
                f"(max {_ENUM_VALUES_CAP}). Use Code to match whole values "
                f"(like districts), or Text to search within them (like names)."
            )
