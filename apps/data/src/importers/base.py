"""The importer contract + the field manifest model.

The `Manifest` is the per-dataset-version field catalog, the one structure both
sides consume: the web fetches it to render the segment/zone editors
(`apps/web/src/lib/manifest.ts`), and the data server derives its SQL compiler's
catalog from it (`dsl/criteria.py`).

Scope principle: **fields become data, kinds stay code.** The *set* of filter
kinds (below) and their per-kind logic (how each renders an input / compiles to
SQL) stay hardcoded — parallel code in TS + Python, since they're the wire
contract + behaviour. Only the *field list* becomes per-version data. Adding a
field is free manifest data; adding a kind is the expensive cross-language change.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Literal, Protocol
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel

if TYPE_CHECKING:
    from collections.abc import Mapping

    import duckdb
    from src.models import TableRef

# The fixed filter-kind vocabulary. This is the "stays code" set — adding an
# entry here touches the editor + both compilers. Kinds mirror the filter
# *instance* kinds 1:1 (see dsl/criteria.py), so mapping manifest → filter is
# near-identity. Excludes the system filters (`all`, `canvass-outcome`,
# `canvass-response`, `segment`): those read canvass_events / other segments,
# not the person row, so they're always present and live outside the manifest.
FilterKind = Literal[
    "text",  # substring match — names
    "enum",  # multi-select over a scalar column; curated or data-derived values
    "text-multi",  # type-a-list of codes; scalar IN over open-valued codes
    "age-range",  # numeric age range derived from `date_of_birth` or `year_of_birth`
    "date-range",  # date range
    "voting-history-count",  # count of matching elections in a recency window
    "voting-history-detail",  # membership in specific named elections (multi-select)
    "address",  # the geocodable composite (canonical; also filters)
    "phone",  # 10-digit phone number; digits-prefix match and/or exists
    "email",  # lowercased email address; substring match and/or exists
]


class _CamelModel(BaseModel):
    """Manifest models serialize camelCase to match the rest of the jsonb wire
    (turf_data, segments.criteria) and give the web idiomatic field names.
    Python attribute access stays snake_case; only the JSON keys are camel."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class EnumValue(_CamelModel):
    """One choice for an `enum` / `text-multi` field. `label` is the display
    text; absent → show the raw `value`. Curated by a known-format importer, or
    auto-derived from the data (+ optional relabel) for generic imports."""

    value: str
    label: str | None = None


class FieldDef(_CamelModel):
    """One filterable field — the union of what the web editor and the SQL
    compiler each need, as data."""

    # The physical `persons_geocoded` column this filter reads (shredded for
    # Parquet pruning + Bloom filters). How it's read is the compiler clause's
    # business — a scalar `age-range` computes age from its `date_of_birth` or
    # `year_of_birth` column; a `voting-history-*` kind array-scans its
    # `voting_history` STRUCT[].
    # None for a column-less composite (`address` reads several columns directly).
    column: str | None = None
    # Unique field identifier — the filter `key` the editor and compiler match on.
    # Defaults to `column`; set explicitly only to disambiguate two filters over
    # one column (the `voting_history` count/detail pair) or to name a column-less
    # composite (`address`). Use `identifier` for the resolved value.
    key: str | None = None
    label: str  # editor display label
    filter_kind: FilterKind
    # `enum` / `text-multi` value catalog. None → no fixed catalog (freetext
    # code entry, or values not yet derived).
    values: list[EnumValue] | None = None
    # Marks this field as a zone boundary key for the named key group. The zone
    # editor offers a key group only when a dataset has a field carrying it. `zip5` always carries one; others are
    # present only if the source provides the column. Exactly one field carries a
    # given key group, so `key_group_label` (the group's display name in the zone
    # editor, e.g. "Election districts") rides alongside it. Compiler ignores both.
    key_group: str | None = None
    key_group_label: str | None = None

    @model_validator(mode="after")
    def _require_identifier(self) -> FieldDef:
        if self.key is None and self.column is None:
            raise ValueError("FieldDef requires `column` or `key`")
        return self

    @property
    def identifier(self) -> str:
        ident = self.key or self.column
        assert ident is not None  # guaranteed by _require_identifier
        return ident


class Manifest(_CamelModel):
    """The per-version filterable-field catalog. Consumed by the web editor and
    the SQL compiler; resolved *per queried version* (a live segment reads the
    active version's manifest, a published turf its pinned version's).

    `fields` is a list of *sections* (each an inner list) — the grouping the
    editor renders with separators between groups; the structure is the grouping,
    so sections need no names. The SQL compiler flattens and ignores sections. The
    web wraps these with its dataset-independent system-filter sections (`all` on
    top; canvass + segment at the bottom).

    Only filterable fields live here. The required canonical fields the app
    can't run without — `external_id`, name, geocodable address, coords — are
    the importer's transform concern (baked for known formats, user-mapped for
    generic); a canonical one that also filters (name → text, address → the
    `address` kind) appears here too, but `external_id`/coords don't.
    """

    fields: list[list[FieldDef]]

    def column_of_kind(self, kind: FilterKind) -> str | None:
        """The column of this manifest's field of `kind`, if it has one."""
        return next((fd.column for section in self.fields for fd in section if fd.filter_kind == kind), None)


class ImportFilter(_CamelModel):
    """Row filter applied at import, fixed on the dataset like its importer.
    `column` is a decoded source column from the importer's `FILTERS`; rows
    whose value isn't in `values` are dropped before transform, so every version
    of the dataset is the same slice."""

    column: str
    values: list[str]


# What an Update does with a source: `replace` reads only what's supplied;
# `keep` reuses the version it builds on when left blank; `add` adds what's
# supplied to that version's.
OnUpdate = Literal["replace", "keep", "add"]


class SourceSpec(_CamelModel):
    """One file an importer reads. A dataset version's `sources` maps each
    `key` to a path or URL; the import form renders one input per spec."""

    key: str
    label: str
    description: str
    required: bool = True
    on_update: OnUpdate = "replace"
    # The raw table the source fills, which a `keep` or `add` source carries
    # from version to version.
    table: str | None = Field(default=None, exclude=True)

    @model_validator(mode="after")
    def _carried_sources_name_their_table(self) -> SourceSpec:
        if self.on_update != "replace" and self.table is None:
            raise ValueError(f"Source {self.key!r} must name its table to {self.on_update} on update")
        return self


class FilterSpec(_CamelModel):
    """A source column an `ImportFilter` may name, with its form label."""

    column: str
    label: str


class ImporterSpec(_CamelModel):
    """What the web needs to offer an importer: served by `GET /importers`, so
    the import form, its server-side checks, and the dataset page's labels all
    read the registry rather than a copy of it."""

    name: str
    label: str
    sources: list[SourceSpec]
    filters: list[FilterSpec]


class InvalidImportFilterError(ValueError):
    """The filter names a column the importer doesn't allow. Message is user-facing."""


class InvalidImportSourcesError(ValueError):
    """The sources miss a required file or name one the importer doesn't read.
    Message is user-facing."""


class Progress(Protocol):
    """What `load` reports against — a step counter shared with the DAG. `advance`
    is called once per load stage; the job sizes the total from `PROGRESS_STEPS`
    plus the DAG's node count."""

    def advance(self, n: int = 1) -> None: ...


def raw_column_name(field: str) -> str:
    """A source field's column name in `persons_raw`: the source's own name,
    lowercased, with each run of anything but letters and digits as `_` — so
    `RZIP5` → `rzip5`, `Residence Zipcode` → `residence_zipcode`. Every importer
    names its raw columns this way and renames only in its transform, onto the
    `Person` schema. Also normalizes a tabular source's header for matching."""
    return re.sub(r"[^a-z0-9]+", "_", field.strip().lstrip("\ufeff").lower()).strip("_")


def is_readable_source(source: str) -> bool:
    """Whether an import can read `source`: an http(s) link, or a path on the
    data server. Other URL schemes (`s3://`, …) are refused: the server holds no
    credentials for them, so a link carries its own access or it's public."""
    return urlsplit(source.strip()).scheme.lower() in ("", "http", "https")


def redact_source(source: str) -> str:
    """A source safe to put in an error message: scheme, host, and path only.

    Presigned URLs carry their signature in the query string and some URIs embed
    `user:secret@`, so the raw string is a credential. The host and path are what
    identify the file (and catch a typo), and neither is secret.
    """
    parts = urlsplit(source)
    if not parts.scheme:
        return source  # local path — nothing to strip
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    return urlunsplit((parts.scheme, host, parts.path, "", ""))


# Substrings of a driver error that mean "the storage refused us", not "the
# file isn't there". S3-compatible stores (Spaces, S3, R2) answer bad
# credentials with `HTTP 401/403` and DuckDB appends its own
# "Authentication Failure" hint; smart_open surfaces boto3's
# "InvalidAccessKeyId"/"SignatureDoesNotMatch" and FTP its "530 Login
# incorrect". Order matters only for the test's readability — matching is a
# plain substring scan.
_AUTH_FAILURE_MARKERS = (
    "http 401",
    "http 403",
    "authentication failure",
    "invalidaccesskeyid",
    "signagedoesnotmatch",
    "signaturedoesnotmatch",
    "login incorrect",
    "permission denied",
    "accessdenied",
)


def is_authentication_failure(exc: Exception) -> bool:
    """Whether a driver error means the storage rejected our credentials.

    A `403` from object storage looks nothing like a missing file, but the
    importers' shared wrap-up used to funnel every `duckdb.Error`/`OSError`
    into "Check that it exists and is reachable" — sending the admin hunting
    for a file that was fine while the real problem was the storage
    credentials (#126).
    """
    text = str(exc).lower()
    return any(marker in text for marker in _AUTH_FAILURE_MARKERS)


def unreadable_source_message(source: str, exc: Exception) -> str:
    """The admin-facing message for a source the driver refused to read.

    Authentication and permission failures get their own wording — what to
    check is the storage credentials, not the file. Everything else keeps the
    existing "exists and is reachable" guidance. The message must be built
    with `redact_source`; the driver's own text stays on the chain only.
    """
    if is_authentication_failure(exc):
        return (
            f"Could not read the import source {redact_source(source)!r}: "
            "the storage refused access (401/403 or bad credentials). "
            "Check the storage credentials and the account's permission on the file."
        )
    return f"Could not read the import source {redact_source(source)!r}. Check that it exists and is reachable."


class SourceUnreadableError(RuntimeError):
    """The import source couldn't be read.

    Raised by `load` instead of letting the driver's error through: this message
    lands verbatim in `dataset_versions.error` and is what the admin reads in the
    UI, so it says what to check. DuckDB's own text for a missing remote file
    ("HTTP 0 Internal Server Error") is both noise and misleading — raise `from`
    the original so the chain still reaches the job log. Build the message with
    `unreadable_source_message` (which redacts the source); never interpolate a
    raw source.
    """


class Importer(Protocol):
    """Turns a source into `(persons_validated, manifest)`.

    `load` owns the full source→canonical path: an optional decode stage (a raw
    fixed-width state file → tabular columns), the transform to the `Person`
    schema, value canonicalization, and validation — returning the
    `persons_validated` TableRef the shared pipeline picks up from. Each source
    may be a raw distribution (decoded) or an already-tabular parquet/CSV (decode
    skipped).

    Convention: each importer is a package whose `importer.py` defines the
    concrete class, with supporting stages in sibling modules; the package
    `__init__` re-exports the class.
    """

    name: str
    # Display name shown in the import form.
    LABEL: str
    # The files `load` reads, keyed in its `sources` mapping.
    SOURCES: tuple[SourceSpec, ...]
    # Decoded source columns an `ImportFilter` may name.
    FILTERS: tuple[FilterSpec, ...]
    # Number of times `load` calls `progress.advance()`, so the job can size the
    # progress total (these stages + the DAG's nodes) before running.
    PROGRESS_STEPS: int

    def manifest(self) -> Manifest: ...

    # `base_schema` is the version an Update builds on, which sources that keep
    # or add on update read from (None on a first import).
    def load(
        self,
        sources: Mapping[str, str],
        schema: str,
        conn: duckdb.DuckDBPyConnection,
        progress: Progress,
        filter: ImportFilter | None = None,
        base_schema: str | None = None,
    ) -> TableRef: ...


def importer_spec(importer: type[Importer]) -> ImporterSpec:
    return ImporterSpec(
        name=importer.name,
        label=importer.LABEL,
        sources=list(importer.SOURCES),
        filters=list(importer.FILTERS),
    )


def check_import_inputs(
    importer: type[Importer] | Importer,
    sources: Mapping[str, str],
    filter: ImportFilter | None,
    update: bool = False,
) -> None:
    """Reject sources and a filter the importer can't take, before anything is
    read. `update` is whether the import builds on an earlier version, which
    `keep` and `add` sources may leave blank. `load` calls this first; the web
    runs the same checks from the spec."""
    known = {s.key for s in importer.SOURCES}
    unknown = sorted(set(sources) - known)
    if unknown:
        raise InvalidImportSourcesError(f"This dataset type doesn't read {', '.join(map(repr, unknown))}.")
    supplied = {key for key, value in sources.items() if value.strip()}
    missing = [
        s.label
        for s in importer.SOURCES
        if s.required and s.key not in supplied and not (update and s.on_update != "replace")
    ]
    if missing:
        raise InvalidImportSourcesError(f"Missing {', '.join(missing)}.")
    if not supplied:
        raise InvalidImportSourcesError("Nothing to import: supply at least one file.")
    unreadable = [s.label for s in importer.SOURCES if not is_readable_source(sources.get(s.key, ""))]
    if unreadable:
        raise InvalidImportSourcesError(f"{', '.join(unreadable)} must be an http:// or https:// link.")
    if filter is not None and filter.column not in {f.column for f in importer.FILTERS}:
        raise InvalidImportFilterError(
            f"Import filter column {filter.column!r} is not available for this dataset type."
        )
