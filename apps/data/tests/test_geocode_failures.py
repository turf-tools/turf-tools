"""Unit tests for assembly.geocode_failures classification."""

from __future__ import annotations

from src.dags import assembly
from src.models import TableRef
from src.tables import PERSON_CATALOG, ensure_schema, table_fqn

ORG = "gf_test"


def _ref(table: str) -> TableRef:
    return TableRef(catalog=PERSON_CATALOG, schema=ORG, table=table, version=0)


def _seed(conn) -> None:
    ensure_schema(conn, ORG)
    conn.execute(f"""
        CREATE TABLE {table_fqn(ORG, "persons_validated")} AS
        SELECT * FROM (VALUES
            ('u1', 'Ada', 'Lovelace', '12 MAIN ST', 'ATLANTA', 'GA', '30307'),
            ('u2', 'Alan', 'Turing', 'NO NUMBER HERE', 'ATLANTA', 'GA', '30307'),
            ('u3', 'Grace', 'Hopper', '100 UNKNOWN RD', 'ATLANTA', 'GA', '30307'),
            ('u4', 'Katherine', 'Johnson', '50 MATCHED AVE', 'ATLANTA', 'GA', '30307')
        ) t(external_id, first_name, last_name, address_line_1, city, state, zip5)
    """)
    # Only u1 and u3 decomposed; u2 is unparseable. u4 is geocoded so absent
    # from failures entirely.
    conn.execute(f"""
        CREATE TABLE {table_fqn(ORG, "persons_decomposed")} AS
        SELECT * FROM (VALUES
            ('u1', 12, '', ['main', 'st'], 'even', '30307'),
            ('u3', 100, '', ['unknown', 'rd'], 'even', '30307')
        ) t(external_id, house_number, house_num_prefix, street_name_tokens, number_type, zip5)
    """)
    conn.execute(f"""
        CREATE TABLE {table_fqn(ORG, "persons_geocoded")} AS
        SELECT * FROM (VALUES
            ('u4', 33.7, -84.3)
        ) t(external_id, latitude, longitude)
    """)
    conn.execute(f"""
        CREATE TABLE {table_fqn(ORG, "geocoding_summary")} AS
        SELECT 4 AS total_persons, 1 AS matched, 3 AS unmatched, 25.0 AS match_pct
    """)
    # TIGER hit for u1 under a different ZIP → wrong_zip. No hit for u3.
    conn.execute("CREATE SCHEMA IF NOT EXISTS ducklake_geo.tiger")
    conn.execute("""
        CREATE OR REPLACE TABLE ducklake_geo.tiger.blockface_final AS
        SELECT * FROM (VALUES
            ('30308', 'even', '', 1, 99, ['main', 'st'], '13')
        ) t(zip_code, number_type, house_num_prefix, from_house_num, to_house_num,
            street_tokens_match, state_fips)
    """)


def test_geocode_failures_classifies_reasons(dual_conn) -> None:
    conn = dual_conn
    _seed(conn)
    ref = assembly.geocode_failures(
        geocoding_summary=_ref("geocoding_summary"),
        persons_geocoded=_ref("persons_geocoded"),
        persons_validated=_ref("persons_validated"),
        persons_decomposed=_ref("persons_decomposed"),
        blockface_final=TableRef(catalog="ducklake_geo", schema="tiger", table="blockface_final", version=0),
        schema=ORG,
        conn=conn,
    )
    rows = {
        r[0]: (r[1], r[2])
        for r in conn.execute(
            f"SELECT external_id, reason, suggested_zip5 FROM {ref.fqn} ORDER BY external_id"
        ).fetchall()
    }
    assert set(rows) == {"u1", "u2", "u3"}
    assert rows["u1"] == ("wrong_zip", "30308")
    assert rows["u2"] == ("unparseable_house", None)
    assert rows["u3"] == ("no_match", None)
