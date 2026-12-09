"""The Illinois voter-file importer.

`sources → (persons_validated, manifest)` for the State Board of Elections'
single-file voter export, which carries each voter's history on their own
record. Reads the file into a raw table, gathers its history slots into each
voter's `voting_history`, transforms to the canonical `Person` schema, and
validates. Everything below the returned `persons_validated` is the shared
pipeline.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from src.importers.base import FilterSpec, ImportFilter, SourceSpec, check_import_inputs
from src.importers.history import group_votes
from src.importers.il_voter_file.decode import read_voter_file
from src.importers.il_voter_file.manifest import IL_MANIFEST
from src.importers.il_voter_file.transform import FILTER_EXPRESSIONS, il_transformation_query, il_votes_query
from src.importers.validate import validated_persons
from src.tables import ensure_schema, table_fqn

if TYPE_CHECKING:
    from collections.abc import Mapping

    import duckdb
    from src.importers.base import Manifest, Progress
    from src.models import TableRef


class IlVoterFileImporter:
    """Curated importer for the Illinois single-file voter export. Implements `Importer`."""

    name = "il_voter_file"
    LABEL = "Illinois Voter File"
    SOURCES = (
        SourceSpec(
            key="file",
            label="Voter file",
            description="URL of a .txt, .csv, or .zip file",
        ),
    )
    # Wards and county board districts are numbered within a place, so a
    # number alone would select one in every city or county.
    FILTERS = (
        # Both computed from the jurisdiction (`FILTER_EXPRESSIONS`): Chicago's
        # board is `105`, in Cook, `016`.
        FilterSpec(column="county_code", label="County"),
        FilterSpec(column="city_election_board", label="City election board"),
        FilterSpec(column="votezip", label="ZIP code"),
    )
    FILTER_EXPRESSIONS = FILTER_EXPRESSIONS
    PROGRESS_STEPS = 3  # voter file, transform, validate

    def manifest(self) -> Manifest:
        return IL_MANIFEST

    def load(
        self,
        sources: Mapping[str, str],
        schema: str,
        conn: duckdb.DuckDBPyConnection,
        progress: Progress,
        filter: ImportFilter | None = None,
        base_schema: str | None = None,
    ) -> TableRef:
        """Read the voter file → transform → validate. Reports one progress
        step per stage (`PROGRESS_STEPS`)."""
        check_import_inputs(self, sources, filter)
        ensure_schema(conn, schema)
        registration_fqn = table_fqn(schema, "persons_raw")

        read_voter_file(os.path.expanduser(sources["file"].strip()), registration_fqn, conn)
        progress.advance()

        votes_fqn = table_fqn(schema, "voting_history_votes")
        conn.execute(f"CREATE OR REPLACE TABLE {votes_fqn} AS {il_votes_query(registration_fqn, filter)}")
        grouped_fqn = table_fqn(schema, "voting_history_grouped")
        group_votes(votes_fqn, grouped_fqn, conn)
        query = il_transformation_query(registration_fqn, grouped_fqn, filter)
        conn.execute(f"CREATE OR REPLACE TABLE {table_fqn(schema, 'persons_validated')} AS {query}")
        progress.advance()

        persons_validated = validated_persons(schema, conn)
        progress.advance()
        return persons_validated
