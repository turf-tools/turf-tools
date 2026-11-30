"""The contract every registered importer meets, run against its committed samples.

Each importer package ships fake-data files at `sample_data/<source key>.<ext>`;
the files sharing an extension are one sample, a complete set of sources in one
accepted format, and every format holds the same people. These tests load each
sample through the importer and check what the shared pipeline and the app rely
on, and that every format yields identical people — so a new importer, or a new
format, is covered by adding its sample. Format-specific behaviour lives in each
importer's own test module.
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from src.importers.base import ImportFilter, importer_spec
from src.importers.history import ELECTION_TYPES
from src.importers.registry import IMPORTERS
from src.models import Person
from src.tables import table_fqn

SCHEMA = "contract_v1"


def _samples(importer_cls) -> list[dict[str, Path]]:
    """The importer's samples, each a source key → file mapping, by extension."""
    keys = {s.key for s in importer_cls.SOURCES}
    by_ext: dict[str, dict[str, Path]] = {}
    for path in sorted((Path(inspect.getfile(importer_cls)).parent / "sample_data").iterdir()):
        if path.stem in keys:
            by_ext.setdefault(path.suffix, {})[path.stem] = path
    return [by_ext[ext] for ext in sorted(by_ext)]


def _sample_id(sample: dict[str, Path]) -> str:
    return next(iter(sample.values())).suffix.lstrip(".")


importers = pytest.mark.parametrize("importer_cls", list(IMPORTERS.values()), ids=list(IMPORTERS))
samples = pytest.mark.parametrize(
    ("importer_cls", "sample"),
    [pytest.param(cls, s, id=f"{cls.name}-{_sample_id(s)}") for cls in IMPORTERS.values() for s in _samples(cls)],
)


class _Progress:
    def __init__(self) -> None:
        self.steps = 0

    def advance(self, n: int = 1) -> None:
        self.steps += n


def _filter_columns(importer_cls) -> set[str]:
    return {f.column for f in importer_cls.FILTERS}


def _filter_expression(importer_cls, column: str) -> str:
    """How a filter column reads off the raw table, aliased `raw`."""
    spec = next(f for f in importer_cls.FILTERS if f.column == column)
    return spec.expression or f"raw.{column}"


def _load(importer_cls, sample: dict[str, Path], conn, filter: ImportFilter | None = None) -> _Progress:
    progress = _Progress()
    importer_cls().load({key: str(path) for key, path in sample.items()}, SCHEMA, conn, progress, filter)
    return progress


def _people(conn) -> list[tuple]:
    return conn.sql(f"SELECT * FROM {table_fqn(SCHEMA, 'persons_validated')} ORDER BY external_id").fetchall()


def _columns(conn, table: str) -> set[str]:
    return set(conn.table(table_fqn(SCHEMA, table)).columns)


@samples
def test_progress_steps_match_the_declared_count(importer_cls, sample, conn) -> None:
    assert _load(importer_cls, sample, conn).steps == importer_cls.PROGRESS_STEPS


@samples
def test_output_carries_the_person_core_with_unique_ids(importer_cls, sample, conn) -> None:
    _load(importer_cls, sample, conn)
    assert set(Person.model_fields) <= _columns(conn, "persons_validated")
    total, distinct, nulls = conn.sql(
        f"SELECT count(*), count(DISTINCT external_id), count(*) - count(external_id) "
        f"FROM {table_fqn(SCHEMA, 'persons_validated')}"
    ).fetchone()
    assert total > 0
    assert distinct == total
    assert nulls == 0


@samples
def test_every_manifest_column_is_in_the_output(importer_cls, sample, conn) -> None:
    _load(importer_cls, sample, conn)
    columns = _columns(conn, "persons_validated")
    manifest_columns = {f.column for section in importer_cls().manifest().fields for f in section if f.column}
    assert manifest_columns <= columns


@samples
def test_voting_history_uses_the_shared_election_types(importer_cls, sample, conn) -> None:
    _load(importer_cls, sample, conn)
    if "voting_history" not in _columns(conn, "persons_validated"):
        return
    people = table_fqn(SCHEMA, "persons_validated")
    types = conn.sql(f"SELECT DISTINCT e.type FROM (SELECT unnest(voting_history) AS e FROM {people})").fetchall()
    assert {t for (t,) in types} <= set(ELECTION_TYPES)


@samples
def test_filter_columns_read_off_the_raw_table(importer_cls, sample, conn) -> None:
    _load(importer_cls, sample, conn)
    raw = table_fqn(SCHEMA, "persons_raw")
    for column in sorted(_filter_columns(importer_cls)):
        conn.sql(f"SELECT {_filter_expression(importer_cls, column)} FROM {raw} AS raw LIMIT 0").fetchall()


@samples
def test_filter_keeps_exactly_the_matching_rows(importer_cls, sample, conn) -> None:
    _load(importer_cls, sample, conn)
    raw = table_fqn(SCHEMA, "persons_raw")
    total = conn.sql(f"SELECT count(*) FROM {raw}").fetchone()[0]
    # The commonest value per column, read before any filtered load: a kept raw
    # table stores only the rows its filter selects.
    commonest = {
        column: conn.sql(
            f"SELECT {_filter_expression(importer_cls, column)} AS value, count(*) FROM {raw} AS raw "
            "WHERE value IS NOT NULL GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 1"
        ).fetchone()
        for column in sorted(_filter_columns(importer_cls))
    }
    for column, (value, expected) in commonest.items():
        # The sample has to vary on every filter column, or this proves nothing.
        assert expected < total, f"sample has a single value for filter column {column!r}"

        _load(importer_cls, sample, conn, ImportFilter(column=column, values=[value]))
        kept = conn.sql(f"SELECT count(*) FROM {table_fqn(SCHEMA, 'persons_validated')}").fetchone()[0]
        assert kept == expected, column


@importers
def test_spec_keys_are_unique_and_a_source_is_required(importer_cls) -> None:
    spec = importer_spec(importer_cls)
    keys = [s.key for s in spec.sources]
    assert len(keys) == len(set(keys))
    assert any(s.required for s in spec.sources)
    columns = [f.column for f in spec.filters]
    assert len(columns) == len(set(columns))


@importers
def test_sources_declare_the_formats_their_samples_import_from(importer_cls) -> None:
    formats = {s.key: s.formats for s in importer_cls.SOURCES}
    for source_formats in formats.values():
        assert source_formats, f"{importer_cls.name} has a source with no formats"
        assert all(f.startswith(".") and f == f.lower() for f in source_formats)
    for sample in _samples(importer_cls):
        for key, path in sample.items():
            assert path.suffix in formats[key], f"{importer_cls.name} {path.name} isn't a declared {key} format"


@importers
def test_every_filter_names_a_manifest_field(importer_cls) -> None:
    fields = {fd.identifier for section in importer_cls().manifest().fields for fd in section}
    assert {f.field for f in importer_cls.FILTERS} <= fields


@importers
def test_importer_ships_a_complete_sample(importer_cls) -> None:
    keys = {s.key for s in importer_cls.SOURCES}
    assert _samples(importer_cls), f"{importer_cls.name} has no sample_data/<source key>.<ext> files"
    for sample in _samples(importer_cls):
        assert set(sample) == keys, f"{importer_cls.name} sample {_sample_id(sample)} lacks {keys - set(sample)}"


@samples
def test_load_is_deterministic(importer_cls, sample, conn) -> None:
    _load(importer_cls, sample, conn)
    first = _people(conn)
    _load(importer_cls, sample, conn)
    assert _people(conn) == first


@importers
def test_every_format_yields_the_same_people(importer_cls, conn) -> None:
    reference, *others = _samples(importer_cls)
    _load(importer_cls, reference, conn)
    expected = _people(conn)
    for sample in others:
        _load(importer_cls, sample, conn)
        assert _people(conn) == expected, f"{_sample_id(sample)} differs from {_sample_id(reference)}"
