"""Unit tests for the voting-history parser and canonical-label maps."""

from src.importers.history import ELECTION_TYPES, VOTING_HISTORY_TYPE
from src.importers.ny_voter_file.transform import (
    NY_ENROLLMENTS,
    NY_REGISTRATION_STATUSES,
)
from src.importers.ny_voter_file.voting_history import (
    NY_ELECTION_TYPES,
    NY_VOTING_METHODS,
    parse_entry,
    parse_voting_history,
)

# ---------------------------------------------------------------------------
# parse_entry — strict patterns
# ---------------------------------------------------------------------------


def test_parse_entry_modern_format():
    """The dominant `YYYYMMDD CODE(STATUS)` format produces full record."""
    assert parse_entry("20221108 GE(P)") == {
        "year": 2022,
        "type": "general",
        "date": "2022-11-08",
        "method": "poll_site",
        "party": None,
        "key": "2022-general",
    }


def test_parse_entry_modern_all_election_codes():
    """Every documented two-letter election code maps to a canonical type."""
    cases = [
        ("20221108 GE(P)", "general"),
        ("20220628 PR(E)", "primary"),
        ("20200623 PP(A)", "presidential_primary"),
        ("20190226 SP(P)", "special"),
        ("20131001 RO(P)", "primary_runoff"),
    ]
    for entry, expected_type in cases:
        result = parse_entry(entry)
        assert result is not None, entry
        assert result["type"] == expected_type, entry


def test_parse_entry_modern_all_method_codes():
    """Every documented one-letter voting-method code maps to a canonical label."""
    cases = [
        ("20221108 GE(P)", "poll_site"),
        ("20201103 GE(E)", "early_voting"),
        ("20261103 GE(D)", "early_voting"),
        ("20261103 GE(T)", "early_voting"),
        ("20221108 GE(A)", "absentee"),
        ("20141104 GE(F)", "affidavit"),
        ("20241105 GE(M)", "military"),
        ("20161108 GE(O)", "other"),
    ]
    for entry, expected_method in cases:
        result = parse_entry(entry)
        assert result is not None, entry
        assert result["method"] == expected_method, entry


def test_parse_entry_code_first_format():
    """`CODE YYYYMMDD(STATUS)` format (some county feeds use it)."""
    assert parse_entry("GE 20201103(A)") == {
        "year": 2020,
        "type": "general",
        "date": "2020-11-03",
        "method": "absentee",
        "party": None,
        "key": "2020-general",
    }


# ---------------------------------------------------------------------------
# parse_entry — loose fallback
# ---------------------------------------------------------------------------


def test_parse_entry_legacy_long_form_year_only():
    """Pre-2007 entries have a description + year but no full date."""
    result = parse_entry("General Election 2004(P)")
    assert result == {
        "year": 2004,
        "type": "general",
        "date": None,
        "method": "poll_site",
        "party": None,
        "key": "2004-general",
    }


def test_parse_entry_legacy_long_comma_separator():
    """Some legacy entries use a comma between description and year."""
    result = parse_entry("General Election, 2003(P)")
    assert result is not None
    assert result["year"] == 2003
    assert result["type"] == "general"
    assert result["date"] is None


def test_parse_entry_year_first_form():
    """`YYYY DESCRIPTION(STATUS)` — observed in a small fraction of feeds."""
    result = parse_entry("2016 GENERAL ELECTION(P)")
    assert result is not None
    assert result["year"] == 2016
    assert result["type"] == "general"


def test_parse_entry_two_digit_year_prefix():
    """Truncated 2-digit-year prefixes are expanded via SBOE-realistic pivot (0-26 → 2000s)."""
    result = parse_entry("24 GENERAL(A)")
    assert result is not None
    assert result["year"] == 2024
    assert result["type"] == "general"
    assert result["method"] == "absentee"


def test_parse_entry_classifier_picks_specific_over_general():
    """A description containing both 'presidential primary' and 'primary' resolves to presidential_primary."""
    result = parse_entry("Presidential Primary Election 2016(P)")
    assert result is not None
    assert result["type"] == "presidential_primary"


# ---------------------------------------------------------------------------
# parse_entry — failure modes
# ---------------------------------------------------------------------------


def test_parse_entry_no_year_returns_none():
    """Entries with no year anywhere (e.g. some county data quality issues) are dropped."""
    assert parse_entry("PRES PRIMARY ELECTION(P)") is None
    assert parse_entry("GENERAL ELECTION(P)") is None


def test_parse_entry_empty_returns_none():
    assert parse_entry("") is None
    assert parse_entry("   ") is None


def test_parse_entry_unknown_election_code_returns_none():
    """A strict-pattern entry with an unrecognized code (e.g. '??') is dropped."""
    assert parse_entry("20080205 ??(P)") is None


def test_parse_entry_unknown_method_code_buckets_to_other():
    """Method codes outside the documented set are bucketed as 'other' rather than dropped."""
    result = parse_entry("20221108 GE(Z)")
    assert result is not None
    assert result["method"] == "other"


def test_parse_entry_implausible_year_dropped():
    """A corrupt 8-digit date yielding an out-of-range year is dropped, not
    surfaced as a bogus election (e.g. the observed '3812 November General')."""
    assert parse_entry("38120810 GE(P)") is None  # modern format
    assert parse_entry("GE 38120810(P)") is None  # code-first format


# ---------------------------------------------------------------------------
# parse_voting_history — full-string parsing
# ---------------------------------------------------------------------------


def test_parse_voting_history_empty_inputs():
    """NULL or empty strings produce an empty list, not an error."""
    assert parse_voting_history(None) == []
    assert parse_voting_history("") == []


def test_parse_voting_history_splits_on_semicolons():
    result = parse_voting_history("20221108 GE(P);20220628 PR(P)")
    assert len(result) == 2
    assert result[0]["year"] == 2022 and result[0]["type"] == "general"
    assert result[1]["year"] == 2022 and result[1]["type"] == "primary"


def test_parse_voting_history_multi_primary_year():
    """NY ran two primaries in 2022 (state-local + federal). Both entries are preserved."""
    vh = "20221108 GE(P);20220823 PR(P);20220628 PR(P)"
    result = parse_voting_history(vh)
    primaries = [e for e in result if e["type"] == "primary" and e["year"] == 2022]
    assert len(primaries) == 2
    dates = {e["date"] for e in primaries}
    assert dates == {"2022-08-23", "2022-06-28"}


def test_parse_voting_history_mixes_modern_and_legacy():
    """A single voter's history can mix modern (full date) and legacy (year-only) entries."""
    vh = "20221108 GE(P);General Election 2004(P)"
    result = parse_voting_history(vh)
    assert len(result) == 2
    modern, legacy = result
    assert modern["date"] == "2022-11-08"
    assert legacy["date"] is None and legacy["year"] == 2004


def test_parse_voting_history_drops_unparseable_silently():
    """Unparseable entries are dropped; the rest still come through."""
    vh = "20221108 GE(P);PRES PRIMARY ELECTION(P);20210622 PR(P)"
    result = parse_voting_history(vh)
    assert len(result) == 2
    assert all(e["year"] in {2021, 2022} for e in result)


# ---------------------------------------------------------------------------
# Canonical label maps
# ---------------------------------------------------------------------------


def test_election_type_label_values_are_canonical_set():
    """The canonical labels stay within the shared election types."""
    assert set(NY_ELECTION_TYPES.values()) <= set(ELECTION_TYPES)


def test_voting_method_label_values_are_canonical_set():
    assert set(NY_VOTING_METHODS.values()) == {
        "poll_site",
        "early_voting",
        "absentee",
        "affidavit",
        "military",
        "other",
    }


def test_registration_status_known_codes():
    assert NY_REGISTRATION_STATUSES["A"] == "active"
    assert NY_REGISTRATION_STATUSES["I"] == "inactive"
    assert NY_REGISTRATION_STATUSES["AF"] == "federal_only"
    assert NY_REGISTRATION_STATUSES["AP"] == "presidential_only"
    assert NY_REGISTRATION_STATUSES["AM"] == "military"
    assert NY_REGISTRATION_STATUSES["AU"] == "overseas"
    assert NY_REGISTRATION_STATUSES["17"] == "preregistered"


def test_enrollment_top_level_codes():
    """Top-level New York enrollment codes resolve without the OTH+OTHERPARTY two-step."""
    assert NY_ENROLLMENTS[("DEM", None)] == "democratic"
    assert NY_ENROLLMENTS[("REP", None)] == "republican"
    assert NY_ENROLLMENTS[("CON", None)] == "conservative"
    assert NY_ENROLLMENTS[("WOR", None)] == "working_families"
    assert NY_ENROLLMENTS[("BLK", None)] == "unaffiliated"


def test_enrollment_oth_resolves_to_specific_parties():
    """`OTH` + `OTHERPARTY` resolves to specific cross-state-portable labels."""
    assert NY_ENROLLMENTS[("OTH", "IND")] == "independence"
    assert NY_ENROLLMENTS[("OTH", "Ind")] == "independence"  # case variant
    assert NY_ENROLLMENTS[("OTH", "GRE")] == "green"
    assert NY_ENROLLMENTS[("OTH", "LBT")] == "libertarian"
    assert NY_ENROLLMENTS[("OTH", "REF")] == "reform"


def test_enrollment_defunct_ny_only_parties_bucket_to_other():
    """WEP and SAM are NY-only defunct ballot lines; bucketed to 'other'."""
    assert NY_ENROLLMENTS[("OTH", "WEP")] == "other"
    assert NY_ENROLLMENTS[("OTH", "SAM")] == "other"


def test_udf_parses_voting_history_inside_duckdb(conn):
    """The parse runs as a DuckDB scalar UDF during import (streamed, never the
    whole column in Python). Pins the mechanism end to end: registration, NULL
    handling, and the JSON → STRUCT[] cast, against a real DuckLake connection."""
    from src.importers.ny_voter_file.importer import register_voting_history_udf

    conn.execute(
        "CREATE TABLE _vh_probe AS SELECT * FROM (VALUES "
        "  ('a', '20201103 GE(P);20180626 PR(A)'),"
        "  ('b', NULL),"
        "  ('c', 'not an election')"
        ") t(external_id, voter_history)"
    )
    register_voting_history_udf(conn)
    try:
        rows = conn.execute(f"""
            SELECT external_id,
                   CAST(parse_voting_history_json(voter_history)::JSON
                        AS {VOTING_HISTORY_TYPE}
                       ) AS voting_history
            FROM _vh_probe ORDER BY external_id
        """).fetchall()
    finally:
        conn.remove_function("parse_voting_history_json")

    parsed = {row[0]: row[1] for row in rows}
    assert [e["year"] for e in parsed["a"]] == [2020, 2018]
    assert parsed["a"][0]["type"] == "general"
    assert parsed["a"][0]["method"] == "poll_site"
    assert parsed["a"][0]["key"] == "2020-general"
    assert parsed["b"] == []
    assert parsed["c"] == []
