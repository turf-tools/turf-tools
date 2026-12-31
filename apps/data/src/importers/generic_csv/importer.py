"""Generic Person-column CSV/parquet importer.

`sources → persons_validated` for a tabular file whose headers are already the
Person field names (`external_id`, `address_line_1`, …). No voter history; no
state-specific decode. An example CSV ships in `sample_data/file.csv`.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import duckdb
from src.importers.base import (
    FilterSpec,
    ImportFilter,
    SourceSpec,
    SourceUnreadableError,
    check_import_inputs,
    redact_source,
)
from src.importers.generic_csv.decode import GENERIC_LAYOUT, source_format
from src.importers.generic_csv.manifest import GENERIC_MANIFEST
from src.importers.generic_csv.transform import generic_transformation_query
from src.importers.sql import filter_predicate
from src.importers.streams import check_source_exists
from src.importers.tabular import load_tabular_to_table
from src.importers.validate import validated_persons
from src.tables import ensure_schema, table_fqn

if TYPE_CHECKING:
    from collections.abc import Mapping

    from src.importers.base import Manifest, Progress
    from src.models import TableRef


class GenericCsvImporter:
    """Curated importer for a CSV/parquet already laid out as Person columns."""

    name = "generic_csv"
    LABEL = "Generic CSV"
    # Headers that match these (via raw_column_name) are Person fields; anything
    # else is offered as a custom field on upload.
    PERSON_COLUMNS = tuple(GENERIC_LAYOUT.columns)
    SOURCES = (
        SourceSpec(
            key="file",
            label="People file",
            formats=(".csv", ".parquet"),
            example="file.csv",
        ),
    )
    FILTERS = (
        FilterSpec(column="zip5", field="zip5"),
        FilterSpec(column="city", field="city"),
        FilterSpec(column="state", field="state"),
    )
    PROGRESS_STEPS = 3  # read, transform, validate

    def manifest(self) -> Manifest:
        return GENERIC_MANIFEST

    def load(
        self,
        sources: Mapping[str, str],
        schema: str,
        conn: duckdb.DuckDBPyConnection,
        progress: Progress,
        filter: ImportFilter | None = None,
        base_schema: str | None = None,
    ) -> TableRef:
        """Read the people file → project onto Person → validate."""
        check_import_inputs(self, sources, filter, update=base_schema is not None)
        predicate = filter_predicate(filter, self.FILTERS)
        ensure_schema(conn, schema)
        raw_fqn = table_fqn(schema, "persons_raw")

        source = os.path.expanduser(sources["file"].strip())
        _read_people_file(source, raw_fqn, conn)
        progress.advance()

        query = generic_transformation_query(raw_fqn, predicate)
        conn.execute(f"CREATE OR REPLACE TABLE {table_fqn(schema, 'persons_validated')} AS {query}")
        progress.advance()

        persons_validated = validated_persons(schema, conn)
        progress.advance()
        return persons_validated


def _read_people_file(source: str, table_fqn: str, conn: duckdb.DuckDBPyConnection) -> None:
    fmt = source_format(source)
    if fmt is None:
        raise SourceUnreadableError(f"{redact_source(source)!r} must be a .csv or .parquet people file.")
    check_source_exists(source)
    try:
        # Keep columns outside the Person layout so the import job can turn
        # them into custom fields from the user's mapping.
        load_tabular_to_table(source, fmt, table_fqn, conn, GENERIC_LAYOUT, keep_extras=True)
    except (duckdb.Error, OSError) as exc:
        raise SourceUnreadableError(
            f"Could not read the import source {redact_source(source)!r}. Check that it exists and is reachable."
        ) from exc
