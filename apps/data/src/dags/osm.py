"""Prepare OSM reference data for address matching.

Parallels `tiger.py`: extracts OSM-derived data into `ducklake_geo`
for the geocoding pipeline. The actual lat/lon assignment (using
both TIGER blockfaces and OSM buildings) lives in `geocode.py`.

OSM comes in Geofabrik's per-state extracts. Each state the import's
addresses fall in (`geo_extent`) is built once, tagged `state_fips`, and
serves every later import that touches it.

    osm_states_built ─► osm_pbfs ─┬─► osm_buildings_polygons   (building polygon centroids)
                                  ├─► osm_addresses            (addressed OSM elements)
                                  └─► osm_landuse_residential  (residential land-use polygons)

    osm_addresses + osm_landuse_residential + address_tokens
        ─► osm_addresses_keyed               (per element, keyed for voter lookup)

`osm_addresses_keyed` is the consumer-facing output — one row per addressed
OSM element, keyed on `(canonical_key, housenumber_norm)` with its ZIP when
it has one. `src/osm_lookup.py` is how geocoding picks a voter's record.
"""

import json
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

import duckdb
from src.addressing import (
    canonical_key_sql,
    housenumber_norm_sql,
    street_rewrite_sql,
    tokenize_street_sql,
)
from src.geo_tables import replace_state_rows, states_to_build
from src.models import GeoExtent, TableRef

GEO_CATALOG = "ducklake_geo"
OSM_SCHEMA = "osm"

GEOFABRIK_US_URL = "https://download.geofabrik.de/north-america/us"
# State FIPS → Geofabrik extract name: the 50 states, DC, and Puerto Rico.
GEOFABRIK_REGIONS: dict[str, str] = {
    "01": "alabama",
    "02": "alaska",
    "04": "arizona",
    "05": "arkansas",
    "06": "california",
    "08": "colorado",
    "09": "connecticut",
    "10": "delaware",
    "11": "district-of-columbia",
    "12": "florida",
    "13": "georgia",
    "15": "hawaii",
    "16": "idaho",
    "17": "illinois",
    "18": "indiana",
    "19": "iowa",
    "20": "kansas",
    "21": "kentucky",
    "22": "louisiana",
    "23": "maine",
    "24": "maryland",
    "25": "massachusetts",
    "26": "michigan",
    "27": "minnesota",
    "28": "mississippi",
    "29": "missouri",
    "30": "montana",
    "31": "nebraska",
    "32": "nevada",
    "33": "new-hampshire",
    "34": "new-jersey",
    "35": "new-mexico",
    "36": "new-york",
    "37": "north-carolina",
    "38": "north-dakota",
    "39": "ohio",
    "40": "oklahoma",
    "41": "oregon",
    "42": "pennsylvania",
    "44": "rhode-island",
    "45": "south-carolina",
    "46": "south-dakota",
    "47": "tennessee",
    "48": "texas",
    "49": "utah",
    "50": "vermont",
    "51": "virginia",
    "53": "washington",
    "54": "west-virginia",
    "55": "wisconsin",
    "56": "wyoming",
    "72": "puerto-rico",
}


def _fqn(table: str) -> str:
    return f"{GEO_CATALOG}.{OSM_SCHEMA}.{table}"


def _ensure_schema(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute(f"CREATE SCHEMA IF NOT EXISTS {GEO_CATALOG}.{OSM_SCHEMA}")


def _current_version(conn: duckdb.DuckDBPyConnection) -> int:
    return conn.sql(f"FROM {GEO_CATALOG}.current_snapshot()").fetchone()[0]


# ---------------------------------------------------------------------------
# Node 1 – download (or reuse) each needed state's PBF
# ---------------------------------------------------------------------------


# The tables built from the PBFs, one state at a time.
_PBF_TABLES = ("buildings_polygons", "addresses", "landuse_residential")


def _ensure_state_table(conn: duckdb.DuckDBPyConnection, table: str, columns: str) -> str:
    """Create `table` with `columns` plus `state_fips` if missing, and return its fqn."""
    fqn = _fqn(table)
    _ensure_schema(conn)
    conn.execute(f"CREATE TABLE IF NOT EXISTS {fqn} ({columns}, state_fips VARCHAR)")
    return fqn


def osm_states_built(conn: duckdb.DuckDBPyConnection) -> dict[str, set[str]]:
    """The states each PBF-derived table already holds, read once per import
    and shared by every node below."""
    built: dict[str, set[str]] = {}
    for table in _PBF_TABLES:
        try:
            rows = conn.execute(f"SELECT DISTINCT state_fips FROM {_fqn(table)}").fetchall()
        except duckdb.CatalogException:
            rows = []  # table doesn't exist yet — fresh install
        built[table] = {r[0] for r in rows}
    return built


def osm_pbfs(
    geo_extent: GeoExtent,
    osm_states_built: dict[str, set[str]],
    osm_snapshot: str,
    osm_data_dir: str,
) -> dict[str, Path]:
    """The Geofabrik PBF of each extent state whose OSM tables aren't all built
    yet, keyed by state FIPS, downloaded into ``osm_data_dir`` if not present.
    States already built in every table need no PBF and are left out."""
    built = set.intersection(*osm_states_built.values())
    cache = Path(osm_data_dir)
    cache.mkdir(parents=True, exist_ok=True)
    pbfs: dict[str, Path] = {}
    for state in geo_extent.states:
        if state in built:
            continue
        region = GEOFABRIK_REGIONS.get(state)
        if region is None:
            raise ValueError(f"No OpenStreetMap extract is available for state FIPS {state}.")
        filename = f"{region}-{osm_snapshot}.osm.pbf"
        pbf_path = cache / filename
        pbfs[state] = pbf_path
        if pbf_path.exists():
            size_mb = pbf_path.stat().st_size / (1024 * 1024)
            print(f"OSM PBF: {filename} ({size_mb:.1f} MB, cached)")
            continue
        url = f"{GEOFABRIK_US_URL}/{filename}"
        print(f"Downloading OSM PBF: {url}")
        # Download beside the target and rename, so an interrupted download
        # never looks cached.
        partial = pbf_path.with_name(f"{filename}.part")
        try:
            urllib.request.urlretrieve(url, partial)
            partial.rename(pbf_path)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise RuntimeError(
                    f"OSM snapshot {filename} is no longer on Geofabrik; set osm_snapshot to a newer YY0101 date."
                ) from exc
            raise
        size_mb = pbf_path.stat().st_size / (1024 * 1024)
        print(f"  done ({size_mb:.1f} MB)")
    return pbfs


# ---------------------------------------------------------------------------
# Node 2 – building polygons (via osmium-tool)
# ---------------------------------------------------------------------------


def _require_osmium(osmium_binary_path: str) -> str:
    """Resolve osmium-tool to an absolute path or fail with an install hint."""
    osmium = shutil.which(osmium_binary_path)
    if osmium is None:
        raise RuntimeError(
            f"osmium-tool not found at {osmium_binary_path!r}. Install:\n"
            "  macOS:  brew install osmium-tool\n"
            "  Debian: apt install osmium-tool\n"
            "Or set OSMIUM_BINARY to the binary path."
        )
    return osmium


def osm_buildings_polygons(
    osm_pbfs: dict[str, Path],
    osm_states_built: dict[str, set[str]],
    osmium_binary_path: str,
    conn: duckdb.DuckDBPyConnection,
) -> TableRef:
    """Building polygons with area-weighted centroids.

    osmium-tool assembles closed-way + multipolygon-relation building
    geometries from the PBF (in C++, streaming, off-disk) and emits a
    GeoJSONSeq. We then stream it line by line and compute
    `ST_Centroid` per polygon — area-weighted so it's robust to vertex
    density artifacts (the bias we saw with in-DB vertex-means).

    `ST_PointOnSurface` fallback when the centroid lands outside a
    concave polygon (L-buildings, courtyard apartment blocks).

    Two on-disk caches live next to each PBF:
      - `<stem>-buildings.osm.pbf`     (filtered PBF, building-tagged
                                        ways/relations + their refs)
      - `<stem>-buildings.geojsonseq`  (assembled polygon features)

    Incremental per state: skips states already loaded. Delete a
    geojsonseq to force its re-extraction.
    """
    table = "buildings_polygons"
    fqn = _ensure_state_table(
        conn,
        table,
        "osm_id BIGINT, centroid_lat DOUBLE, centroid_lon DOUBLE",
    )
    built = osm_states_built[table]

    for state, osm_pbf in osm_pbfs.items():
        if state in built:
            continue
        filtered_pbf = osm_pbf.with_name(f"{osm_pbf.stem}-buildings.osm.pbf")
        geojson_path = osm_pbf.with_name(f"{osm_pbf.stem}-buildings.geojsonseq")
        config_path = osm_pbf.with_name("osmium-export-buildings.json")

        osmium = _require_osmium(osmium_binary_path)

        # osmium-export config (https://docs.osmcode.org/osmium/latest/osmium-export.html):
        #   - emit @id and @type as the only attributes
        #   - linear_tags=false: skip linestrings entirely
        #   - area_tags=true:    export every area in the filtered PBF
        #   - include_tags=[building]: keep only the `building` tag as a
        #     property column. Avoids GDAL's case-insensitive collision
        #     between `fixme` / `FIXME` etc. when loading the geojsonseq.
        # Always rewrite so config edits take effect on next run.
        config_path.write_text(
            json.dumps(
                {
                    "attributes": {"id": True, "type": True},
                    "linear_tags": False,
                    "area_tags": True,
                    "include_tags": ["building"],
                }
            )
        )

        if not filtered_pbf.exists():
            print(f"Filtering buildings from {osm_pbf.name}…")
            subprocess.run(
                [osmium, "tags-filter", str(osm_pbf), "wr/building", "-o", str(filtered_pbf)],
                check=True,
            )
            size_mb = filtered_pbf.stat().st_size / (1024 * 1024)
            print(f"  done ({size_mb:.1f} MB)")

        if not geojson_path.exists():
            print("Exporting building polygons to GeoJSONSeq…")
            subprocess.run(
                [
                    osmium,
                    "export",
                    str(filtered_pbf),
                    "-c",
                    str(config_path),
                    "-f",
                    "geojsonseq",
                    "-o",
                    str(geojson_path),
                ],
                check=True,
            )
            size_mb = geojson_path.stat().st_size / (1024 * 1024)
            print(f"  done ({size_mb:.1f} MB)")
        else:
            size_mb = geojson_path.stat().st_size / (1024 * 1024)
            print(f"Building GeoJSONSeq: {geojson_path.name} ({size_mb:.1f} MB, cached)")

        print("Loading building polygons + computing centroids…")
        conn.execute(f"""
            INSERT INTO {fqn}
            WITH features AS (
                -- One feature per line, each prefixed with an RS byte (RFC 8142).
                -- Read as text so a state's file streams under DuckDB's memory limit.
                SELECT ltrim(line, chr(30))::JSON AS feature
                FROM read_csv('{geojson_path}', columns = {{'line': 'VARCHAR'}}, delim = '\\x01',
                              quote = '', escape = '', header = false)
            ),
            polys AS (
                SELECT TRY_CAST(json_extract_string(feature, '$.properties."@id"') AS BIGINT) AS osm_id,
                       ST_GeomFromGeoJSON(json_extract(feature, '$.geometry')) AS geom
                FROM features
            ),
            centroided AS (
                SELECT osm_id, geom, ST_Centroid(geom) AS c FROM polys
            ),
            anchored AS (
                SELECT osm_id,
                    CASE WHEN ST_Contains(geom, c) THEN c
                         ELSE ST_PointOnSurface(geom) END AS pt
                FROM centroided
                WHERE geom IS NOT NULL
            )
            SELECT osm_id, ST_Y(pt) AS centroid_lat, ST_X(pt) AS centroid_lon, '{state}' AS state_fips
            FROM anchored
            WHERE osm_id IS NOT NULL
        """)
        n = conn.execute(f"SELECT count(*) FROM {fqn} WHERE state_fips = ?", [state]).fetchone()[0]
        print(f"  {n:,} building polygons loaded")

    return TableRef(catalog=GEO_CATALOG, schema=OSM_SCHEMA, table=table, version=_current_version(conn))


# ---------------------------------------------------------------------------
# Node 3 – addressed OSM elements, raw positions only
# ---------------------------------------------------------------------------


def osm_addresses(
    osm_pbfs: dict[str, Path],
    osm_states_built: dict[str, set[str]],
    osm_buildings_polygons: TableRef,
    conn: duckdb.DuckDBPyConnection,
) -> TableRef:
    """One row per address-tagged OSM element with its raw lat/lon.

    Nodes use their own (door) lat/lon. Ways are looked up in
    `osm_buildings_polygons` to use the area-weighted ST_Centroid
    of the assembled polygon (osmium-tool extraction). Way-tagged
    addresses whose polygon couldn't be assembled (multipolygon
    relations not yet supported, or otherwise) are dropped.

    Incremental per state: skips states already loaded. An element in
    more than one state's extract gets a row per state; voter lookups
    pick one record per address (`src/osm_lookup.py`).
    """
    table = "addresses"
    fqn = _ensure_state_table(
        conn,
        table,
        """
            osm_id        BIGINT,
            kind          VARCHAR,
            housenumber   VARCHAR,
            street        VARCHAR,
            unit          VARCHAR,
            zip_code      VARCHAR,
            city          VARCHAR,
            state         VARCHAR,
            building      VARCHAR,
            lat           DOUBLE,
            lon           DOUBLE
        """,
    )
    built = osm_states_built[table]
    polys_fqn = osm_buildings_polygons.fqn

    for state, osm_pbf in osm_pbfs.items():
        if state in built:
            continue
        print(f"Loading addressed OSM elements from {osm_pbf.name}…")
        conn.execute(f"""
            CREATE OR REPLACE TEMP TABLE _addressed AS
            SELECT
                id, kind, lat, lon,
                list_extract(map_extract(tags, 'addr:housenumber'), 1) AS housenumber,
                list_extract(map_extract(tags, 'addr:street'),       1) AS street,
                list_extract(map_extract(tags, 'addr:unit'),         1) AS unit,
                list_extract(map_extract(tags, 'addr:postcode'),     1) AS zip_code,
                list_extract(map_extract(tags, 'addr:city'),         1) AS city,
                list_extract(map_extract(tags, 'addr:state'),        1) AS state,
                list_extract(map_extract(tags, 'building'),          1) AS building
            FROM ST_ReadOSM('{osm_pbf}')
            WHERE kind IN ('node', 'way')
              AND list_extract(map_extract(tags, 'addr:housenumber'), 1) IS NOT NULL
              AND list_extract(map_extract(tags, 'addr:street'),       1) IS NOT NULL
        """)

        print(f"  writing to {fqn}…")
        conn.execute(f"""
            INSERT INTO {fqn}
            SELECT
                a.id   AS osm_id,
                a.kind,
                a.housenumber,
                a.street,
                a.unit,
                a.zip_code,
                a.city,
                a.state,
                a.building,
                CASE WHEN a.kind = 'way' THEN p.centroid_lat ELSE a.lat END AS lat,
                CASE WHEN a.kind = 'way' THEN p.centroid_lon ELSE a.lon END AS lon,
                '{state}' AS state_fips
            FROM _addressed a
            LEFT JOIN {polys_fqn} p ON p.osm_id = a.id AND p.state_fips = '{state}'
            WHERE (a.kind = 'way'  AND p.centroid_lat IS NOT NULL)
               OR (a.kind = 'node' AND a.lat IS NOT NULL)
        """)

        by_kind = conn.execute(
            f"SELECT kind, count(*) AS n FROM {fqn} WHERE state_fips = ? GROUP BY 1 ORDER BY n DESC",
            [state],
        ).fetchall()
        print(f"  loaded {sum(n for _, n in by_kind):,} OSM addresses:")
        for kind, n in by_kind:
            print(f"    {kind:>4}: {n:,}")

    return TableRef(catalog=GEO_CATALOG, schema=OSM_SCHEMA, table=table, version=_current_version(conn))


# ---------------------------------------------------------------------------
# Node 3 – landuse=residential polygons (for geocode's `osm_complex` placement)
# ---------------------------------------------------------------------------


def osm_landuse_residential(
    osm_pbfs: dict[str, Path],
    osm_states_built: dict[str, set[str]],
    conn: duckdb.DuckDBPyConnection,
) -> TableRef:
    """Assembled `landuse=residential` polygons. Way-only — multipolygon
    relations are rare (~14 of ~13k state-wide) and skipped in v1.

    Geocoding places a voter whose OSM building is inside one at that
    building's centroid rather than projecting onto the blockface
    (`osm_complex`). Mappers draw these areas at every scale, from one
    housing complex to each city block.

    Incremental per state: skips states already loaded.
    """
    table = "landuse_residential"
    fqn = _ensure_state_table(conn, table, "landuse_id BIGINT, name VARCHAR, geom GEOMETRY")
    built = osm_states_built[table]

    for state, osm_pbf in osm_pbfs.items():
        if state in built:
            continue
        print(f"Loading landuse=residential ways from {osm_pbf.name}…")
        conn.execute(f"""
            CREATE OR REPLACE TEMP TABLE _landuse_res AS
            SELECT id, refs,
                   list_extract(map_extract(tags, 'name'), 1) AS name
            FROM ST_ReadOSM('{osm_pbf}') o
            WHERE kind = 'way'
              AND list_extract(map_extract(tags, 'landuse'), 1) = 'residential'
        """)

        print("  reading node positions for landuse refs…")
        conn.execute("""
            CREATE OR REPLACE TEMP TABLE _needed_node_ids AS
            SELECT DISTINCT u.ref_id AS id FROM _landuse_res, UNNEST(refs) AS u(ref_id)
        """)
        conn.execute(f"""
            CREATE OR REPLACE TEMP TABLE _landuse_node_pos AS
            SELECT o.id, o.lat, o.lon
            FROM ST_ReadOSM('{osm_pbf}') o
            JOIN _needed_node_ids n ON n.id = o.id
            WHERE o.kind = 'node'
        """)

        print("  assembling polygons (close-aware)…")
        conn.execute(f"""
            INSERT INTO {fqn}
            WITH ordered_pts AS (
                SELECT lr.id AS landuse_id, lr.name, u.idx, np.lat, np.lon
                FROM _landuse_res lr,
                     UNNEST(lr.refs) WITH ORDINALITY AS u(ref_id, idx)
                JOIN _landuse_node_pos np ON np.id = u.ref_id
            ),
            -- One list per way, sorted by its first field (the ref index), so
            -- points run in way order. `list()` with an ORDER BY buffers and
            -- sorts each group on its own, which doesn't fit for a state with
            -- hundreds of thousands of residential ways.
            agg AS (
                SELECT landuse_id, name, list_sort(list({{'idx': idx, 'lon': lon, 'lat': lat}})) AS pts
                FROM ordered_pts GROUP BY 1, 2
            ),
            closed AS (
                SELECT landuse_id, name,
                       CASE WHEN pts[1].lat = pts[-1].lat AND pts[1].lon = pts[-1].lon
                            THEN pts ELSE list_append(pts, pts[1]) END AS closed_pts
                FROM agg
            )
            SELECT landuse_id, name,
                   TRY_CAST(ST_MakePolygon(ST_MakeLine(list_transform(closed_pts, p -> ST_Point(p.lon, p.lat))))
                            AS GEOMETRY) AS geom,
                   '{state}' AS state_fips
            FROM closed
            WHERE len(closed_pts) >= 4
        """)

        total, named = conn.execute(f"SELECT count(*), count(name) FROM {fqn} WHERE state_fips = ?", [state]).fetchone()
        print(f"  loaded {total:,} landuse=residential polygons ({named:,} named)")

    return TableRef(catalog=GEO_CATALOG, schema=OSM_SCHEMA, table=table, version=_current_version(conn))


# ---------------------------------------------------------------------------
# Addressed OSM elements keyed for voter lookup. Rebuilt per state by every
# import that touches the state, consumed by refined_positions and
# osm_only_matches (see src/osm_lookup.py).
# ---------------------------------------------------------------------------


def osm_addresses_keyed(
    osm_addresses: TableRef,
    osm_landuse_residential: TableRef,
    address_tokens: TableRef,
    conn: duckdb.DuckDBPyConnection,
    geo_extent: GeoExtent | None = None,
) -> TableRef:
    """Every addressed OSM element with a street, keyed for voter lookup: one
    row per element, with or without a ZIP.

    Schema: (osm_id, kind, zip_code, canonical_key, housenumber,
             housenumber_norm, street, lat, lon, in_residential_complex)

    `canonical_key` tokenizes the OSM `street` (with STREET_REWRITES applied),
    expands it with every `address_tokens` equivalency group it touches, and
    sorts and `|`-joins the result; every token participates. Voters derive
    the same key from their matched blockface. `housenumber_norm` strips
    leading zeros after hyphens, then hyphens (the voter-side normalization).
    `in_residential_complex` is true when the element's point falls inside a
    landuse=residential polygon.

    Rebuilt per state (`geo_tables.replace_state_rows`) by every import that
    touches the state, so changes to STREET_REWRITES or address_tokens take
    effect on a state's next import. Other states' rows are untouched.
    """
    table = "addresses_keyed"
    fqn = _fqn(table)
    _ensure_schema(conn)

    print("Keying OSM addresses…")
    t0 = time.time()

    osm = osm_addresses.fqn
    tok = address_tokens.fqn
    res = osm_landuse_residential.fqn

    for state in states_to_build(conn, osm, geo_extent):
        # STREET_REWRITES (see src/addressing.py) normalize OSM's surface
        # form toward TIGER's before tokenizing.
        conn.execute(f"""
            CREATE OR REPLACE TEMP TABLE _ak_raw_tokens AS
            SELECT
                osm_id, kind, housenumber, zip_code, lat, lon, street,
                {tokenize_street_sql(street_rewrite_sql("street"))} AS raw_tokens
            FROM {osm}
            WHERE state_fips = '{state}'
              AND street IS NOT NULL
        """)
        # Inverted-index equivalency expansion: explode raw_tokens to
        # (element, token) and address_tokens groups to (group_array, token),
        # equi-join on token, dedupe by (element, group_array), then flatten
        # the matched group arrays into `extra`. Elements are (osm_id, kind):
        # OSM numbers nodes and ways separately, so an id alone can name two.
        replace_state_rows(
            conn,
            fqn,
            state,
            f"""
            WITH b_tok AS (
                SELECT osm_id, kind, t
                FROM _ak_raw_tokens, UNNEST(raw_tokens) AS u(t)
            ),
            g_tok AS (
                SELECT equivalent_tokens, t
                FROM {tok}, UNNEST(equivalent_tokens) AS u(t)
            ),
            matched AS (
                SELECT DISTINCT b.osm_id, b.kind, g.equivalent_tokens
                FROM b_tok b JOIN g_tok g ON g.t = b.t
            ),
            extras AS (
                SELECT osm_id, kind, flatten(list(equivalent_tokens)) AS extra
                FROM matched
                GROUP BY osm_id, kind
            ),
            keyed AS (
                SELECT
                    b.osm_id, b.kind, b.zip_code, b.housenumber, b.street, b.lat, b.lon,
                    {canonical_key_sql("list_distinct(list_concat(b.raw_tokens, COALESCE(e.extra, [])))")}
                        AS canonical_key,
                    {housenumber_norm_sql("b.housenumber")} AS housenumber_norm
                FROM _ak_raw_tokens b LEFT JOIN extras e USING (osm_id, kind)
            ),
            -- A one-shot spatial semi-join rather than a per-row correlated
            -- EXISTS, so DuckDB's spatial bbox pre-filter applies.
            in_complex AS (
                SELECT DISTINCT k.osm_id, k.kind
                FROM keyed k
                JOIN {res} r
                  ON r.state_fips = '{state}'
                 AND ST_Contains(r.geom, ST_Point(k.lon, k.lat))
            )
            SELECT k.osm_id, k.kind, k.zip_code, k.canonical_key, k.housenumber,
                   k.housenumber_norm, k.street, k.lat, k.lon,
                   c.osm_id IS NOT NULL AS in_residential_complex,
                   '{state}' AS state_fips
            FROM keyed k
            LEFT JOIN in_complex c USING (osm_id, kind)
            WHERE k.canonical_key != ''
            """,
        )
    n = conn.execute(f"SELECT count(*) FROM {fqn}").fetchone()[0]
    print(f"  {n:,} OSM addresses keyed in {time.time() - t0:.1f}s")

    return TableRef(catalog=GEO_CATALOG, schema=OSM_SCHEMA, table=table, version=_current_version(conn))
