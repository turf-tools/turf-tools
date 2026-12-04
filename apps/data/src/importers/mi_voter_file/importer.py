"""The Michigan voter-file importer.

`sources → (persons_validated, manifest)` for the Qualified Voter File FOIA
export: the voter list (required) and voter history (optional). Reads each into
a raw table, joins history onto the voter list in one transform to the
canonical `Person` schema, and validates. Everything below the returned
`persons_validated` is the shared pipeline.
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
from src.importers.history import group_votes
from src.importers.mi_voter_file.decode import create_empty_history, read_history, read_voter_list
from src.importers.mi_voter_file.manifest import MI_MANIFEST
from src.importers.mi_voter_file.transform import mi_transformation_query, mi_votes_query
from src.importers.validate import validated_persons
from src.tables import ensure_schema, table_fqn

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from src.importers.base import Manifest, Progress
    from src.models import TableRef


class MiVoterFileImporter:
    """Curated importer for the Michigan Qualified Voter File. Implements `Importer`."""

    name = "mi_voter_file"
    LABEL = "Michigan Voter File"
    SOURCES = (
        SourceSpec(
            key="file",
            label="Voter file",
            description="URL of a .csv or .zip file",
        ),
        SourceSpec(
            key="history",
            label="Voter history",
            description="URL of a .csv file or .zip file",
            required=False,
        ),
    )
    FILTERS = (
        FilterSpec(column="county_code", label="County"),
        # By code: township names repeat across counties.
        FilterSpec(column="jurisdiction_code", label="Jurisdiction"),
        FilterSpec(column="us_congress_district_code", label="Congressional district"),
        FilterSpec(column="state_senate_district_code", label="Senate district"),
        FilterSpec(column="state_house_district_code", label="House district"),
        FilterSpec(column="zip_code", label="ZIP code"),
    )
    PROGRESS_STEPS = 4  # voter list, history, transform, validate

    def manifest(self) -> Manifest:
        return MI_MANIFEST

    def load(
        self,
        sources: Mapping[str, str],
        schema: str,
        conn: duckdb.DuckDBPyConnection,
        progress: Progress,
        filter: ImportFilter | None = None,
        base_schema: str | None = None,
    ) -> TableRef:
        """Read the voter list (+ optional history) → transform → validate.
        Reports one progress step per stage (`PROGRESS_STEPS`)."""
        check_import_inputs(self, sources, filter)
        ensure_schema(conn, schema)
        registration_fqn = table_fqn(schema, "persons_raw")
        history_fqn = table_fqn(schema, "voting_history_raw")

        _read(read_voter_list, sources["file"], registration_fqn, conn)
        progress.advance()

        history = sources.get("history", "").strip()
        if history:
            _read(read_history, history, history_fqn, conn)
        else:
            create_empty_history(history_fqn, conn)
        progress.advance()

        votes_fqn = table_fqn(schema, "voting_history_votes")
        conn.execute(f"CREATE OR REPLACE TABLE {votes_fqn} AS {mi_votes_query(registration_fqn, history_fqn, filter)}")
        grouped_fqn = table_fqn(schema, "voting_history_grouped")
        group_votes(votes_fqn, grouped_fqn, conn)
        query = mi_transformation_query(registration_fqn, grouped_fqn, filter)
        conn.execute(f"CREATE OR REPLACE TABLE {table_fqn(schema, 'persons_validated')} AS {query}")
        progress.advance()

        persons_validated = validated_persons(schema, conn)
        progress.advance()
        return persons_validated


def _read(
    reader: Callable[[str, str, duckdb.DuckDBPyConnection], None],
    source: str,
    table_fqn: str,
    conn: duckdb.DuckDBPyConnection,
) -> None:
    """Run a decode `reader` on `source`; a source that can't be read fails
    with a message the admin can act on."""
    source = os.path.expanduser(source.strip())
    try:
        reader(source, table_fqn, conn)
    except (duckdb.Error, OSError) as exc:
        raise SourceUnreadableError(
            f"Could not read the import source {redact_source(source)!r}. Check that it exists and is reachable."
        ) from exc
