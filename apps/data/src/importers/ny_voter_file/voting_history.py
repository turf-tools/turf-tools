"""Voting-history parsing and its code maps.

The parser handles the New York SBOE `VoterHistory` field's five legacy
formats. The maps normalize state-specific raw codes to canonical
cross-state values as each entry is parsed. Entries are keyed by year and type
(`2024-general`): months in this field are unreliable (corrupt date bytes, and
older entries carry none), and New York's history records no primary ballot
party.
"""

from __future__ import annotations

import re

NY_ELECTION_TYPES: dict[str, str] = {
    "GE": "general",
    "PR": "primary",
    "PP": "presidential_primary",
    "SP": "special",
    "RO": "primary_runoff",
}

# D (early voting by affidavit) and T (early voting by other method) are early
# votes; the affidavit only concerns how eligibility was checked.
NY_VOTING_METHODS: dict[str, str] = {
    "P": "poll_site",
    "E": "early_voting",
    "D": "early_voting",
    "T": "early_voting",
    "A": "absentee",
    "F": "affidavit",
    "M": "military",
    "O": "other",
}


_RE_MODERN = re.compile(r"^(\d{8})\s+([A-Z]{1,4})\(([A-Z])\)$")
_RE_CODE_FIRST = re.compile(r"^([A-Z]{1,4})\s+(\d{8})\(([A-Z])\)$")
_RE_TRAILING_STATUS = re.compile(r"^(.*)\(([A-Za-z])\)$")
_RE_YEAR_4 = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
_RE_YEAR_2_PREFIX = re.compile(r"^(\d{2})(?!\d)")


def _classify_description(desc: str) -> str | None:
    d = desc.lower()
    if "presidential primary" in d or "pres primary" in d:
        return "presidential_primary"
    if "runoff" in d or "run-off" in d:
        return "primary_runoff"
    if "special" in d:
        return "special"
    if "primary" in d:
        return "primary"
    if "general" in d:
        return "general"
    return None


# Plausible election-year window. Guards the date-first paths (`_RE_MODERN` /
# `_RE_CODE_FIRST`), which take `year = date[:4]` verbatim — a corrupt 8-digit
# date like `38120810 GE(P)` would otherwise yield year 3812, which also
# pollutes the count filter's recency window. Static bounds keep the parser
# deterministic; the trailing-status path is already bounded by `_RE_YEAR_4`.
_YEAR_MIN = 1900
_YEAR_MAX = 2100


def _plausible_year(year: int) -> bool:
    return _YEAR_MIN <= year <= _YEAR_MAX


def _expand_two_digit_year(y: int) -> int:
    # SBOE-realistic pivot: 0-26 → 2000s, else 1900s.
    return 2000 + y if y <= 26 else 1900 + y


def _yyyymmdd_to_iso(date: str | None) -> str | None:
    return f"{date[:4]}-{date[4:6]}-{date[6:8]}" if date else None


def _entry(year: int, etype: str, date: str | None, method: str) -> dict:
    """A `voting_history` entry, keyed by year and type."""
    return {"year": year, "type": etype, "date": date, "method": method, "party": None, "key": f"{year}-{etype}"}


def parse_entry(entry: str) -> dict | None:
    """Parse one VoterHistory entry into a `voting_history` entry, or None."""
    entry = entry.strip()
    if not entry:
        return None

    if m := _RE_MODERN.match(entry):
        date, code, method = m.groups()
        etype = NY_ELECTION_TYPES.get(code)
        if etype is None or not _plausible_year(int(date[:4])):
            return None
        return _entry(int(date[:4]), etype, _yyyymmdd_to_iso(date), NY_VOTING_METHODS.get(method, "other"))

    if m := _RE_CODE_FIRST.match(entry):
        code, date, method = m.groups()
        etype = NY_ELECTION_TYPES.get(code)
        if etype is None or not _plausible_year(int(date[:4])):
            return None
        return _entry(int(date[:4]), etype, _yyyymmdd_to_iso(date), NY_VOTING_METHODS.get(method, "other"))

    m = _RE_TRAILING_STATUS.match(entry)
    if not m:
        return None
    body, method_raw = m.groups()
    method_raw = method_raw.upper()

    if ym := _RE_YEAR_4.search(body):
        year = int(ym.group(1))
    elif ym := _RE_YEAR_2_PREFIX.match(body):
        year = _expand_two_digit_year(int(ym.group(1)))
    else:
        return None

    etype = _classify_description(body)
    if etype is None:
        return None

    return _entry(year, etype, None, NY_VOTING_METHODS.get(method_raw, "other"))


def parse_voting_history(raw: str | None) -> list[dict]:
    """Parse a semicolon-separated VoterHistory string into a list of
    structured entries. Unparseable entries are silently dropped."""
    if not raw:
        return []
    out: list[dict] = []
    for token in raw.split(";"):
        p = parse_entry(token.strip())
        if p is not None:
            out.append(p)
    return out
