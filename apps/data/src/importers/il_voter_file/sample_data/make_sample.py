"""Write the Illinois samples: invented voters with history, in three formats.

`file.txt` — the voter file as a jurisdiction ships it: UTF-8, every field
quoted, every row ending in a trailing comma. `file.csv` — the same, re-saved
as Windows-1252. `file.zip` — `file.txt`, zipped.

Run from apps/data/ after editing the rows:

    uv run python -m src.importers.il_voter_file.sample_data.make_sample
"""

from __future__ import annotations

import zipfile
from pathlib import Path

from src.importers.il_voter_file.decode import HISTORY_SLOTS, LAYOUT

HERE = Path(__file__).parent

# District columns per row, as the file names them.
DISTRICT_FIELDS = [f"DistrictType{n}" for n in range(1, 5)]

# Each history slot's election, the same for every voter. The specials are invented.
ELECTIONS: list[tuple[str, str]] = [
    ("3/17/2026", "GP"),
    ("4/1/2025", "CE"),
    ("2/25/2025", "CP"),
    ("11/5/2024", "GE"),
    ("3/19/2024", "GP"),
    ("4/4/2023", "CE"),
    ("2/28/2023", "CP"),
    ("11/8/2022", "GE"),
    ("6/28/2022", "GP"),
    ("8/3/2021", "SE"),
    ("6/15/2021", "SP"),
    ("11/3/2020", "GE"),
    ("3/17/2020", "GP"),
    ("4/2/2019", "CE"),
    ("2/26/2019", "CP"),
]
assert len(ELECTIONS) == HISTORY_SLOTS

DEFAULTS: dict[str, str] = {
    "JID": "105",
    "MiddleName": "",
    "NameSuffix": "",
    "RegistrationDate": "3/15/2016",
    "Age": "40",
    "DateModified": "10/6/2026",
    "Status": "A",
    "Sex": "F",
    "Telephone": "",
    "EmailAddress": "",
    "VoteHouseNumber": "1224",
    "VotePreDirection": "W",
    "VoteStreetName": "GRAND",
    "VoteStreetType": "AVE",
    "VotePostDirection": "",
    "VoteCity": "CHICAGO",
    "VoteState": "IL",
    "VoteZip": "60642",
    "Address2": "",
}

# (field → value) overrides, plus `districts` (the row's district fields) and
# `votes` (history slot, 1-based → ballot party, blank off primaries).
PEOPLE: list[dict] = [
    # Baseline Chicago voter: city elections in February and April, party
    # primaries, generals.
    {
        "LastName": "TESTER",
        "FirstName": "AVERY",
        "Telephone": "3125550101",
        "EmailAddress": "Avery.Tester@Example.com",
        "Address2": "3R",
        "districts": ["PR - 1", "PN - PRECINCT 1  WARD 27", "WD - 27", "CB - 2"],
        "votes": {
            1: "DEMOCRATIC",
            4: "",
            5: "DEMOCRATIC",
            6: "",
            7: "NONPARTISAN",
            12: "",
            13: "DEMOCRATIC",
            14: "",
            15: "",
        },
    },
    # A street with no type; a pre-registered 17-year-old; a short phone
    # number; a nonpartisan primary ballot after a Republican one.
    {
        "LastName": "SAMPLE",
        "FirstName": "BLAKE",
        "RegistrationDate": "10/1/2026",
        "Age": "17",
        "Telephone": "5550123",
        "VoteHouseNumber": "10400",
        "VotePreDirection": "S",
        "VoteStreetName": "AVENUE L",
        "VoteStreetType": "",
        "VoteZip": "60617",
        "districts": ["PR - 31", "PN - PRECINCT 31 WARD 10", "WD - 10", "CB - 4"],
        "votes": {5: "NONPARTISAN", 8: "", 9: "REPUBLICAN"},
    },
    # Suburban Cook: no ward, a district type the importer doesn't read, a
    # ZIP+4, and the consolidated elections as a primary and an election.
    {
        "JID": "016",
        "LastName": "EXAMPLE",
        "FirstName": "CASEY",
        "Sex": "M",
        "VoteHouseNumber": "123",
        "VotePreDirection": "N",
        "VoteStreetName": "OAK PARK",
        "VoteCity": "OAK PARK",
        "VoteZip": "60302-1234",
        "districts": ["PR - 12", "XX - 9", "CB - 15", ""],
        "votes": {3: "REPUBLICAN", 6: "", 7: "", 10: "", 11: "DEMOCRATIC"},
    },
    # Inactive; an accented name; an age past any real one; an email that isn't one.
    {
        "LastName": "MÉNDEZ",
        "FirstName": "DREW",
        "MiddleName": "Q",
        "NameSuffix": "JR",
        "Age": "125",
        "Status": "I",
        "Sex": "X",
        "EmailAddress": "NONE",
        "VoteHouseNumber": "4655",
        "VoteStreetName": "BERTEAU",
        "VoteZip": "60641",
        "Address2": "UNIT 403",
        "districts": ["PR - 23", "PN - PRECINCT 23 WARD 47", "WD - 47", "CB - 12"],
        "votes": {},
    },
    # A withheld address.
    {
        "LastName": "WITHHELD",
        "FirstName": "ELLIS",
        **{
            field: "Redacted"
            for field in (
                "VoteHouseNumber",
                "VotePreDirection",
                "VoteStreetName",
                "VoteStreetType",
                "VotePostDirection",
                "VoteCity",
                "VoteState",
                "VoteZip",
                "Address2",
            )
        },
        "districts": ["PR - 3", "PN - PRECINCT 3  WARD 32", "WD - 32", "CB - 12"],
        "votes": {4: ""},
    },
    # No city.
    {
        "LastName": "NOCITY",
        "FirstName": "FINN",
        "VoteCity": "",
        "districts": ["PR - 13", "PN - PRECINCT 13 WARD 11", "WD - 11", "CB - 11"],
        "votes": {4: ""},
    },
    # No ZIP.
    {
        "LastName": "NOZIP",
        "FirstName": "GRAY",
        "VoteZip": "",
        "districts": ["PR - 13", "PN - PRECINCT 13 WARD 11", "WD - 11", "CB - 11"],
        "votes": {4: ""},
    },
    # A second voter in the baseline's ward, board district, and ZIP; no sex on
    # record; a party the importer doesn't list.
    {
        "LastName": "DEMO",
        "FirstName": "HALE",
        "Sex": "",
        "VoteHouseNumber": "1230",
        "districts": ["PR - 2", "PN - PRECINCT 2  WARD 27", "WD - 27", "CB - 2"],
        "votes": {1: "LIBERTARIAN", 2: "", 13: "GREEN"},
    },
    # Outside Cook: a county clerk's jurisdiction, with its own county board.
    {
        "JID": "022",
        "LastName": "PLACEHOLDER",
        "FirstName": "IVY",
        "VoteHouseNumber": "400",
        "VotePreDirection": "S",
        "VoteStreetName": "EAGLE",
        "VoteStreetType": "ST",
        "VoteCity": "NAPERVILLE",
        "VoteZip": "60540",
        "districts": ["PR - 5", "CB - 4", "", ""],
        "votes": {4: "", 6: "", 7: ""},
    },
]


def voter_id(index: int) -> str:
    """1-based sample person → SUID as the file spells it."""
    return f"SAMPLE{index:02d}Y"


def _quoted(values: list[str]) -> str:
    return ",".join(f'"{v}"' for v in values) + ","


def _row(index: int, person: dict) -> list[str]:
    row = {**DEFAULTS, **{k: v for k, v in person.items() if k not in ("districts", "votes")}}
    row["SUID"] = voter_id(index)
    parts = [row[f] for f in ("VoteHouseNumber", "VotePreDirection", "VoteStreetName", "VoteStreetType")]
    row["VoteAddress"] = " ".join(p for p in [*parts, row["Address2"]] if p)
    for n, (date, code) in enumerate(ELECTIONS, start=1):
        voted = n in person["votes"]
        row[f"ElectionDate{n}"] = date if voted else ""
        row[f"ElectionType{n}"] = code if voted else ""
        row[f"Party{n}"] = person["votes"].get(n, "")
    return [row.get(f, "") for f in LAYOUT] + person["districts"]


def voter_file_text() -> str:
    lines = [_quoted(LAYOUT + DISTRICT_FIELDS)]
    lines += [_quoted(_row(i, person)) for i, person in enumerate(PEOPLE, start=1)]
    return "".join(f"{line}\r\n" for line in lines)


def main() -> None:
    text = voter_file_text()
    (HERE / "file.txt").write_bytes(text.encode("utf-8"))
    (HERE / "file.csv").write_bytes(text.encode("cp1252"))
    with zipfile.ZipFile(HERE / "file.zip", "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("City_of_Example_Pref_11-16-2026.txt", text.encode("utf-8"))
    print(f"wrote file.txt, file.csv, and file.zip in {HERE} ({len(PEOPLE)} rows)")


if __name__ == "__main__":
    main()
