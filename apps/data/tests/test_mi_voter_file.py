"""Michigan-specific importer behaviour beyond the shared contract tests."""

from __future__ import annotations

from pathlib import Path

import pytest

import duckdb
from src.importers.base import ImportFilter, SourceUnreadableError
from src.importers.mi_voter_file import MiVoterFileImporter
from src.importers.mi_voter_file.decode import create_empty_history
from src.importers.mi_voter_file.sample_data.make_sample import voter_id
from src.importers.mi_voter_file.transform import mi_votes_query
from src.tables import table_fqn

SCHEMA = "mi_v1"
SAMPLE_DATA = Path(__file__).parent.parent / "src/importers/mi_voter_file/sample_data"
SOURCES = {"file": str(SAMPLE_DATA / "file.zip"), "history": str(SAMPLE_DATA / "history.zip")}


class _Progress:
    def __init__(self) -> None:
        self.steps = 0

    def advance(self, n: int = 1) -> None:
        self.steps += n


def _load(conn, sources=SOURCES, filter: ImportFilter | None = None) -> _Progress:
    progress = _Progress()
    MiVoterFileImporter().load(sources, SCHEMA, conn, progress, filter)
    return progress


def _people(conn) -> dict[str, dict]:
    rel = conn.table(table_fqn(SCHEMA, "persons_validated"))
    return {row[0]: dict(zip(rel.columns, row, strict=True)) for row in rel.order("external_id").fetchall()}


def _history(conn, index: int) -> list[tuple]:
    person = _people(conn)[voter_id(index)]
    return [(e["date"], e["type"]) for e in person["voting_history"]]


def test_regular_elections_are_typed_by_the_calendar(conn) -> None:
    _load(conn)
    assert _history(conn, 1) == [
        ("2024-02-27", "presidential_primary"),
        ("2024-08-06", "primary"),
        ("2024-11-05", "general"),
        # Odd-year consolidated elections read as a primary and a general.
        ("2025-08-05", "primary"),
        ("2025-11-04", "general"),
        ("2026-05-05", "other"),
    ]


def test_off_calendar_dates_are_specials(conn) -> None:
    _load(conn)
    assert _history(conn, 2) == [
        # February's consolidated election, held until 2016.
        ("2010-02-23", "other"),
        ("2024-01-30", "special_primary"),
        ("2024-04-16", "special"),
        ("2026-02-03", "special"),
    ]


def test_calendar_rule_types_each_kind_of_date() -> None:
    """Dates from the state's election codes, typed without the codes file."""
    conn = duckdb.connect()
    create_empty_history("h", conn)
    conn.execute("CREATE TABLE r (voter_identification_number VARCHAR)")
    dates = {
        "2012-02-28": "presidential_primary",
        "2016-03-08": "presidential_primary",
        "2020-03-10": "presidential_primary",
        "2012-05-08": "other",
        "2013-02-26": "other",
        "2014-08-05": "primary",
        "2019-11-05": "general",
        "2012-06-26": "special",
        "2013-09-24": "special",
        "2012-09-05": "special_primary",
        "2022-03-01": "special_primary",
    }
    for i, day in enumerate(dates, start=1):
        conn.execute("INSERT INTO r VALUES (?)", [str(i)])
        conn.execute(
            "INSERT INTO h (voter_identification_number, election_date) VALUES (?, ?)", [str(i), f"{day} 00:00:00"]
        )
    rows = conn.execute(
        f"SELECT strftime(election_date, '%Y-%m-%d'), type FROM ({mi_votes_query('r', 'h')}) ORDER BY 1"
    ).fetchall()
    assert dict(rows) == dates


def test_a_vote_repeated_across_parts_counts_once(conn) -> None:
    _load(conn)
    assert _history(conn, 3) == [("2016-03-08", "presidential_primary"), ("2026-11-03", "general")]


def test_a_glued_line_is_skipped(conn, caplog) -> None:
    _load(conn)
    # Neither of the line's two votes is kept.
    assert _history(conn, 4) == [("2009-11-03", "general")]
    assert "2018-11-06" not in [d for d, _ in _history(conn, 1)]
    assert "Skipped 1 malformed rows" in caplog.text


def test_one_csv_reads_like_the_zipped_parts(conn) -> None:
    _load(conn)
    zipped = _people(conn)
    _load(conn, {"file": str(SAMPLE_DATA / "file.csv"), "history": str(SAMPLE_DATA / "history.csv")})
    assert _people(conn) == zipped


def test_windows_1252_names_read_as_their_characters(conn) -> None:
    _load(conn)
    assert _people(conn)[voter_id(3)]["last_name"] == "O’PLACEHOLDER"


def test_house_number_prefix_and_suffix_join_the_number(conn) -> None:
    _load(conn)
    people = _people(conn)
    assert [(people[voter_id(i)]["address_line_1"], people[voter_id(i)]["half_code"]) for i in (1, 2, 3, 4, 5)] == [
        ("2300 WOODWARD AVE", None),
        ("N1835 E DUCK LAKE RD", None),
        ("412 S MAIN ST", "1/2"),
        ("97A MAIN ST", None),
        # A suffix that isn't a letter or a half is a typo, and dropped.
        ("1321 MARION AVE", None),
    ]
    assert people[voter_id(1)]["address_line_2"] == "APT 201"


def test_place_fields(conn) -> None:
    _load(conn)
    blake = _people(conn)[voter_id(2)]
    assert (
        blake["city"],
        blake["state"],
        blake["zip5"],
        blake["county_code"],
        blake["county_fips"],
        blake["jurisdiction"],
        blake["precinct"],
        blake["county_commission_district"],
    ) == ("LAND O LAKES", "WI", "54540", "27", "26053", "84960", "84960-00001", "2703")
    casey = _people(conn)[voter_id(3)]
    assert (casey["zip5"], casey["county_fips"], casey["precinct"], casey["school_district"]) == (
        "48104",
        "26161",
        "03000-05004",
        "ANN ARBOR PUBLIC SCHOOLS",
    )
    assert _people(conn)[voter_id(4)]["village"] == "VILLAGE OF ROMEO"


def test_statuses_and_absentee_lists(conn) -> None:
    _load(conn)
    people = _people(conn)
    assert [
        (
            people[voter_id(i)]["registration_status"],
            people[voter_id(i)]["permanent_absentee"],
            people[voter_id(i)]["uocava_status"],
            people[voter_id(i)]["gender"],
        )
        for i in (1, 2, 3, 4, 5)
    ] == [
        ("active", "yes", "none", "F"),
        ("active", "no", "none", "M"),
        ("verify", "yes", "overseas", "F"),
        ("challenged", "yes", "military", "X"),
        ("active", "yes", "military", "U"),
    ]


def test_a_voter_listed_twice_is_one_person(conn) -> None:
    _load(conn)
    people = _people(conn)
    assert len(people) == 7
    assert people[voter_id(5)]["voting_history"][0]["date"] == "2020-11-03"


def test_birth_year_and_last_voted(conn) -> None:
    _load(conn)
    people = _people(conn)
    assert people[voter_id(4)]["year_of_birth"] == 1952
    assert people[voter_id(1)]["last_voted_date"] == "2026-05-05"
    assert people[voter_id(7)]["last_voted_date"] is None


def test_without_history_everyone_has_an_empty_history(conn) -> None:
    progress = _load(conn, {"file": SOURCES["file"]})
    assert progress.steps == MiVoterFileImporter.PROGRESS_STEPS
    assert all(p["voting_history"] == [] for p in _people(conn).values())


def test_filter_restricts_history_to_the_kept_voters(conn) -> None:
    _load(conn, filter=ImportFilter(column="county_code", values=["27"]))
    assert list(_people(conn)) == [voter_id(2)]
    assert len(_history(conn, 2)) == 4


def test_a_voter_list_missing_required_columns_fails_readably(conn, tmp_path) -> None:
    source = tmp_path / "voters.csv"
    source.write_text('"LAST_NAME","FIRST_NAME"\r\n"TESTER","AVERY"\r\n')
    with pytest.raises(SourceUnreadableError, match="missing columns"):
        _load(conn, {"file": str(source)})


def test_an_unsupported_file_type_fails_readably(conn, tmp_path) -> None:
    source = tmp_path / "voters.parquet"
    source.write_bytes(b"")
    with pytest.raises(SourceUnreadableError, match=r"\.csv or a \.zip"):
        _load(conn, {"file": str(source)})


def test_history_records_no_method_or_party(conn) -> None:
    _load(conn)
    entries = _people(conn)[voter_id(1)]["voting_history"]
    assert {(e["method"], e["party"]) for e in entries} == {(None, None)}
