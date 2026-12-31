"""Generic CSV keeps unmatched columns and turns mapped ones into custom fields."""

from __future__ import annotations

from src.custom_fields import CustomColumnMapping, ingest_custom_columns
from src.duckdb import OPERATIONAL_PG_ALIAS
from src.importers.base import importer_spec, raw_column_name
from src.importers.generic_csv import GenericCsvImporter
from src.importers.generic_csv.decode import GENERIC_LAYOUT
from src.tables import table_fqn

SCHEMA = "generic_custom_v1"


class _Progress:
    def advance(self, n: int = 1) -> None:
        pass


def _csv(tmp_path, text: str) -> str:
    path = tmp_path / "people.csv"
    path.write_text(text)
    return str(path)


def _people_csv(tmp_path, extra_header: str, extra_value: str) -> str:
    header = ",".join(GENERIC_LAYOUT.fields)
    row = "G1,custom,Ada,Lovelace,,,1 MAIN ST,,,TOWN,GA,30301,,"
    return _csv(tmp_path, f"{header},{extra_header}\n{row},{extra_value}\n")


def test_load_keeps_extra_columns(conn, tmp_path):
    src = _people_csv(tmp_path, "Support Score,Tags", '0.8,"a,b"')
    GenericCsvImporter().load({"file": src}, SCHEMA, conn, _Progress())
    raw_cols = set(conn.table(table_fqn(SCHEMA, "persons_raw")).columns)
    assert "support_score" in raw_cols
    assert "tags" in raw_cols
    # Extras must not leak into the Person-validated table.
    validated_cols = set(conn.table(table_fqn(SCHEMA, "persons_validated")).columns)
    assert "support_score" not in validated_cols
    assert "tags" not in validated_cols


def test_load_sets_empty_voting_history(conn, tmp_path):
    src = _people_csv(tmp_path, "note", "x")
    GenericCsvImporter().load({"file": src}, SCHEMA, conn, _Progress())
    people = table_fqn(SCHEMA, "persons_validated")
    assert "voting_history" in conn.table(people).columns
    rows = conn.sql(f"SELECT voting_history FROM {people}").fetchall()
    assert rows == [([],)]


def test_person_columns_on_spec():
    spec = importer_spec(GenericCsvImporter)
    assert set(spec.person_columns) == set(GENERIC_LAYOUT.columns)
    assert all(c == raw_column_name(c) for c in spec.person_columns)


def test_ingest_custom_columns_writes_values(conn, tmp_path, monkeypatch):
    src = _people_csv(tmp_path, "employer", "Acme")
    GenericCsvImporter().load({"file": src}, SCHEMA, conn, _Progress())

    conn.execute(f"ATTACH ':memory:' AS {OPERATIONAL_PG_ALIAS}")
    conn.execute(f"CREATE SCHEMA {OPERATIONAL_PG_ALIAS}.app")
    conn.execute(
        f"""
        CREATE TABLE {OPERATIONAL_PG_ALIAS}.app.custom_fields (
            custom_field_id UUID, dataset_id UUID, label VARCHAR, field_type VARCHAR,
            archived_at TIMESTAMPTZ, person_count INTEGER, values VARCHAR[]
        )
        """
    )
    monkeypatch.setattr("src.custom_fields.attach_operational_postgres", lambda *_a, **_k: None)
    monkeypatch.setattr("src.custom_fields.get_settings", lambda: None)
    monkeypatch.setattr("src.custom_fields.sync_registry", lambda *_a, **_k: None)
    monkeypatch.setattr("src.custom_fields.rebuild_custom_wide", lambda *_a, **_k: None)
    monkeypatch.setattr("src.custom_fields.ensure_custom_fields_table", lambda *_a, **_k: None)
    values = "custom_values"
    conn.execute(f"CREATE TABLE {values} (external_id VARCHAR, field_id VARCHAR, value VARCHAR, upload_id VARCHAR)")
    monkeypatch.setattr("src.custom_fields.custom_fields_fqn", lambda *_a, **_k: values)

    labels = ingest_custom_columns(
        conn,
        dataset_id="00000000-0000-0000-0000-000000000001",
        dataset_slug="ds",
        upload_id="upload-1",
        table=table_fqn(SCHEMA, "persons_raw"),
        mappings=[
            CustomColumnMapping(source_column="employer", label="Employer", field_type="enum"),
        ],
        persons_table=table_fqn(SCHEMA, "persons_validated"),
    )
    assert labels == ["Employer"]
    rows = conn.execute(f"SELECT external_id, value FROM {values}").fetchall()
    assert rows == [("G1", "Acme")]
    reg = conn.execute(f"SELECT label, field_type FROM {OPERATIONAL_PG_ALIAS}.app.custom_fields").fetchall()
    assert reg == [("Employer", "enum")]
