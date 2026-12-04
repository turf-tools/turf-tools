"""Synthetic-data tests for the geocode DAG.

Covers `refined_positions` (the per-voter lat/lon for TIGER-matched
voters) and `osm_only_matches` (the TIGER-miss rescue via direct OSM
lookup).

`refined_positions` has four mutually-exclusive branches keyed on
position_source:

  - `osm_complex`     — voter inside a residential complex → OSM centroid
  - `osm_matched`     — OSM building projects strictly onto blockface
  - `osm_off_segment` — OSM building projects OFF the blockface (clamps)
  - `tiger_only`      — no OSM match → DENSE_RANK fraction along blockface

This file constructs synthetic upstream tables — `persons_best_match`,
`persons_decomposed`, `blockface_final`, `osm_addresses_keyed`,
`address_tokens` — and asserts each branch is exercised correctly.
"""

import pytest

from src.addressing import (
    canonical_key_sql,
    street_rewrite_sql,
    tokenize_street_sql,
)
from src.dags import geocode, tiger
from src.models import TableRef
from src.projection import utm_crs_sql
from src.tables import ensure_schema, table_fqn

ORG = "geocode_test"


def _org_ref(table: str) -> TableRef:
    return TableRef(catalog="ducklake", schema=ORG, table=table, version=0)


def _create_persons_decomposed(conn) -> TableRef:
    fqn = table_fqn(ORG, "persons_decomposed")
    conn.execute(f"DROP TABLE IF EXISTS {fqn}")
    conn.execute(f"""
        CREATE TABLE {fqn} (
            external_id        VARCHAR,
            house_number       INTEGER,
            house_num_prefix   VARCHAR,
            house_num_suffix   VARCHAR,
            half_code          VARCHAR,
            street_name_raw    VARCHAR,
            street_name_tokens VARCHAR[],
            number_type        VARCHAR,
            zip5               VARCHAR
        )
    """)
    return _org_ref("persons_decomposed")


def _create_persons_best_match(conn) -> TableRef:
    fqn = table_fqn(ORG, "persons_best_match")
    conn.execute(f"DROP TABLE IF EXISTS {fqn}")
    conn.execute(f"""
        CREATE TABLE {fqn} (
            external_id        VARCHAR,
            blockface_id       VARCHAR,
            tiger_line_id      VARCHAR,
            side               VARCHAR,
            from_house_num     INTEGER,
            to_house_num       INTEGER,
            house_num_prefix   VARCHAR,
            full_name          VARCHAR,
            from_node_id       VARCHAR,
            to_node_id         VARCHAR,
            geom               GEOMETRY,
            person_house_number INTEGER,
            match_score        INTEGER
        )
    """)
    return _org_ref("persons_best_match")


def _create_blockface_final(conn) -> TableRef:
    conn.execute("CREATE SCHEMA IF NOT EXISTS ducklake_geo.tiger")
    conn.execute("DROP TABLE IF EXISTS ducklake_geo.tiger.blockface_final")
    conn.execute("""
        CREATE TABLE ducklake_geo.tiger.blockface_final (
            blockface_id          VARCHAR,
            side                  VARCHAR,
            from_house_num        INTEGER,
            to_house_num          INTEGER,
            house_num_prefix      VARCHAR,
            number_type           VARCHAR,
            zip_code              VARCHAR,
            full_name             VARCHAR,
            tiger_line_id         VARCHAR,
            street_tokens_match   VARCHAR[],
            street_tokens_lookup  VARCHAR[],
            from_node_id          VARCHAR,
            to_node_id            VARCHAR,
            geom                  GEOMETRY,
            utm_crs               VARCHAR
        )
    """)
    return TableRef(catalog="ducklake_geo", schema="tiger", table="blockface_final", version=0)


def _create_osm_addresses_keyed(conn) -> TableRef:
    conn.execute("CREATE SCHEMA IF NOT EXISTS ducklake_geo.osm")
    conn.execute("DROP TABLE IF EXISTS ducklake_geo.osm.addresses_keyed")
    conn.execute("""
        CREATE TABLE ducklake_geo.osm.addresses_keyed (
            osm_id                 BIGINT,
            kind                   VARCHAR,
            zip_code               VARCHAR,
            canonical_key          VARCHAR,
            housenumber            VARCHAR,
            housenumber_norm       VARCHAR,
            street                 VARCHAR,
            lat                    DOUBLE,
            lon                    DOUBLE,
            in_residential_complex BOOLEAN,
            state_fips             VARCHAR
        )
    """)
    return TableRef(catalog="ducklake_geo", schema="osm", table="addresses_keyed", version=0)


def _tokens(conn, s):
    return conn.execute(f"SELECT {tokenize_street_sql('s')} FROM (VALUES (?)) AS t(s)", [s]).fetchone()[0]


def _expanded_tokens(conn, street):
    """Mirror production: tokenize → equivalency-expand. blockface_final and
    osm_addresses_keyed both expand; this helper produces the same array
    so synthetic test fixtures match what the pipeline would compute."""
    tokens_sql = tokenize_street_sql(street_rewrite_sql("s"))
    return conn.execute(
        f"""
        WITH raw AS (
            SELECT {tokens_sql} AS tokens FROM (VALUES (?)) AS t(s)
        ),
        extras AS (
            SELECT flatten(list(g.equivalent_tokens)) AS extra
            FROM raw, ducklake_geo.tiger.address_tokens g
            WHERE len(list_intersect(raw.tokens, g.equivalent_tokens)) > 0
        )
        SELECT list_distinct(list_concat(
            raw.tokens, COALESCE((SELECT extra FROM extras), [])
        ))
        FROM raw
        """,
        [street],
    ).fetchone()[0]


def _canonical_key(conn, street):
    """Compute the same canonical_key that the production pipeline derives
    on the voter side (`osm_only_matches`) and the OSM side
    (`osm_addresses_keyed`). Tests insert this value directly into a
    hand-built `osm_addresses_keyed` row.
    """
    tokens_sql = tokenize_street_sql(street_rewrite_sql("s"))
    return conn.execute(
        f"""
        WITH raw AS (
            SELECT {tokens_sql} AS tokens
            FROM (VALUES (?)) AS t(s)
        ),
        extras AS (
            SELECT flatten(list(g.equivalent_tokens)) AS extra
            FROM raw, ducklake_geo.tiger.address_tokens g
            WHERE len(list_intersect(raw.tokens, g.equivalent_tokens)) > 0
        ),
        combined AS (
            SELECT list_distinct(list_concat(
                raw.tokens,
                COALESCE((SELECT extra FROM extras), [])
            )) AS expanded
            FROM raw
        )
        SELECT {canonical_key_sql("expanded")} FROM combined
        """,
        [street],
    ).fetchone()[0]


@pytest.fixture()
def synth(dual_conn):
    ensure_schema(dual_conn, ORG)
    pd = _create_persons_decomposed(dual_conn)
    pbm = _create_persons_best_match(dual_conn)
    bf = _create_blockface_final(dual_conn)
    obl = _create_osm_addresses_keyed(dual_conn)
    tokens = tiger.address_tokens(conn=dual_conn)
    return dual_conn, pd, pbm, bf, obl, tokens


def _insert_decomposed(conn, eid, hn, street, zip5="10001", prefix="", half_code="", suffix=""):
    toks = _tokens(conn, street)
    nt = "odd" if hn % 2 == 1 else "even"
    conn.execute(
        f"INSERT INTO {table_fqn(ORG, 'persons_decomposed')} VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [eid, hn, prefix, suffix, half_code, street, toks, nt, zip5],
    )


def _insert_best_match(
    conn,
    eid,
    blockface_id,
    full_name,
    hn,
    prefix="",
    side="left",
    tiger_line_id=None,
    bf_geom="LINESTRING(0 0, 0 0.01)",
    from_hn=1,
    to_hn=199,
):
    if tiger_line_id is None:
        tiger_line_id = blockface_id.split(":")[0]
    conn.execute(
        f"INSERT INTO {table_fqn(ORG, 'persons_best_match')} VALUES "
        "(?, ?, ?, ?, ?, ?, ?, ?, 'n1', 'n2', "
        f"ST_GeomFromText('{bf_geom}'), ?, 2)",
        [eid, blockface_id, tiger_line_id, side, from_hn, to_hn, prefix, full_name, hn],
    )


def _insert_blockface(
    conn, blockface_id, full_name, zip_code="10001", side="left", tiger_line_id=None, geom="LINESTRING(0 0, 0 0.01)"
):
    if tiger_line_id is None:
        tiger_line_id = blockface_id.split(":")[0]
    # Production's blockface_final expands tokens via address_tokens. Both
    # `street_tokens_match` and `street_tokens_lookup` carry the expanded
    # set — the test fixture must do the same so canonical_key derivation
    # on the voter side hits the OSM lookup.
    expanded = _expanded_tokens(conn, full_name)
    zone = utm_crs_sql(f"ST_X(ST_Centroid(ST_GeomFromText('{geom}')))")
    conn.execute(
        "INSERT INTO ducklake_geo.tiger.blockface_final VALUES "
        "(?, ?, 1, 199, '', 'odd', ?, ?, ?, ?, ?, 'n1', 'n2', "
        f"ST_GeomFromText('{geom}'), {zone})",
        [blockface_id, side, zip_code, full_name, tiger_line_id, expanded, expanded],
    )


def _insert_osm_building(
    conn,
    canonical_key,
    housenumber_norm,
    lat,
    lon,
    zip_code="10001",
    street="Broadway",
    housenumber="100",
    in_complex=False,
    osm_id=1,
    kind="way",
):
    conn.execute(
        "INSERT INTO ducklake_geo.osm.addresses_keyed VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '36')",
        [osm_id, kind, zip_code, canonical_key, housenumber, housenumber_norm, street, lat, lon, in_complex],
    )


# ---------------------------------------------------------------------------
# refined_positions branches
# ---------------------------------------------------------------------------


class TestRefinedPositionsBranches:
    """For each test, set up exactly one voter and shape the OSM/TIGER
    inputs so that exactly one branch fires. Then assert the resulting
    `position_source` is the expected branch and lat/lon land in a
    plausible region.
    """

    def _run(self, conn, pd, pbm, bf, obl):
        return geocode.refined_positions(
            persons_best_match=pbm,
            persons_decomposed=pd,
            blockface_final=bf,
            osm_addresses_keyed=obl,
            schema=ORG,
            conn=conn,
        )

    def test_osm_complex_branch(self, synth):
        """`in_residential_complex=true` → OSM centroid used directly,
        no road projection."""
        conn, pd, pbm, bf, obl, _ = synth
        _insert_decomposed(conn, "v1", 100, "WEST 42 STREET")
        _insert_best_match(conn, "v1", "T1:left", "West 42 Street", 100)
        # blockface_final.street_tokens_lookup drives canonical_key.
        _insert_blockface(conn, "T1:left", "West 42 Street")
        # OSM record at a distinctive coordinate, in_complex=True.
        canonical_key = _canonical_key(conn, "West 42 Street")
        _insert_osm_building(conn, canonical_key, "100", lat=40.7777, lon=-73.8888, in_complex=True)
        ref = self._run(conn, pd, pbm, bf, obl)
        row = conn.execute(f"SELECT position_source, latitude, longitude FROM {ref.fqn}").fetchone()
        assert row[0] == "osm_complex"
        # Coords ARE the OSM centroid, not a road projection.
        assert row[1] == pytest.approx(40.7777, abs=1e-6)
        assert row[2] == pytest.approx(-73.8888, abs=1e-6)

    def test_osm_off_segment_branch(self, synth):
        """OSM building geometrically projects beyond the matched blockface
        (clamps to fraction 0 or 1). Should use the OSM centroid directly,
        not snap the voter to a wrong endpoint."""
        conn, pd, pbm, bf, obl, _ = synth
        _insert_decomposed(conn, "v1", 100, "WEST 42 STREET")
        # Blockface is a tiny segment near (0,0).
        _insert_best_match(conn, "v1", "T1:left", "West 42 Street", 100, bf_geom="LINESTRING(-74 40.75, -73.999 40.75)")
        _insert_blockface(conn, "T1:left", "West 42 Street", geom="LINESTRING(-74 40.75, -73.999 40.75)")
        # OSM building sits FAR from the blockface — projection will clamp.
        canonical_key = _canonical_key(conn, "West 42 Street")
        _insert_osm_building(conn, canonical_key, "100", lat=40.85, lon=-73.85, in_complex=False)
        ref = self._run(conn, pd, pbm, bf, obl)
        row = conn.execute(f"SELECT position_source, latitude, longitude FROM {ref.fqn}").fetchone()
        assert row[0] == "osm_off_segment"
        # Coords ARE the OSM centroid (not the blockface).
        assert row[1] == pytest.approx(40.85, abs=1e-6)
        assert row[2] == pytest.approx(-73.85, abs=1e-6)

    def test_osm_matched_branch(self, synth):
        """OSM building projects strictly onto the blockface. The voter
        gets the OSM-projected fraction with the perpendicular offset
        applied."""
        conn, pd, pbm, bf, obl, _ = synth
        _insert_decomposed(conn, "v1", 100, "WEST 42 STREET")
        # Long enough blockface that the OSM point projects in its middle.
        bf_geom = "LINESTRING(-74.01 40.75, -73.99 40.75)"
        _insert_best_match(conn, "v1", "T1:left", "West 42 Street", 100, bf_geom=bf_geom)
        _insert_blockface(conn, "T1:left", "West 42 Street", geom=bf_geom)
        # OSM near the middle of the blockface.
        canonical_key = _canonical_key(conn, "West 42 Street")
        _insert_osm_building(conn, canonical_key, "100", lat=40.7501, lon=-74.0, in_complex=False)
        ref = self._run(conn, pd, pbm, bf, obl)
        row = conn.execute(f"SELECT position_source, latitude, longitude FROM {ref.fqn}").fetchone()
        assert row[0] == "osm_matched"
        # Coords land on/near the blockface (latitude ≈ 40.75 +/- offset).
        assert abs(row[1] - 40.75) < 0.001

    @pytest.mark.parametrize(("suffix", "expected_source"), [("B", "osm_complex"), ("", "tiger_only")])
    def test_letter_suffix_matches_only_its_osm_building(self, synth, suffix, expected_source):
        """243B finds OSM's 243B (stored by OSM as `243 B`); plain 243 doesn't."""
        conn, pd, pbm, bf, obl, _ = synth
        _insert_decomposed(conn, "v1", 243, "WEST 42 STREET", suffix=suffix)
        _insert_best_match(conn, "v1", "T1:left", "West 42 Street", 243, from_hn=201, to_hn=299)
        _insert_blockface(conn, "T1:left", "West 42 Street")
        canonical_key = _canonical_key(conn, "West 42 Street")
        _insert_osm_building(
            conn, canonical_key, "243B", lat=40.7777, lon=-73.8888, housenumber="243 B", in_complex=True
        )
        ref = self._run(conn, pd, pbm, bf, obl)
        assert conn.execute(f"SELECT position_source FROM {ref.fqn}").fetchone()[0] == expected_source

    def test_tiger_only_branch(self, synth):
        """No OSM building lookup match → fallback to DENSE_RANK fraction
        along the blockface, source='tiger_only'."""
        conn, pd, pbm, bf, obl, _ = synth
        _insert_decomposed(conn, "v1", 100, "WEST 42 STREET")
        bf_geom = "LINESTRING(-74.01 40.75, -73.99 40.75)"
        _insert_best_match(conn, "v1", "T1:left", "West 42 Street", 100, bf_geom=bf_geom)
        _insert_blockface(conn, "T1:left", "West 42 Street", geom=bf_geom)
        # No OSM record inserted → no match.
        ref = self._run(conn, pd, pbm, bf, obl)
        row = conn.execute(f"SELECT position_source, latitude, longitude FROM {ref.fqn}").fetchone()
        assert row[0] == "tiger_only"
        # Coords still land on the blockface.
        assert abs(row[1] - 40.75) < 0.001


class TestRefinedPositionsRankPartition:
    """`DENSE_RANK` partitions by `(tiger_line_id, side)`. Two voters on
    the same `(tlid, side)` with different (prefix, house_number) get
    distinct ranks → distinct positions even when they fall in the same
    blockface_id."""

    def test_two_voters_get_distinct_positions(self, synth):
        conn, pd, pbm, bf, obl, _ = synth
        _insert_decomposed(conn, "v1", 101, "WEST 42 STREET")
        _insert_decomposed(conn, "v2", 103, "WEST 42 STREET")
        bf_geom = "LINESTRING(-74.01 40.75, -73.99 40.75)"
        _insert_best_match(conn, "v1", "T1:left", "West 42 Street", 101, bf_geom=bf_geom)
        _insert_best_match(conn, "v2", "T1:left", "West 42 Street", 103, bf_geom=bf_geom)
        _insert_blockface(conn, "T1:left", "West 42 Street", geom=bf_geom)
        # No OSM → DENSE_RANK fallback path.
        ref = geocode.refined_positions(
            persons_best_match=pbm,
            persons_decomposed=pd,
            blockface_final=bf,
            osm_addresses_keyed=obl,
            schema=ORG,
            conn=conn,
        )
        rows = {
            r[0]: (r[1], r[2])
            for r in conn.execute(f"SELECT external_id, latitude, longitude FROM {ref.fqn}").fetchall()
        }
        assert rows["v1"] != rows["v2"], "voters with distinct house numbers should get distinct positions"

    @pytest.mark.parametrize(("from_hn", "to_hn", "increasing"), [(1, 199, True), (199, 1, False)])
    def test_ramp_follows_the_range_direction(self, synth, from_hn, to_hn, increasing):
        """A side whose TIGER range falls along the line (from > to) ramps
        from the line's far end, so higher numbers sit nearer its start."""
        conn, pd, pbm, bf, obl, _ = synth
        bf_geom = "LINESTRING(-74.01 40.75, -73.99 40.75)"  # drawn west to east
        for eid, hn in (("v1", 101), ("v2", 103), ("v3", 105)):
            _insert_decomposed(conn, eid, hn, "WEST 42 STREET")
            _insert_best_match(
                conn, eid, "T1:left", "West 42 Street", hn, bf_geom=bf_geom, from_hn=from_hn, to_hn=to_hn
            )
        _insert_blockface(conn, "T1:left", "West 42 Street", geom=bf_geom)
        ref = geocode.refined_positions(
            persons_best_match=pbm,
            persons_decomposed=pd,
            blockface_final=bf,
            osm_addresses_keyed=obl,
            schema=ORG,
            conn=conn,
        )
        lons = [r[0] for r in conn.execute(f"SELECT longitude FROM {ref.fqn} ORDER BY external_id").fetchall()]
        assert lons == sorted(lons, reverse=not increasing)
        assert len(set(lons)) == 3


class TestRefinedPositionsNearbyMatch:
    """A voter with no OSM match in their ZIP takes the address with their
    street key and number nearest their matched blockface, within
    `NEARBY_MATCH_M`, whatever ZIP it carries."""

    BF = "LINESTRING(-74.01 40.75, -73.99 40.75)"  # ~1.7 km along 40.75 N

    def _voter(self, conn):
        _insert_decomposed(conn, "v1", 100, "WEST 42 STREET")
        _insert_best_match(conn, "v1", "T1:left", "West 42 Street", 100, bf_geom=self.BF)
        _insert_blockface(conn, "T1:left", "West 42 Street", geom=self.BF)
        return _canonical_key(conn, "West 42 Street")

    def _run(self, conn, pd, pbm, bf, obl):
        ref = geocode.refined_positions(
            persons_best_match=pbm,
            persons_decomposed=pd,
            blockface_final=bf,
            osm_addresses_keyed=obl,
            schema=ORG,
            conn=conn,
        )
        return conn.execute(f"SELECT position_source, latitude, longitude FROM {ref.fqn}").fetchone()

    def test_address_without_zip_near_the_blockface_matches(self, synth):
        conn, pd, pbm, bf, obl, _ = synth
        key = self._voter(conn)
        # ~33 m north of the line.
        _insert_osm_building(conn, key, "100", lat=40.7503, lon=-74.0, zip_code=None)
        assert self._run(conn, pd, pbm, bf, obl)[0] == "osm_matched"

    def test_address_with_another_zip_near_the_blockface_matches(self, synth):
        conn, pd, pbm, bf, obl, _ = synth
        key = self._voter(conn)
        _insert_osm_building(conn, key, "100", lat=40.7503, lon=-74.0, zip_code="10099")
        assert self._run(conn, pd, pbm, bf, obl)[0] == "osm_matched"

    def test_address_beyond_the_limit_does_not_match(self, synth):
        conn, pd, pbm, bf, obl, _ = synth
        key = self._voter(conn)
        # ~220 m north of the line.
        _insert_osm_building(conn, key, "100", lat=40.752, lon=-74.0, zip_code=None)
        assert self._run(conn, pd, pbm, bf, obl)[0] == "tiger_only"

    def test_zip_match_wins_over_a_nearer_address(self, synth):
        conn, pd, pbm, bf, obl, _ = synth
        key = self._voter(conn)
        _insert_osm_building(conn, key, "100", lat=40.7509, lon=-74.005, zip_code="10001", osm_id=1)
        _insert_osm_building(conn, key, "100", lat=40.7501, lon=-74.0, zip_code=None, osm_id=2)
        source, lat, lon = self._run(conn, pd, pbm, bf, obl)
        assert source == "osm_matched"
        # Projected onto the line at the ZIP match's position, not the nearer one's.
        assert abs(lon - -74.005) < 0.0005

    def test_nearest_address_wins(self, synth):
        conn, pd, pbm, bf, obl, _ = synth
        key = self._voter(conn)
        _insert_osm_building(conn, key, "100", lat=40.7508, lon=-74.007, zip_code=None, osm_id=1)
        _insert_osm_building(conn, key, "100", lat=40.7502, lon=-73.995, zip_code=None, osm_id=2)
        _, _, lon = self._run(conn, pd, pbm, bf, obl)
        assert abs(lon - -73.995) < 0.0005


class TestRefinedPositionsOneWordOsmStreet:
    """A voter on TIGER's `Esplanade Ave` takes the OSM address `100 Esplanade`
    near their blockface, unless another road with that word is near it too."""

    BF = "LINESTRING(-74.01 40.75, -73.99 40.75)"  # ~1.7 km along 40.75 N

    def _voter(self, conn):
        _insert_decomposed(conn, "v1", 100, "ESPLANADE AVE")
        _insert_best_match(conn, "v1", "T1:left", "Esplanade Ave", 100, bf_geom=self.BF)
        _insert_blockface(conn, "T1:left", "Esplanade Ave", geom=self.BF)

    def _run(self, conn, pd, pbm, bf, obl):
        ref = geocode.refined_positions(
            persons_best_match=pbm,
            persons_decomposed=pd,
            blockface_final=bf,
            osm_addresses_keyed=obl,
            schema=ORG,
            conn=conn,
        )
        return conn.execute(f"SELECT position_source, osm_id FROM {ref.fqn}").fetchone()

    def test_one_word_osm_street_matches(self, synth):
        conn, pd, pbm, bf, obl, _ = synth
        self._voter(conn)
        # ~33 m north of the line, no ZIP.
        _insert_osm_building(conn, "esplanade", "100", lat=40.7503, lon=-74.0, zip_code=None, street="Esplanade")
        assert self._run(conn, pd, pbm, bf, obl) == ("osm_matched", 1)

    def test_another_name_on_the_same_line_is_the_same_road(self, synth):
        conn, pd, pbm, bf, obl, _ = synth
        self._voter(conn)
        _insert_blockface(conn, "T1:left", "Esplanade", geom=self.BF)
        _insert_osm_building(conn, "esplanade", "100", lat=40.7503, lon=-74.0, zip_code=None, street="Esplanade")
        assert self._run(conn, pd, pbm, bf, obl)[0] == "osm_matched"

    def test_another_road_with_the_word_nearby_blocks_the_match(self, synth):
        conn, pd, pbm, bf, obl, _ = synth
        self._voter(conn)
        # Esplanade Pl ~55 m north, ~22 m from the OSM point.
        _insert_blockface(conn, "T2:left", "Esplanade Pl", geom="LINESTRING(-74.01 40.7505, -73.99 40.7505)")
        _insert_osm_building(conn, "esplanade", "100", lat=40.7503, lon=-74.0, zip_code=None, street="Esplanade")
        assert self._run(conn, pd, pbm, bf, obl)[0] == "tiger_only"

    def test_one_word_osm_street_beyond_the_limit_does_not_match(self, synth):
        conn, pd, pbm, bf, obl, _ = synth
        self._voter(conn)
        # ~220 m north of the line.
        _insert_osm_building(conn, "esplanade", "100", lat=40.752, lon=-74.0, zip_code=None, street="Esplanade")
        assert self._run(conn, pd, pbm, bf, obl)[0] == "tiger_only"

    def test_the_exact_street_wins_over_a_one_word_street(self, synth):
        conn, pd, pbm, bf, obl, _ = synth
        self._voter(conn)
        key = _canonical_key(conn, "Esplanade Ave")
        _insert_osm_building(conn, "esplanade", "100", lat=40.7501, lon=-74.0, zip_code=None, osm_id=1)
        _insert_osm_building(conn, key, "100", lat=40.7505, lon=-74.002, zip_code=None, osm_id=2)
        assert self._run(conn, pd, pbm, bf, obl) == ("osm_matched", 2)


# ---------------------------------------------------------------------------
# osm_only_matches — TIGER-miss rescue
# ---------------------------------------------------------------------------


class TestOsmOnlyMatches:
    def test_voter_without_best_match_recovered_via_osm(self, synth):
        """A voter with no `persons_best_match` row but a hit in
        `osm_addresses_keyed` (same canonical_key + housenumber_norm + zip)
        is rescued and snapped to the nearest blockface in the same zip."""
        conn, pd, pbm, bf, obl, tokens = synth
        # Voter exists in persons_decomposed but NOT in persons_best_match.
        _insert_decomposed(conn, "v1", 100, "WEST 42 STREET", zip5="10001")
        # A blockface in the same zip for the snap target.
        _insert_blockface(conn, "T1:left", "West 42 Street", geom="LINESTRING(-74.01 40.75, -73.99 40.75)")
        # OSM record keyed on the same tokens.
        canonical_key = _canonical_key(conn, "West 42 Street")
        _insert_osm_building(conn, canonical_key, "100", lat=40.7501, lon=-73.999)
        ref = geocode.osm_only_matches(
            persons_decomposed=pd,
            persons_best_match=pbm,
            osm_addresses_keyed=obl,
            blockface_final=bf,
            address_tokens=tokens,
            schema=ORG,
            conn=conn,
        )
        row = conn.execute(f"SELECT external_id, latitude, longitude, blockface_id FROM {ref.fqn}").fetchone()
        assert row is not None, "TIGER-miss voter not rescued"
        eid, lat, lon, bf_id = row
        assert eid == "v1"
        # Coordinates are the OSM centroid.
        assert lat == pytest.approx(40.7501, abs=1e-6)
        # Snapped to a real blockface in the same zip.
        assert bf_id == "T1:left"

    def test_street_number_read_as_ordinal(self, synth):
        """ "WEST 127 STREET" finds OSM's "West 127th Street" on the second
        try, which reads the bare number as an ordinal."""
        conn, pd, pbm, bf, obl, tokens = synth
        _insert_decomposed(conn, "v1", 100, "WEST 127 STREET", zip5="10027")
        _insert_blockface(
            conn, "T1:left", "West 127th Street", geom="LINESTRING(-74.01 40.75, -73.99 40.75)", zip_code="10027"
        )
        key = _canonical_key(conn, "West 127th Street")
        assert key != _canonical_key(conn, "WEST 127 STREET")
        _insert_osm_building(conn, key, "100", lat=40.7501, lon=-73.999, zip_code="10027", street="West 127th Street")
        ref = geocode.osm_only_matches(
            persons_decomposed=pd,
            persons_best_match=pbm,
            osm_addresses_keyed=obl,
            blockface_final=bf,
            address_tokens=tokens,
            schema=ORG,
            conn=conn,
        )
        assert conn.execute(f"SELECT osm_street, osm_key FROM {ref.fqn}").fetchone() == ("West 127th Street", key)

    def test_voter_with_best_match_not_rescued_twice(self, synth):
        """Voters who already have a TIGER blockface match should NOT
        appear in osm_only_matches — they go through refined_positions."""
        conn, pd, pbm, bf, obl, tokens = synth
        _insert_decomposed(conn, "v1", 100, "WEST 42 STREET")
        _insert_best_match(conn, "v1", "T1:left", "West 42 Street", 100)
        _insert_blockface(conn, "T1:left", "West 42 Street", geom="LINESTRING(-74.01 40.75, -73.99 40.75)")
        canonical_key = _canonical_key(conn, "West 42 Street")
        _insert_osm_building(conn, canonical_key, "100", lat=40.7501, lon=-73.999)
        ref = geocode.osm_only_matches(
            persons_decomposed=pd,
            persons_best_match=pbm,
            osm_addresses_keyed=obl,
            blockface_final=bf,
            address_tokens=tokens,
            schema=ORG,
            conn=conn,
        )
        count = conn.execute(f"SELECT count(*) FROM {ref.fqn}").fetchone()[0]
        assert count == 0, "TIGER-matched voter shouldn't appear in osm_only"


# ---------------------------------------------------------------------------
# The matched OSM record rides along for canonical_addresses
# ---------------------------------------------------------------------------


class TestMatchedRecordCarried:
    BF = "LINESTRING(-74.01 40.75, -73.99 40.75)"

    def _tiger_voter(self, conn):
        _insert_decomposed(conn, "v1", 100, "WEST 42 STREET")
        _insert_best_match(conn, "v1", "T1:left", "West 42 Street", 100, bf_geom=self.BF)
        _insert_blockface(conn, "T1:left", "West 42 Street", geom=self.BF)
        return _canonical_key(conn, "West 42 Street")

    def _refined(self, conn, pd, pbm, bf, obl):
        ref = geocode.refined_positions(
            persons_best_match=pbm,
            persons_decomposed=pd,
            blockface_final=bf,
            osm_addresses_keyed=obl,
            schema=ORG,
            conn=conn,
        )
        return conn.execute(f"SELECT osm_id, osm_kind, osm_key FROM {ref.fqn}").fetchone()

    @pytest.mark.parametrize("in_complex", [False, True])
    def test_record_matched_by_zip(self, synth, in_complex):
        conn, pd, pbm, bf, obl, _ = synth
        key = self._tiger_voter(conn)
        _insert_osm_building(conn, key, "100", lat=40.7501, lon=-74.0, in_complex=in_complex, osm_id=11)
        assert self._refined(conn, pd, pbm, bf, obl) == (11, "way", key)

    def test_record_matched_nearby(self, synth):
        conn, pd, pbm, bf, obl, _ = synth
        key = self._tiger_voter(conn)
        _insert_osm_building(conn, key, "100", lat=40.7503, lon=-74.0, zip_code=None, osm_id=12, kind="node")
        assert self._refined(conn, pd, pbm, bf, obl) == (12, "node", key)

    def test_no_record_without_a_match(self, synth):
        conn, pd, pbm, bf, obl, _ = synth
        self._tiger_voter(conn)
        assert self._refined(conn, pd, pbm, bf, obl) == (None, None, None)

    def test_osm_only_record(self, synth):
        conn, pd, pbm, bf, obl, tokens = synth
        _insert_decomposed(conn, "v1", 100, "WEST 42 STREET")
        _insert_blockface(conn, "T1:left", "West 42 Street", geom=self.BF)
        key = _canonical_key(conn, "West 42 Street")
        _insert_osm_building(conn, key, "100", lat=40.7501, lon=-73.999, osm_id=13)
        ref = geocode.osm_only_matches(
            persons_decomposed=pd,
            persons_best_match=pbm,
            osm_addresses_keyed=obl,
            blockface_final=bf,
            address_tokens=tokens,
            schema=ORG,
            conn=conn,
        )
        assert conn.execute(f"SELECT osm_id, osm_kind, osm_key FROM {ref.fqn}").fetchone() == (13, "way", key)
