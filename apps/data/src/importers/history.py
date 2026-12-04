"""Votes → each person's `voting_history` list, for importers whose history
arrives as one row per vote.

The importer reduces its raw history to counted votes (`voter_id`,
`election_date`, canonical `type`, `method`, and the ballot's `party`);
`one_vote_per_election_sql` keeps one per voter per election and `group_votes`
gathers each voter's into the canonical `voting_history` list.

Each entry's `key` identifies the election it belongs to. `group_votes` keys by
date (`election_date_key_sql`), for sources whose every vote carries a reliable
election date; an importer whose dates aren't reliable writes coarser keys
itself (New York keys by year).
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Literal, NamedTuple

if TYPE_CHECKING:
    import duckdb

VOTING_HISTORY_TYPE = "STRUCT(year INT, type VARCHAR, date VARCHAR, method VARCHAR, party VARCHAR, key VARCHAR)[]"


class ElectionKind(NamedTuple):
    """What an election type is: its stage (None for an election that's neither
    a general nor a primary), and whether it's a runoff and whether a special."""

    stage: Literal["general", "primary"] | None
    runoff: bool
    special: bool


# Every importer's election types. `other` is an election the source names but
# doesn't classify (local elections, unmapped labels). A presidential primary is
# a first-round primary.
ELECTION_TYPES: dict[str, ElectionKind] = {
    "general": ElectionKind("general", runoff=False, special=False),
    "general_runoff": ElectionKind("general", runoff=True, special=False),
    "primary": ElectionKind("primary", runoff=False, special=False),
    "primary_runoff": ElectionKind("primary", runoff=True, special=False),
    "presidential_primary": ElectionKind("primary", runoff=False, special=False),
    "special": ElectionKind("general", runoff=False, special=True),
    "special_runoff": ElectionKind("general", runoff=True, special=True),
    "special_primary": ElectionKind("primary", runoff=False, special=True),
    "special_primary_runoff": ElectionKind("primary", runoff=True, special=True),
    "other": ElectionKind(None, runoff=False, special=False),
}

# When a voter has several counted votes for one election, the first method here wins.
METHOD_PRIORITY = ("poll_site", "early_voting", "absentee", "other")

# Votes grouped into lists per pass. Florida statewide (about 69M votes) groups
# in 14 passes within a 10GB memory limit; a county-sized import in one.
VOTES_PER_BATCH = 5_000_000


def primary_types() -> tuple[str, ...]:
    """The election types whose ballots can carry a party."""
    return tuple(t for t, kind in ELECTION_TYPES.items() if kind.stage == "primary")


def election_date_key_sql(date: str, type_: str, party: str) -> str:
    """SQL for the key of an election identified by its date: `<YYYY-MM-DD>-<type>`,
    then `-<party>` for a party's ballot, e.g. `2026-05-19-primary-democratic`.
    `date` is a YYYY-MM-DD VARCHAR expression."""
    return f"{date} || '-' || {type_} || coalesce('-' || {party}, '')"


def one_vote_per_election_sql(votes_sql: str) -> str:
    """SQL keeping one vote per voter per election from `votes_sql`, a query
    yielding `voter_id`, `election_date` (DATE), `type`, `method`, and `party`
    (the last two NULL when the source records none). Rows missing any of the
    first three are dropped. A ballot party is kept only on primaries; where one voter's rows
    for an election disagree, the alphabetically first party wins."""
    rank = " ".join(f"WHEN '{method}' THEN {i}" for i, method in enumerate(METHOD_PRIORITY))
    primaries = ", ".join(f"'{t}'" for t in primary_types())
    return f"""
SELECT
    voter_id,
    election_date,
    type,
    arg_min(method, rank) AS method,
    min(CASE WHEN type IN ({primaries}) THEN party END) AS party
FROM (SELECT *, CASE method {rank} END AS rank FROM ({votes_sql}))
WHERE voter_id IS NOT NULL AND election_date IS NOT NULL AND type IS NOT NULL
GROUP BY voter_id, election_date, type
"""


def _batch_sql(votes_table: str, batches: int, batch: int) -> str:
    """SQL grouping batch `batch` of `batches` (a hash-partition of voters) into
    one `voting_history` list per voter."""
    return f"""
SELECT
    voter_id,
    -- `list_sort` orders by the first field, the date, so entries run
    -- chronologically; `list()` with an ORDER BY would need every input in
    -- memory before it could finish.
    list_transform(
        list_sort(list({{
            'date': strftime(election_date, '%Y-%m-%d'),
            'type': type,
            'method': method,
            'party': party
        }})),
        e -> {{
            'year': CAST(left(e.date, 4) AS INT),
            'type': e.type,
            'date': e.date,
            'method': e.method,
            'party': e.party,
            'key': {election_date_key_sql("e.date", "e.type", "e.party")}
        }}
    )::{VOTING_HISTORY_TYPE} AS voting_history
FROM {votes_table}
WHERE hash(voter_id) % {batches} = {batch}
GROUP BY voter_id
"""


def group_votes(votes_table: str, grouped_table: str, conn: duckdb.DuckDBPyConnection) -> None:
    """`votes_table` (one vote per voter per election) → `grouped_table`, one
    `voting_history` per voter, keyed by election date. DuckDB can't spill
    `list()` state to disk, so voters are grouped `VOTES_PER_BATCH` votes at a
    time."""
    conn.execute(f"CREATE OR REPLACE TABLE {grouped_table} (voter_id VARCHAR, voting_history {VOTING_HISTORY_TYPE})")
    votes = conn.execute(f"SELECT count(*) FROM {votes_table}").fetchone()[0]
    batches = max(1, math.ceil(votes / VOTES_PER_BATCH))
    for batch in range(batches):
        conn.execute(f"INSERT INTO {grouped_table} {_batch_sql(votes_table, batches, batch)}")
