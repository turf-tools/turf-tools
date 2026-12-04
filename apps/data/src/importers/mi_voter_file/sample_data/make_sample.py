"""Write the Michigan samples: invented voters + history, in two formats.

`file.csv` + `history.csv` — the voter list (Windows-1252, every field quoted)
and history (every row ending in a trailing comma), as the state's CSVs.
`file.zip` + `history.zip` — the same, zipped; the history zip holds it as two
parts, the way the statewide export splits it.

Run from apps/data/ after editing the rows:

    uv run python -m src.importers.mi_voter_file.sample_data.make_sample
"""

from __future__ import annotations

import zipfile
from pathlib import Path

from src.importers.mi_voter_file.decode import HISTORY_LAYOUT, VOTER_LAYOUT

HERE = Path(__file__).parent

DEFAULTS: dict[str, str] = {
    "MIDDLE_NAME": "",
    "NAME_SUFFIX": "",
    "YEAR_OF_BIRTH": "1985",
    "GENDER": "F",
    "REGISTRATION_DATE": "2016-03-15",
    "STREET_NUMBER_PREFIX": "",
    "STREET_NUMBER": "2300",
    "STREET_NUMBER_SUFFIX": "",
    "DIRECTION_PREFIX": "",
    "STREET_NAME": "WOODWARD",
    "STREET_TYPE": "AVE",
    "DIRECTION_SUFFIX": "",
    "EXTENSION": "",
    "CITY": "DETROIT",
    "STATE": "MI",
    "ZIP_CODE": "48201",
    "MAILING_ADDRESS_LINE_ONE": "",
    "MAILING_ADDRESS_LINE_TWO": "",
    "MAILING_ADDRESS_LINE_THREE": "",
    "MAILING_ADDRESS_LINE_FOUR": "",
    "MAILING_ADDRESS_LINE_FIVE": "",
    "COUNTY_CODE": "82",
    "COUNTY_NAME": "WAYNE",
    "JURISDICTION_CODE": "22000",
    "JURISDICTION_NAME": "DETROIT CITY",
    "PRECINCT": "00101",
    "WARD": "",
    "SCHOOL_DISTRICT_CODE": "82010",
    "SCHOOL_DISTRICT_NAME": "DETROIT PUBLIC SCHOOLS COMMUNITY DISTRICT",
    "STATE_HOUSE_DISTRICT_CODE": "007",
    "STATE_HOUSE_DISTRICT_NAME": "7th District",
    "STATE_SENATE_DISTRICT_CODE": "03",
    "STATE_SENATE_DISTRICT_NAME": "3rd District",
    "US_CONGRESS_DISTRICT_CODE": "13",
    "US_CONGRESS_DISTRICT_NAME": "13th District",
    "COUNTY_COMMISSIONER_DISTRICT_CODE": "8207",
    "COUNTY_COMMISSIONER_DISTRICT_NAME": "7th District",
    "VILLAGE_DISTRICT_CODE": "",
    "VILLAGE_DISTRICT_NAME": "",
    "VILLAGE_PRECINCT": "",
    "SCHOOL_PRECINCT": "",
    "IS_PERM_AV_BALLOT_VOTER": "Y",
    "VOTER_STATUS_TYPE_CODE": "A",
    "UOCAVA_STATUS_CODE": "N",
    "UOCAVA_STATUS_NAME": "NON-UOCAVA",
    "IS_PERM_AV_APP_VOTER": "N",
}

# (layout field → value) overrides. Voter IDs are assigned by row; a row with
# `"same_as"` repeats an earlier voter's ID.
PEOPLE: list[dict[str, str]] = [
    # Baseline Detroit voter on the permanent absentee list.
    {"LAST_NAME": "TESTER", "FIRST_NAME": "AVERY", "EXTENSION": "APT 201"},
    # An Upper Peninsula grid address with a Wisconsin postal address.
    {
        "LAST_NAME": "SAMPLE",
        "FIRST_NAME": "BLAKE",
        "MIDDLE_NAME": "Q",
        "GENDER": "M",
        "STREET_NUMBER_PREFIX": "N",
        "STREET_NUMBER": "1835",
        "DIRECTION_PREFIX": "E",
        "STREET_NAME": "DUCK LAKE",
        "STREET_TYPE": "RD",
        "CITY": "LAND O LAKES",
        "STATE": "WI",
        "ZIP_CODE": "54540",
        "COUNTY_CODE": "27",
        "COUNTY_NAME": "GOGEBIC",
        "JURISDICTION_CODE": "84960",
        "JURISDICTION_NAME": "WATERSMEET TOWNSHIP",
        "PRECINCT": "00001",
        "SCHOOL_DISTRICT_CODE": "27070",
        "SCHOOL_DISTRICT_NAME": "WATERSMEET TOWNSHIP SCHOOL DISTRICT",
        "STATE_HOUSE_DISTRICT_CODE": "109",
        "STATE_SENATE_DISTRICT_CODE": "38",
        "US_CONGRESS_DISTRICT_CODE": "01",
        "COUNTY_COMMISSIONER_DISTRICT_CODE": "2703",
        "IS_PERM_AV_BALLOT_VOTER": "N",
    },
    # A Windows-1252 apostrophe; a half address; awaiting verification; overseas.
    {
        "LAST_NAME": "O’PLACEHOLDER",
        "FIRST_NAME": "CASEY",
        "STREET_NUMBER": "412",
        "STREET_NUMBER_SUFFIX": "1/2",
        "DIRECTION_PREFIX": "S",
        "STREET_NAME": "MAIN",
        "STREET_TYPE": "ST",
        "CITY": "ANN ARBOR",
        "ZIP_CODE": "481042213",
        "COUNTY_CODE": "81",
        "COUNTY_NAME": "WASHTENAW",
        "JURISDICTION_CODE": "03000",
        "JURISDICTION_NAME": "ANN ARBOR CITY",
        "PRECINCT": "05004",
        "WARD": "05",
        "SCHOOL_DISTRICT_CODE": "81010",
        "SCHOOL_DISTRICT_NAME": "ANN ARBOR PUBLIC SCHOOLS",
        "STATE_HOUSE_DISTRICT_CODE": "023",
        "STATE_SENATE_DISTRICT_CODE": "15",
        "US_CONGRESS_DISTRICT_CODE": "06",
        "COUNTY_COMMISSIONER_DISTRICT_CODE": "8108",
        "VOTER_STATUS_TYPE_CODE": "V",
        "UOCAVA_STATUS_CODE": "C",
        "UOCAVA_STATUS_NAME": "OVERSEAS CIVILIAN",
        "MAILING_ADDRESS_LINE_ONE": "12 RUE EXEMPLE",
        "MAILING_ADDRESS_LINE_TWO": "PARIS FRANCE",
    },
    # A lettered address in a village; challenged; military.
    {
        "LAST_NAME": "FAKERSON",
        "FIRST_NAME": "DREW",
        "NAME_SUFFIX": "JR",
        "YEAR_OF_BIRTH": "1952",
        "GENDER": "X",
        "STREET_NUMBER": "97",
        "STREET_NUMBER_SUFFIX": "A",
        "STREET_NAME": "MAIN",
        "STREET_TYPE": "ST",
        "CITY": "ROMEO",
        "ZIP_CODE": "48065",
        "COUNTY_CODE": "50",
        "COUNTY_NAME": "MACOMB",
        "JURISDICTION_CODE": "06010",
        "JURISDICTION_NAME": "BRUCE TOWNSHIP",
        "PRECINCT": "00002",
        "SCHOOL_DISTRICT_CODE": "50020",
        "SCHOOL_DISTRICT_NAME": "ROMEO COMMUNITY SCHOOLS",
        "STATE_HOUSE_DISTRICT_CODE": "060",
        "STATE_SENATE_DISTRICT_CODE": "24",
        "US_CONGRESS_DISTRICT_CODE": "10",
        "COUNTY_COMMISSIONER_DISTRICT_CODE": "5001",
        "VILLAGE_DISTRICT_CODE": "70",
        "VILLAGE_DISTRICT_NAME": "VILLAGE OF ROMEO",
        "VILLAGE_PRECINCT": "00001",
        "VOTER_STATUS_TYPE_CODE": "CH",
        "UOCAVA_STATUS_CODE": "I",
        "UOCAVA_STATUS_NAME": "MILITARY - ABROAD ACTIVE SERVICE",
    },
    # A junk house-number suffix; listed twice, the records differing only in a mailing line.
    {
        "LAST_NAME": "MOCKLEY",
        "FIRST_NAME": "ELLIS",
        "GENDER": "U",
        "STREET_NUMBER": "1321",
        "STREET_NUMBER_SUFFIX": ",",
        "STREET_NAME": "MARION",
        "CITY": "GRAND HAVEN",
        "ZIP_CODE": "49417",
        "COUNTY_CODE": "70",
        "COUNTY_NAME": "OTTAWA",
        "JURISDICTION_CODE": "33340",
        "JURISDICTION_NAME": "GRAND HAVEN CITY",
        "PRECINCT": "00003",
        "SCHOOL_DISTRICT_CODE": "70040",
        "SCHOOL_DISTRICT_NAME": "GRAND HAVEN AREA PUBLIC SCHOOLS",
        "STATE_HOUSE_DISTRICT_CODE": "088",
        "STATE_SENATE_DISTRICT_CODE": "31",
        "US_CONGRESS_DISTRICT_CODE": "03",
        "COUNTY_COMMISSIONER_DISTRICT_CODE": "7010",
        "UOCAVA_STATUS_CODE": "U",
        "UOCAVA_STATUS_NAME": "MILITARY - STATESIDE",
        "MAILING_ADDRESS_LINE_ONE": "PSC 402 BOX 1337",
        "MAILING_ADDRESS_LINE_TWO": "APO, AE 09180",
    },
    {"same_as": "5", "MAILING_ADDRESS_LINE_TWO": "APO, 0 09180"},
    # No history on record.
    {"LAST_NAME": "EXAMPLE", "FIRST_NAME": "FINN", "STREET_NUMBER": "300", "REGISTRATION_DATE": "2026-11-20"},
    # A third Detroit voter, so the commonest value of every filter column is
    # a place with more people than the repeated voter's rows.
    {"LAST_NAME": "DEMO", "FIRST_NAME": "GALE", "STREET_NUMBER": "2310"},
]


def voter_id(index: int) -> str:
    """1-based sample person → voter ID as the voter list spells it."""
    return f"{160_000_000 + index}"


def _vote(index: int, date: str) -> list[str]:
    county, county_name, jurisdiction, jurisdiction_name = {
        1: ("82", "WAYNE", "22000", "DETROIT CITY"),
        2: ("27", "GOGEBIC", "84960", "WATERSMEET TOWNSHIP"),
        3: ("81", "WASHTENAW", "03000", "ANN ARBOR CITY"),
        4: ("50", "MACOMB", "06010", "BRUCE TOWNSHIP"),
        5: ("70", "OTTAWA", "33340", "GRAND HAVEN CITY"),
        9: ("41", "KENT", "34000", "GRAND RAPIDS CITY"),
    }[index]
    return [voter_id(index), county, county_name, jurisdiction, jurisdiction_name, "00000", "SAMPLE SCHOOLS", date]


# History in two parts, each with its own header, as the statewide export splits it.
HISTORY_PARTS: list[list[list[str]]] = [
    [
        # Avery: a presidential primary, a primary, and a general in an even
        # year, then odd-year consolidated elections and May's.
        _vote(1, "2024-02-27 00:00:00"),
        _vote(1, "2024-08-06 00:00:00"),
        _vote(1, "2024-11-05 00:00:00"),
        _vote(1, "2025-08-05 00:00:00"),
        _vote(1, "2025-11-04 00:00:00"),
        _vote(1, "2026-05-05 00:00:00"),
        # Blake: February consolidated, a special primary, and specials off the calendar.
        _vote(2, "2010-02-23 00:00:00"),
        _vote(2, "2024-01-30 00:00:00"),
        _vote(2, "2024-04-16 00:00:00"),
        _vote(2, "2026-02-03 00:00:00"),
        # Casey: a March presidential primary; the 2026 general, repeated in part two.
        _vote(3, "2016-03-08 00:00:00"),
        _vote(3, "2026-11-03 00:00:00"),
    ],
    [
        _vote(3, "2026-11-03 00:00:00"),
        # Drew: the general of the year the history starts.
        _vote(4, "2009-11-03 00:00:00"),
        # Ellis: a general; and a voter elsewhere in the state.
        _vote(5, "2020-11-03 00:00:00"),
        _vote(9, "2024-11-05 00:00:00"),
    ],
]


def _quoted(values: list[str]) -> str:
    return ",".join(f'"{v}"' for v in values)


# Two records glued onto one line, the way the export occasionally writes them;
# skipped on read, so neither vote counts.
GLUED_LINE = _quoted(_vote(4, "2018-11-06 00:00:00")) + _quoted(_vote(1, "2018-11-06 00:00:00")) + ","


def voter_list_text() -> str:
    lines = [_quoted(VOTER_LAYOUT)]
    for i, overrides in enumerate(PEOPLE, start=1):
        index = int(overrides.get("same_as", i))
        base = PEOPLE[index - 1] if "same_as" in overrides else {}
        row = {**DEFAULTS, **base, **overrides, "VOTER_IDENTIFICATION_NUMBER": voter_id(index)}
        lines.append(_quoted([row[field] for field in VOTER_LAYOUT]))
    return "".join(f"{line}\r\n" for line in lines)


def history_part_text(part: int) -> str:
    lines = [_quoted(HISTORY_LAYOUT) + ","]
    rows = HISTORY_PARTS[part]
    for i, row in enumerate(rows):
        lines.append(_quoted(row) + ",")
        if part == 1 and i == 0:
            lines.append(GLUED_LINE)
    return "".join(f"{line}\r\n" for line in lines)


def main() -> None:
    voters = voter_list_text().encode("cp1252")
    (HERE / "file.csv").write_bytes(voters)
    parts = [history_part_text(0).encode("ascii"), history_part_text(1).encode("ascii")]
    # One CSV: the parts back to back, the second without its header.
    second_body = parts[1].split(b"\r\n", 1)[1]
    (HERE / "history.csv").write_bytes(parts[0] + second_body)
    with zipfile.ZipFile(HERE / "file.zip", "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Entire State Voters List.csv", voters)
    with zipfile.ZipFile(HERE / "history.zip", "w", zipfile.ZIP_DEFLATED) as zf:
        for n, part in enumerate(parts, start=1):
            zf.writestr(f"Entire State Voter History Part {n}.csv", part)
    print(f"wrote {HERE / 'file.csv'} and {HERE / 'file.zip'} ({len(PEOPLE)} rows)")
    print(f"wrote {HERE / 'history.csv'} and {HERE / 'history.zip'}")


if __name__ == "__main__":
    main()
