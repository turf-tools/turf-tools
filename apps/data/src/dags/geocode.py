"""Assign lat/lon coordinates to voters.

Takes voters from `matching.py` (`persons_best_match`) and OSM address
data from `osm.py` (`osm_addresses_keyed`, looked up as `src/osm_lookup.py`
describes) and produces a per-voter position. Two mutually-exclusive paths;
`assembly.py` unions them.

- `refined_positions` — for TIGER-matched voters. Project the OSM
  building centroid onto the matched blockface (or use the OSM
  centroid directly when the projection clamps or the building sits
  inside a residential complex).

- `osm_only_matches` — for TIGER-miss voters. Look the voter up
  directly in OSM and snap them to the nearest blockface in their zip
  for downstream grouping.

`position_source` values, in priority order:

  - `osm_matched`     — TIGER + OSM, projected onto the matched blockface
  - `osm_complex`     — OSM centroid (voter inside a residential complex)
  - `osm_off_segment` — OSM centroid (projection clamps off the matched blockface)
  - `tiger_only`      — TIGER blockface, rank-based fallback (no OSM)
  - `osm_only`        — TIGER-miss voter rescued via direct OSM lookup
"""

import time

import duckdb
from src.addressing import (
    GENERIC_STREET_TOKENS,
    canonical_key_sql,
    housenumber_display_sql,
    housenumber_norm_sql,
    ordinal_tokens_sql,
    street_rewrite_sql,
    tokenize_street_sql,
)
from src.geo_tables import scoped
from src.models import GeoExtent, TableRef
from src.osm_lookup import NEARBY_MATCH_M, zip_lookup_sql
from src.projection import utm_crs_sql
from src.tables import PERSON_CATALOG, ensure_schema, table_fqn


def _current_version(conn: duckdb.DuckDBPyConnection) -> int:
    return conn.sql(f"FROM {PERSON_CATALOG}.current_snapshot()").fetchone()[0]


# Geometric constants for road-projected positioning (metres, in the blockface's UTM zone).
#
# `MIN_BUILDING_SPACING_M` — minimum desired along-line distance between
# distinct buildings on the same blockface side. The shove logic tries to
# keep adjacent buildings at least this far apart along the road.
MIN_BUILDING_SPACING_M = 4.0

# `ROAD_OFFSET_M` — perpendicular offset from the blockface centerline to
# the rendered voter position. Puts the dot off the road on the side the
# building is on, rather than on the road itself.
ROAD_OFFSET_M = 7.0


# ---------------------------------------------------------------------------
# Node 1 – per-voter refined position (TIGER + OSM)
# ---------------------------------------------------------------------------


def refined_positions(
    persons_best_match: TableRef,
    persons_decomposed: TableRef,
    blockface_final: TableRef,
    osm_addresses_keyed: TableRef,
    schema: str,
    conn: duckdb.DuckDBPyConnection,
    geo_extent: GeoExtent | None = None,
) -> TableRef:
    """Per-voter (latitude, longitude, position_source, osm_street,
    osm_housenumber, osm_id, osm_kind, osm_key).

    Position rule:
      1. Match the voter to an OSM address by exact
         `(zip5, canonical_key, housenumber)`, picking the way variant
         over a node variant when both exist (way = building polygon
         centroid; node = doorway). A voter with no match in their ZIP
         takes the address with their `(canonical_key, housenumber)`
         nearest their matched blockface, within `NEARBY_MATCH_M` and
         whatever its ZIP (see `src/osm_lookup.py`). A voter still
         unmatched takes an OSM address with their house number whose
         street is one word of their TIGER street's name (`Esplanade` for
         `Esplanade Ave`), within `NEARBY_MATCH_M` of their blockface, when
         no other road with that word lies within `NEARBY_MATCH_M` of it.
      2. If matched AND the building centroid is inside an OSM
         `landuse=residential` polygon (large residential complexes
         where individual buildings sit well off any road), use the
         OSM centroid directly — no road projection, no perpendicular
         offset.
      3. Else if matched AND the OSM centroid projects strictly onto
         the matched TIGER blockface (`osm_frac ∈ (0, 1)`):
         `fraction = ST_LineLocatePoint(blockface, OSM)` projects the
         OSM-known building centroid onto the TIGER blockface for an
         along-road position.
      4. Else if matched but the projection *clamps*
         (`osm_frac = 0.0 or 1.0` — the OSM building is geometrically
         beyond the blockface's endpoints, typically because TIGER's
         address range exceeds its physical geometry): use the OSM
         centroid directly. This avoids snapping voters to the wrong
         end of a too-short blockface.
      5. Else (no OSM match): `fraction = rank / (max_rank + 1)` via
         DENSE_RANK ordering by (prefix, housenumber, half_code),
         measured from the end where the side's TIGER range starts —
         the line's far end when its numbers fall along it.
      6. Road-projected positions (cases 3 and 5) get a perpendicular
         offset (`ROAD_OFFSET_M`) and a 1D shove so distinct buildings
         stay ≥ `MIN_BUILDING_SPACING_M` apart.

    `position_source` is one of:
      - `osm_complex`     — OSM centroid, inside a residential complex
      - `osm_matched`     — fraction from OSM projection onto the blockface
      - `osm_off_segment` — OSM centroid (projection clamped on matched blockface)
      - `tiger_only`      — fraction from DENSE_RANK fallback

    The matched OSM record (`osm_id`, `osm_kind`), its street and house
    number, and its street key (`osm_key`) are carried through for
    `canonical_addresses`, which gives each OSM building one address.

    Non-incremental: drops + recreates every run. DENSE_RANK is a
    window over the full blockface, so new voters would shift everyone
    else's rank.
    """
    table_suffix = "refined_positions"
    ensure_schema(conn, schema)
    fqn = table_fqn(schema, table_suffix)

    pbm = persons_best_match.fqn
    pd_ = persons_decomposed.fqn
    bf_ = scoped(blockface_final.fqn, geo_extent)
    oak = scoped(osm_addresses_keyed.fqn, geo_extent)

    conn.execute(f"DROP TABLE IF EXISTS {fqn}")

    print("Refining voter positions…")
    t0 = time.time()
    # Dedup blockface_final to one row per (blockface_id, prefix). The
    # prefix bucket matters: a single TIGER line can carry multiple
    # address ranges with different prefixes (Queens hyphen-prefix
    # blocks), and those ranges sometimes correspond to *different
    # streets* (e.g. "Astoria Blvd" and "Astoria Blvd S" share a TIGER
    # line). Keying dedup on `blockface_id` alone non-deterministically
    # picked a row from the wrong sibling street, producing the wrong
    # `street_tokens_lookup` and silently routing voters off the OSM
    # lookup.
    #
    # ORDER BY trails out to zip_code so zip-boundary blockfaces (one
    # physical face, two zip rows, same full_name and tokens) resolve
    # deterministically too.
    conn.execute(f"""
        CREATE OR REPLACE TEMP TABLE _bf_for_voters AS
        SELECT DISTINCT ON (blockface_id, COALESCE(house_num_prefix, ''))
            blockface_id,
            COALESCE(house_num_prefix, '') AS house_num_prefix,
            street_tokens_lookup,
            utm_crs
        FROM {bf_}
        WHERE geom IS NOT NULL
        ORDER BY blockface_id, COALESCE(house_num_prefix, ''),
                 from_house_num, to_house_num, zip_code
    """)
    hn_display = housenumber_display_sql("d.house_num_prefix", "d.house_number", "d.house_num_suffix", "d.half_code")
    conn.execute(f"""
        CREATE OR REPLACE TEMP TABLE _voter_keyed AS
        SELECT
            m.external_id, m.blockface_id, m.geom AS bf_geom, m.side AS bf_side,
            m.tiger_line_id,
            m.person_house_number,
            -- TIGER draws a line in either direction; a range whose numbers
            -- fall along it (from > to) runs from the line's far end.
            m.from_house_num > m.to_house_num AS bf_descending,
            COALESCE(d.half_code, '') AS half_code,
            COALESCE(d.house_num_prefix, '') AS house_num_prefix,
            COALESCE(d.house_num_suffix, '') AS house_num_suffix,
            d.zip5,
            {canonical_key_sql("b.street_tokens_lookup")} AS canonical_key,
            {hn_display} AS housenumber_str,
            {housenumber_norm_sql(hn_display)} AS housenumber_norm,
            b.utm_crs AS crs
        FROM {pbm} m
        JOIN {pd_} d ON d.external_id = m.external_id
        JOIN _bf_for_voters b
            ON b.blockface_id = m.blockface_id
           AND b.house_num_prefix = COALESCE(m.house_num_prefix, '')
    """)

    # Hash join on (zip, canonical_key, housenumber_norm) — strict equality.
    # When the voter has a half_code, the joined OSM housenumber must also
    # carry that suffix; OSM rarely tags half-codes, so half-coded voters
    # mostly fall back to the DENSE_RANK ramp (which orders by half_code,
    # so 47 and 47-1/2 still get distinct positions).
    conn.execute(f"""
        CREATE OR REPLACE TEMP TABLE _voter_by_zip AS
        SELECT v.*, o.osm_lat, o.osm_lon,
               o.street AS osm_street,
               o.housenumber AS osm_housenumber,
               o.osm_id, o.kind AS osm_kind,
               COALESCE(o.in_residential_complex, false) AS in_complex
        FROM _voter_keyed v
        LEFT JOIN ({zip_lookup_sql(oak)}) o
          ON o.zip_code         = v.zip5
         AND o.canonical_key    = v.canonical_key
         AND o.housenumber_norm = v.housenumber_norm
    """)
    # A voter the ZIP lookup misses takes the address with their key nearest
    # their matched blockface, measured in the blockface's UTM zone.
    conn.execute(f"""
        CREATE OR REPLACE TEMP TABLE _voter_nearby AS
        WITH missed AS (
            SELECT external_id, canonical_key, housenumber_norm, crs,
                   ST_Transform(bf_geom, 'OGC:CRS84', crs) AS bf_m
            FROM _voter_by_zip
            WHERE osm_lat IS NULL AND canonical_key != ''
        ),
        candidates AS (
            SELECT m.external_id, a.osm_id, a.kind, a.lat, a.lon, a.street, a.housenumber,
                   a.in_residential_complex,
                   ST_Distance(m.bf_m, ST_Transform(ST_Point(a.lon, a.lat), 'OGC:CRS84', m.crs)) AS d_m
            FROM missed m
            JOIN {oak} a
              ON a.canonical_key    = m.canonical_key
             AND a.housenumber_norm = m.housenumber_norm
        )
        SELECT external_id, lat AS osm_lat, lon AS osm_lon, street AS osm_street,
               housenumber AS osm_housenumber, osm_id, kind AS osm_kind,
               in_residential_complex AS in_complex
        FROM (
            SELECT *, ROW_NUMBER() OVER (PARTITION BY external_id ORDER BY d_m, osm_id) AS rn
            FROM candidates
            WHERE d_m <= {NEARBY_MATCH_M}
        )
        WHERE rn = 1
    """)
    # A voter still unmatched takes an OSM address whose street is one word
    # of their TIGER street's name, with their house number, near their
    # blockface, unless another road with that word is near it too: names
    # on the voter's own TIGER line are their road.
    generic = "[" + ", ".join(f"'{t}'" for t in GENERIC_STREET_TOKENS) + "]"
    conn.execute(f"""
        CREATE OR REPLACE TEMP TABLE _voter_one_word AS
        WITH missed AS (
            SELECT z.external_id, z.tiger_line_id, z.housenumber_norm, z.crs,
                   ST_Transform(z.bf_geom, 'OGC:CRS84', z.crs) AS bf_m,
                   u.word
            FROM _voter_by_zip z,
                 UNNEST(string_split(z.canonical_key, '|')) AS u(word)
            WHERE z.osm_lat IS NULL
              AND z.canonical_key LIKE '%|%'
              AND z.external_id NOT IN (SELECT external_id FROM _voter_nearby)
              AND NOT list_contains({generic}, u.word)
        ),
        candidates AS (
            SELECT m.external_id, m.tiger_line_id, m.crs, m.word,
                   a.osm_id, a.kind, a.lat, a.lon, a.street, a.housenumber, a.in_residential_complex,
                   ST_Distance(m.bf_m, ST_Transform(ST_Point(a.lon, a.lat), 'OGC:CRS84', m.crs)) AS d_m
            FROM missed m
            JOIN {oak} a
              ON a.canonical_key    = m.word
             AND a.housenumber_norm = m.housenumber_norm
        ),
        near AS (SELECT * FROM candidates WHERE d_m <= {NEARBY_MATCH_M}),
        own_names AS (
            SELECT tiger_line_id, list(DISTINCT full_name) AS names
            FROM {bf_}
            WHERE tiger_line_id IN (SELECT DISTINCT tiger_line_id FROM near)
            GROUP BY 1
        ),
        word_roads AS (
            SELECT full_name, street_tokens_lookup, geom
            FROM {bf_}
            WHERE list_has_any(street_tokens_lookup, (SELECT list(DISTINCT word) FROM near))
        ),
        other_road AS (
            SELECT DISTINCT n.external_id, n.osm_id
            FROM near n
            JOIN own_names o USING (tiger_line_id)
            JOIN word_roads b
              ON list_contains(b.street_tokens_lookup, n.word)
             AND n.lon BETWEEN ST_XMin(b.geom) - 0.003 AND ST_XMax(b.geom) + 0.003
             AND n.lat BETWEEN ST_YMin(b.geom) - 0.003 AND ST_YMax(b.geom) + 0.003
            WHERE NOT list_contains(o.names, b.full_name)
              AND ST_Distance(
                    ST_Transform(b.geom, 'OGC:CRS84', n.crs),
                    ST_Transform(ST_Point(n.lon, n.lat), 'OGC:CRS84', n.crs)
                  ) <= {NEARBY_MATCH_M}
        )
        SELECT external_id, lat AS osm_lat, lon AS osm_lon, street AS osm_street,
               housenumber AS osm_housenumber, osm_id, kind AS osm_kind,
               in_residential_complex AS in_complex
        FROM (
            SELECT *, ROW_NUMBER() OVER (PARTITION BY external_id ORDER BY d_m, osm_id) AS rn
            FROM near
            ANTI JOIN other_road USING (external_id, osm_id)
        )
        WHERE rn = 1
    """)
    conn.execute("""
        CREATE OR REPLACE TEMP TABLE _voter_with_osm AS
        SELECT z.* REPLACE (
                   COALESCE(z.osm_lat, n.osm_lat, w.osm_lat) AS osm_lat,
                   COALESCE(z.osm_lon, n.osm_lon, w.osm_lon) AS osm_lon,
                   CASE WHEN z.osm_lat IS NOT NULL THEN z.osm_street
                        WHEN n.osm_lat IS NOT NULL THEN n.osm_street ELSE w.osm_street END AS osm_street,
                   CASE WHEN z.osm_lat IS NOT NULL THEN z.osm_housenumber
                        WHEN n.osm_lat IS NOT NULL THEN n.osm_housenumber ELSE w.osm_housenumber END
                       AS osm_housenumber,
                   CASE WHEN z.osm_lat IS NOT NULL THEN z.osm_id
                        WHEN n.osm_lat IS NOT NULL THEN n.osm_id ELSE w.osm_id END AS osm_id,
                   CASE WHEN z.osm_lat IS NOT NULL THEN z.osm_kind
                        WHEN n.osm_lat IS NOT NULL THEN n.osm_kind ELSE w.osm_kind END AS osm_kind,
                   CASE WHEN z.osm_lat IS NOT NULL THEN z.in_complex
                        WHEN n.osm_lat IS NOT NULL THEN COALESCE(n.in_complex, false)
                        ELSE COALESCE(w.in_complex, false) END AS in_complex
               )
        FROM _voter_by_zip z
        LEFT JOIN _voter_nearby n USING (external_id)
        LEFT JOIN _voter_one_word w USING (external_id)
    """)
    n_by_zip, n_nearby, n_one_word, n_total = conn.execute("""
        SELECT (SELECT count(*) FROM _voter_by_zip WHERE osm_lat IS NOT NULL),
               (SELECT count(*) FROM _voter_nearby),
               (SELECT count(*) FROM _voter_one_word),
               (SELECT count(*) FROM _voter_with_osm)
    """).fetchone()
    n_matched = n_by_zip + n_nearby + n_one_word
    print(
        f"  {n_matched:,}/{n_total:,} voters got an OSM match "
        f"({100.0 * n_matched / max(n_total, 1):.1f}%; {n_nearby:,} by location, ZIP aside; "
        f"{n_one_word:,} by a one-word street) in {time.time() - t0:.1f}s"
    )

    print("  computing fractions + final positions…")
    t0 = time.time()
    # All math in the blockface's UTM zone (`crs`). ST_LineLocatePoint in
    # geographic degrees gives a non-perpendicular foot on non-cardinal
    # streets — the rotated grid skews along-street by up to ~20% of the
    # perpendicular offset.
    conn.execute(f"""
        CREATE TABLE {fqn} AS
        -- Pre-compute the UTM-transformed geometry and OSM projection
        -- fraction once per voter. Doing this up-front lets us route
        -- clamping-OSM voters to the OSM-centroid branch before they
        -- enter the projection/shove pipeline.
        WITH voter_geo AS (
            SELECT
                external_id, blockface_id, bf_side, tiger_line_id,
                house_num_prefix, person_house_number, house_num_suffix, half_code, bf_descending,
                osm_lat, osm_lon, osm_street, osm_housenumber, osm_id, osm_kind,
                canonical_key, in_complex, crs,
                ST_Transform(bf_geom, 'OGC:CRS84', crs) AS bf_m,
                CASE WHEN osm_lat IS NOT NULL
                     THEN ST_Transform(ST_Point(osm_lon, osm_lat), 'OGC:CRS84', crs)
                     ELSE NULL
                END AS osm_pt_m
            FROM _voter_with_osm
        ),
        with_osm_frac AS (
            SELECT *,
                CASE WHEN osm_pt_m IS NOT NULL
                     THEN ST_LineLocatePoint(bf_m, osm_pt_m)
                     ELSE NULL
                END AS osm_frac
            FROM voter_geo
        ),
        -- Voters going through the projection/shove path: NOT
        -- in_complex AND NOT off-segment-clamped. The clamped-with-OSM
        -- voters are routed to the OSM-centroid branch in the final
        -- UNION below — projecting them onto a blockface whose
        -- geometry doesn't span their OSM building would land them at
        -- a wrong endpoint of a too-short TIGER segment.
        ranked AS (
            -- Partition by (tiger_line_id, bf_side) so all voters on
            -- one physical road side share a ranking partition, even
            -- when TIGER splits the side into multiple addrfeat rows
            -- (hyphen-prefix address ranges on the same line).
            -- Ordering by (prefix, house_number, suffix, half_code) puts
            -- each prefix-block's voters in a contiguous chunk of the line,
            -- with 243A before 243B.
            -- For the common case of one prefix per (tlid, side), this
            -- is equivalent to partitioning by blockface_id.
            SELECT *,
                DENSE_RANK() OVER (
                    PARTITION BY tiger_line_id, bf_side
                    ORDER BY house_num_prefix, person_house_number, house_num_suffix, half_code
                ) AS house_rank
            FROM with_osm_frac
            WHERE NOT in_complex
              AND NOT (osm_lat IS NOT NULL
                       AND (osm_frac = 0.0 OR osm_frac = 1.0))
        ),
        fracced AS (
            SELECT *,
                MAX(house_rank) OVER (PARTITION BY tiger_line_id, bf_side) AS max_rank,
                -- A side whose ranges mostly descend along the line ramps
                -- from its far end, so house numbers run the way TIGER says.
                AVG(bf_descending::INT) OVER (PARTITION BY tiger_line_id, bf_side) > 0.5
                    AS side_descending
            FROM ranked
        ),
        with_frac AS (
            SELECT external_id, blockface_id, bf_side, tiger_line_id, bf_m, crs,
                house_rank, side_descending,
                CASE WHEN osm_frac > 0.0 AND osm_frac < 1.0
                     THEN 'osm_matched' ELSE 'tiger_only'
                END AS position_source,
                LEAST(GREATEST(
                    CASE WHEN osm_frac > 0.0 AND osm_frac < 1.0
                         THEN osm_frac
                         WHEN side_descending
                         THEN 1.0 - house_rank::DOUBLE / (1 + max_rank)
                         ELSE house_rank::DOUBLE / (1 + max_rank)
                    END,
                    0.05
                ), 0.95) AS frac
            FROM fracced
        ),
        shoved AS (
            -- 1D shove in building space: keep distinct buildings on
            -- the same blockface side at least MIN_BUILDING_SPACING_M
            -- apart along the line. DENSE_RANK groups voters that
            -- share a (frac, house_rank) into one slot so apartment
            -- buildings stay anchored. The house_rank tiebreak keeps
            -- two distinct buildings whose OSM projections coincide
            -- at the same frac from collapsing onto a single point.
            -- sep_frac shrinks when more buildings exist than fit at
            -- the minimum spacing — overflow distributes evenly along
            -- the line instead of piling at the 0.95 cap. The
            -- backward cap (0.95 - (n_buildings - rn) * sep_frac)
            -- prevents buildings clustered near the end of a
            -- blockface from all piling at 0.95 when the forward
            -- pass overshoots.
            SELECT external_id, bf_side, bf_m, crs, position_source,
                LEAST(GREATEST(
                    LEAST(
                        MAX(frac - rn * sep_frac)
                            OVER (PARTITION BY tiger_line_id, bf_side
                                  ORDER BY rn)
                          + rn * sep_frac,
                        0.95 - (n_buildings - rn) * sep_frac
                    ),
                    0.05
                ), 0.95) AS frac
            FROM (
                SELECT *,
                    LEAST({MIN_BUILDING_SPACING_M},
                          0.9 * bf_len_m / GREATEST(n_buildings, 1))
                      / NULLIF(bf_len_m, 0) AS sep_frac
                FROM (
                    SELECT *,
                        MAX(rn) OVER (PARTITION BY tiger_line_id, bf_side)
                            AS n_buildings
                    FROM (
                        SELECT *,
                            DENSE_RANK() OVER (PARTITION BY tiger_line_id,
                                                            bf_side
                                               ORDER BY frac,
                                                        CASE WHEN side_descending
                                                             THEN -house_rank
                                                             ELSE house_rank END) AS rn,
                            ST_Length(bf_m) AS bf_len_m
                        FROM with_frac
                    )
                )
            )
        ),
        offset_geom AS (
            SELECT external_id, bf_side, crs, position_source,
                ST_LineInterpolatePoint(bf_m, frac) AS pt_m,
                ST_X(ST_LineInterpolatePoint(bf_m, LEAST(frac + 0.01, 1.0)))
                  - ST_X(ST_LineInterpolatePoint(bf_m, frac)) AS dx_m,
                ST_Y(ST_LineInterpolatePoint(bf_m, LEAST(frac + 0.01, 1.0)))
                  - ST_Y(ST_LineInterpolatePoint(bf_m, frac)) AS dy_m
            FROM shoved
        ),
        final_geom AS (
            SELECT external_id, position_source,
                ST_Transform(
                  CASE WHEN sqrt(dx_m * dx_m + dy_m * dy_m) > 0 THEN
                    ST_Translate(pt_m,
                      {ROAD_OFFSET_M} * CASE WHEN bf_side = 'left' THEN -dy_m ELSE  dy_m END
                            / sqrt(dx_m * dx_m + dy_m * dy_m),
                      {ROAD_OFFSET_M} * CASE WHEN bf_side = 'left' THEN  dx_m ELSE -dx_m END
                            / sqrt(dx_m * dx_m + dy_m * dy_m)
                    )
                  ELSE pt_m
                  END,
                  crs, 'OGC:CRS84'
                ) AS pt_4326
            FROM offset_geom
        )
        SELECT f.external_id,
               ST_Y(f.pt_4326) AS latitude,
               ST_X(f.pt_4326) AS longitude,
               f.position_source,
               v.osm_street,
               v.osm_housenumber,
               v.osm_id,
               v.osm_kind,
               CASE WHEN v.osm_id IS NOT NULL THEN v.canonical_key END AS osm_key
        FROM final_geom f
        LEFT JOIN _voter_with_osm v ON v.external_id = f.external_id
        UNION ALL
        -- in_complex: OSM centroid for voters inside a
        -- landuse=residential polygon. Buildings in those polygons
        -- typically don't have a meaningful relationship to a road
        -- edge, so we don't project.
        SELECT external_id,
               osm_lat  AS latitude,
               osm_lon  AS longitude,
               'osm_complex' AS position_source,
               osm_street,
               osm_housenumber,
               osm_id,
               osm_kind,
               canonical_key AS osm_key
        FROM _voter_with_osm
        WHERE in_complex
        UNION ALL
        -- osm_off_segment: OSM centroid for voters whose OSM building
        -- centroid projects strictly outside the matched TIGER
        -- blockface's geometry (osm_frac clamps to 0.0 or 1.0). Happens
        -- when TIGER's address range claims more houses than the
        -- physical line can hold. Snapping to the clamp endpoint would
        -- put the voter at the wrong end of the wrong segment; using
        -- the OSM centroid places them at their actual building.
        SELECT vof.external_id,
               vof.osm_lat AS latitude,
               vof.osm_lon AS longitude,
               'osm_off_segment' AS position_source,
               vof.osm_street,
               vof.osm_housenumber,
               vof.osm_id,
               vof.osm_kind,
               vof.canonical_key AS osm_key
        FROM with_osm_frac vof
        WHERE NOT vof.in_complex
          AND vof.osm_lat IS NOT NULL
          AND (vof.osm_frac = 0.0 OR vof.osm_frac = 1.0)
    """)
    print(f"  done in {time.time() - t0:.1f}s")

    return TableRef(
        catalog=PERSON_CATALOG,
        schema=schema,
        table=table_suffix,
        version=_current_version(conn),
    )


# ---------------------------------------------------------------------------
# Node 2 – OSM-only matches for voters TIGER couldn't place
# ---------------------------------------------------------------------------


def osm_only_matches(
    persons_decomposed: TableRef,
    persons_best_match: TableRef,
    osm_addresses_keyed: TableRef,
    blockface_final: TableRef,
    address_tokens: TableRef,
    schema: str,
    conn: duckdb.DuckDBPyConnection,
    geo_extent: GeoExtent | None = None,
) -> TableRef:
    """Voters TIGER couldn't match, rescued by direct OSM lookup.

    For each voter without a `persons_best_match` row, derive a
    canonical_key from their raw address (same STREET_REWRITES +
    equivalency expansion as the OSM side), look it up in
    `osm_addresses_keyed` by ZIP to find their building (and, when that
    finds nothing, again with bare street numbers read as ordinals:
    "WEST 127 STREET" as "West 127th Street"), then snap to the
    nearest blockface in the same zip5 for downstream consumers that
    need a `blockface_id` (e.g. turf assignment).

    Schema: (external_id, latitude, longitude, osm_street, osm_housenumber,
             osm_id, osm_kind, osm_key, blockface_id, snap_distance_m).

    The snap is informational — `snap_distance_m` reports how far the
    voter is from their associated blockface. Large distances just mean
    the building isn't directly on a street (residential complexes
    where buildings sit set back from any road); the blockface_id is
    still useful for grouping.

    Non-incremental: drops + recreates every run.
    """
    table_suffix = "osm_only_matches"
    ensure_schema(conn, schema)
    fqn = table_fqn(schema, table_suffix)

    pd_ = persons_decomposed.fqn
    pbm = persons_best_match.fqn
    oak = scoped(osm_addresses_keyed.fqn, geo_extent)
    bf_ = scoped(blockface_final.fqn, geo_extent)
    tok = address_tokens.fqn

    conn.execute(f"DROP TABLE IF EXISTS {fqn}")

    print("Rescuing TIGER-miss voters via OSM lookup…")
    t0 = time.time()

    # Step 1: keyed TIGER-miss voters. Each gets a second key that also reads
    # bare street numbers as ordinals, for streets the voter file writes
    # without them ("WEST 127 STREET" vs OSM's "West 127th Street").
    hn_display = housenumber_display_sql("d.house_num_prefix", "d.house_number", "d.house_num_suffix", "d.half_code")
    conn.execute(f"""
        CREATE OR REPLACE TEMP TABLE _miss_raw AS
        SELECT d.external_id, d.zip5,
            {street_rewrite_sql("d.street_name_raw")} AS street_norm,
            {housenumber_norm_sql(hn_display)} AS housenumber_norm
        FROM {pd_} d
        WHERE d.external_id NOT IN (SELECT external_id FROM {pbm})
          AND d.street_name_raw IS NOT NULL
    """)
    conn.execute(f"""
        CREATE OR REPLACE TEMP TABLE _miss_keyed AS
        WITH tokens AS (
            SELECT external_id, zip5, housenumber_norm, raw_tokens,
                list_distinct(list_concat(raw_tokens, {ordinal_tokens_sql("raw_tokens")})) AS ordinal_tokens
            FROM (
                SELECT external_id, zip5, housenumber_norm,
                    {tokenize_street_sql("street_norm")} AS raw_tokens
                FROM _miss_raw
            )
        ),
        extras AS (
            SELECT b.external_id, flatten(list(t.equivalent_tokens)) AS extra
            FROM tokens b
            JOIN {tok} t ON len(list_intersect(b.raw_tokens, t.equivalent_tokens)) > 0
            GROUP BY b.external_id
        ),
        ordinal_extras AS (
            SELECT b.external_id, flatten(list(t.equivalent_tokens)) AS extra
            FROM tokens b
            JOIN {tok} t ON len(list_intersect(b.ordinal_tokens, t.equivalent_tokens)) > 0
            GROUP BY b.external_id
        ),
        combined AS (
            SELECT b.external_id, b.zip5, b.housenumber_norm,
                list_distinct(list_concat(b.raw_tokens, COALESCE(e.extra, []))) AS expanded,
                list_distinct(list_concat(b.ordinal_tokens, COALESCE(oe.extra, []))) AS ordinal_expanded
            FROM tokens b
            LEFT JOIN extras e USING (external_id)
            LEFT JOIN ordinal_extras oe USING (external_id)
        )
        SELECT external_id, zip5, housenumber_norm,
            {canonical_key_sql("expanded")} AS canonical_key,
            {canonical_key_sql("ordinal_expanded")} AS ordinal_key
        FROM combined
    """)
    n_miss = conn.execute("SELECT count(*) FROM _miss_keyed").fetchone()[0]
    print(f"  {n_miss:,} TIGER-miss voters keyed in {time.time() - t0:.1f}s")

    # Step 2: lookup each in OSM, by the voter's key first and the ordinal
    # key only for voters the first finds nothing for.
    print("  joining to osm_addresses_keyed…")
    t0 = time.time()
    conn.execute(f"""
        CREATE OR REPLACE TEMP TABLE _miss_with_osm AS
        WITH lookup AS ({zip_lookup_sql(oak)}),
        found AS (
            SELECT v.external_id, v.zip5, o.*, 1 AS attempt
            FROM _miss_keyed v
            JOIN lookup o
              ON o.zip_code         = v.zip5
             AND o.canonical_key    = v.canonical_key
             AND o.housenumber_norm = v.housenumber_norm
            WHERE v.canonical_key != ''
            UNION ALL
            SELECT v.external_id, v.zip5, o.*, 2 AS attempt
            FROM _miss_keyed v
            JOIN lookup o
              ON o.zip_code         = v.zip5
             AND o.canonical_key    = v.ordinal_key
             AND o.housenumber_norm = v.housenumber_norm
            WHERE v.ordinal_key != v.canonical_key
        )
        SELECT external_id, zip5, attempt,
               osm_lat AS latitude, osm_lon AS longitude,
               street  AS osm_street,
               housenumber AS osm_housenumber,
               osm_id, kind AS osm_kind,
               canonical_key AS osm_key
        FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY external_id ORDER BY attempt) AS rn FROM found)
        WHERE rn = 1
    """)
    n_osm, n_ordinal = conn.execute(
        "SELECT count(*), count(*) FILTER (WHERE attempt = 2) FROM _miss_with_osm"
    ).fetchone()
    print(f"  {n_osm:,} matched to OSM ({n_ordinal:,} reading street numbers as ordinals) in {time.time() - t0:.1f}s")

    # Step 3: snap each matched voter to nearest blockface in same zip.
    # Many osm_only voters live in the same building (same osm_lat,
    # osm_lon) — apartment blocks especially. Dedupe to distinct
    # (zip, lat, lon), snap each location once, then join back. Cuts
    # the spatial work by 10-50× on dense urban data.
    print("  snapping to nearest blockface in zip…")
    t0 = time.time()
    conn.execute(f"""
        CREATE TABLE {fqn} AS
        WITH distinct_locs AS (
            SELECT zip5, latitude, longitude, {utm_crs_sql("longitude")} AS crs
            FROM (SELECT DISTINCT zip5, latitude, longitude FROM _miss_with_osm)
        ),
        candidates AS (
            SELECT v.zip5, v.latitude, v.longitude,
                   b.blockface_id,
                   ST_Distance(
                       ST_Transform(b.geom, 'OGC:CRS84', v.crs),
                       ST_Transform(ST_Point(v.longitude, v.latitude), 'OGC:CRS84', v.crs)
                   ) AS d_m
            FROM distinct_locs v
            JOIN {bf_} b ON b.zip_code = v.zip5
        ),
        loc_snaps AS (
            SELECT DISTINCT ON (zip5, latitude, longitude)
                   zip5, latitude, longitude, blockface_id, d_m AS snap_distance_m
            FROM candidates
            -- blockface_id tiebreak so equidistant blockfaces resolve
            -- deterministically; without it the chosen blockface_id can
            -- vary between runs.
            ORDER BY zip5, latitude, longitude, d_m, blockface_id
        ),
        -- A street's two sides share one line, so distance alone always
        -- ties them; take the side of the line the building sits on
        -- (TIGER left/right follow the line's digitized direction), or the
        -- snapped side when the zip has no blockface on the other.
        lines AS (
            SELECT blockface_id, ANY_VALUE(tiger_line_id) AS tiger_line_id,
                   ANY_VALUE(ST_Transform(geom, 'OGC:CRS84', utm_crs)) AS line_m,
                   ANY_VALUE(utm_crs) AS crs
            FROM {bf_}
            WHERE blockface_id IN (SELECT blockface_id FROM loc_snaps)
            GROUP BY blockface_id
        ),
        placed AS (
            SELECT s.*, l.tiger_line_id, p.pt_m,
                   ST_LineInterpolatePoint(l.line_m, GREATEST(ST_LineLocatePoint(l.line_m, p.pt_m) - 0.02, 0.0)) AS p0,
                   ST_LineInterpolatePoint(l.line_m, LEAST(ST_LineLocatePoint(l.line_m, p.pt_m) + 0.02, 1.0)) AS p1
            FROM loc_snaps s
            JOIN lines l USING (blockface_id),
            LATERAL (SELECT ST_Transform(ST_Point(s.longitude, s.latitude), 'OGC:CRS84', l.crs) AS pt_m) p
        ),
        sided AS (
            SELECT p.zip5, p.latitude, p.longitude, p.snap_distance_m,
                   COALESCE(o.blockface_id, p.blockface_id) AS blockface_id
            FROM placed p
            LEFT JOIN (SELECT DISTINCT blockface_id, tiger_line_id, side, zip_code FROM {bf_}) o
              ON o.tiger_line_id = p.tiger_line_id
             AND o.zip_code = p.zip5
             AND o.side = CASE WHEN (ST_X(p.p1) - ST_X(p.p0)) * (ST_Y(p.pt_m) - ST_Y(p.p0))
                                  - (ST_Y(p.p1) - ST_Y(p.p0)) * (ST_X(p.pt_m) - ST_X(p.p0)) > 0
                               THEN 'left' ELSE 'right' END
        )
        SELECT v.external_id, v.latitude, v.longitude, v.osm_street, v.osm_housenumber,
               v.osm_id, v.osm_kind, v.osm_key,
               s.blockface_id, s.snap_distance_m
        FROM _miss_with_osm v
        JOIN sided s
          ON s.zip5 = v.zip5
         AND s.latitude = v.latitude
         AND s.longitude = v.longitude
    """)
    n_out = conn.execute(f"SELECT count(*) FROM {fqn}").fetchone()[0]
    print(f"  {n_out:,} osm_only voters snapped in {time.time() - t0:.1f}s")

    return TableRef(
        catalog=PERSON_CATALOG,
        schema=schema,
        table=table_suffix,
        version=_current_version(conn),
    )
