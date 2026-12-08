"""Illinois raw voter file → the `Person` schema plus filterable fields.

Codes come from the State Board of Elections' "Preferred Single File Format"
(IVRS). Illinois doesn't register party: a voter's party is the ballot they
took in their last primary (`last_party_voted`). Age is the only birth signal
(`year_of_birth`). History sits on each voter's own record, in numbered slots
(`il_votes_query`).
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from src.importers.history import VOTING_HISTORY_TYPE, one_vote_per_election_sql
from src.importers.il_voter_file.decode import HISTORY_SLOTS
from src.importers.sql import case_from_map, where_sql

if TYPE_CHECKING:
    from src.importers.base import ImportFilter

# County code → (county name, 5-digit Census county FIPS). Codes from the
# Board's "Jurisdiction Commission Codes", which number the counties 001–102;
# names and FIPS from the Census Bureau's 2020 Illinois county list.
IL_COUNTIES: dict[str, tuple[str, str]] = {
    "001": ("Adams", "17001"),
    "002": ("Alexander", "17003"),
    "003": ("Bond", "17005"),
    "004": ("Boone", "17007"),
    "005": ("Brown", "17009"),
    "006": ("Bureau", "17011"),
    "007": ("Calhoun", "17013"),
    "008": ("Carroll", "17015"),
    "009": ("Cass", "17017"),
    "010": ("Champaign", "17019"),
    "011": ("Christian", "17021"),
    "012": ("Clark", "17023"),
    "013": ("Clay", "17025"),
    "014": ("Clinton", "17027"),
    "015": ("Coles", "17029"),
    "016": ("Cook", "17031"),
    "017": ("Crawford", "17033"),
    "018": ("Cumberland", "17035"),
    "019": ("DeKalb", "17037"),
    "020": ("De Witt", "17039"),
    "021": ("Douglas", "17041"),
    "022": ("DuPage", "17043"),
    "023": ("Edgar", "17045"),
    "024": ("Edwards", "17047"),
    "025": ("Effingham", "17049"),
    "026": ("Fayette", "17051"),
    "027": ("Ford", "17053"),
    "028": ("Franklin", "17055"),
    "029": ("Fulton", "17057"),
    "030": ("Gallatin", "17059"),
    "031": ("Greene", "17061"),
    "032": ("Grundy", "17063"),
    "033": ("Hamilton", "17065"),
    "034": ("Hancock", "17067"),
    "035": ("Hardin", "17069"),
    "036": ("Henderson", "17071"),
    "037": ("Henry", "17073"),
    "038": ("Iroquois", "17075"),
    "039": ("Jackson", "17077"),
    "040": ("Jasper", "17079"),
    "041": ("Jefferson", "17081"),
    "042": ("Jersey", "17083"),
    "043": ("Jo Daviess", "17085"),
    "044": ("Johnson", "17087"),
    "045": ("Kane", "17089"),
    "046": ("Kankakee", "17091"),
    "047": ("Kendall", "17093"),
    "048": ("Knox", "17095"),
    "049": ("Lake", "17097"),
    "050": ("LaSalle", "17099"),
    "051": ("Lawrence", "17101"),
    "052": ("Lee", "17103"),
    "053": ("Livingston", "17105"),
    "054": ("Logan", "17107"),
    "055": ("Macon", "17115"),
    "056": ("Macoupin", "17117"),
    "057": ("Madison", "17119"),
    "058": ("Marion", "17121"),
    "059": ("Marshall", "17123"),
    "060": ("Mason", "17125"),
    "061": ("Massac", "17127"),
    "062": ("McDonough", "17109"),
    "063": ("McHenry", "17111"),
    "064": ("McLean", "17113"),
    "065": ("Menard", "17129"),
    "066": ("Mercer", "17131"),
    "067": ("Monroe", "17133"),
    "068": ("Montgomery", "17135"),
    "069": ("Morgan", "17137"),
    "070": ("Moultrie", "17139"),
    "071": ("Ogle", "17141"),
    "072": ("Peoria", "17143"),
    "073": ("Perry", "17145"),
    "074": ("Piatt", "17147"),
    "075": ("Pike", "17149"),
    "076": ("Pope", "17151"),
    "077": ("Pulaski", "17153"),
    "078": ("Putnam", "17155"),
    "079": ("Randolph", "17157"),
    "080": ("Richland", "17159"),
    "081": ("Rock Island", "17161"),
    "082": ("Saline", "17165"),
    "083": ("Sangamon", "17167"),
    "084": ("Schuyler", "17169"),
    "085": ("Scott", "17171"),
    "086": ("Shelby", "17173"),
    "087": ("Stark", "17175"),
    "088": ("St. Clair", "17163"),
    "089": ("Stephenson", "17177"),
    "090": ("Tazewell", "17179"),
    "091": ("Union", "17181"),
    "092": ("Vermilion", "17183"),
    "093": ("Wabash", "17185"),
    "094": ("Warren", "17187"),
    "095": ("Washington", "17189"),
    "096": ("Wayne", "17191"),
    "097": ("White", "17193"),
    "098": ("Whiteside", "17195"),
    "099": ("Will", "17197"),
    "100": ("Williamson", "17199"),
    "101": ("Winnebago", "17201"),
    "102": ("Woodford", "17203"),
}

# A city election commission's jurisdiction code → (city, its county's code).
# Every other jurisdiction is a county, less any city commission in it.
IL_CITY_COMMISSIONS: dict[str, tuple[str, str]] = {
    "104": ("Bloomington", "064"),
    "105": ("Chicago", "016"),
    "106": ("Danville", "092"),
    "107": ("East St. Louis", "088"),
    "108": ("Galesburg", "048"),
    "110": ("Rockford", "101"),
}

# Jurisdiction code → its name: the city for a commission, else the county.
IL_JURISDICTIONS: dict[str, str] = {
    **{code: f"{name} County" for code, (name, _) in IL_COUNTIES.items()},
    **{code: city for code, (city, _) in IL_CITY_COMMISSIONS.items()},
}

IL_REGISTRATION_STATUSES: dict[str, str] = {"A": "active", "I": "inactive"}

IL_GENDERS: dict[str, str] = {"M": "M", "F": "F", "X": "X"}

# Party of a primary ballot. Other parties are `other`.
IL_PARTIES: dict[str, str] = {
    "DEMOCRATIC": "democratic",
    "REPUBLICAN": "republican",
    "LIBERTARIAN": "libertarian",
    "NONPARTISAN": "non_partisan",
}

# Election type code → canonical type. Even years hold the general primary
# (GP) and general election (GE); odd years the consolidated primary (CP) and
# consolidated election (CE) for local offices. Unlisted codes are `other`.
IL_ELECTION_TYPES: dict[str, str] = {
    "GP": "primary",
    "GE": "general",
    "CP": "primary",
    "CE": "general",
    "SP": "special_primary",
    "SE": "special",
    "NE": "other",
}

# (jurisdiction, type code) → the type, ahead of `IL_ELECTION_TYPES`. Chicago's
# city elections are decided in February, with a runoff in April where no
# candidate won a majority, on the consolidated primary and election dates.
IL_ELECTION_EXCEPTIONS: dict[tuple[str, str], str] = {
    ("105", "CP"): "general",
    ("105", "CE"): "general_runoff",
}

# The jurisdiction code, zero-padded as the Board writes it.
_JID = "lpad(raw.jid, 3, '0')"
# The voter's county code: their jurisdiction's, or its city commission's county.
_COMMISSION_COUNTIES = {code: county for code, (_, county) in IL_CITY_COMMISSIONS.items()}
_COUNTY = f"coalesce({case_from_map(_JID, _COMMISSION_COUNTIES)}, {_JID})"

# Filter columns whose raw text isn't compared as-is: a ZIP may be ZIP+4, so
# it's matched on its first five digits; the file has no county of its own.
FILTER_EXPRESSIONS: dict[str, str] = {"votezip": "left(raw.votezip, 5)", "county_code": _COUNTY}


def _iso_date_sql(col: str) -> str:
    """SQL converting an M/D/YYYY VARCHAR to YYYY-MM-DD. NULL on malformed input."""
    return f"strftime(try_strptime({col}, '%m/%d/%Y'), '%Y-%m-%d')"


def _election_type_sql(jid: str, code: str) -> str:
    """SQL typing an election by its type code, in the voter's jurisdiction."""
    exceptions = " ".join(
        f"WHEN {jid} = '{j}' AND {code} = '{c}' THEN '{type_}'" for (j, c), type_ in IL_ELECTION_EXCEPTIONS.items()
    )
    return f"CASE {exceptions} ELSE {case_from_map(code, IL_ELECTION_TYPES, default='other')} END"


def il_votes_query(registration_table: str, filter: ImportFilter | None = None) -> str:
    """SQL reducing the history slots of the voters the filter keeps to one vote
    per voter per election. History has no jurisdiction of its own, so each vote
    is typed in the voter's current one."""
    slots = "\n    UNION ALL\n    ".join(
        f"SELECT raw.suid AS voter_id, {_JID} AS jid, raw.electiondate{n} AS election_date, "
        f"upper(raw.electiontype{n}) AS code, upper(raw.party{n}) AS party "
        f"FROM {registration_table} AS raw {where_sql(filter, FILTER_EXPRESSIONS)}"
        for n in range(1, HISTORY_SLOTS + 1)
    )
    votes = f"""
    SELECT
        voter_id,
        try_strptime(election_date, '%m/%d/%Y')::DATE AS election_date,
        {_election_type_sql("jid", "code")} AS type,
        -- The file doesn't record how a ballot was cast.
        CAST(NULL AS VARCHAR) AS method,
        {case_from_map("party", IL_PARTIES, default="other")} AS party
    FROM (
    {slots}
    )
    WHERE code IS NOT NULL
"""
    return one_vote_per_election_sql(votes)


def il_transformation_query(
    registration_table: str,
    history_table: str,
    filter: ImportFilter | None = None,
) -> str:
    """SQL mapping the raw voter file, joined to the grouped history, to the
    Person schema.

    Args:
        registration_table: fully-qualified raw voter file (`persons_raw`).
        history_table: fully-qualified grouped history table, one
            `voting_history` per voter (`group_votes`).
        filter: optional row filter on a raw column, the dataset's fixed import slice.
    """
    county_fips = {code: fips for code, (_, fips) in IL_COUNTIES.items()}
    # The county as districts carry it: uppercase, letters only.
    county_key = case_from_map(
        _COUNTY, {code: re.sub("[^A-Z]", "", name.upper()) for code, (name, _) in IL_COUNTIES.items()}
    )
    ward = f"{_JID} || '-' || lpad(raw.district_wd, 2, '0')"
    # The file was written on the day of its newest registration; ages are as of then.
    as_of_year = f"(SELECT year(max(try_strptime(registrationdate, '%m/%d/%Y'))) FROM {registration_table})"
    phone_digits = "regexp_replace(raw.telephone, '[^0-9]', '', 'g')"
    zip_digits = "regexp_replace(raw.votezip, '[^0-9]', '', 'g')"
    return f"""
SELECT
    raw.suid AS external_id,
    'il_sbe' AS external_id_type,
    raw.firstname AS first_name,
    raw.lastname AS last_name,
    raw.middlename AS middle_name,
    raw.namesuffix AS name_suffix,
    concat_ws(
        ' ',
        raw.votehousenumber,
        raw.votepredirection,
        raw.votestreetname,
        raw.votestreettype,
        raw.votepostdirection
    ) AS address_line_1,
    raw.address2 AS address_line_2,
    CAST(NULL AS VARCHAR) AS half_code,
    raw.votecity AS city,
    coalesce(raw.votestate, 'IL') AS state,
    left({zip_digits}, 5) AS zip5,
    CASE WHEN length({zip_digits}) = 9 THEN right({zip_digits}, 4) END AS zip4,
    {case_from_map("raw.sex", IL_GENDERS)} AS gender,
    CASE
        WHEN regexp_full_match(raw.age, '[0-9]+') AND CAST(raw.age AS INTEGER) BETWEEN 17 AND 115
        THEN {as_of_year} - CAST(raw.age AS INTEGER)
    END AS year_of_birth,
    {_iso_date_sql("raw.registrationdate")} AS registration_date,
    {case_from_map("raw.status", IL_REGISTRATION_STATUSES, default="unknown")} AS registration_status,
    history.voting_history[-1].date AS last_voted_date,
    -- Only primary ballots carry a party.
    coalesce(list_filter(history.voting_history, e -> e.party IS NOT NULL)[-1].party, 'none') AS last_party_voted,
    CASE WHEN length({phone_digits}) = 10 THEN {phone_digits} END AS phone,
    CASE WHEN contains(raw.emailaddress, '@') THEN lower(raw.emailaddress) END AS email,
    {_COUNTY} AS county_code,
    {_JID} AS jurisdiction,
    {case_from_map(_COUNTY, county_fips)} AS county_fips,
    -- Wards and precincts are numbered within a jurisdiction, and county board
    -- districts within a county, so each carries its place.
    CASE WHEN raw.district_wd IS NOT NULL AND raw.district_pr IS NOT NULL
        THEN {ward} || '-' || lpad(raw.district_pr, 3, '0')
    END AS precinct,
    CASE WHEN raw.district_wd IS NOT NULL THEN {ward} END AS ward,
    {county_key} || '-' || raw.district_cb AS county_commission_district,
    coalesce(history.voting_history, CAST([] AS {VOTING_HISTORY_TYPE})) AS voting_history
FROM {registration_table} AS raw
LEFT JOIN {history_table} AS history ON history.voter_id = raw.suid
{where_sql(filter, FILTER_EXPRESSIONS)}
"""
