"""Read Michigan Qualified Voter File exports into raw tables.

The Bureau of Elections' FOIA exports, laid out per its "Voter Registration File
Layout" (v08.01.2024) and "History File Layout" (v02.29.2024): quoted CSVs with
a header row, each shipped alone in a zip. Both are read as Windows-1252: the
voter list carries a few `’`, `–`, and `Š` in names and addresses, and history
is ASCII, every row ending in a trailing comma. The statewide history arrives
split into parts, so the history source takes a `.csv` or a `.zip` of any
number of them.

Columns are matched by name from each file's own header (`raw_column_name`), so
column order doesn't matter. Values are read faithfully: trimmed, blanks as NULL.
Rows with the wrong number of fields are skipped and counted rather than
repaired: the export glues an occasional pair of records onto one line.
"""

from __future__ import annotations

import codecs
import csv
import logging
import re
from typing import TYPE_CHECKING, Literal

from src.importers.base import SourceUnreadableError, raw_column_name, redact_source
from src.importers.streams import (
    TRIM_CHARS,
    check_source_exists,
    check_zip,
    first_line,
    source_chunks,
    source_extension,
    sql_str,
    stream_text_to_table,
    zip_member_chunks,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    import duckdb

logger = logging.getLogger("uvicorn")

SourceFormat = Literal["csv", "zip"]

# Bytes Windows-1252 leaves undefined (0x81, 0x8D, 0x8F, 0x90, 0x9D) are
# dropped, as C1 control bytes are from Latin-1 sources.
ENCODING = "cp1252"

# The voter list's fields as its header spells them, in file order.
VOTER_LAYOUT: list[str] = [
    "LAST_NAME",
    "FIRST_NAME",
    "MIDDLE_NAME",
    "NAME_SUFFIX",
    "YEAR_OF_BIRTH",
    "GENDER",
    "REGISTRATION_DATE",
    "STREET_NUMBER_PREFIX",
    "STREET_NUMBER",
    "STREET_NUMBER_SUFFIX",
    "DIRECTION_PREFIX",
    "STREET_NAME",
    "STREET_TYPE",
    "DIRECTION_SUFFIX",
    "EXTENSION",
    "CITY",
    "STATE",
    "ZIP_CODE",
    "MAILING_ADDRESS_LINE_ONE",
    "MAILING_ADDRESS_LINE_TWO",
    "MAILING_ADDRESS_LINE_THREE",
    "MAILING_ADDRESS_LINE_FOUR",
    "MAILING_ADDRESS_LINE_FIVE",
    "VOTER_IDENTIFICATION_NUMBER",
    "COUNTY_CODE",
    "COUNTY_NAME",
    "JURISDICTION_CODE",
    "JURISDICTION_NAME",
    "PRECINCT",
    "WARD",
    "SCHOOL_DISTRICT_CODE",
    "SCHOOL_DISTRICT_NAME",
    "STATE_HOUSE_DISTRICT_CODE",
    "STATE_HOUSE_DISTRICT_NAME",
    "STATE_SENATE_DISTRICT_CODE",
    "STATE_SENATE_DISTRICT_NAME",
    "US_CONGRESS_DISTRICT_CODE",
    "US_CONGRESS_DISTRICT_NAME",
    "COUNTY_COMMISSIONER_DISTRICT_CODE",
    "COUNTY_COMMISSIONER_DISTRICT_NAME",
    "VILLAGE_DISTRICT_CODE",
    "VILLAGE_DISTRICT_NAME",
    "VILLAGE_PRECINCT",
    "SCHOOL_PRECINCT",
    "IS_PERM_AV_BALLOT_VOTER",
    "VOTER_STATUS_TYPE_CODE",
    "UOCAVA_STATUS_CODE",
    "UOCAVA_STATUS_NAME",
    "IS_PERM_AV_APP_VOTER",
]
VOTER_COLUMNS: list[str] = [raw_column_name(f) for f in VOTER_LAYOUT]
_VOTER_REQUIRED = (
    "last_name",
    "first_name",
    "street_number",
    "street_name",
    "city",
    "zip_code",
    "voter_identification_number",
    "county_code",
    "jurisdiction_code",
    "precinct",
)

HISTORY_LAYOUT: list[str] = [
    "VOTER_IDENTIFICATION_NUMBER",
    "COUNTY_CODE",
    "COUNTY_NAME",
    "JURISDICTION_CODE",
    "JURISDICTION_NAME",
    "SCHOOL_DISTRICT_CODE",
    "SCHOOL_DISTRICT_NAME",
    "ELECTION_DATE",
]
HISTORY_COLUMNS: list[str] = [raw_column_name(f) for f in HISTORY_LAYOUT]
_HISTORY_REQUIRED = ("voter_identification_number", "election_date")

_CSV_MEMBER = re.compile(r".*\.csv$", re.IGNORECASE)


# The voter list's and history's formats by extension.
FORMATS: dict[str, SourceFormat] = {".csv": "csv", ".zip": "zip"}


def source_format(source: str) -> SourceFormat | None:
    """A source's format by extension. None if unsupported."""
    return FORMATS.get(source_extension(source))


def read_voter_list(source: str, table_fqn: str, conn: duckdb.DuckDBPyConnection) -> None:
    """The voter list `.csv`, or the `.csv` in its `.zip`, → `table_fqn`."""
    _create_empty(table_fqn, VOTER_COLUMNS, conn)
    _read_csvs(source, "voter list", table_fqn, VOTER_COLUMNS, _VOTER_REQUIRED, conn)


def read_history(source: str, table_fqn: str, conn: duckdb.DuckDBPyConnection) -> None:
    """A history `.csv`, or every `.csv` in a history `.zip`, → `table_fqn`."""
    create_empty_history(table_fqn, conn)
    _read_csvs(source, "voter history", table_fqn, HISTORY_COLUMNS, _HISTORY_REQUIRED, conn)


def create_empty_history(table_fqn: str, conn: duckdb.DuckDBPyConnection) -> None:
    """An empty history table, for an import without history."""
    _create_empty(table_fqn, HISTORY_COLUMNS, conn)


def _create_empty(table_fqn: str, columns: list[str], conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute(f"CREATE OR REPLACE TABLE {table_fqn} ({', '.join(f'{c} VARCHAR' for c in columns)})")


def _read_csvs(
    source: str,
    kind: str,
    table_fqn: str,
    columns: list[str],
    required: tuple[str, ...],
    conn: duckdb.DuckDBPyConnection,
) -> None:
    """Append the `.csv` source, or each `.csv` in the `.zip` source, onto `table_fqn`."""
    fmt = source_format(source)
    if fmt is None:
        raise SourceUnreadableError(f"{redact_source(source)!r} must be a Michigan {kind} .csv or a .zip of them.")
    if fmt == "csv":
        check_source_exists(source)
        _append_csv(source, None, lambda: source_chunks(source), table_fqn, columns, required, conn)
        return
    for member in check_zip(source, _CSV_MEMBER, f"{kind} (.csv)"):
        _append_csv(source, member, lambda m=member: zip_member_chunks(source, m), table_fqn, columns, required, conn)


def _append_csv(
    source: str,
    member: str | None,
    chunks: Callable[[], Iterator[bytes]],
    table_fqn: str,
    columns: list[str],
    required: tuple[str, ...],
    conn: duckdb.DuckDBPyConnection,
) -> None:
    """Stream one CSV onto `table_fqn`, its columns matched by name from its own
    header row. Rows whose field count doesn't match the header are skipped and
    logged."""
    name = member or redact_source(source)
    header = first_line(source, member).removeprefix(codecs.BOM_UTF8).decode("latin-1")
    fields = next(csv.reader([header]), [])
    positions: dict[str, int] = {}
    for i, field in enumerate(fields, start=1):
        column = raw_column_name(field)
        if column in columns:
            positions.setdefault(column, i)
    missing = [c for c in required if c not in positions]
    if missing:
        raise SourceUnreadableError(f"{name!r} is missing columns: {', '.join(missing)}.")

    # Dropped after each file, so the count is this file's alone.
    rejects_scan, rejects_table = "mi_rejects_scan", "mi_rejects"

    def select(stream_path: str) -> str:
        struct = ", ".join(f"'c{i:02d}': 'VARCHAR'" for i in range(1, len(fields) + 1))
        trim_set = sql_str(TRIM_CHARS)
        projections = ",\n    ".join(
            f"NULLIF(trim(c{positions[column]:02d}, {trim_set}), '') AS {column}"
            if column in positions
            else f"CAST(NULL AS VARCHAR) AS {column}"
            for column in columns
        )
        reader = (
            f"read_csv({sql_str(stream_path)}, header=true, auto_detect=false, delim=',', quote='\"', "
            f"escape='\"', all_varchar=true, columns={{{struct}}}, ignore_errors=true, store_rejects=true, "
            f"rejects_scan={sql_str(rejects_scan)}, rejects_table={sql_str(rejects_table)})"
        )
        return f"SELECT\n    {projections}\nFROM {reader}"

    stream_text_to_table(chunks, select, table_fqn, conn, encoding=ENCODING, errors="ignore", append=True)
    try:
        skipped = conn.execute(f"SELECT count(DISTINCT line) FROM temp.{rejects_table}").fetchone()[0]
    finally:
        conn.execute(f"DROP TABLE IF EXISTS temp.{rejects_table}")
        conn.execute(f"DROP TABLE IF EXISTS temp.{rejects_scan}")
    if skipped:
        logger.warning("Skipped %d malformed rows in %s", skipped, name)
