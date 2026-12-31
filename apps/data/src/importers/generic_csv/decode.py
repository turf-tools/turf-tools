"""Read a generic CSV/parquet whose columns are already Person field names."""

from __future__ import annotations

from src.importers.base import raw_column_name
from src.importers.tabular import Layout
from src.models import Person

# Person fields as the CSV should spell them (snake_case). Required ones must
# be present; optional ones load as NULL when omitted.
_PERSON_FIELDS = list(Person.model_fields)
_OPTIONAL = {name for name, field in Person.model_fields.items() if field.is_required() is False}

GENERIC_LAYOUT = Layout(
    name="Person",
    examples="external_id, first_name, last_name, address_line_1, city, state, zip5",
    fields=_PERSON_FIELDS,
    required=frozenset(raw_column_name(f) for f in _PERSON_FIELDS if f not in _OPTIONAL),
    zero_padded={"zip5": 5, "zip4": 4, "county_fips": 5},
)


def source_format(source: str) -> str | None:
    """`csv` / `parquet` from the path or URL, ignoring query strings."""
    path = source.split("?", 1)[0].rstrip("/").lower()
    if path.endswith(".csv"):
        return "csv"
    if path.endswith(".parquet"):
        return "parquet"
    return None
