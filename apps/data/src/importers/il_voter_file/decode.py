"""Read Illinois "Preferred Single File" voter files into a raw table.

The State Board of Elections' single-file layout (IVRS), as each election
jurisdiction distributes it: a quoted CSV with a header row, every row ending
in a trailing comma. Each voter carries up to 15 elections of history as
numbered slots (`ElectionDate1`, `ElectionType1`, `Party1`, …), the same
election in the same slot throughout a file, and their districts as numbered
`DistrictTypeN` columns, each `TYPE - VALUE` (`WD - 32`). How many district
columns a file has depends on what was requested, so they're read by type code,
not position.

Columns are matched by name from each file's own header (`raw_column_name`).
Values are read faithfully: trimmed, blanks as NULL. A file is read as UTF-8,
or as Windows-1252 if it isn't valid UTF-8. Rows with the wrong number of
fields are skipped and logged. Voters whose address is withheld (every address
field reads `Redacted`) and voters with no city or ZIP can't be placed, so
they're dropped on read and counted in the log.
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

SourceFormat = Literal["text", "zip"]

# History slots per voter.
HISTORY_SLOTS = 15

# The fields as the header spells them, in file order, before the district columns.
LAYOUT: list[str] = [
    "SUID",
    "JID",
    "LastName",
    "FirstName",
    "MiddleName",
    "NameSuffix",
    "RegistrationDate",
    "Age",
    "DateModified",
    "Status",
    "Sex",
    "Telephone",
    "EmailAddress",
    "VoteHouseNumber",
    "VotePreDirection",
    "VoteStreetName",
    "VoteStreetType",
    "VotePostDirection",
    "VoteAddress",
    "VoteCity",
    "VoteState",
    "VoteZip",
    "Address1",
    "Address2",
    "Address3",
    "MailLine1",
    "MailLine2",
    "MailLine3",
    "MailCity",
    "MailState",
    "MailZip",
    "MailCountry",
    *(field for n in range(1, HISTORY_SLOTS + 1) for field in (f"ElectionDate{n}", f"ElectionType{n}", f"Party{n}")),
]
LAYOUT_COLUMNS: list[str] = [raw_column_name(f) for f in LAYOUT]
_REQUIRED = ("suid", "jid", "lastname", "firstname", "votestreetname", "votecity", "votezip")

# District type code → raw column. PN, the precinct's name (`PRECINCT 3  WARD
# 32`), repeats PR and WD. Other codes are counted in the log and not read.
DISTRICT_COLUMNS: dict[str, str] = {
    "PR": "district_pr",
    "PN": "district_pn",
    "WD": "district_wd",
    "CB": "district_cb",
}

RAW_COLUMNS: list[str] = LAYOUT_COLUMNS + list(DISTRICT_COLUMNS.values())

_DISTRICT_FIELD = re.compile(r"^districttype\d+$")
_TEXT_MEMBER = re.compile(r".*\.(txt|csv)$", re.IGNORECASE)

# The withheld-address placeholder.
REDACTED = "Redacted"

# One file's read errors.
_REJECTS_SCAN, _REJECTS = "il_rejects_scan", "il_rejects"


# The voter file's formats by extension.
FORMATS: dict[str, SourceFormat] = {".txt": "text", ".csv": "text", ".zip": "zip"}


def source_format(source: str) -> SourceFormat | None:
    """A source's format by extension. None if unsupported."""
    return FORMATS.get(source_extension(source))


def read_voter_file(source: str, table_fqn: str, conn: duckdb.DuckDBPyConnection) -> None:
    """The voter file (`.txt` or `.csv`), or each `.txt` and `.csv` in a `.zip`, → `table_fqn`."""
    fmt = source_format(source)
    if fmt is None:
        raise SourceUnreadableError(
            f"{redact_source(source)!r} must be an Illinois voter file .txt or .csv, or a .zip of one."
        )
    conn.execute(f"CREATE OR REPLACE TABLE {table_fqn} ({', '.join(f'{c} VARCHAR' for c in RAW_COLUMNS)})")
    if fmt == "text":
        check_source_exists(source)
        _append_file(source, None, lambda: source_chunks(source), table_fqn, conn)
        return
    for member in check_zip(source, _TEXT_MEMBER, "voter file (.txt or .csv)"):
        _append_file(source, member, lambda m=member: zip_member_chunks(source, m), table_fqn, conn)


def _value_sql(expression: str) -> str:
    """A field trimmed, blank as NULL."""
    return f"NULLIF(trim({expression}, {sql_str(TRIM_CHARS)}), '')"


# A district field reads `TYPE - VALUE`: the code before the first ` - `, the value after it.
_SEPARATOR = sql_str(" - ")


def _district_code_sql(column: str) -> str:
    return _value_sql(f"split_part({column}, {_SEPARATOR}, 1)")


def _district_value_sql(column: str) -> str:
    after = _value_sql(f"substr({column}, strpos({column}, {_SEPARATOR}) + 3)")
    return f"CASE WHEN strpos({column}, {_SEPARATOR}) > 0 THEN {after} END"


def _append_file(
    source: str,
    member: str | None,
    chunks: Callable[[], Iterator[bytes]],
    table_fqn: str,
    conn: duckdb.DuckDBPyConnection,
) -> None:
    """Stream one file onto `table_fqn`, its columns matched by name from its own
    header row, dropping and counting voters who can't be placed."""
    name = member or redact_source(source)
    header = first_line(source, member).removeprefix(codecs.BOM_UTF8).decode("latin-1")
    fields = next(csv.reader([header]), [])
    positions: dict[str, int] = {}
    district_positions: list[int] = []
    for i, field in enumerate(fields, start=1):
        column = raw_column_name(field)
        if column in LAYOUT_COLUMNS:
            positions.setdefault(column, i)
        elif _DISTRICT_FIELD.match(column):
            district_positions.append(i)
    missing = [c for c in _REQUIRED if c not in positions]
    if missing:
        raise SourceUnreadableError(f"{name!r} is missing columns: {', '.join(missing)}.")

    def select(stream_path: str) -> str:
        struct = ", ".join(f"'c{i:02d}': 'VARCHAR'" for i in range(1, len(fields) + 1))
        layout = [
            f"{_value_sql(f'c{positions[column]:02d}')} AS {column}"
            if column in positions
            else f"CAST(NULL AS VARCHAR) AS {column}"
            for column in LAYOUT_COLUMNS
        ]
        district_fields = [f"c{i:02d}" for i in district_positions]
        codes = [_district_code_sql(f) for f in district_fields]
        districts = [
            "coalesce("
            + ", ".join(
                f"CASE WHEN {_district_code_sql(f)} = {sql_str(code)} THEN {_district_value_sql(f)} END"
                for f in district_fields
            )
            + f") AS {column}"
            if district_fields
            else f"CAST(NULL AS VARCHAR) AS {column}"
            for code, column in DISTRICT_COLUMNS.items()
        ]
        district_codes = f"[{', '.join(codes)}]::VARCHAR[]"
        projections = ",\n    ".join([*layout, *districts, f"{district_codes} AS district_codes"])
        reader = (
            f"read_csv({sql_str(stream_path)}, header=true, auto_detect=false, delim=',', quote='\"', "
            f"escape='\"', all_varchar=true, columns={{{struct}}}, ignore_errors=true, store_rejects=true, "
            f"rejects_scan={sql_str(_REJECTS_SCAN)}, rejects_table={sql_str(_REJECTS)})"
        )
        return f"SELECT\n    {projections}\nFROM {reader}"

    # The file's rows before the unplaceable ones are dropped.
    stage = f"{table_fqn}_stage"
    try:
        _stage(chunks, select, stage, conn)
        skipped = conn.execute(f"SELECT count(DISTINCT line) FROM temp.{_REJECTS}").fetchone()[0]
        if skipped:
            logger.warning("Skipped %d malformed rows in %s", skipped, name)
        _log_unread_district_types(name, stage, conn)
        _log_unplaceable(name, stage, conn)
        columns = ", ".join(RAW_COLUMNS)
        conn.execute(f"INSERT INTO {table_fqn} ({columns}) SELECT {columns} FROM {stage} WHERE {_PLACEABLE}")
    finally:
        conn.execute(f"DROP TABLE IF EXISTS {stage}")
        conn.execute(f"DROP TABLE IF EXISTS temp.{_REJECTS}")
        conn.execute(f"DROP TABLE IF EXISTS temp.{_REJECTS_SCAN}")


def _stage(
    chunks: Callable[[], Iterator[bytes]],
    select: Callable[[str], str],
    stage: str,
    conn: duckdb.DuckDBPyConnection,
) -> None:
    """Read one file into `stage` as UTF-8, or again as Windows-1252 if
    it isn't valid UTF-8. Bytes Windows-1252 leaves undefined are dropped."""
    try:
        stream_text_to_table(chunks, select, stage, conn, encoding="utf-8")
    except UnicodeDecodeError:
        conn.execute(f"DROP TABLE IF EXISTS temp.{_REJECTS}")
        conn.execute(f"DROP TABLE IF EXISTS temp.{_REJECTS_SCAN}")
        stream_text_to_table(chunks, select, stage, conn, encoding="cp1252", errors="ignore")


_REDACTED_SQL = (
    f"{sql_str(REDACTED)} IN (coalesce(votehousenumber, ''), coalesce(votestreetname, ''), coalesce(votecity, ''))"
)
_ZIP_SQL = "regexp_full_match(coalesce(votezip, ''), '[0-9]{5}(-?[0-9]{4})?')"
_PLACEABLE = f"NOT ({_REDACTED_SQL}) AND votecity IS NOT NULL AND {_ZIP_SQL}"


def _log_unplaceable(name: str, stage: str, conn: duckdb.DuckDBPyConnection) -> None:
    """Log how many of the voters in `stage` are dropped, by reason."""
    redacted, no_city, no_zip = conn.execute(
        f"""
        SELECT
            count(*) FILTER (WHERE {_REDACTED_SQL}),
            count(*) FILTER (WHERE NOT ({_REDACTED_SQL}) AND votecity IS NULL),
            count(*) FILTER (WHERE NOT ({_REDACTED_SQL}) AND votecity IS NOT NULL AND NOT {_ZIP_SQL})
        FROM {stage}
        """
    ).fetchone()
    for count, reason in ((redacted, "with a withheld address"), (no_city, "with no city"), (no_zip, "with no ZIP")):
        if count:
            logger.info("Dropped %d voters %s in %s", count, reason, name)


def _log_unread_district_types(name: str, stage: str, conn: duckdb.DuckDBPyConnection) -> None:
    """Log the district type codes the file carries that aren't read, with how
    many voters have each."""
    known = ", ".join(sql_str(code) for code in DISTRICT_COLUMNS)
    rows = conn.execute(
        f"""
        SELECT code, count(*) FROM (SELECT unnest(district_codes) AS code FROM {stage})
        WHERE code IS NOT NULL AND code NOT IN ({known})
        GROUP BY 1 ORDER BY 1
        """
    ).fetchall()
    for code, count in rows:
        logger.warning("Ignored district type %s (%d voters) in %s", code, count, name)
