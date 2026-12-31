"""Generic CSV → Person: columns already use Person names, so the transform
is normalization only (ZIP digits, state case), not a field rename."""

from __future__ import annotations

from src.importers.history import VOTING_HISTORY_TYPE
from src.importers.sql import where_sql
from src.models import Person

_OPTIONAL = {name for name, field in Person.model_fields.items() if not field.is_required()}


def generic_transformation_query(raw_table: str, predicate: str | None = None) -> str:
    """SQL projecting `persons_raw` onto the Person schema.

    Required columns pass through; optional ones that the file omitted stay
    NULL. ZIP keeps digits only (5 / 4); state is uppercased. Every row gets
    an empty `voting_history` — this importer has no history source, but
    downstream reads (person detail, publish) expect the column."""
    projections: list[str] = []
    for name in Person.model_fields:
        col = f"raw.{name}"
        if name == "zip5":
            expr = f"left(regexp_replace({col}, '[^0-9]', '', 'g'), 5)"
        elif name == "zip4":
            expr = f"left(regexp_replace({col}, '[^0-9]', '', 'g'), 4)"
        elif name == "county_fips":
            expr = f"lpad(regexp_replace({col}, '[^0-9]', '', 'g'), 5, '0')"
        elif name == "state":
            expr = f"upper({col})"
        else:
            expr = col
        if name in _OPTIONAL:
            # A blank optional stays NULL; required columns keep their trimmed text.
            projections.append(f"CASE WHEN {col} IS NULL THEN NULL ELSE {expr} END AS {name}")
        else:
            projections.append(f"{expr} AS {name}")
    projections.append(f"CAST([] AS {VOTING_HISTORY_TYPE}) AS voting_history")
    joined = ",\n    ".join(projections)
    return f"""
SELECT
    {joined}
FROM {raw_table} AS raw
{where_sql(predicate)}
"""
