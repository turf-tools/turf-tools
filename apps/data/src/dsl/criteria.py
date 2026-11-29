"""Pydantic models for the criteria DSL + the compiler's field catalog.

The filter *shapes* (`EnumFilter`, `TextFilter`, …) mirror the wire contract in
`apps/web/src/lib/filters.ts` — the fixed vocabulary of filter kinds both sides
speak. Adding a *kind* touches both languages; that duplication is types-only
(compiler logic lives here, see `compile.py`).

The *field list*, by contrast, is no longer hardcoded: `build_field_catalog`
derives the compiler's `FieldCatalog` from a dataset version's `Manifest` (the
authority). The `*FieldDef` classes below are the compiler's internal typed form.
"""

from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from src.importers.base import Manifest

# ---------------------------------------------------------------------------
# Filter instances — what flows in the request body.
# ---------------------------------------------------------------------------


class AllFilter(BaseModel):
    """Matches every person. Useful as the target of a "remove" step to
    reset the running set to empty, enabling a build-from-nothing flow.
    Compiles to ``1=1``."""

    kind: Literal["all"]


class EnumFilter(BaseModel):
    kind: Literal["enum"]
    key: str
    values: list[str]


class AgeRangeFilter(BaseModel):
    kind: Literal["age-range"]
    key: str
    min: int | None = None
    max: int | None = None


class TextFilter(BaseModel):
    kind: Literal["text"]
    key: str
    value: str


class PhoneFilter(BaseModel):
    """Phone numbers starting with `value`'s digits (punctuation ignored).
    `exists` True keeps only people with a phone, False only people without
    (and ignores `value`), None either."""

    kind: Literal["phone"]
    key: str
    value: str = ""
    exists: bool | None = None


class EmailFilter(BaseModel):
    """Email addresses containing `value` (case-insensitive). `exists` True
    keeps only people with an email, False only people without (and ignores
    `value`), None either."""

    kind: Literal["email"]
    key: str
    value: str = ""
    exists: bool | None = None


class TextMultiFilter(BaseModel):
    """OR-matches the column against any value in `values`. Compiles to
    SQL `IN (...)`. Single-value usage remains expressible as a
    one-element list."""

    kind: Literal["text-multi"]
    key: str
    values: list[str]


class DateRangeFilter(BaseModel):
    """ISO-8601 (YYYY-MM-DD) range. Either bound is optional."""

    kind: Literal["date-range"]
    key: str
    min: str | None = None
    max: str | None = None


class VotingHistoryCountFilter(BaseModel):
    """Count of recent elections matching a type within a year window.

    ``primary`` covers both `primary` and `presidential_primary` canonical
    types — the common meaning of "primary" when targeting voters.
    """

    model_config = ConfigDict(populate_by_name=True)

    kind: Literal["voting-history-count"]
    key: str
    type: Literal["primary", "general"]  # noqa: A003
    window_years: int = Field(validation_alias="windowYears")
    comparator: Literal["at_least", "exactly"]
    count: int


class VotingHistoryDetailFilter(BaseModel):
    """Membership in specific named elections, each identified by its stable key
    (see `dsl/elections.py`), e.g. `2024-06-primary`. `mode` picks the set
    semantics: ``any`` matches a person who voted in at least one selected
    election (OR); ``all`` requires every selected election (AND)."""

    kind: Literal["voting-history-detail"]
    key: str
    mode: Literal["any", "all"]
    elections: list[str]


class PartyBallotDetailFilter(BaseModel):
    """Party ballot in specific named primaries. `party` is the canonical ballot
    party; `elections` are stable keys (see `dsl/elections.py`); `mode` is any
    (OR) or all (AND) over those elections."""

    kind: Literal["party-ballot-detail"]
    key: str
    party: Literal["democratic", "republican", "non_partisan"]
    mode: Literal["any", "all"]
    elections: list[str]


class AddressFilter(BaseModel):
    """Single UI element, multiple columns. Compiles to AND-joined clauses
    for whichever sub-fields are non-empty."""

    kind: Literal["address"]
    key: Literal["address"]
    line1: str
    city: str
    state: str
    zip: str  # noqa: A003


class NumberRangeFilter(BaseModel):
    """Numeric range over a number-type custom field (values cast at query
    time). Either bound is optional; both unset → inactive."""

    kind: Literal["number-range"]
    key: str
    min: float | None = None  # noqa: A003
    max: float | None = None  # noqa: A003


class CanvassOutcomeFilter(BaseModel):
    """Prior canvass dispositions read back from canvass_events. Matches a
    person if any of their per-turf current results has an outcome in
    `outcomes`. Resolved to a `PersonIdSetFilter` by `resolve_canvass_refs`
    before SQL compilation — the compiler never sees this kind."""

    kind: Literal["canvass-outcome"]
    outcomes: list[str]


class CanvassResponseFilter(BaseModel):
    """A prior canvass answer to a specific question. Matches a person if any
    of their per-turf current results answered `question_id` with one of
    `option_ids`. Resolved to a `PersonIdSetFilter` before SQL compilation —
    the compiler never sees this kind."""

    model_config = ConfigDict(populate_by_name=True)

    kind: Literal["canvass-response"]
    question_id: str = Field(validation_alias="questionId")
    option_ids: list[str] = Field(validation_alias="optionIds")


class PersonIdSetFilter(BaseModel):
    """A literal set of person `external_id`s. Produced by resolving an
    operational-data filter (e.g. CanvassOutcomeFilter) down to the persons
    that match; compiles to ``external_id IN (...)``. Never persisted —
    only exists post-resolution, like NestedFilter."""

    kind: Literal["person-id-set"]
    ids: list[str]


class NestedFilter(BaseModel):
    """Wraps a complete sub-criteria as a single filter. Produced by
    `expand_segment_refs` when resolving segment references; the SQL
    compiler never sees a `SegmentFilter` — only `NestedFilter`. Compiles
    to a parenthesised boolean expression that the outer step's verb
    composes in the usual way."""

    kind: Literal["nested"]
    criteria: "Criteria"


class SegmentFilter(BaseModel):
    """Reference to another segment by id. Resolved to a `NestedFilter`
    by `expand_segment_refs` before SQL compilation."""

    model_config = ConfigDict(populate_by_name=True)

    kind: Literal["segment"]
    segment_id: str | None = Field(default=None, validation_alias="segmentId")


class HouseholdFilter(BaseModel):
    """Household Members: under ``add``, everyone sharing a door with the
    running set, or a building when ``building`` is set."""

    kind: Literal["household"]
    building: bool = False


Filter = Annotated[
    AllFilter
    | EnumFilter
    | AgeRangeFilter
    | TextFilter
    | TextMultiFilter
    | PhoneFilter
    | EmailFilter
    | DateRangeFilter
    | VotingHistoryCountFilter
    | VotingHistoryDetailFilter
    | PartyBallotDetailFilter
    | AddressFilter
    | NumberRangeFilter
    | CanvassOutcomeFilter
    | CanvassResponseFilter
    | PersonIdSetFilter
    | NestedFilter
    | SegmentFilter
    | HouseholdFilter,
    Field(discriminator="kind"),
]


class KeyFilter(BaseModel):
    """Spatial scope — clip results to persons whose boundary key falls in
    the supplied set. Used by the campaign editor to constrain segment
    queries to a zone group's zones (segment ∩ zone group).
    """

    model_config = ConfigDict(populate_by_name=True)

    key_group: str = Field(validation_alias="keyGroup")
    keys: list[str]


# ---------------------------------------------------------------------------
# Criteria — ordered sequence of steps with verbs.
# ---------------------------------------------------------------------------

Verb = Literal["add", "narrow", "remove"]


class Step(BaseModel):
    verb: Verb
    filter: Filter  # noqa: A003


class Criteria(BaseModel):
    steps: list[Step] = []


# NestedFilter forward-references Criteria; resolve once both exist.
NestedFilter.model_rebuild()


# ---------------------------------------------------------------------------
# Field catalog — schema metadata used by the SQL compiler.
# ---------------------------------------------------------------------------


class EnumFieldDef(BaseModel):
    kind: Literal["enum"]
    key: str


class AgeRangeFieldDef(BaseModel):
    kind: Literal["age-range"]
    key: str
    # `date_of_birth` (YYYY-MM-DD) or `year_of_birth` (an integer year).
    column: str


class TextFieldDef(BaseModel):
    kind: Literal["text"]
    key: str


class TextMultiFieldDef(BaseModel):
    kind: Literal["text-multi"]
    key: str


class PhoneFieldDef(BaseModel):
    kind: Literal["phone"]
    key: str


class EmailFieldDef(BaseModel):
    kind: Literal["email"]
    key: str


class DateRangeFieldDef(BaseModel):
    kind: Literal["date-range"]
    key: str


class VotingHistoryCountFieldDef(BaseModel):
    kind: Literal["voting-history-count"]
    key: str  # catalog identifier, e.g. "voting_history_count"
    column: str  # the STRUCT[] column the masks were materialized from, e.g. "voting_history"
    # The version's election registry (key→bit). Both clauses compile to bitwise
    # tests on the `<column>_mask_<w>` columns; None means the version has no
    # registry (compile raises).
    bits: dict[str, int] | None = None


class VotingHistoryDetailFieldDef(BaseModel):
    kind: Literal["voting-history-detail"]
    key: str  # catalog identifier, e.g. "voting_history_detail"
    column: str  # the STRUCT[] column the masks were materialized from (shared with count)
    bits: dict[str, int] | None = None


class PartyBallotDetailFieldDef(BaseModel):
    kind: Literal["party-ballot-detail"]
    key: str  # catalog identifier, e.g. "party_ballot_detail"
    column: str  # the `party_ballot_history` STRUCT[] column


class AddressFieldDef(BaseModel):
    kind: Literal["address"]
    key: Literal["address"]


FieldDef = (
    EnumFieldDef
    | AgeRangeFieldDef
    | TextFieldDef
    | TextMultiFieldDef
    | PhoneFieldDef
    | EmailFieldDef
    | DateRangeFieldDef
    | VotingHistoryCountFieldDef
    | VotingHistoryDetailFieldDef
    | PartyBallotDetailFieldDef
    | AddressFieldDef
)


# ---------------------------------------------------------------------------
# Field catalog — the compiler's per-version view of a dataset's fields, built
# from the `Manifest` (the authority). The `*FieldDef` classes above stay the
# compiler's internal typed form; `build_field_catalog` derives them from the
# manifest — the single field catalog `apps/web/src/lib/filters.ts` also reads.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FieldCatalog:
    """A resolved version's compilable fields.

    `fields` maps a filter `key` → the compiler's typed `FieldDef`. `key_groups`
    maps a boundary keyGroup → the field key carrying that key on
    persons_geocoded (drives `keyFilter` clauses + per-key aggregation GROUP BYs).
    `custom_table` is the FQN of the dataset's wide custom-fields companion
    (`main.<slug>_custom_wide`, typed column per field, keyed by `person_h`),
    or None before any append — custom-field filters then compile to
    match-nothing. Custom fields enter `fields` alongside manifest fields as
    `CustomFieldDef`s keyed by field id, so the same filter kinds work against
    both; the compiler branches only on where the field lives (persons column
    vs. companion semi-join).
    """

    fields: dict[str, "FieldDef | CustomFieldDef"]
    key_groups: dict[str, str]
    custom_table: str | None = None


class CustomFieldDef(BaseModel):
    """A custom (appended) field in the compiler catalog. `kind` is the
    field's type; `key` is the registry id (`custom_fields.custom_field_id`)."""

    kind: Literal["number", "date", "text", "text_multi", "enum", "enum_multi"]
    key: str


def wide_column(field_id: str) -> str:
    """The custom-wide table's column for a registry field id — shared by the
    rebuild (which names the columns) and the compiler (which references
    them), so the two can't drift. UUIDs aren't valid bare identifiers."""
    return f"f_{field_id.replace('-', '')}"


def person_h_sql() -> str:
    """The `person_h` key expression over `external_id` — the single place it
    lives, so persons_geocoded (assembly) and the custom-wide rebuild can't
    drift. MD5 because the mapping must be stable across engine versions. Low
    64 bits; every writer pairs it with a distinct-count collision guard."""
    return "md5_number_lower(external_id)"


def build_field_catalog(
    manifest: Manifest,
    custom_table: str | None = None,
    custom_fields: dict[str, str] | None = None,
    election_bits: dict[str, int] | None = None,
) -> FieldCatalog:
    """Derive the compiler catalog from a dataset version's `Manifest`.

    Manifest `filter_kind` values mirror the compiler's `FieldDef` kinds 1:1, so
    this is near-identity. `election_bits` is the resolved version's registry
    (see `elections.election_bits`) and lands on the voting-history field defs.
    """
    fields: dict[str, FieldDef] = {}
    key_groups: dict[str, str] = {}
    # Sections are a display concern; the compiler flattens them away. `key` is
    # the field's catalog identifier (defaults to its column); scalar clauses use
    # it directly as the SQL column, so for them identifier == column. The
    # voting-history kinds carry `column` separately (identifier != column).
    for fd in (fd for section in manifest.fields for fd in section):
        key = fd.identifier
        if fd.filter_kind == "text":
            fields[key] = TextFieldDef(kind="text", key=key)
        elif fd.filter_kind == "enum":
            fields[key] = EnumFieldDef(kind="enum", key=key)
        elif fd.filter_kind == "text-multi":
            fields[key] = TextMultiFieldDef(kind="text-multi", key=key)
        elif fd.filter_kind == "phone":
            fields[key] = PhoneFieldDef(kind="phone", key=key)
        elif fd.filter_kind == "email":
            fields[key] = EmailFieldDef(kind="email", key=key)
        elif fd.filter_kind == "age-range":
            fields[key] = AgeRangeFieldDef(kind="age-range", key=key, column=fd.column or key)
        elif fd.filter_kind == "date-range":
            fields[key] = DateRangeFieldDef(kind="date-range", key=key)
        elif fd.filter_kind == "voting-history-count":
            fields[key] = VotingHistoryCountFieldDef(
                kind="voting-history-count", key=key, column=fd.column or key, bits=election_bits
            )
        elif fd.filter_kind == "voting-history-detail":
            fields[key] = VotingHistoryDetailFieldDef(
                kind="voting-history-detail", key=key, column=fd.column or key, bits=election_bits
            )
        elif fd.filter_kind == "party-ballot-detail":
            fields[key] = PartyBallotDetailFieldDef(kind="party-ballot-detail", key=key, column=fd.column or key)
        elif fd.filter_kind == "address":
            fields[key] = AddressFieldDef(kind="address", key="address")
        if fd.key_group:
            key_groups[fd.key_group] = key
    merged: dict[str, FieldDef | CustomFieldDef] = dict(fields)
    for field_id, field_type in (custom_fields or {}).items():
        merged[field_id] = CustomFieldDef(kind=field_type, key=field_id)  # type: ignore[arg-type]
    return FieldCatalog(fields=merged, key_groups=key_groups, custom_table=custom_table)
