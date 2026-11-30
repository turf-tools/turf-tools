# /// script
# requires-python = ">=3.13"
# ///
"""Write `file.csv` — a small Person-column example for the generic importer.

uv run python -m src.importers.generic_csv.sample_data.make_sample
"""

from __future__ import annotations

import csv
from pathlib import Path

from src.models import Person

HERE = Path(__file__).resolve().parent

# Invented people spanning enough cities/ZIPs/states for the contract filter test.
PEOPLE: list[dict[str, str]] = [
    {
        "external_id": "G001",
        "external_id_type": "custom",
        "first_name": "Avery",
        "last_name": "Nguyen",
        "middle_name": "J",
        "name_suffix": "",
        "address_line_1": "100 MAIN ST",
        "address_line_2": "APT 2",
        "half_code": "",
        "city": "ATLANTA",
        "state": "GA",
        "zip5": "30303",
        "zip4": "1234",
        "county_fips": "13121",
    },
    {
        "external_id": "G002",
        "external_id_type": "custom",
        "first_name": "Blake",
        "last_name": "Ortiz",
        "middle_name": "",
        "name_suffix": "JR",
        "address_line_1": "200 PEACHTREE ST",
        "address_line_2": "",
        "half_code": "",
        "city": "ATLANTA",
        "state": "GA",
        "zip5": "30308",
        "zip4": "",
        "county_fips": "13121",
    },
    {
        "external_id": "G003",
        "external_id_type": "custom",
        "first_name": "Casey",
        "last_name": "Patel",
        "middle_name": "",
        "name_suffix": "",
        "address_line_1": "15 OCEAN AVE",
        "address_line_2": "",
        "half_code": "1/2",
        "city": "MIAMI",
        "state": "FL",
        "zip5": "33139",
        "zip4": "0001",
        "county_fips": "12086",
    },
    {
        "external_id": "G004",
        "external_id_type": "custom",
        "first_name": "Drew",
        "last_name": "Quinn",
        "middle_name": "A",
        "name_suffix": "",
        "address_line_1": "88 BROADWAY",
        "address_line_2": "FL 4",
        "half_code": "",
        "city": "NEW YORK",
        "state": "NY",
        "zip5": "10004",
        "zip4": "",
        "county_fips": "36061",
    },
    {
        "external_id": "G005",
        "external_id_type": "custom",
        "first_name": "Ellis",
        "last_name": "Rivera",
        "middle_name": "",
        "name_suffix": "",
        "address_line_1": "9 MARKET ST",
        "address_line_2": "",
        "half_code": "",
        "city": "MIAMI",
        "state": "FL",
        "zip5": "33130",
        "zip4": "2222",
        "county_fips": "12086",
    },
]


def main() -> None:
    fields = list(Person.model_fields)
    path = HERE / "file.csv"
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for person in PEOPLE:
            writer.writerow({k: person.get(k, "") for k in fields})
    print(f"Wrote {len(PEOPLE)} people to {path}")


if __name__ == "__main__":
    main()
