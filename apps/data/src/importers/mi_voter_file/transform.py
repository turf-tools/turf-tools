"""Michigan raw voter list + history → the `Person` schema plus filterable fields.

Codes come from the Bureau of Elections' "Voter Registration File Layout"
(v08.01.2024) and "History File Layout" (v02.29.2024). Michigan doesn't register
party, and the file carries no race; the birth year is the only age signal
(`year_of_birth`). History records only the date of each vote, so each
election's type comes from the state's election calendar (`_election_type_sql`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from src.importers.dedupe import one_record_per_id_sql
from src.importers.history import VOTING_HISTORY_TYPE, one_vote_per_election_sql
from src.importers.sql import case_from_map, where_sql

if TYPE_CHECKING:
    from src.importers.base import ImportFilter

# County code → (county name, 5-digit Census county FIPS). The state numbers
# its counties alphabetically, with St. Clair and St. Joseph filed as "Saint".
# Names and FIPS from the Census Bureau's 2020 Michigan county list.
MI_COUNTIES: dict[str, tuple[str, str]] = {
    "01": ("Alcona", "26001"), "02": ("Alger", "26003"), "03": ("Allegan", "26005"), "04": ("Alpena", "26007"),
    "05": ("Antrim", "26009"), "06": ("Arenac", "26011"), "07": ("Baraga", "26013"), "08": ("Barry", "26015"),
    "09": ("Bay", "26017"), "10": ("Benzie", "26019"), "11": ("Berrien", "26021"), "12": ("Branch", "26023"),
    "13": ("Calhoun", "26025"), "14": ("Cass", "26027"), "15": ("Charlevoix", "26029"), "16": ("Cheboygan", "26031"),
    "17": ("Chippewa", "26033"), "18": ("Clare", "26035"), "19": ("Clinton", "26037"), "20": ("Crawford", "26039"),
    "21": ("Delta", "26041"), "22": ("Dickinson", "26043"), "23": ("Eaton", "26045"), "24": ("Emmet", "26047"),
    "25": ("Genesee", "26049"), "26": ("Gladwin", "26051"), "27": ("Gogebic", "26053"),
    "28": ("Grand Traverse", "26055"), "29": ("Gratiot", "26057"), "30": ("Hillsdale", "26059"),
    "31": ("Houghton", "26061"), "32": ("Huron", "26063"), "33": ("Ingham", "26065"), "34": ("Ionia", "26067"),
    "35": ("Iosco", "26069"), "36": ("Iron", "26071"), "37": ("Isabella", "26073"), "38": ("Jackson", "26075"),
    "39": ("Kalamazoo", "26077"), "40": ("Kalkaska", "26079"), "41": ("Kent", "26081"), "42": ("Keweenaw", "26083"),
    "43": ("Lake", "26085"), "44": ("Lapeer", "26087"), "45": ("Leelanau", "26089"), "46": ("Lenawee", "26091"),
    "47": ("Livingston", "26093"), "48": ("Luce", "26095"), "49": ("Mackinac", "26097"), "50": ("Macomb", "26099"),
    "51": ("Manistee", "26101"), "52": ("Marquette", "26103"), "53": ("Mason", "26105"), "54": ("Mecosta", "26107"),
    "55": ("Menominee", "26109"), "56": ("Midland", "26111"), "57": ("Missaukee", "26113"),
    "58": ("Monroe", "26115"), "59": ("Montcalm", "26117"), "60": ("Montmorency", "26119"),
    "61": ("Muskegon", "26121"), "62": ("Newaygo", "26123"), "63": ("Oakland", "26125"), "64": ("Oceana", "26127"),
    "65": ("Ogemaw", "26129"), "66": ("Ontonagon", "26131"), "67": ("Osceola", "26133"), "68": ("Oscoda", "26135"),
    "69": ("Otsego", "26137"), "70": ("Ottawa", "26139"), "71": ("Presque Isle", "26141"),
    "72": ("Roscommon", "26143"), "73": ("Saginaw", "26145"), "74": ("St. Clair", "26147"),
    "75": ("St. Joseph", "26149"), "76": ("Sanilac", "26151"), "77": ("Schoolcraft", "26153"),
    "78": ("Shiawassee", "26155"), "79": ("Tuscola", "26157"), "80": ("Van Buren", "26159"),
    "81": ("Washtenaw", "26161"), "82": ("Wayne", "26163"), "83": ("Wexford", "26165"),
}  # fmt: skip

# V is a registration awaiting verification; CH one under challenge.
MI_REGISTRATION_STATUSES: dict[str, str] = {"A": "active", "V": "verify", "CH": "challenged"}

MI_GENDERS: dict[str, str] = {"M": "M", "F": "F", "X": "X", "U": "U"}

# UOCAVA status code → military or overseas; N is neither.
MI_UOCAVA_STATUSES: dict[str, str] = {
    "N": "none",
    "C": "overseas",
    "U": "military",
    "D": "military",
    "I": "military",
    "S": "military",
}

# Special primaries, which the calendar can't tell from special elections.
MI_SPECIAL_PRIMARIES: tuple[str, ...] = ("2012-09-05", "2020-01-07", "2022-03-01", "2024-01-30")

# Filter columns whose raw text isn't compared as-is: a ZIP may be ZIP+4, so
# it's matched on its first five digits.
FILTER_EXPRESSIONS: dict[str, str] = {"zip_code": "left(raw.zip_code, 5)"}


def _election_type_sql(date: str) -> str:
    """SQL typing an election by its DATE on Michigan's calendar.

    Regular elections fall on the Tuesday after the first Monday of May, August,
    and November. November's is a general and August's a primary, odd years'
    consolidated local elections included; May's consolidated elections are
    `other`, as are February's, held on its fourth Tuesday until 2016. The
    presidential primary is the fourth Tuesday of February or the second of
    March. Any other date is a special election.
    """
    tuesday = f"dayofweek({date}) = 2"
    first_tuesday = f"{tuesday} AND day({date}) BETWEEN 2 AND 8"
    fourth_tuesday = f"{tuesday} AND day({date}) BETWEEN 22 AND 28"
    second_tuesday = f"{tuesday} AND day({date}) BETWEEN 8 AND 14"
    special_primaries = ", ".join(f"DATE '{d}'" for d in MI_SPECIAL_PRIMARIES)
    return f"""CASE
        WHEN {date} IN ({special_primaries}) THEN 'special_primary'
        WHEN year({date}) % 4 = 0
         AND ((month({date}) = 2 AND {fourth_tuesday}) OR (month({date}) = 3 AND {second_tuesday}))
        THEN 'presidential_primary'
        WHEN month({date}) = 11 AND {first_tuesday} THEN 'general'
        WHEN month({date}) = 8 AND {first_tuesday} THEN 'primary'
        WHEN month({date}) = 5 AND {first_tuesday} THEN 'other'
        WHEN month({date}) = 2 AND year({date}) <= 2015 AND {fourth_tuesday} THEN 'other'
        ELSE 'special'
    END"""


def _registration_sql(registration_table: str, filter: ImportFilter | None) -> str:
    """The voter list with one record per voter, restricted to the import filter.
    A voter listed more than once keeps their latest registration."""
    deduped = one_record_per_id_sql(registration_table, "voter_identification_number", "r.registration_date DESC")
    return f"SELECT * FROM {deduped} AS raw {where_sql(filter, FILTER_EXPRESSIONS)}"


def mi_votes_query(registration_table: str, history_table: str, filter: ImportFilter | None = None) -> str:
    """SQL reducing raw history to one vote per voter per election, restricted to
    the voters the filter keeps. Joined on voter ID alone, since a history row's
    jurisdiction is wherever the voter lived at the time."""
    votes = f"""
    SELECT
        voter_id,
        election_date,
        {_election_type_sql("election_date")} AS type,
        -- The history doesn't record how a ballot was cast.
        CAST(NULL AS VARCHAR) AS method,
        CAST(NULL AS VARCHAR) AS party
    FROM (
        SELECT
            h.voter_identification_number AS voter_id,
            try_strptime(left(h.election_date, 10), '%Y-%m-%d')::DATE AS election_date
        FROM {history_table} AS h
        WHERE h.voter_identification_number IN (
            SELECT raw.voter_identification_number
            FROM {registration_table} AS raw
            {where_sql(filter, FILTER_EXPRESSIONS)}
        )
    )
"""
    return one_vote_per_election_sql(votes)


def mi_transformation_query(
    registration_table: str,
    history_table: str,
    filter: ImportFilter | None = None,
) -> str:
    """SQL mapping the raw voter list, joined to the grouped history, to the
    Person schema.

    Args:
        registration_table: fully-qualified raw voter list (`persons_raw`).
        history_table: fully-qualified grouped history table, one
            `voting_history` per voter (`group_votes`).
        filter: optional row filter on a raw voter-list column, the dataset's
            fixed import slice.
    """
    county_fips = {code: fips for code, (_, fips) in MI_COUNTIES.items()}
    return f"""
SELECT
    raw.voter_identification_number AS external_id,
    'mi_qvf' AS external_id_type,
    raw.first_name AS first_name,
    raw.last_name AS last_name,
    raw.middle_name AS middle_name,
    raw.name_suffix AS name_suffix,
    -- A letter prefix is an Upper Peninsula grid number (`N1835`) and a
    -- one-letter suffix a lettered address (`97A`); other suffixes are typos.
    concat_ws(
        ' ',
        coalesce(raw.street_number_prefix, '') || raw.street_number
            || CASE WHEN regexp_full_match(raw.street_number_suffix, '[A-Z]') THEN raw.street_number_suffix ELSE '' END,
        raw.direction_prefix,
        raw.street_name,
        raw.street_type,
        raw.direction_suffix
    ) AS address_line_1,
    raw.extension AS address_line_2,
    CASE WHEN raw.street_number_suffix = '1/2' THEN '1/2' END AS half_code,
    raw.city AS city,
    -- Some Upper Peninsula voters have a Wisconsin postal address.
    coalesce(raw.state, 'MI') AS state,
    left(regexp_replace(raw.zip_code, '[^0-9]', '', 'g'), 5) AS zip5,
    CAST(NULL AS VARCHAR) AS zip4,
    {case_from_map("raw.gender", MI_GENDERS)} AS gender,
    CASE WHEN regexp_full_match(raw.year_of_birth, '[0-9]{{4}}') THEN CAST(raw.year_of_birth AS INTEGER) END
        AS year_of_birth,
    strftime(try_strptime(raw.registration_date, '%Y-%m-%d'), '%Y-%m-%d') AS registration_date,
    {case_from_map("raw.voter_status_type_code", MI_REGISTRATION_STATUSES, default="unknown")} AS registration_status,
    history.voting_history[-1].date AS last_voted_date,
    {case_from_map("raw.is_perm_av_ballot_voter", {"Y": "yes", "N": "no"})} AS permanent_absentee,
    {case_from_map("raw.uocava_status_code", MI_UOCAVA_STATUSES)} AS uocava_status,
    raw.county_code AS county_code,
    {case_from_map("raw.county_code", county_fips)} AS county_fips,
    -- By code: township names repeat across counties.
    raw.jurisdiction_code AS jurisdiction,
    -- Precincts are numbered within a jurisdiction, whose code is unique
    -- statewide (a city spanning two counties keeps one code).
    CASE WHEN raw.precinct IS NOT NULL THEN raw.jurisdiction_code || '-' || raw.precinct END AS precinct,
    raw.us_congress_district_code AS congressional_district,
    raw.state_senate_district_code AS senate_district,
    raw.state_house_district_code AS house_district,
    -- The state's code carries the county (`3906`: Kalamazoo, district 6).
    raw.county_commissioner_district_code AS county_commission_district,
    raw.school_district_name AS school_district,
    raw.village_district_name AS village,
    coalesce(history.voting_history, CAST([] AS {VOTING_HISTORY_TYPE})) AS voting_history
FROM ({_registration_sql(registration_table, filter)}) AS raw
LEFT JOIN {history_table} AS history ON history.voter_id = raw.voter_identification_number
"""
