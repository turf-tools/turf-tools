"""Tests for criteria → WHERE compilation and the cascade aggregate query."""

from datetime import date

import pytest

import duckdb
from src.dsl.compile import (
    CriteriaError,
    boundary_key_expr_for,
    cascade_sql,
    column_expr_for,
    criteria_to_where,
)
from src.dsl.criteria import (
    AddressFilter,
    AgeRangeFilter,
    AllFilter,
    CanvassOutcomeFilter,
    CanvassResponseFilter,
    Criteria,
    DateRangeFilter,
    EmailFilter,
    EnumFilter,
    KeyFilter,
    NestedFilter,
    NumberRangeFilter,
    PersonIdSetFilter,
    PhoneFilter,
    Step,
    TextFilter,
    TextMultiFilter,
    VotingHistoryCountFilter,
    VotingHistoryDetailFilter,
    build_field_catalog,
)
from src.dsl.elections import Election
from src.importers.fl_voter_file.manifest import FL_MANIFEST
from src.importers.ga_voter_file.manifest import GA_MANIFEST
from src.importers.ny_voter_file.manifest import NY_MANIFEST

# The compiler is manifest-driven; exercise it against the real New York field set.
# The election registry is per-version data (bits assigned newest-first at
# import); count-filter windows are relative to today, so key years are too.
# New York keys elections by year; `2005-general` at bit 64 exercises the
# second mask word.
_Y = date.today().year


def _year_election(year: int, type_: str, bit: int) -> Election:
    return Election(f"{year}-{type_}", year, type_, None, None, bit)


def _date_election(day: str, type_: str, bit: int, party: str | None = None) -> Election:
    key = f"{day}-{type_}" + (f"-{party}" if party else "")
    return Election(key, int(day[:4]), type_, day, party, bit)


ELECTIONS = [
    _year_election(_Y, "general", 0),
    _year_election(_Y, "primary", 1),
    _year_election(_Y - 1, "general", 2),
    _year_election(_Y - 1, "presidential_primary", 3),
    _year_election(_Y - 2, "general", 4),
    _year_election(_Y - 2, "primary_runoff", 5),
    _year_election(_Y - 2, "special", 6),
    _year_election(2005, "general", 64),
]
CATALOG = build_field_catalog(NY_MANIFEST, elections=ELECTIONS)

# Georgia keys elections by date, and a primary's party ballots are separate
# entries of one election.
_PRIMARY = f"{_Y}-05-19-primary"
GA_ELECTIONS = [
    _date_election(f"{_Y}-11-03", "general", 0),
    _date_election(f"{_Y}-08-25", "special_runoff", 1),
    _date_election(f"{_Y}-06-16", "primary_runoff", 2, "democratic"),
    _date_election(f"{_Y}-06-16", "primary_runoff", 3, "republican"),
    _date_election(f"{_Y}-05-19", "primary", 4, "democratic"),
    _date_election(f"{_Y}-05-19", "primary", 5, "non_partisan"),
    _date_election(f"{_Y}-05-19", "primary", 6, "republican"),
    _date_election(f"{_Y}-05-19", "primary", 7),
    _date_election(f"{_Y}-03-10", "special", 8),
    _date_election(f"{_Y - 1}-06-17", "special_primary", 9, "democratic"),
]
GA_CATALOG = build_field_catalog(GA_MANIFEST, elections=GA_ELECTIONS)


def _narrow(*filters) -> Criteria:
    return Criteria(steps=[Step(verb="narrow", filter=f) for f in filters])


# ---------------------------------------------------------------------------
# Empty / passthrough cases
# ---------------------------------------------------------------------------


def test_empty_criteria_returns_empty_clause() -> None:
    params: list = []
    where = criteria_to_where(CATALOG, Criteria(), None, params)
    assert where == ""
    assert params == []


def test_step_with_inactive_filter_drops_out() -> None:
    # Inactive filters (empty enum values, empty text, unbounded age)
    # produce no clause, regardless of verb.
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(
            EnumFilter(kind="enum", key="enrollment", values=[]),
            TextFilter(kind="text", key="last_name", value=""),
            AgeRangeFilter(kind="age-range", key="date_of_birth", min=None, max=None),
        ),
        None,
        params,
    )
    assert where == ""
    assert params == []


# ---------------------------------------------------------------------------
# Per-kind compilation (single narrow step)
# ---------------------------------------------------------------------------


def test_enum_filter_on_top_level_column() -> None:
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(EnumFilter(kind="enum", key="enrollment", values=["democratic", "working_families"])),
        None,
        params,
    )
    assert where == "WHERE enrollment IN (?, ?)"
    assert params == ["democratic", "working_families"]


def test_text_multi_filter_on_top_level_column() -> None:
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(TextMultiFilter(kind="text-multi", key="zip5", values=["10001", "10002"])),
        None,
        params,
    )
    assert where == "WHERE upper(zip5) IN (?, ?)"
    assert params == ["10001", "10002"]


def test_text_multi_filter_ignores_case() -> None:
    """A typed `Atlanta` finds the file's `ATLANTA`."""
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(TextMultiFilter(kind="text-multi", key="zip5", values=[" Atlanta ", "atlanta"])),
        None,
        params,
    )
    assert where == "WHERE upper(zip5) IN (?, ?)"
    assert params == ["ATLANTA", "ATLANTA"]


# How a text filter on last_name compiles (punctuation and spaces ignored).
LAST_NAME_MATCH = "regexp_replace(last_name, '[^\\p{L}\\p{N}]', '', 'g') ILIKE ?"


def test_text_filter_contains_on_top_level_column() -> None:
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(TextFilter(kind="text", key="last_name", value="smith")),
        None,
        params,
    )
    assert where == f"WHERE {LAST_NAME_MATCH}"
    assert params == ["%smith%"]


def test_text_filter_ignores_punctuation_and_spaces() -> None:
    for typed in ("O'Brien", "O Brien", "OBrien"):
        params: list = []
        criteria_to_where(CATALOG, _narrow(TextFilter(kind="text", key="last_name", value=typed)), None, params)
        assert params == ["%OBrien%"]
    blank = _narrow(TextFilter(kind="text", key="last_name", value=" - "))
    assert criteria_to_where(CATALOG, blank, None, []) == ""


FL_CATALOG = build_field_catalog(FL_MANIFEST)


def test_phone_filter_matches_typed_digits_from_the_start() -> None:
    params: list = []
    criteria = _narrow(PhoneFilter(kind="phone", key="phone", value="(305) 555-"))
    where = criteria_to_where(FL_CATALOG, criteria, None, params)
    assert where == "WHERE starts_with(phone, ?)"
    assert params == ["305555"]


def test_phone_filter_exists_alone_and_with_digits() -> None:
    params: list = []
    where = criteria_to_where(FL_CATALOG, _narrow(PhoneFilter(kind="phone", key="phone", exists=True)), None, params)
    assert where == "WHERE phone IS NOT NULL"
    assert params == []
    where = criteria_to_where(
        FL_CATALOG, _narrow(PhoneFilter(kind="phone", key="phone", value="305", exists=True)), None, params
    )
    assert where == "WHERE phone IS NOT NULL AND starts_with(phone, ?)"
    assert params == ["305"]


def test_contact_filter_not_exists_ignores_the_value() -> None:
    params: list = []
    criteria = _narrow(EmailFilter(kind="email", key="email", value="@gmail.com", exists=False))
    assert criteria_to_where(FL_CATALOG, criteria, None, params) == "WHERE email IS NULL"
    assert params == []


def test_email_filter_is_a_case_insensitive_substring() -> None:
    params: list = []
    where = criteria_to_where(
        FL_CATALOG, _narrow(EmailFilter(kind="email", key="email", value=" @Gmail.com ")), None, params
    )
    assert where == "WHERE contains(email, ?)"
    assert params == ["@gmail.com"]


def test_contact_filters_without_value_or_toggle_are_inactive() -> None:
    params: list = []
    criteria = _narrow(PhoneFilter(kind="phone", key="phone", value=" - "), EmailFilter(kind="email", key="email"))
    assert criteria_to_where(FL_CATALOG, criteria, None, params) == ""
    assert params == []


def test_phone_filter_on_a_non_phone_field_raises() -> None:
    with pytest.raises(CriteriaError):
        criteria_to_where(FL_CATALOG, _narrow(PhoneFilter(kind="phone", key="email", value="305")), None, [])


def test_age_range_with_both_bounds() -> None:
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(AgeRangeFilter(kind="age-range", key="date_of_birth", min=18, max=64)),
        None,
        params,
    )
    # Bounds compile to string comparisons against constant-folded
    # cutoffs; the max bound binds max+1 (born after that cutoff).
    assert where.count("date_of_birth <=") == 1
    assert where.count("date_of_birth >") == 1
    assert params == [18, 65]


def test_age_range_min_only() -> None:
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(AgeRangeFilter(kind="age-range", key="date_of_birth", min=18, max=None)),
        None,
        params,
    )
    assert "date_of_birth <=" in where
    assert "date_of_birth >" not in where.replace("date_of_birth <=", "")
    assert params == [18]


def test_age_range_max_only() -> None:
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(AgeRangeFilter(kind="age-range", key="date_of_birth", min=None, max=64)),
        None,
        params,
    )
    assert "date_of_birth >" in where
    assert "date_of_birth <=" not in where
    assert params == [65]


def test_age_range_matches_calendar_age_semantics() -> None:
    """The string-comparison clause selects exactly the rows the direct
    age computation would, across every birthdate incl. Feb 29."""
    conn = duckdb.connect()
    # Through today only: a future birthdate can't occur in imported data
    # (the importer digit-validates DOBs), and the clause excludes any
    # such row — a negative age satisfies no bound.
    conn.execute(
        "CREATE TABLE p AS SELECT strftime(d, '%Y-%m-%d') AS date_of_birth "
        "FROM generate_series(DATE '1900-01-01', current_date, INTERVAL 1 DAY) t(d)"
    )
    for lo, hi in [(18, 64), (18, None), (None, 64), (0, 0), (25, 25)]:
        params: list = []
        where = criteria_to_where(
            CATALOG,
            _narrow(AgeRangeFilter(kind="age-range", key="date_of_birth", min=lo, max=hi)),
            None,
            params,
        )
        age = "extract(year from age(current_date, try_strptime(date_of_birth, '%Y-%m-%d')::DATE))"
        old_parts = ([f"{age} >= {lo}"] if lo is not None else []) + ([f"{age} <= {hi}"] if hi is not None else [])
        diff = conn.execute(
            f"SELECT count(*) FROM p {where.replace('WHERE', 'WHERE (')} ) != ({' AND '.join(old_parts)})",
            params,
        ).fetchone()
        assert diff is not None and diff[0] == 0, f"bounds ({lo}, {hi}) diverge"


def test_age_range_on_a_birth_year_is_the_age_reached_this_year() -> None:
    """Over a birth year alone, the clause selects exactly the years whose age
    this year (this year minus the birth year) is within the bounds."""
    conn = duckdb.connect()
    conn.execute("CREATE TABLE p AS SELECT y::INTEGER AS year_of_birth FROM range(1900, year(current_date) + 1) t(y)")
    for lo, hi in [(18, 64), (18, None), (None, 64), (0, 0), (25, 25)]:
        params: list = []
        where = criteria_to_where(
            GA_CATALOG,
            _narrow(AgeRangeFilter(kind="age-range", key="year_of_birth", min=lo, max=hi)),
            None,
            params,
        )
        assert "year_of_birth" in where
        age = "year(current_date) - year_of_birth"
        expected = ([f"{age} >= {lo}"] if lo is not None else []) + ([f"{age} <= {hi}"] if hi is not None else [])
        diff = conn.execute(
            f"SELECT count(*) FROM p {where.replace('WHERE', 'WHERE (')} ) != ({' AND '.join(expected)})",
            params,
        ).fetchone()
        assert diff is not None and diff[0] == 0, f"bounds ({lo}, {hi}) diverge"


def test_all_filter_compiles_to_match_all() -> None:
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(AllFilter(kind="all")),
        None,
        params,
    )
    assert where == "WHERE 1=1"
    assert params == []


def test_date_range_both_bounds() -> None:
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(
            DateRangeFilter(
                kind="date-range",
                key="registration_date",
                min="2020-01-01",
                max="2024-12-31",
            )
        ),
        None,
        params,
    )
    assert "registration_date >= ?" in where
    assert "registration_date <= ?" in where
    assert params == ["2020-01-01", "2024-12-31"]


def test_date_range_min_only() -> None:
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(DateRangeFilter(kind="date-range", key="registration_date", min="2020-01-01", max=None)),
        None,
        params,
    )
    assert "registration_date >= ?" in where
    assert "<= ?" not in where
    assert params == ["2020-01-01"]


def test_date_range_both_null_is_inactive() -> None:
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(DateRangeFilter(kind="date-range", key="registration_date", min=None, max=None)),
        None,
        params,
    )
    assert where == ""
    assert params == []


def test_voting_history_at_least_primary() -> None:
    """Triple-prime targeting: voted in 3+ primaries (incl. presidential) in last 4y."""
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(
            VotingHistoryCountFilter(
                kind="voting-history-count",
                key="voting_history_count",
                type="primary",
                window_years=4,
                comparator="at_least",
                count=3,
            )
        ),
        None,
        params,
    )
    # In-window primaries: bits 1 (this year's primary) + 3 (last year's
    # presidential primary) → mask 0b1010; popcount against the mask column.
    assert where == "WHERE (bit_count(voting_history_mask_0 & 10::UBIGINT)) >= ?"
    assert params == [3]


def test_address_all_four_fields() -> None:
    """Address filter AND-joins clauses for every non-empty sub-field."""
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(
            AddressFilter(
                kind="address",
                key="address",
                line1="Broadway",
                city="New York",
                state="ny",
                zip="10024",
            )
        ),
        None,
        params,
    )
    assert "address_line_1 ILIKE ?" in where
    assert "city ILIKE ?" in where
    assert "state = ?" in where
    assert "zip5 = ?" in where
    # state is uppercased; line1/city wrapped in %%.
    assert params == ["%Broadway%", "%New York%", "NY", "10024"]


def test_address_partial_fields() -> None:
    """Only non-empty sub-fields contribute clauses."""
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(AddressFilter(kind="address", key="address", line1="", city="brooklyn", state="", zip="")),
        None,
        params,
    )
    assert "city ILIKE ?" in where
    assert "address_line_1" not in where
    assert "state =" not in where
    assert "zip5 =" not in where
    assert params == ["%brooklyn%"]


def test_address_all_empty_is_inactive() -> None:
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(AddressFilter(kind="address", key="address", line1="", city="", state="", zip="")),
        None,
        params,
    )
    assert where == ""
    assert params == []


def test_voting_history_exactly_general() -> None:
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(
            VotingHistoryCountFilter(
                kind="voting-history-count",
                key="voting_history_count",
                type="general",
                window_years=4,
                comparator="exactly",
                count=1,
            )
        ),
        None,
        params,
    )
    # In-window generals: bits 0, 2, 4 → mask 0b10101.
    assert where == "WHERE (bit_count(voting_history_mask_0 & 21::UBIGINT)) = ?"
    assert params == [1]


def test_voting_history_detail_any_membership() -> None:
    """`any` mode matches persons who voted in at least one selected election."""
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(
            VotingHistoryDetailFilter(
                kind="voting-history-detail",
                key="voting_history_detail",
                mode="any",
                elections=[f"{_Y}-primary", f"{_Y - 1}-general"],
            )
        ),
        None,
        params,
    )
    # Bits 1 + 2 → mask 0b110; selected keys map to a mask literal, not params.
    assert where == "WHERE (voting_history_mask_0 & 6::UBIGINT) != 0"
    assert params == []


def test_voting_history_detail_all_membership() -> None:
    """`all` mode requires every selected election."""
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(
            VotingHistoryDetailFilter(
                kind="voting-history-detail",
                key="voting_history_detail",
                mode="all",
                elections=[f"{_Y}-primary", f"{_Y - 1}-general"],
            )
        ),
        None,
        params,
    )
    assert where == "WHERE (voting_history_mask_0 & 6::UBIGINT) = 6::UBIGINT"
    assert params == []


def test_voting_history_detail_spans_mask_words() -> None:
    """A selection reaching past bit 63 adds a second-word term; words the
    selection doesn't touch contribute none."""
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(
            VotingHistoryDetailFilter(
                kind="voting-history-detail",
                key="voting_history_detail",
                mode="any",
                elections=[f"{_Y}-general", "2005-general"],
            )
        ),
        None,
        params,
    )
    assert where == ("WHERE ((voting_history_mask_0 & 1::UBIGINT) != 0 OR (voting_history_mask_1 & 1::UBIGINT) != 0)")
    assert params == []


def test_voting_history_detail_unknown_key_matches_nothing() -> None:
    """Keys absent from the version's registry: `any` over only-unknown keys is
    unsatisfiable, and one unknown key poisons `all`."""
    for mode, elections in (("any", ["1900-general"]), ("all", [f"{_Y}-general", "1900-general"])):
        params: list = []
        where = criteria_to_where(
            CATALOG,
            _narrow(
                VotingHistoryDetailFilter(
                    kind="voting-history-detail",
                    key="voting_history_detail",
                    mode=mode,
                    elections=elections,
                )
            ),
            None,
            params,
        )
        assert where == "WHERE 1=0"
        assert params == []


def test_voting_history_without_registry_raises() -> None:
    """A version resolved without an election registry can't compile
    voting-history filters — backfill/reimport, never silently mis-filter."""
    catalog = build_field_catalog(NY_MANIFEST)
    with pytest.raises(CriteriaError, match="registry"):
        criteria_to_where(
            catalog,
            _narrow(
                VotingHistoryDetailFilter(
                    kind="voting-history-detail",
                    key="voting_history_detail",
                    mode="any",
                    elections=[f"{_Y}-general"],
                )
            ),
            None,
            [],
        )


def test_voting_history_detail_empty_is_inactive() -> None:
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(
            VotingHistoryDetailFilter(
                kind="voting-history-detail",
                key="voting_history_detail",
                mode="any",
                elections=[],
            )
        ),
        None,
        params,
    )
    assert where == ""
    assert params == []


def _detail(catalog, mode: str, elections: list[str], party: str | None = None) -> str:
    params: list = []
    where = criteria_to_where(
        catalog,
        _narrow(
            VotingHistoryDetailFilter(
                kind="voting-history-detail", key="voting_history_detail", mode=mode, elections=elections, party=party
            )
        ),
        None,
        params,
    )
    assert params == []
    return where


def _count(catalog, type_: str, party: str | None = None) -> str:
    params: list = []
    where = criteria_to_where(
        catalog,
        _narrow(
            VotingHistoryCountFilter(
                kind="voting-history-count",
                key="voting_history_count",
                type=type_,
                party=party,
                window_years=4,
                comparator="at_least",
                count=1,
            )
        ),
        None,
        params,
    )
    return where


def test_voting_history_count_runoffs_and_specials() -> None:
    """Runoffs and specials are their own groups; neither counts as a primary
    or a general."""
    assert _count(CATALOG, "runoff") == "WHERE (bit_count(voting_history_mask_0 & 32::UBIGINT)) >= ?"
    assert _count(CATALOG, "special") == "WHERE (bit_count(voting_history_mask_0 & 64::UBIGINT)) >= ?"
    # A special runoff is both a runoff and a special.
    assert _count(GA_CATALOG, "runoff") == "WHERE (bit_count(voting_history_mask_0 & 14::UBIGINT)) >= ?"
    assert _count(GA_CATALOG, "special") == "WHERE (bit_count(voting_history_mask_0 & 770::UBIGINT)) >= ?"


def test_voting_history_count_party() -> None:
    """A party counts only that party's ballots, in each election that has
    party ballots."""
    # Primaries: the May primary's variants (bits 4-7); Democratic narrows to bit 4.
    assert _count(GA_CATALOG, "primary") == "WHERE (bit_count(voting_history_mask_0 & 240::UBIGINT)) >= ?"
    assert _count(GA_CATALOG, "primary", "democratic") == "WHERE (bit_count(voting_history_mask_0 & 16::UBIGINT)) >= ?"
    # Generals have no party ballots, so a party doesn't narrow them.
    assert _count(GA_CATALOG, "general", "democratic") == "WHERE (bit_count(voting_history_mask_0 & 1::UBIGINT)) >= ?"


def test_voting_history_detail_party_variants() -> None:
    """An election stands for all its party ballots; a party narrows the ones
    that have party ballots and leaves the rest."""
    assert _detail(GA_CATALOG, "any", [_PRIMARY]) == "WHERE (voting_history_mask_0 & 240::UBIGINT) != 0"
    assert (
        _detail(GA_CATALOG, "any", [_PRIMARY, f"{_Y}-11-03-general"], "republican")
        == "WHERE (voting_history_mask_0 & 65::UBIGINT) != 0"
    )


def test_voting_history_detail_all_with_party_variants() -> None:
    """`all` needs one ballot from each election: single-bit elections fold
    into one equality, an election with several variants needs any of them."""
    assert _detail(GA_CATALOG, "all", [f"{_Y}-11-03-general", f"{_Y}-08-25-special_runoff", _PRIMARY]) == (
        "WHERE ((voting_history_mask_0 & 3::UBIGINT) = 3::UBIGINT AND (voting_history_mask_0 & 240::UBIGINT) != 0)"
    )
    # A party leaves each primary one variant, so everything folds.
    assert _detail(GA_CATALOG, "all", [f"{_Y}-11-03-general", _PRIMARY], "democratic") == (
        "WHERE (voting_history_mask_0 & 17::UBIGINT) = 17::UBIGINT"
    )


def test_voting_history_detail_party_missing_from_election() -> None:
    """An election with party ballots but none of the chosen party's matches
    nobody: it poisons `all`."""
    assert _detail(GA_CATALOG, "all", [f"{_Y - 1}-06-17-special_primary", _PRIMARY], "republican") == "WHERE 1=0"


def test_voting_history_detail_year_key_in_a_date_keyed_version_matches_nothing() -> None:
    """A `<year>-<type>` selection names no election where the version keys by
    date, so it matches nobody."""
    assert _detail(GA_CATALOG, "any", [f"{_Y}-special"]) == "WHERE 1=0"


# ---------------------------------------------------------------------------
# Verb combinations — Boolean algebra
# ---------------------------------------------------------------------------


def test_narrow_chain_ands_filters() -> None:
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(
            EnumFilter(kind="enum", key="enrollment", values=["democratic"]),
            TextFilter(kind="text", key="last_name", value="smith"),
        ),
        None,
        params,
    )
    assert " AND " in where
    assert "enrollment IN (?)" in where
    assert LAST_NAME_MATCH in where
    assert params == ["democratic", "%smith%"]


def test_add_step_compiles_as_or() -> None:
    params: list = []
    where = criteria_to_where(
        CATALOG,
        Criteria(
            steps=[
                Step(verb="narrow", filter=EnumFilter(kind="enum", key="enrollment", values=["democratic"])),
                Step(verb="add", filter=EnumFilter(kind="enum", key="enrollment", values=["republican"])),
            ]
        ),
        None,
        params,
    )
    assert " OR " in where
    assert params == ["democratic", "republican"]


def test_remove_step_compiles_as_and_not() -> None:
    params: list = []
    where = criteria_to_where(
        CATALOG,
        Criteria(
            steps=[
                Step(verb="narrow", filter=EnumFilter(kind="enum", key="enrollment", values=["democratic"])),
                Step(verb="remove", filter=TextFilter(kind="text", key="last_name", value="smith")),
            ]
        ),
        None,
        params,
    )
    assert " AND NOT " in where
    assert params == ["democratic", "%smith%"]


def test_remove_as_first_step_negates() -> None:
    params: list = []
    where = criteria_to_where(
        CATALOG,
        Criteria(
            steps=[
                Step(verb="remove", filter=TextFilter(kind="text", key="last_name", value="smith")),
            ]
        ),
        None,
        params,
    )
    assert where == f"WHERE NOT ({LAST_NAME_MATCH})"
    assert params == ["%smith%"]


def test_remove_all_resets_to_empty_set() -> None:
    # `remove: all` is the "build mode" escape hatch — should match nothing.
    params: list = []
    where = criteria_to_where(
        CATALOG,
        Criteria(steps=[Step(verb="remove", filter=AllFilter(kind="all"))]),
        None,
        params,
    )
    assert where == "WHERE NOT (1=1)"


def test_mixed_verb_sequence_preserves_order() -> None:
    # narrow D, add R, remove last_name — final: (D OR R) AND NOT name
    params: list = []
    where = criteria_to_where(
        CATALOG,
        Criteria(
            steps=[
                Step(verb="narrow", filter=EnumFilter(kind="enum", key="enrollment", values=["democratic"])),
                Step(verb="add", filter=EnumFilter(kind="enum", key="enrollment", values=["republican"])),
                Step(verb="remove", filter=TextFilter(kind="text", key="last_name", value="smith")),
            ]
        ),
        None,
        params,
    )
    # Verify structure: outermost AND NOT, inside the OR.
    assert " OR " in where
    assert " AND NOT " in where
    assert params == ["democratic", "republican", "%smith%"]


# ---------------------------------------------------------------------------
# Custom-field filters (wide-companion semi-join on person_h)
# ---------------------------------------------------------------------------


WIDE = "ducklake.main.ny_custom_wide"
CUSTOM_CATALOG = build_field_catalog(
    NY_MANIFEST,
    custom_table=WIDE,
    custom_fields={
        "f-num": "number",
        "f-date": "date",
        "f-text": "text",
        "f-code": "text_multi",
        "f-enum": "enum",
        "f-multi": "enum_multi",
    },
)


def test_custom_number_range_semi_join() -> None:
    params: list = []
    where = criteria_to_where(
        CUSTOM_CATALOG,
        _narrow(NumberRangeFilter(kind="number-range", key="f-num", min=0.5, max=0.9)),
        None,
        params,
    )
    # The companion column is natively DOUBLE — bounds compare directly.
    assert where == f"WHERE person_h IN (SELECT person_h FROM {WIDE} WHERE f_fnum >= ? AND f_fnum <= ?)"
    assert params == [0.5, 0.9]


def test_custom_date_range_native_column() -> None:
    params: list = []
    where = criteria_to_where(
        CUSTOM_CATALOG,
        _narrow(DateRangeFilter(kind="date-range", key="f-date", min="2026-01-01", max=None)),
        None,
        params,
    )
    assert "f_fdate >= ?" in where
    assert params == ["2026-01-01"]


def test_custom_narrows_fold_into_one_probe() -> None:
    """Consecutive narrow custom-field steps share a single semi-join probe."""
    params: list = []
    where = criteria_to_where(
        CUSTOM_CATALOG,
        _narrow(
            EnumFilter(kind="enum", key="f-enum", values=["a", "b"]),
            TextFilter(kind="text", key="f-text", value="smith"),
        ),
        None,
        params,
    )
    assert where == f"WHERE person_h IN (SELECT person_h FROM {WIDE} WHERE f_fenum IN (?, ?) AND f_ftext ILIKE ?)"
    assert params == ["a", "b", "%smith%"]


def test_custom_fold_spans_noncustom_narrows() -> None:
    """A non-custom narrow between two custom narrows doesn't split the fold —
    the whole narrow run is one conjunction, and bind order follows textual
    order (persons clause first, probe last)."""
    params: list = []
    where = criteria_to_where(
        CUSTOM_CATALOG,
        _narrow(
            EnumFilter(kind="enum", key="f-enum", values=["a"]),
            EnumFilter(kind="enum", key="enrollment", values=["democratic"]),
            TextMultiFilter(kind="text-multi", key="f-code", values=["40"]),
        ),
        None,
        params,
    )
    assert where == (
        f"WHERE (enrollment IN (?)) AND (person_h IN (SELECT person_h FROM {WIDE} "
        f"WHERE f_fenum IN (?) AND upper(f_fcode) IN (?)))"
    )
    assert params == ["democratic", "a", "40"]


def test_custom_add_verb_probes_individually() -> None:
    """`add` ends the narrow run: its custom filter gets its own probe, OR-ed
    after the folded conjunction."""
    params: list = []
    where = criteria_to_where(
        CUSTOM_CATALOG,
        Criteria(
            steps=[
                Step(verb="narrow", filter=EnumFilter(kind="enum", key="f-enum", values=["a"])),
                Step(verb="add", filter=TextMultiFilter(kind="text-multi", key="f-code", values=["40"])),
            ]
        ),
        None,
        params,
    )
    assert where == (
        f"WHERE (person_h IN (SELECT person_h FROM {WIDE} WHERE f_fenum IN (?))) "
        f"OR (person_h IN (SELECT person_h FROM {WIDE} WHERE upper(f_fcode) IN (?)))"
    )
    assert params == ["a", "40"]


def test_custom_without_table_matches_nothing() -> None:
    catalog = build_field_catalog(NY_MANIFEST, custom_table=None, custom_fields={"f-enum": "enum"})
    params: list = []
    where = criteria_to_where(
        catalog,
        _narrow(EnumFilter(kind="enum", key="f-enum", values=["a"])),
        None,
        params,
    )
    assert where == "WHERE 1=0"
    assert params == []


def test_custom_code_matches_whole_values_not_substrings() -> None:
    # The reason Code exists: a Text filter for "3" would compile to
    # `value ILIKE '%3%'` and sweep up 13, 23, 30-39. Code binds each value
    # whole, so district 3 stays district 3.
    params: list = []
    where = criteria_to_where(
        CUSTOM_CATALOG,
        _narrow(TextMultiFilter(kind="text-multi", key="f-code", values=["3", "40"])),
        None,
        params,
    )
    assert where == f"WHERE person_h IN (SELECT person_h FROM {WIDE} WHERE upper(f_fcode) IN (?, ?))"
    assert params == ["3", "40"]


def test_custom_code_blank_values_are_inactive() -> None:
    # Whitespace-only tokens are dropped; an all-blank list is an inactive
    # filter (matches everyone), not an `IN ()` syntax error.
    params: list = []
    assert (
        criteria_to_where(
            CUSTOM_CATALOG,
            _narrow(TextMultiFilter(kind="text-multi", key="f-code", values=["  ", ""])),
            None,
            params,
        )
        == ""
    )
    assert params == []


def test_custom_field_kind_mismatch_raises() -> None:
    with pytest.raises(CriteriaError):
        criteria_to_where(
            CUSTOM_CATALOG,
            _narrow(NumberRangeFilter(kind="number-range", key="f-date", min=1.0, max=None)),
            None,
            [],
        )


# ---------------------------------------------------------------------------
# Key filter (spatial scope)
# ---------------------------------------------------------------------------


def test_key_filter_alone() -> None:
    params: list = []
    where = criteria_to_where(
        CATALOG,
        Criteria(),
        KeyFilter(key_group="nyc_zips", keys=["10001", "10002"]),
        params,
    )
    assert where == "WHERE zip5 IN (SELECT unnest(?))"
    assert params == [["10001", "10002"]]


def test_key_filter_combines_with_criteria() -> None:
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(EnumFilter(kind="enum", key="enrollment", values=["democratic"])),
        KeyFilter(key_group="nyc_eds", keys=["75-001"]),
        params,
    )
    assert " AND " in where
    assert "enrollment IN (?)" in where
    assert "precinct IN (SELECT unnest(?))" in where
    assert params == ["democratic", ["75-001"]]


def test_key_filter_clips_criteria_with_trailing_add() -> None:
    # A trailing `add` makes the criteria a top-level OR; the key filter must
    # still clip the whole expression, not just the add branch.
    params: list = []
    where = criteria_to_where(
        CATALOG,
        Criteria(
            steps=[
                Step(verb="narrow", filter=EnumFilter(kind="enum", key="enrollment", values=["democratic"])),
                Step(verb="add", filter=EnumFilter(kind="enum", key="enrollment", values=["republican"])),
            ]
        ),
        KeyFilter(key_group="nyc_zips", keys=["10001"]),
        params,
    )
    assert where == "WHERE ((enrollment IN (?)) OR (enrollment IN (?))) AND (zip5 IN (SELECT unnest(?)))"
    assert params == ["democratic", "republican", ["10001"]]


def test_empty_key_set_short_circuits_to_match_nothing() -> None:
    # Empty `keys` is "no zones selected" — should match no rows rather
    # than emit a `IN ()` SQL syntax error.
    params: list = []
    where = criteria_to_where(
        CATALOG,
        Criteria(),
        KeyFilter(key_group="nyc_zips", keys=[]),
        params,
    )
    assert where == "WHERE 1=0"
    assert params == []


# ---------------------------------------------------------------------------
# Cascade — one query, N+1 filtered counts
# ---------------------------------------------------------------------------


def test_cascade_empty_criteria_emits_baseline_only() -> None:
    params: list = []
    sql = cascade_sql(CATALOG, Criteria(), "persons", params)
    assert sql == "SELECT count(*) AS step_0 FROM persons"
    assert params == []


def test_cascade_emits_one_filter_per_step() -> None:
    params: list = []
    sql = cascade_sql(
        CATALOG,
        Criteria(
            steps=[
                Step(verb="narrow", filter=EnumFilter(kind="enum", key="enrollment", values=["democratic"])),
                Step(verb="add", filter=EnumFilter(kind="enum", key="enrollment", values=["republican"])),
            ]
        ),
        "persons",
        params,
    )
    assert "step_0" in sql
    assert "step_1" in sql
    assert "step_2" in sql
    assert sql.count("FILTER (WHERE") == 2
    # Each step's filter compiles exactly once, in step order. Both clauses
    # are pushdown disjuncts here, so pushdown would save nothing and no
    # copies are appended.
    assert params == ["democratic", "republican"]


def test_cascade_pushdown_appends_first_clause_params() -> None:
    params: list = []
    sql = cascade_sql(
        CATALOG,
        Criteria(
            steps=[
                Step(verb="narrow", filter=EnumFilter(kind="enum", key="enrollment", values=["democratic"])),
                Step(verb="narrow", filter=EnumFilter(kind="enum", key="gender", values=["F"])),
            ]
        ),
        "persons",
        params,
    )
    # All-narrow chain: the first clause pushes into WHERE (its params bind
    # last, after the projection's) and step_0 becomes a scalar subquery.
    assert "WHERE" in sql
    assert "(SELECT count(*) FROM persons) AS step_0" in sql
    assert params == ["democratic", "F", "democratic"]


def test_cascade_pushdown_survives_add_when_narrows_follow() -> None:
    params: list = []
    sql = cascade_sql(
        CATALOG,
        Criteria(
            steps=[
                Step(verb="narrow", filter=EnumFilter(kind="enum", key="enrollment", values=["democratic"])),
                Step(verb="add", filter=EnumFilter(kind="enum", key="enrollment", values=["republican"])),
                Step(verb="narrow", filter=EnumFilter(kind="enum", key="gender", values=["F"])),
            ]
        ),
        "persons",
        params,
    )
    # The pushdown predicate is the first clause OR-ed with the add clause —
    # implied by every prefix — with both copies' params binding last.
    assert "WHERE (enrollment IN (?)) OR (enrollment IN (?))" in sql
    assert params == ["democratic", "republican", "F", "democratic", "republican"]


def _cascade_oracle(conn, criteria: Criteria) -> list[int]:
    """Per-prefix counts via the (verb-aware) WHERE compiler — the ground
    truth cascade_sql must reproduce in one scan."""
    counts = [conn.execute("SELECT count(*) FROM persons").fetchone()[0]]
    for i in range(1, len(criteria.steps) + 1):
        params: list = []
        where = criteria_to_where(CATALOG, Criteria(steps=criteria.steps[:i]), None, params)
        counts.append(conn.execute(f"SELECT count(*) FROM persons {where}", params).fetchone()[0])
    return counts


@pytest.mark.parametrize(
    "steps",
    [
        # Pure narrowing chain — takes the first-step WHERE pushdown path.
        [
            Step(verb="narrow", filter=TextMultiFilter(kind="text-multi", key="zip5", values=["11226", "10025"])),
            Step(verb="narrow", filter=EnumFilter(kind="enum", key="gender", values=["F"])),
            Step(verb="narrow", filter=EnumFilter(kind="enum", key="enrollment", values=["democratic"])),
        ],
        # A widening `add` — pushdown becomes first-clause OR add-clause;
        # counts can grow across the add step.
        [
            Step(verb="narrow", filter=EnumFilter(kind="enum", key="gender", values=["F"])),
            Step(verb="add", filter=EnumFilter(kind="enum", key="enrollment", values=["republican"])),
            Step(verb="narrow", filter=TextMultiFilter(kind="text-multi", key="zip5", values=["11226"])),
        ],
        # Adds interleaved with narrows and a remove — the OR-of-disjuncts
        # pushdown must stay implied by every prefix.
        [
            Step(verb="narrow", filter=TextMultiFilter(kind="text-multi", key="zip5", values=["11226", "10025"])),
            Step(verb="add", filter=EnumFilter(kind="enum", key="enrollment", values=["republican"])),
            Step(verb="remove", filter=EnumFilter(kind="enum", key="gender", values=["M"])),
            Step(verb="add", filter=TextMultiFilter(kind="text-multi", key="zip5", values=["10314"])),
            Step(verb="narrow", filter=EnumFilter(kind="enum", key="enrollment", values=["democratic"])),
        ],
        # `remove` first (a NOT disjunct) with a later add.
        [
            Step(verb="remove", filter=EnumFilter(kind="enum", key="gender", values=["M"])),
            Step(verb="add", filter=EnumFilter(kind="enum", key="enrollment", values=["republican"])),
            Step(verb="narrow", filter=TextMultiFilter(kind="text-multi", key="zip5", values=["11226"])),
        ],
        # `remove` after narrow, plus an inactive step (empty enum) mid-chain.
        [
            Step(verb="narrow", filter=TextMultiFilter(kind="text-multi", key="zip5", values=["11226", "10025"])),
            Step(verb="narrow", filter=EnumFilter(kind="enum", key="enrollment", values=[])),
            Step(verb="remove", filter=EnumFilter(kind="enum", key="gender", values=["M"])),
        ],
        # `remove` as the first step.
        [
            Step(verb="remove", filter=EnumFilter(kind="enum", key="gender", values=["M"])),
            Step(verb="narrow", filter=TextMultiFilter(kind="text-multi", key="zip5", values=["11226"])),
        ],
        # Inactive leading step: the prefix stays the full universe.
        [
            Step(verb="narrow", filter=EnumFilter(kind="enum", key="enrollment", values=[])),
            Step(verb="narrow", filter=EnumFilter(kind="enum", key="gender", values=["F"])),
        ],
    ],
)
def test_cascade_counts_match_prefix_where_compilation(steps) -> None:
    import duckdb

    conn = duckdb.connect()
    conn.execute("""
        CREATE TABLE persons AS
        FROM (VALUES
            ('11226', 'F', 'democratic'),
            ('11226', 'M', 'democratic'),
            ('11226', 'F', 'republican'),
            ('10025', 'F', 'democratic'),
            ('10025', 'M', 'republican'),
            ('10314', 'F', 'democratic'),
            ('10314', 'M', NULL)
        ) t(zip5, gender, enrollment)
    """)
    criteria = Criteria(steps=steps)
    params: list = []
    sql = cascade_sql(CATALOG, criteria, "persons", params)
    got = list(conn.execute(sql, params).fetchone())
    assert got == _cascade_oracle(conn, criteria)


def test_cascade_supports_stacked_subquery_filters() -> None:
    """Two custom-field steps: both compile to semi-join subqueries, which
    lateral column aliases can't chain (DuckDB BinderException) — the clause
    columns live in a real projection precisely so this shape works."""
    import duckdb

    conn = duckdb.connect()
    conn.execute("CREATE TABLE persons (external_id VARCHAR, person_h UBIGINT, zip5 VARCHAR)")
    conn.execute("INSERT INTO persons VALUES ('p1',1,'11226'), ('p2',2,'10025'), ('p3',3,'10025')")
    conn.execute("CREATE TABLE cf (person_h UBIGINT, f_fenum VARCHAR, f_fcode VARCHAR)")
    conn.execute("INSERT INTO cf VALUES (1,'1','40'), (2,'2',NULL)")

    catalog = build_field_catalog(
        NY_MANIFEST, custom_table="cf", custom_fields={"f-enum": "enum", "f-code": "text_multi"}
    )
    criteria = Criteria(
        steps=[
            Step(verb="narrow", filter=EnumFilter(kind="enum", key="f-enum", values=["1", "2"])),
            Step(verb="narrow", filter=TextMultiFilter(kind="text-multi", key="f-code", values=["40"])),
        ]
    )
    params: list = []
    sql = cascade_sql(catalog, criteria, "persons", params)
    step_0, step_1, step_2 = conn.execute(sql, params).fetchone()
    assert (step_0, step_1, step_2) == (3, 2, 1)


def test_custom_multi_category_list_has_any() -> None:
    params: list = []
    where = criteria_to_where(
        CUSTOM_CATALOG,
        _narrow(EnumFilter(kind="enum", key="f-multi", values=["1", "3"])),
        None,
        params,
    )
    assert where == f"WHERE person_h IN (SELECT person_h FROM {WIDE} WHERE list_has_any(f_fmulti, ?))"
    assert params == [["1", "3"]]


def test_custom_multi_category_matches_any_value_end_to_end() -> None:
    """A: 1,2 · B: 1 · C: 2,3 — filtering on 1 → A,B; on 2 → A,C; on 3 → C;
    a person with no value never matches."""
    import duckdb

    conn = duckdb.connect()
    conn.execute("CREATE TABLE persons (external_id VARCHAR, person_h UBIGINT)")
    conn.execute("INSERT INTO persons VALUES ('A',1), ('B',2), ('C',3), ('D',4)")
    conn.execute("CREATE TABLE cf (person_h UBIGINT, f_fmulti VARCHAR[])")
    conn.execute("INSERT INTO cf VALUES (1,['1','2']), (2,['1']), (3,['2','3']), (4,NULL)")
    catalog = build_field_catalog(NY_MANIFEST, custom_table="cf", custom_fields={"f-multi": "enum_multi"})

    def matches(values: list[str]) -> list[str]:
        params: list = []
        where = criteria_to_where(catalog, _narrow(EnumFilter(kind="enum", key="f-multi", values=values)), None, params)
        rows = conn.execute(f"SELECT external_id FROM persons {where} ORDER BY 1", params).fetchall()
        return [r[0] for r in rows]

    assert matches(["1"]) == ["A", "B"]
    assert matches(["2"]) == ["A", "C"]
    assert matches(["3"]) == ["C"]
    assert matches(["1", "3"]) == ["A", "B", "C"]
    assert matches(["9"]) == []


# ---------------------------------------------------------------------------
# Validation / error cases
# ---------------------------------------------------------------------------


def test_unknown_field_raises() -> None:
    with pytest.raises(CriteriaError):
        criteria_to_where(
            CATALOG,
            _narrow(EnumFilter(kind="enum", key="not_a_field", values=["x"])),
            None,
            [],
        )


def test_kind_field_def_mismatch_raises() -> None:
    # `zip5` is a text field; using it as an enum should error.
    with pytest.raises(CriteriaError):
        criteria_to_where(
            CATALOG,
            _narrow(EnumFilter(kind="enum", key="zip5", values=["10001"])),
            None,
            [],
        )


def test_unknown_key_group_raises() -> None:
    with pytest.raises(CriteriaError):
        boundary_key_expr_for(CATALOG, "not_a_group")


# ---------------------------------------------------------------------------
# Helper expressions
# ---------------------------------------------------------------------------


def test_column_expr_for_top_level() -> None:
    assert column_expr_for(CATALOG, "zip5") == "zip5"


def test_column_expr_for_promoted_field() -> None:
    assert column_expr_for(CATALOG, "enrollment") == "enrollment"


def test_boundary_key_expr_for_known_groups() -> None:
    assert boundary_key_expr_for(CATALOG, "nyc_zips") == "zip5"
    assert boundary_key_expr_for(CATALOG, "nyc_eds") == "precinct"


# ---------------------------------------------------------------------------
# NestedFilter — produced by the web layer when expanding segment refs.
# Compiles to a parenthesised boolean of the inner criteria; the outer
# step's verb composes it like any other filter.
# ---------------------------------------------------------------------------


def _inner_dem() -> NestedFilter:
    return NestedFilter(
        kind="nested",
        criteria=_narrow(EnumFilter(kind="enum", key="enrollment", values=["democratic"])),
    )


def test_nested_filter_narrow_composes_as_and() -> None:
    params: list = []
    where = criteria_to_where(
        CATALOG,
        Criteria(
            steps=[
                Step(verb="narrow", filter=TextFilter(kind="text", key="last_name", value="smith")),
                Step(verb="narrow", filter=_inner_dem()),
            ],
        ),
        None,
        params,
    )
    assert where == f"WHERE ({LAST_NAME_MATCH}) AND ((enrollment IN (?)))"
    assert params == ["%smith%", "democratic"]


def test_nested_filter_add_composes_as_or() -> None:
    params: list = []
    where = criteria_to_where(
        CATALOG,
        Criteria(
            steps=[
                Step(verb="narrow", filter=TextFilter(kind="text", key="last_name", value="smith")),
                Step(verb="add", filter=_inner_dem()),
            ],
        ),
        None,
        params,
    )
    assert where == f"WHERE ({LAST_NAME_MATCH}) OR ((enrollment IN (?)))"
    assert params == ["%smith%", "democratic"]


def test_nested_filter_remove_composes_as_and_not() -> None:
    params: list = []
    where = criteria_to_where(
        CATALOG,
        Criteria(
            steps=[
                Step(verb="narrow", filter=TextFilter(kind="text", key="last_name", value="smith")),
                Step(verb="remove", filter=_inner_dem()),
            ],
        ),
        None,
        params,
    )
    assert where == f"WHERE ({LAST_NAME_MATCH}) AND NOT ((enrollment IN (?)))"
    assert params == ["%smith%", "democratic"]


def test_empty_nested_filter_matches_universe() -> None:
    # An empty segment matches everyone standalone (no WHERE), so an
    # empty NestedFilter must compile to 1=1 — letting "add: empty-seg"
    # after "remove: Everyone" correctly produce everyone.
    params: list = []
    where = criteria_to_where(
        CATALOG,
        Criteria(
            steps=[
                Step(verb="remove", filter=AllFilter(kind="all")),
                Step(verb="add", filter=NestedFilter(kind="nested", criteria=Criteria())),
            ],
        ),
        None,
        params,
    )
    assert where == "WHERE (NOT (1=1)) OR (1=1)"
    assert params == []


def test_nested_filter_with_internal_verbs_preserves_composition() -> None:
    # Inner criteria uses both narrow and add internally; the parenthesised
    # OR group must be wrapped intact when the outer step ANDs it in.
    inner = Criteria(
        steps=[
            Step(verb="narrow", filter=EnumFilter(kind="enum", key="enrollment", values=["democratic"])),
            Step(verb="add", filter=EnumFilter(kind="enum", key="enrollment", values=["working_families"])),
        ],
    )
    params: list = []
    where = criteria_to_where(
        CATALOG,
        Criteria(
            steps=[
                Step(verb="narrow", filter=TextFilter(kind="text", key="last_name", value="smith")),
                Step(verb="narrow", filter=NestedFilter(kind="nested", criteria=inner)),
            ],
        ),
        None,
        params,
    )
    assert where == f"WHERE ({LAST_NAME_MATCH}) AND (((enrollment IN (?)) OR (enrollment IN (?))))"
    assert params == ["%smith%", "democratic", "working_families"]


def test_nested_filter_compiles_recursively() -> None:
    # Nested-inside-nested — what a chain of segment references produces.
    leaf = NestedFilter(
        kind="nested",
        criteria=_narrow(EnumFilter(kind="enum", key="enrollment", values=["democratic"])),
    )
    middle = NestedFilter(
        kind="nested",
        criteria=Criteria(steps=[Step(verb="narrow", filter=leaf)]),
    )
    params: list = []
    where = criteria_to_where(
        CATALOG,
        Criteria(steps=[Step(verb="narrow", filter=middle)]),
        None,
        params,
    )
    assert where == "WHERE ((enrollment IN (?)))"
    assert params == ["democratic"]


# ---------------------------------------------------------------------------
# PersonIdSetFilter — produced by resolving operational-data filters (e.g.
# CanvassOutcomeFilter) to a literal set of person external_ids.
# ---------------------------------------------------------------------------


def test_person_id_set_compiles_to_external_id_in() -> None:
    # One list bind — per-id placeholders dominate plan time at volume.
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(PersonIdSetFilter(kind="person-id-set", ids=["abc", "def"])),
        None,
        params,
    )
    assert where == "WHERE external_id IN (SELECT unnest(?))"
    assert params == [["abc", "def"]]


def test_empty_person_id_set_matches_nothing() -> None:
    # Distinct from an inactive filter: an empty *resolved* set means "no
    # person matched", so it must compile to 1=0 (not drop out).
    params: list = []
    where = criteria_to_where(
        CATALOG,
        _narrow(PersonIdSetFilter(kind="person-id-set", ids=[])),
        None,
        params,
    )
    assert where == "WHERE 1=0"
    assert params == []


def test_person_id_set_remove_composes_as_and_not() -> None:
    # The canonical "remove anyone canvassed" shape.
    params: list = []
    where = criteria_to_where(
        CATALOG,
        Criteria(
            steps=[
                Step(verb="narrow", filter=EnumFilter(kind="enum", key="enrollment", values=["democratic"])),
                Step(verb="remove", filter=PersonIdSetFilter(kind="person-id-set", ids=["abc"])),
            ]
        ),
        None,
        params,
    )
    assert where == "WHERE (enrollment IN (?)) AND NOT (external_id IN (SELECT unnest(?)))"
    assert params == ["democratic", ["abc"]]


def test_unresolved_canvass_outcome_filter_raises() -> None:
    # CanvassOutcomeFilter must be reduced to a PersonIdSetFilter in resolve.py
    # before compilation; reaching the compiler is a bug.
    with pytest.raises(CriteriaError):
        criteria_to_where(
            CATALOG,
            _narrow(CanvassOutcomeFilter(kind="canvass-outcome", outcomes=["canvassed"])),
            None,
            [],
        )


def test_unresolved_canvass_response_filter_raises() -> None:
    # Same contract as the result filter — must be resolved before compilation.
    with pytest.raises(CriteriaError):
        criteria_to_where(
            CATALOG,
            _narrow(CanvassResponseFilter(kind="canvass-response", questionId="q1", optionIds=["supportive"])),
            None,
            [],
        )
