"""The Illinois voter-file field manifest: filterable fields an Illinois import
produces, in the sections the segment and zone editors render."""

from __future__ import annotations

from src.importers.base import EnumValue, FieldDef, Manifest
from src.importers.il_voter_file.transform import IL_CITY_COMMISSIONS, IL_COUNTIES


def _enum(value: str, label: str) -> EnumValue:
    return EnumValue(value=value, label=label)


IL_MANIFEST = Manifest(
    fields=[
        [
            FieldDef(column="first_name", label="First Name", filter_kind="text"),
            FieldDef(column="last_name", label="Last Name", filter_kind="text"),
            FieldDef(key="address", label="Address", filter_kind="address"),
            FieldDef(
                column="zip5",
                label="Zip Code",
                filter_kind="text-multi",
                key_group="il_zips",
                key_group_label="ZIP codes",
            ),
            FieldDef(
                column="county_code",
                label="County",
                filter_kind="enum",
                values=[_enum(code, name) for code, (name, _) in sorted(IL_COUNTIES.items(), key=lambda c: c[1][0])],
            ),
            FieldDef(
                column="gender",
                label="Gender",
                filter_kind="enum",
                values=[_enum("M", "Male"), _enum("F", "Female"), _enum("X", "X")],
            ),
            FieldDef(column="year_of_birth", label="Age", filter_kind="age-range"),
        ],
        [
            FieldDef(column="phone", label="Phone", filter_kind="phone"),
            FieldDef(column="email", label="Email", filter_kind="email"),
        ],
        # Six cities run their own elections; everyone else's board is their
        # county's. Precincts and wards carry their jurisdiction (`105-32-3`,
        # `105-32`), county board districts their county (`016-2`).
        [
            FieldDef(
                column="precinct",
                label="Precinct",
                filter_kind="text-multi",
                key_group="il_precincts",
                key_group_label="Precincts",
            ),
            FieldDef(
                column="ward",
                label="Ward",
                filter_kind="text-multi",
                key_group="il_wards",
                key_group_label="Wards",
            ),
            FieldDef(column="county_commission_district", label="County Board District", filter_kind="text-multi"),
            FieldDef(
                column="city_election_board",
                label="City Election Board",
                filter_kind="enum",
                values=[
                    _enum(code, city) for code, (city, _) in sorted(IL_CITY_COMMISSIONS.items(), key=lambda c: c[1][0])
                ],
            ),
        ],
        [
            FieldDef(column="registration_date", label="Registration Date", filter_kind="date-range"),
            FieldDef(
                column="registration_status",
                label="Registration Status",
                filter_kind="enum",
                values=[_enum("active", "Active"), _enum("inactive", "Inactive"), _enum("unknown", "Unknown")],
            ),
            FieldDef(column="last_voted_date", label="Last Voted", filter_kind="date-range"),
            FieldDef(
                column="last_party_voted",
                label="Last Party Voted",
                filter_kind="enum",
                values=[
                    _enum("democratic", "Democratic"),
                    _enum("republican", "Republican"),
                    _enum("libertarian", "Libertarian"),
                    _enum("non_partisan", "Non-Partisan"),
                    _enum("other", "Other"),
                    _enum("none", "None"),
                ],
            ),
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
