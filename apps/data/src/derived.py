"""Version-level derived metadata — properties computed once from a dataset
version's data at import time and cached on `dataset_versions.derived_metadata`
(Postgres), so reads never recompute them over the immutable version's rows.

Computed here (data already hot post-import) and written by `finalize_version`;
the web reads the blob straight from Postgres, like it reads the manifest. Add a
new derived property by extending `compute_derived_metadata`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import duckdb
from src.dsl.elections import ELECTIONS_TABLE, Election

if TYPE_CHECKING:
    from src.importers.base import Manifest


def compute_derived_metadata(conn: duckdb.DuckDBPyConnection, geocoded_fqn: str, manifest: Manifest) -> dict[str, Any]:
    """Derive all cached properties for a freshly-built version. `geocoded_fqn`
    is the persons_geocoded table; `manifest` drives what's derivable. Callers
    read `rowCount` back from the result (it replaces a separate count query)."""
    derived: dict[str, Any] = {
        "rowCount": conn.execute(f"SELECT count(*) FROM {geocoded_fqn}").fetchone()[0],
    }
    elections = _read_elections(conn, geocoded_fqn, manifest)
    if elections is not None:
        derived["elections"] = elections
    bounds = _read_bounds(conn, geocoded_fqn)
    if bounds is not None:
        derived["bounds"] = bounds
    geocoding = _read_geocoding(conn, geocoded_fqn)
    if geocoding is not None:
        derived["geocoding"] = geocoding
    return derived


def _read_geocoding(conn: duckdb.DuckDBPyConnection, geocoded_fqn: str) -> dict[str, Any] | None:
    """Match-rate summary + per-reason unmatched counts from the version's
    retained geocoding tables. None when `geocoding_summary` isn't there yet
    (unit fixtures that only build `persons_geocoded`)."""
    # `geocoded_fqn` is usually `ducklake.<schema>.persons_geocoded`; bare
    # `persons_geocoded` (unit fixtures) shares the connection's default schema.
    if "." in geocoded_fqn:
        summary_fqn = f"{geocoded_fqn.rsplit('.', 1)[0]}.geocoding_summary"
        failures_fqn = f"{geocoded_fqn.rsplit('.', 1)[0]}.geocode_failures"
    else:
        summary_fqn = "geocoding_summary"
        failures_fqn = "geocode_failures"
    try:
        row = conn.execute(
            f"""
            SELECT total_persons, matched, unmatched, match_pct
            FROM {summary_fqn}
            """
        ).fetchone()
    except duckdb.CatalogException:
        return None
    if row is None:
        return None
    total_persons, matched, unmatched, match_pct = row
    try:
        reason_rows = conn.execute(
            f"""
            SELECT reason, count(*) AS n
            FROM {failures_fqn}
            GROUP BY reason
            ORDER BY n DESC, reason
            """
        ).fetchall()
    except duckdb.CatalogException:
        reason_rows = []
    return {
        "totalPersons": int(total_persons),
        "matched": int(matched),
        "unmatched": int(unmatched),
        "matchPct": float(match_pct) if match_pct is not None else 0.0,
        "byReason": [{"reason": reason, "count": int(n)} for reason, n in reason_rows],
    }


def _read_bounds(conn: duckdb.DuckDBPyConnection, geocoded_fqn: str) -> list[float] | None:
    """`[west, south, east, north]` over the version's geocoded persons — the
    frame maps open on. None when nothing geocoded."""
    row = conn.execute(
        f"SELECT min(longitude), min(latitude), max(longitude), max(latitude) FROM {geocoded_fqn}"
    ).fetchone()
    if row is None or any(v is None for v in row):
        return None
    return [float(v) for v in row]


def _read_elections(
    conn: duckdb.DuckDBPyConnection, geocoded_fqn: str, manifest: Manifest
) -> list[dict[str, Any]] | None:
    """The version's election registry — the voting-history filters' options
    and the bit assignment the compiler maps selections through. Each entry
    names its `election` (the key without its party), the picker's row for it.
    Read back from the `elections` table assembly wrote, the single
    bit-assignment source. None when the dataset has no voting-history-detail
    field."""
    field = next(
        (fd for section in manifest.fields for fd in section if fd.filter_kind == "voting-history-detail"),
        None,
    )
    if field is None:
        return None
    elections_fqn = f"{geocoded_fqn.rsplit('.', 1)[0]}.{ELECTIONS_TABLE}"
    rows = conn.execute(f"SELECT key, year, type, date, party, bit FROM {elections_fqn} ORDER BY bit").fetchall()
    entries = [Election(key, year, type_, date, party, bit) for key, year, type_, date, party, bit in rows]
    return [
        {
            "value": e.key,
            "election": e.election,
            "bit": e.bit,
            "year": e.year,
            "type": e.type,
            "date": e.date,
            "party": e.party,
        }
        for e in entries
    ]
