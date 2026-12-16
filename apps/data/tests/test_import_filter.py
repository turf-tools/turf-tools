"""The dataset-level import filter: a fixed `column IN values` slice applied
before transform. Pins the SQL it compiles to, the allowlist that guards which
columns a payload may name.
"""

from __future__ import annotations

import pytest

from src.importers.base import ImportFilter, InvalidImportFilterError
from src.importers.fl_voter_file import FlVoterFileImporter
from src.importers.ny_voter_file import NyVoterFileImporter
from src.importers.ny_voter_file.transform import ny_sboe_transformation_query
from src.importers.sql import filter_predicate


class _Progress:
    def advance(self, n: int = 1) -> None:
        pass


def test_no_filter_compiles_to_no_where() -> None:
    assert "WHERE" not in ny_sboe_transformation_query("raw_t")


def test_filter_compiles_to_in_clause_with_quotes_escaped() -> None:
    predicate = filter_predicate(ImportFilter(column="cd", values=["13", "1'4"]), NyVoterFileImporter.FILTERS)
    assert predicate == "raw.cd IN ('13', '1''4')"
    assert f"WHERE {predicate}" in ny_sboe_transformation_query("raw_t", predicate)


def test_a_filter_with_an_expression_reads_through_it() -> None:
    predicate = filter_predicate(
        ImportFilter(column="residence_zipcode", values=["33101"]), FlVoterFileImporter.FILTERS
    )
    assert predicate == "left(raw.residence_zipcode, 5) IN ('33101')"


def test_empty_values_means_no_filter() -> None:
    assert filter_predicate(ImportFilter(column="countycode", values=[]), NyVoterFileImporter.FILTERS) is None


def test_unlisted_column_is_rejected_before_the_source_is_read() -> None:
    # No connection needed: the allowlist check precedes the source check.
    with pytest.raises(InvalidImportFilterError, match="not available"):
        NyVoterFileImporter().load(
            {"file": "/nope/not-here.parquet"},
            "irrelevant",
            None,
            _Progress(),
            ImportFilter(column="status", values=["A"]),
        )
