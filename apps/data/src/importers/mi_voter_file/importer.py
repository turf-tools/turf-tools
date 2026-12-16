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

from src.importers.base import (
    FilterSpec,
    ImportFilter,
    SourceSpec,
    check_import_inputs,
)
from src.importers.history import group_votes
from src.importers.mi_voter_file.decode import create_empty_history, read_history, read_voter_list
from src.importers.mi_voter_file.manifest import MI_MANIFEST
from src.importers.mi_voter_file.transform import mi_transformation_query, mi_votes_query
from src.importers.sql import filter_predicate
from src.importers.validate import validated_persons
from src.tables import ensure_schema, table_fqn

if TYPE_CHECKING:
    from collections.abc import Mapping

    import duckdb
    from src.importers.base import Manifest, Progress
    from src.models import TableRef


class MiVoterFileImporter:
    """Curated importer for the Michigan Qualified Voter File. Implements `Importer`."""

    name = "mi_voter_file"
    LABEL = "Michigan Voter File"
    SOURCES = (
        SourceSpec(
            key="file",
            label="Voter list",
            description="URL of a .csv or .zip file",
        ),
        SourceSpec(
            key="history",
            label="Voter history",
            description="URL of a .csv or .zip file",
            required=False,
        ),
    )
    FILTERS = (
        FilterSpec(column="county_code", field="county_code"),
        FilterSpec(column="jurisdiction_code", field="jurisdiction"),
        FilterSpec(column="us_congress_district_code", field="congressional_district"),
        FilterSpec(column="state_senate_district_code", field="senate_district"),
        FilterSpec(column="state_house_district_code", field="house_district"),
        FilterSpec(column="zip_code", field="zip5", expression="left(raw.zip_code, 5)"),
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
        predicate = filter_predicate(filter, self.FILTERS)
        ensure_schema(conn, schema)
        registration_fqn = table_fqn(schema, "persons_raw")
        history_fqn = table_fqn(schema, "voting_history_raw")

        read_voter_list(os.path.expanduser(sources["file"].strip()), registration_fqn, conn)
        progress.advance()

        history = sources.get("history", "").strip()
        if history:
            read_history(os.path.expanduser(history), history_fqn, conn)
        else:
            create_empty_history(history_fqn, conn)
        progress.advance()

        votes_fqn = table_fqn(schema, "voting_history_votes")
        votes_sql = mi_votes_query(registration_fqn, history_fqn, predicate)
        conn.execute(f"CREATE OR REPLACE TABLE {votes_fqn} AS {votes_sql}")
        grouped_fqn = table_fqn(schema, "voting_history_grouped")
        group_votes(votes_fqn, grouped_fqn, conn)
        query = mi_transformation_query(registration_fqn, grouped_fqn, predicate)
        conn.execute(f"CREATE OR REPLACE TABLE {table_fqn(schema, 'persons_validated')} AS {query}")
        progress.advance()

        persons_validated = validated_persons(schema, conn)
        progress.advance()
        return persons_validated
