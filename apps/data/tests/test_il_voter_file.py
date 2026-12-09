"""Illinois-specific importer behaviour beyond the shared contract tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.importers.base import ImportFilter, SourceUnreadableError
from src.importers.il_voter_file import IlVoterFileImporter
from src.importers.il_voter_file.sample_data.make_sample import voter_id
from src.tables import table_fqn

SCHEMA = "il_v1"
SAMPLE_DATA = Path(__file__).parent.parent / "src/importers/il_voter_file/sample_data"
SOURCES = {"file": str(SAMPLE_DATA / "file.txt")}


class _Progress:
    def advance(self, n: int = 1) -> None:
        pass


def _load(conn, sources=SOURCES, filter: ImportFilter | None = None) -> None:
    IlVoterFileImporter().load(sources, SCHEMA, conn, _Progress(), filter)


def _people(conn) -> dict[str, dict]:
    rel = conn.table(table_fqn(SCHEMA, "persons_validated"))
    return {row[0]: dict(zip(rel.columns, row, strict=True)) for row in rel.order("external_id").fetchall()}


def _keys(conn, index: int) -> list[str]:
    return [e["key"] for e in _people(conn)[voter_id(index)]["voting_history"]]


def test_chicago_city_elections_are_a_general_and_its_runoff(conn) -> None:
    _load(conn)
    assert _keys(conn, 1) == [
        "2019-02-26-general",
        "2019-04-02-general_runoff",
        "2020-03-17-primary-democratic",
        "2020-11-03-general",
        # The February election's NONPARTISAN party is dropped: it isn't a primary.
        "2023-02-28-general",
        "2023-04-04-general_runoff",
        "2024-03-19-primary-democratic",
        "2024-11-05-general",
        "2026-03-17-primary-democratic",
    ]


def test_consolidated_elections_elsewhere_are_a_primary_and_an_election(conn) -> None:
    _load(conn)
    assert _keys(conn, 3) == [
        "2021-06-15-special_primary-democratic",
        "2021-08-03-special",
        "2023-02-28-primary",
        "2023-04-04-general",
        "2025-02-25-primary-republican",
    ]


def test_primary_ballot_parties(conn) -> None:
    _load(conn)
    people = _people(conn)
    assert _keys(conn, 2) == [
        "2022-06-28-primary-republican",
        "2022-11-08-general",
        "2024-03-19-primary-non_partisan",
    ]
    # A party the importer doesn't list is `other`.
    assert _keys(conn, 8)[0] == "2020-03-17-primary-other"
    assert [people[voter_id(i)]["last_party_voted"] for i in (1, 2, 3, 4, 8)] == [
        "democratic",
        "non_partisan",
        "republican",
        "none",
        "libertarian",
    ]


def test_history_records_no_method_and_last_voted_is_the_newest(conn) -> None:
    _load(conn)
    people = _people(conn)
    assert {e["method"] for e in people[voter_id(1)]["voting_history"]} == {None}
    assert people[voter_id(1)]["last_voted_date"] == "2026-03-17"
    assert people[voter_id(4)]["last_voted_date"] is None


def test_unplaceable_voters_are_dropped_and_logged(conn, caplog) -> None:
    caplog.set_level("INFO")
    _load(conn)
    assert sorted(_people(conn)) == [voter_id(i) for i in (1, 2, 3, 4, 8, 9)]
    assert "Dropped 1 voters with a withheld address" in caplog.text
    assert "Dropped 1 voters with no city" in caplog.text
    assert "Dropped 1 voters with no ZIP" in caplog.text


def test_districts_carry_their_place(conn) -> None:
    _load(conn)
    people = [_people(conn)[voter_id(i)] for i in (1, 2, 3, 9)]
    assert [(p["precinct"], p["ward"], p["county_commission_district"]) for p in people] == [
        ("105-27-1", "105-27", "016-2"),
        ("105-10-31", "105-10", "016-4"),
        # With no ward in the file there's no ward to place the precinct in.
        (None, None, "016-15"),
        (None, None, "022-4"),
    ]


def test_an_unread_district_type_is_logged(conn, caplog) -> None:
    _load(conn)
    assert "Ignored district type XX (1 voters)" in caplog.text


def test_a_city_commission_voter_is_in_its_county(conn) -> None:
    _load(conn)
    people = _people(conn)
    # Chicago's commission (105) and suburban Cook's clerk (016) are both Cook.
    assert [
        (
            people[voter_id(i)]["city_election_board"],
            people[voter_id(i)]["county_code"],
            people[voter_id(i)]["county_fips"],
        )
        for i in (1, 3, 9)
    ] == [
        ("105", "016", "17031"),
        (None, "016", "17031"),
        (None, "022", "17043"),
    ]


def test_address_fields(conn) -> None:
    _load(conn)
    people = _people(conn)
    assert [(people[voter_id(i)]["address_line_1"], people[voter_id(i)]["address_line_2"]) for i in (1, 2)] == [
        ("1224 W GRAND AVE", "3R"),
        ("10400 S AVENUE L", None),
    ]
    casey = people[voter_id(3)]
    assert (casey["city"], casey["state"], casey["zip5"], casey["zip4"]) == ("OAK PARK", "IL", "60302", "1234")


def test_birth_year_is_counted_back_from_the_newest_registration(conn) -> None:
    _load(conn)
    people = _people(conn)
    # The newest registration is in 2026.
    assert people[voter_id(1)]["year_of_birth"] == 1986
    assert people[voter_id(2)]["year_of_birth"] == 2009
    # No real age.
    assert people[voter_id(4)]["year_of_birth"] is None


def test_contact_fields(conn) -> None:
    _load(conn)
    people = _people(conn)
    assert (people[voter_id(1)]["phone"], people[voter_id(1)]["email"]) == ("3125550101", "avery.tester@example.com")
    # Seven digits isn't a phone number, and NONE isn't an email.
    assert people[voter_id(2)]["phone"] is None
    assert people[voter_id(4)]["email"] is None


def test_codes_map_to_canonical_values(conn) -> None:
    _load(conn)
    people = _people(conn)
    assert [(people[voter_id(i)]["gender"], people[voter_id(i)]["registration_status"]) for i in (1, 3, 4, 8)] == [
        ("F", "active"),
        ("M", "active"),
        ("X", "inactive"),
        (None, "active"),
    ]


def test_windows_1252_reads_like_utf_8(conn) -> None:
    _load(conn)
    utf8 = _people(conn)
    _load(conn, {"file": str(SAMPLE_DATA / "file.csv")})
    assert _people(conn) == utf8
    assert utf8[voter_id(4)]["last_name"] == "MÉNDEZ"


def test_a_county_filter_keeps_its_city_commissions(conn) -> None:
    _load(conn, filter=ImportFilter(column="county_code", values=["016"]))
    assert sorted(_people(conn)) == [voter_id(i) for i in (1, 2, 3, 4, 8)]
    assert len(_keys(conn, 1)) == 9


def test_a_city_board_filter_keeps_only_that_city(conn) -> None:
    _load(conn, filter=ImportFilter(column="city_election_board", values=["105"]))
    assert sorted(_people(conn)) == [voter_id(i) for i in (1, 2, 4, 8)]


def test_a_file_with_fewer_district_columns_reads(conn, tmp_path) -> None:
    header, first, *_ = (SAMPLE_DATA / "file.txt").read_text().splitlines()
    # Drop the last district column, the board district, keeping the trailing comma.
    trim = lambda line: line.rsplit(",", 2)[0] + ","  # noqa: E731
    source = tmp_path / "voters.txt"
    source.write_text(f"{trim(header)}\r\n{trim(first)}\r\n")
    _load(conn, {"file": str(source)})
    avery = _people(conn)[voter_id(1)]
    assert (avery["precinct"], avery["county_commission_district"]) == ("105-27-1", None)


def test_a_file_missing_required_columns_fails_readably(conn, tmp_path) -> None:
    source = tmp_path / "voters.txt"
    source.write_text('"SUID","LastName","FirstName",\r\n"X1","TESTER","AVERY",\r\n')
    with pytest.raises(SourceUnreadableError, match="missing columns"):
        _load(conn, {"file": str(source)})


def test_an_unsupported_file_type_fails_readably(conn, tmp_path) -> None:
    source = tmp_path / "voters.7z"
    source.write_bytes(b"")
    with pytest.raises(SourceUnreadableError, match=r"\.txt or \.csv, or a \.zip"):
        _load(conn, {"file": str(source)})
