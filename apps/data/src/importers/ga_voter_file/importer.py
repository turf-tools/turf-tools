"""The Georgia voter-list importer.

`sources → (persons_validated, manifest)` for the Secretary of State's ordered
voter list (required) and the per-election voter-history CSVs from
mvp.sos.ga.gov (optional). Reads the voter list into `persons_raw` and history
into `voting_history_raw`, joins them in one transform to the canonical
`Person` schema, and validates. Everything below the returned
`persons_validated` is the shared pipeline.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from src.importers.base import (
    FilterSpec,
    ImportFilter,
    SourceSpec,
    SourceUnreadableError,
    check_import_inputs,
    redact_source,
)
from src.importers.carry import carry_forward
from src.importers.ga_voter_file.decode import (
    GA_LAYOUT,
    HISTORY_FORMATS,
    VOTER_LIST_FORMATS,
    create_empty_history,
    read_history,
    source_format,
)
from src.importers.ga_voter_file.manifest import GA_MANIFEST
from src.importers.ga_voter_file.transform import (
    ga_last_party_query,
    ga_transformation_query,
    ga_votes_query,
)
from src.importers.history import group_votes
from src.importers.sql import filter_predicate
from src.importers.streams import check_source_exists
from src.importers.tabular import load_tabular_to_table
from src.importers.validate import validated_persons
from src.tables import ensure_schema, table_fqn

if TYPE_CHECKING:
    from collections.abc import Mapping

    import duckdb
    from src.importers.base import Manifest, Progress
    from src.models import TableRef


class GaVoterFileImporter:
    """Curated importer for the Georgia SOS voter list. Implements `Importer`."""

    name = "ga_voter_file"
    LABEL = "Georgia Voter File"
    SOURCES = (
        SourceSpec(
            key="file",
            label="Voter list",
            formats=tuple(VOTER_LIST_FORMATS),
            on_update="keep",
            table="persons_raw",
        ),
        SourceSpec(
            key="history",
            label="Voter history",
            formats=HISTORY_FORMATS,
            required=False,
            on_update="add",
            table="voting_history_raw",
        ),
    )
    FILTERS = (
        FilterSpec(column="county", field="county_code"),
        FilterSpec(column="municipality", field="municipality"),
        FilterSpec(column="congressional_district", field="congressional_district"),
        FilterSpec(column="state_senate_district", field="senate_district"),
        FilterSpec(column="state_house_district", field="house_district"),
        FilterSpec(column="residence_zipcode", field="zip5", expression="left(raw.residence_zipcode, 5)"),
    )
    PROGRESS_STEPS = 4  # voter list, history, transform, validate

    def manifest(self) -> Manifest:
        return GA_MANIFEST

    def load(
        self,
        sources: Mapping[str, str],
        schema: str,
        conn: duckdb.DuckDBPyConnection,
        progress: Progress,
        filter: ImportFilter | None = None,
        base_schema: str | None = None,
    ) -> TableRef:
        """Read the voter list (+ optional history), add what the base version
        carries forward → transform → validate."""
        check_import_inputs(self, sources, filter, update=base_schema is not None)
        predicate = filter_predicate(filter, self.FILTERS)
        ensure_schema(conn, schema)
        registration_fqn = table_fqn(schema, "persons_raw")
        history_fqn = table_fqn(schema, "voting_history_raw")

        source = os.path.expanduser(sources.get("file", "").strip())
        if source:
            _read_voter_list(source, registration_fqn, conn)
        progress.advance()

        history = os.path.expanduser(sources.get("history", "").strip())
        if history:
            read_history(history, history_fqn, conn)
        else:
            create_empty_history(history_fqn, conn)
        carry_forward(self, sources, schema, base_schema, conn, predicate)
        progress.advance()

        votes_fqn = table_fqn(schema, "voting_history_votes")
        votes_sql = ga_votes_query(registration_fqn, history_fqn, predicate)
        conn.execute(f"CREATE OR REPLACE TABLE {votes_fqn} AS {votes_sql}")
        grouped_fqn = table_fqn(schema, "voting_history_grouped")
        group_votes(votes_fqn, grouped_fqn, conn)
        party_fqn = table_fqn(schema, "voting_history_party")
        conn.execute(
            f"CREATE OR REPLACE TABLE {party_fqn} AS {ga_last_party_query(registration_fqn, history_fqn, predicate)}"
        )
        query = ga_transformation_query(registration_fqn, grouped_fqn, party_fqn, predicate)
        conn.execute(f"CREATE OR REPLACE TABLE {table_fqn(schema, 'persons_validated')} AS {query}")
        progress.advance()

        persons_validated = validated_persons(schema, conn)
        progress.advance()
        return persons_validated


def _read_voter_list(source: str, table_fqn: str, conn: duckdb.DuckDBPyConnection) -> None:
    fmt = source_format(source)
    if fmt is None:
        raise SourceUnreadableError(f"{redact_source(source)!r} must be a .csv or .parquet Georgia voter list.")
    check_source_exists(source)
    load_tabular_to_table(source, fmt, table_fqn, conn, GA_LAYOUT)
