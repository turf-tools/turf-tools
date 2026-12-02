"""Shared election-identity helpers for the voting-history filters.

Each `voting_history` entry carries the `key` of the election it belongs to,
written by the importer at the precision its source supports. Sources whose
every vote carries a reliable date key by date (`2026-05-19-primary`); New York
keys by year (`2024-general`), since per-record months in its history are
unreliable (corrupt date bytes; older records are date-less in the source). A
primary ballot's party extends the key (`2026-05-19-primary-democratic`), so
each party's ballot in a primary is its own registry entry: an *election* is
the key without that suffix, and its entries are the party variants.

Each dataset version also carries a *registry*: every above-floor key is
assigned a bit index (newest first), and per-voter participation is
materialized at import as fixed-width mask columns (`voting_history_mask_0`,
`_1`, …; 64 entries per word). Both voting-history filters compile to bitwise
tests on those columns instead of scanning the STRUCT[] — the nested column
stays the source of truth for display/export. Bit indices are a per-version
contract: they live in the version's `elections` lake table and
`derived_metadata`, and are never shared or reordered across versions (each
import reassigns from scratch). Newest-first assignment keeps typical
(recent-election) selections inside word 0, so queries usually read a single
mask column.
"""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING, Literal, NamedTuple

from src.importers.history import ELECTION_TYPES

if TYPE_CHECKING:
    import duckdb

# Minimum distinct voters for a key to be offered as an election. Real
# elections draw thousands+; corrupt or degenerate keys draw a handful — a raw
# floor (not a share, which would silently re-cut as the data changes) cleanly
# separates them. Kept low so it generalizes beyond NYC-scale datasets.
ELECTION_MIN_VOTERS = 100

# Canonical name of the voting-history STRUCT[] column and its mask companions.
# Assembly detects the column by this name; the compiler derives mask column
# names from the manifest field's `column`, so the two agree as long as
# manifests bind voting-history fields to this column (all importers do).
VOTING_HISTORY_COLUMN = "voting_history"

# Per-version lake table recording the registry (key, year, type, date, party,
# bit). Written by assembly, read back by derived-metadata computation.
ELECTIONS_TABLE = "elections"

# The count filter's election groups.
ElectionGroup = Literal["primary", "general", "runoff", "special"]


class Election(NamedTuple):
    """One registry entry: an election, or one party's ballot in a primary."""

    key: str
    year: int
    type: str  # noqa: A003
    date: str | None  # YYYY-MM-DD when the key identifies the election by date
    party: str | None
    bit: int

    @property
    def election(self) -> str:
        """The election this entry belongs to: its key without the party."""
        return self.key.removesuffix(f"-{self.party}") if self.party else self.key


def election_key_sql(entry: str) -> str:
    """DuckDB expression for a voting_history STRUCT entry's (bound as `entry`)
    election key. The registry and the mask columns both read it through here."""
    return f"{entry}.key"


def mask_words(election_count: int) -> int:
    """Number of UBIGINT mask columns needed for `election_count` bits."""
    return (election_count + 63) // 64


def mask_column(column: str, word: int) -> str:
    """Mask column name for word `word` of a voting-history `column`."""
    return f"{column}_mask_{word}"


def compute_election_registry(
    conn: duckdb.DuckDBPyConnection, src_fqn: str, column: str = VOTING_HISTORY_COLUMN
) -> list[tuple[str, int, str, str | None, str | None]]:
    """The version's election registry: above-floor keys as (key, year, type,
    date, party) tuples, newest first. A key's position in this list is its
    bit index — the ordering is the bit assignment, so it must stay
    deterministic (year desc, date desc, type, party).

    An entry's date belongs to its key only when the key starts with it (keyed
    by date); a year-keyed election's entries carry many dates, so its date is
    NULL. `src_fqn` holds one row per voter (persons_validated is checked for
    it), so each row's elections are de-duplicated and then counted as plain
    rows: the count is distinct voters without a distinct aggregate."""
    rows = conn.execute(
        f"""
        SELECT e.key, e.year, e.type, e.date, e.party
        FROM (
            SELECT unnest(list_distinct(list_transform(
                       list_filter({column}, x -> x.year IS NOT NULL AND x.key IS NOT NULL),
                       x -> {{
                           'key': {election_key_sql("x")},
                           'year': x.year,
                           'type': x.type,
                           'date': CASE WHEN starts_with(x.key, x.date) THEN x.date END,
                           'party': x.party
                       }}
                   ))) AS e
            FROM {src_fqn}
        )
        GROUP BY ALL
        HAVING count(*) >= ?
        """,
        [ELECTION_MIN_VOTERS],
    ).fetchall()
    rows.sort(key=lambda r: (-r[1], _negated_date(r[3]), r[2], r[4] or ""))
    return rows


def _negated_date(date: str | None) -> int:
    """Sort key putting later dates first and undated entries last."""
    return -dt.date.fromisoformat(date).toordinal() if date else 0


def mask_select_exprs(keys: list[str], column: str = VOTING_HISTORY_COLUMN) -> list[str]:
    """SELECT expressions materializing the mask columns from a voting-history
    STRUCT[] column, one per word. `keys` is the registry in bit order. Each
    entry's bit within a word is its key's position in that word's keys. OR-fold
    rather than sum: duplicate history entries for one election must set its
    bit once, never carry into a neighbor. The shift amount is UBIGINT so the
    columns stay UBIGINT: a signed shift amount widens them to HUGEINT, which
    the lake stores lossily."""
    exprs: list[str] = []
    for word in range(mask_words(len(keys))):
        word_keys = "[" + ", ".join(f"'{key.replace("'", "''")}'" for key in keys[64 * word : 64 * word + 64]) + "]"
        positions = f"list_transform({column}, e -> list_position({word_keys}, {election_key_sql('e')}))"
        exprs.append(
            f"coalesce(list_reduce(list_prepend(0::UBIGINT, "
            f"list_transform(list_filter({positions}, p -> p > 0), p -> 1::UBIGINT << (p - 1)::UBIGINT)), "
            f"(a, b) -> a | b), 0::UBIGINT) AS {mask_column(column, word)}"
        )
    return exprs


def word_masks(bits: list[int]) -> list[int]:
    """Fold bit indices into one literal mask per word, sized by the highest
    bit (untouched trailing words contribute no predicate terms anyway)."""
    masks = [0] * mask_words(1 + max(bits))
    for bit in bits:
        masks[bit // 64] |= 1 << (bit % 64)
    return masks


def election_registry(derived_metadata: dict | None) -> list[Election] | None:
    """The registry from a version's derived-metadata blob — what the
    voting-history clauses compile selections through. None when the version
    carries no registry, or one whose entries don't carry their type (backfill
    or reimport it)."""
    elections = (derived_metadata or {}).get("elections")
    if elections is None or any("bit" not in e or "type" not in e for e in elections):
        return None
    return [Election(e["value"], e["year"], e["type"], e.get("date"), e.get("party"), e["bit"]) for e in elections]


def _party_entries(entries: list[Election], party: str | None) -> list[Election]:
    """An election's entries a party choice keeps: only that party's ballots
    when the election has party ballots, else all of them (a party choice
    doesn't apply to an election without party ballots)."""
    if party is None or not any(e.party for e in entries):
        return entries
    return [e for e in entries if e.party == party]


def selected_bits(registry: list[Election], elections: list[str], party: str | None) -> list[list[int]]:
    """The bits each selected election (a key without its party) stands for
    under a party choice, one list per selection: empty when the version has
    no such election."""
    by_election: dict[str, list[Election]] = {}
    for e in registry:
        by_election.setdefault(e.election, []).append(e)
    return [[e.bit for e in _party_entries(by_election.get(selection, []), party)] for selection in elections]


def in_group(type_: str, group: ElectionGroup) -> bool:
    """Whether an election type counts toward a count-filter group. Primaries
    and generals are regular first rounds; runoffs and specials are their own
    groups."""
    kind = ELECTION_TYPES.get(type_)
    if kind is None:
        return False
    if group == "runoff":
        return kind.runoff
    if group == "special":
        return kind.special
    return kind.stage == group and not kind.runoff and not kind.special


def group_bits(registry: list[Election], group: ElectionGroup, party: str | None, after_year: int) -> list[int]:
    """The bits of a group's entries in years after `after_year`, under a
    party choice applied per election."""
    by_election: dict[str, list[Election]] = {}
    for e in registry:
        if e.year > after_year and in_group(e.type, group):
            by_election.setdefault(e.election, []).append(e)
    return [e.bit for entries in by_election.values() for e in _party_entries(entries, party)]
