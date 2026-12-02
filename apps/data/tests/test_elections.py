"""Unit tests for the election registry and mask helpers in src/dsl/elections.py,
against a plain in-memory DuckDB."""

import pytest

import duckdb
from src.dsl.elections import (
    ELECTION_MIN_VOTERS,
    compute_election_registry,
    election_registry,
    mask_select_exprs,
)
from src.importers.history import VOTING_HISTORY_TYPE


@pytest.fixture()
def conn():
    c = duckdb.connect()
    yield c
    c.close()


def _entry(year: int, type_: str = "general") -> dict:
    """A year-keyed entry, the way New York writes them."""
    return {"year": year, "type": type_, "date": None, "method": None, "party": None, "key": f"{year}-{type_}"}


def _dated(day: str, type_: str, party: str | None = None) -> dict:
    """A date-keyed entry, the way `group_votes` writes them."""
    key = f"{day}-{type_}" + (f"-{party}" if party else "")
    return {"year": int(day[:4]), "type": type_, "date": day, "method": None, "party": party, "key": key}


def _voters(conn, histories: list[list[dict]]) -> None:
    conn.execute(f"CREATE TABLE p (external_id VARCHAR, voting_history {VOTING_HISTORY_TYPE})")
    conn.executemany("INSERT INTO p VALUES (?, ?)", [(f"v{i}", h) for i, h in enumerate(histories)])


def test_masks_are_ubigint_with_exact_high_bits(conn):
    """Bit 63 (the last of word 0) and bit 64 (the first of word 1) land exactly,
    and the columns are UBIGINT: the lake can't store a wider integer exactly."""
    keys = [f"{2100 - i}-general" for i in range(70)]
    history = [_entry(2100 - 63), _entry(2100 - 64), _entry(2100 - 64), _entry(1900)]
    exprs = mask_select_exprs(keys)
    row = conn.execute(
        f"SELECT {', '.join(exprs)}, {', '.join(f'typeof({e.rsplit(" AS ", 1)[0]})' for e in exprs)} "
        f"FROM (SELECT ?::{VOTING_HISTORY_TYPE} AS voting_history)",
        [history],
    ).fetchone()
    assert row[:2] == (1 << 63, 1)
    assert row[2:] == ("UBIGINT", "UBIGINT")


def test_registry_counts_each_voter_once(conn):
    """A voter's repeated entries for one election count once toward the floor."""
    histories = [[_entry(2024)] for _ in range(ELECTION_MIN_VOTERS - 1)]
    histories.append([_entry(2022), _entry(2022)])
    histories += [[_entry(2022)] for _ in range(ELECTION_MIN_VOTERS - 2)]
    histories.append([_entry(2024)])
    _voters(conn, histories)
    assert compute_election_registry(conn, "p") == [("2024-general", 2024, "general", None, None)]


def test_year_keyed_registry_has_no_date(conn):
    """A year-keyed election spans its entries' dates, dated or not, so it
    carries none and stays one entry."""
    dated = {**_entry(2024), "date": "2024-11-05"}
    _voters(conn, [[dated] if i % 2 else [_entry(2024)] for i in range(ELECTION_MIN_VOTERS)])
    assert compute_election_registry(conn, "p") == [("2024-general", 2024, "general", None, None)]


def test_date_keyed_registry_carries_date_and_party_newest_first(conn):
    """Each party's ballot is its own entry; entries run newest first, a later
    date before an earlier one in the same year."""
    primary = [_dated("2026-05-19", "primary", party) for party in ("republican", "democratic")]
    general = _dated("2026-11-03", "general")
    _voters(conn, [[primary[i % 2], general] for i in range(2 * ELECTION_MIN_VOTERS)])
    assert compute_election_registry(conn, "p") == [
        ("2026-11-03-general", 2026, "general", "2026-11-03", None),
        ("2026-05-19-primary-democratic", 2026, "primary", "2026-05-19", "democratic"),
        ("2026-05-19-primary-republican", 2026, "primary", "2026-05-19", "republican"),
    ]


def test_registry_without_types_is_unusable():
    """A registry whose entries don't carry their type compiles nothing until
    it's backfilled."""
    assert election_registry({"elections": [{"value": "2024-general", "label": "2024 General", "bit": 0}]}) is None
    entries = election_registry(
        {
            "elections": [
                {
                    "value": "2026-05-19-primary-democratic",
                    "label": "May 19, 2026 · Primary",
                    "bit": 0,
                    "year": 2026,
                    "type": "primary",
                    "date": "2026-05-19",
                    "party": "democratic",
                }
            ]
        }
    )
    assert entries is not None
    assert entries[0].election == "2026-05-19-primary"
