"""The Michigan voter-file field manifest: filterable fields a Michigan import
produces, in the sections the segment and zone editors render."""

from __future__ import annotations

from src.importers.base import EnumValue, FieldDef, Manifest
from src.importers.mi_voter_file.transform import MI_COUNTIES


def _enum(value: str, label: str) -> EnumValue:
    return EnumValue(value=value, label=label)


MI_MANIFEST = Manifest(
    fields=[
        [
            FieldDef(column="first_name", label="First Name", filter_kind="text"),
            FieldDef(column="last_name", label="Last Name", filter_kind="text"),
            FieldDef(key="address", label="Address", filter_kind="address"),
            FieldDef(
                column="zip5",
                label="Zip Code",
                filter_kind="text-multi",
                key_group="mi_zips",
                key_group_label="ZIP codes",
            ),
            FieldDef(
                column="county_code",
                label="County",
                filter_kind="enum",
                values=[_enum(code, name) for code, (name, _) in sorted(MI_COUNTIES.items(), key=lambda c: c[1][0])],
            ),
            FieldDef(
                column="gender",
                label="Gender",
                filter_kind="enum",
                values=[_enum("M", "Male"), _enum("F", "Female"), _enum("X", "X"), _enum("U", "Unknown")],
            ),
            FieldDef(column="year_of_birth", label="Age", filter_kind="age-range"),
        ],
        [
            FieldDef(
                column="precinct",
                label="Precinct",
                filter_kind="text-multi",
                key_group="mi_precincts",
                key_group_label="Precincts",
            ),
            FieldDef(column="house_district", label="House District", filter_kind="text-multi"),
            FieldDef(column="senate_district", label="Senate District", filter_kind="text-multi"),
            FieldDef(column="congressional_district", label="Congressional District", filter_kind="text-multi"),
            FieldDef(
                column="county_commission_district",
                label="County Commission District",
                filter_kind="text-multi",
            ),
            FieldDef(column="school_district", label="School District", filter_kind="text-multi"),
            FieldDef(column="jurisdiction", label="Jurisdiction", filter_kind="text-multi"),
            FieldDef(column="village", label="Village", filter_kind="text-multi"),
        ],
        [
            FieldDef(column="registration_date", label="Registration Date", filter_kind="date-range"),
            FieldDef(
                column="registration_status",
                label="Registration Status",
                filter_kind="enum",
                values=[
                    _enum("active", "Active"),
                    _enum("verify", "Verify"),
                    _enum("challenged", "Challenged"),
                    _enum("unknown", "Unknown"),
                ],
            ),
            FieldDef(
                column="permanent_absentee",
                label="Permanent Absentee",
                filter_kind="enum",
                values=[_enum("yes", "Yes"), _enum("no", "No")],
            ),
            FieldDef(
                column="uocava_status",
                label="Military or Overseas",
                filter_kind="enum",
                values=[_enum("military", "Military"), _enum("overseas", "Overseas"), _enum("none", "Neither")],
            ),
            FieldDef(column="last_voted_date", label="Last Voted", filter_kind="date-range"),
            FieldDef(
                column="voting_history",
                key="voting_history_count",
                label="Voting History Count",
                filter_kind="voting-history-count",
            ),
            FieldDef(
                column="voting_history",
                key="voting_history_detail",
                label="Voting History Detail",
                filter_kind="voting-history-detail",
            ),
        ],
    ]
)
