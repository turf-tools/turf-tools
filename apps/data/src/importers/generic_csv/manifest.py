"""Filterable fields for a generic Person-column CSV import."""

from __future__ import annotations

from src.importers.base import FieldDef, Manifest

GENERIC_MANIFEST = Manifest(
    fields=[
        [
            FieldDef(column="first_name", label="First Name", filter_kind="text"),
            FieldDef(column="last_name", label="Last Name", filter_kind="text"),
            FieldDef(key="address", label="Address", filter_kind="address"),
            FieldDef(
                column="zip5",
                label="Zip Code",
                filter_kind="text-multi",
                key_group="zips",
                key_group_label="ZIP codes",
            ),
            FieldDef(column="city", label="City", filter_kind="text-multi"),
            FieldDef(column="state", label="State", filter_kind="text-multi"),
        ],
    ],
)
