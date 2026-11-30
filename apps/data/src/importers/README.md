# Importers

An importer loads a voter file (or similar source) and produces `persons_validated`, the canonical table the shared geocode pipeline reads, plus the `Manifest` of filterable fields. An importer is chosen when initially creating an import, and importing every subsequent version uses the same importer.

Below we document the currently supported importer formats. We plan to expand this list over time.

## Formats

### New York Voter File (`ny_voter_file`)

The NYSVOTER statewide export, laid out per the state's "Data File Layout for voter list exports from NYSVOTER". It includes 47 fields, with a list and order specified in `ny_voter_file/decode.py`. Accepted formats are:

- **`.txt`** — the raw export as the state ships it: no header, every field quoted, Latin-1. Fields are read by position.
- **`.csv`** — either the raw export (no header, read like the `.txt`) or a CSV (UTF-8 or Latin-1) whose first row names the columns.
- **`.parquet`** — columns named after the layout's fields.

A parquet may store codes as numbers: county and ZIP codes get their leading zeros back. Named columns match the layout's raw field names case-insensitively (`RZIP5`, `rzip5`, and `RZip5` are all fine). The fields the transform reads are required; the rest of the layout is optional, and columns outside it are ignored. A file missing required fields fails with the list of what's missing.

Purged records (status `P`) are dropped on read: they're no longer registrations, and a file that includes them lists a voter once per past county registration. A voter listed more than once keeps their current record (active over inactive, then the latest registration date), chosen before any import filter so a slice sees where the voter is registered now.

Voting history is keyed by year and type (`2024-general`), not by date: dates in the `VoterHistory` field are unreliable (corrupt bytes, and older entries carry none). Special elections are filled by party nomination, not a special primary, so every `SP` is a `special`.

### Florida Voter File (`fl_voter_file`)

The Division of Elections' monthly voter extract, laid out per its "Voter Extract File Layout" (May 2026). It takes the two zips as the state distributes them:

- **Voter detail** (required) — `YYYYMMDD_VoterDetail.zip`, 67 county files named `CNT_YYYYMMDD.txt`, 38 tab-delimited fields each, field list in `fl_voter_file/decode.py`.
- **Voter history** (optional) — `YYYYMMDD_VoterHistory.zip`, county files named `CNT_H_YYYYMMDD.txt`, 5 fields each.

Members are found by name inside each zip, so the zips' own filenames don't matter. Quoting is off (stray `"` appear in names and addresses). Voters who requested a public-records exemption are dropped on read: their protected fields are all `*`. History joins on voter ID alone, because a history row records the county the voter lived in at the time. Only counted ballots become history (codes A, E, Y); `OTH` elections (local, municipal, special) get the `other` type. A `GEN` off November of an even year is a special election and a `PRI` off August of an even year a special primary. History is keyed by date, and records no primary ballot's party. Precincts are only unique within a county, so they're stored county-prefixed (`DAD-135`).

### Generic CSV (`generic_csv`)

A CSV or parquet whose column names are already the Person fields (`external_id`, `first_name`, `address_line_1`, `city`, `state`, `zip5`, …). Case doesn't matter. Required Person columns must be present; optional ones (`middle_name`, `zip4`, `county_fips`, …) may be omitted. Any other columns become custom fields: the import form inspects the file and asks for a name and type per column (same controls as Append). There is no voter history. An example file is served from `GET /importers/generic_csv/sources/file/example` (and linked from the import form).

### Georgia Voter File (`ga_voter_file`)

The Secretary of State's ordered voter list (county extracts and the statewide file), a quoted CSV with a header row, plus the free per-election voter-history files from [mvp.sos.ga.gov](https://mvp.sos.ga.gov/s/voter-history-files). The 53 voter-list fields are in `ga_voter_file/decode.py`. Accepted formats are:

- **Voter list** (required on the first import) — `.csv` (UTF-8 or Latin-1, header row) or `.parquet` (columns named after the layout's fields, case-insensitive; numeric registration numbers, ZIPs, and districts get their leading zeros back).
- **Voter history** (optional) — one election's `.csv`, or a `.zip` of them. Each file's columns are matched by name from its own header, since their order varies between files.

History joins on the 8-digit registration number and is keyed by date, with a primary ballot's `Party` in the key, so each party's ballot is its own entry of the election. Its `Election Type` describes the contest on the voter's ballot, not the election, so a special election for a seat elected at the general is labelled `GENERAL`: a `GENERAL` outside November is a special election, and a `GENERAL ELECTION RUNOFF` outside December or January a special runoff. Some elections' rows carry a regular label that isn't the election's own (the December 2022 Senate runoff's read `GENERAL` as well as `GENERAL ELECTION RUNOFF`); `GA_ELECTION_EXCEPTIONS` maps a date and label to the type its rows take, ahead of the month check; a label not listed for a date reads as it is, so a special held the same day keeps its own type. Labels and ballot styles the importer doesn't list become `other`. Last Voted is the later of the voter list's date and the newest election in history, since the two are separate snapshots.

The state ships one history file per election without API access, so once the entirety of the past is imported, it's much easier to download and import each new election one at a time. For that reason, as an exception to our usual approach, an Update for the Georgia file builds on the history from the version before it. If the voter list is left blank it keeps the previous version's, and history supplied is added to its elections (see "Updates" below). Georgia does not register party; `Last Party Voted` is the party of the voter's last primary ballot, not enrollment, taken from history when a party ballot there is newer than the voter list's last vote, and `none` when there's no party ballot on record. Age comes from the birth year alone (`year_of_birth`), as the age reached this year. Precincts and county commission districts are numbered within each county, so they're stored with the county after the code, the way the file writes city council districts (`02F1-FULTON`, `3-FULTON`, `05-ATLANTA`); place names in all three are uppercase without spaces.

### Michigan Voter File (`mi_voter_file`)

The Bureau of Elections' Qualified Voter File FOIA export, laid out per its "Voter Registration File Layout" (v08.01.2024) and "History File Layout" (v02.29.2024): quoted CSVs with a header row, each of which the state ships alone in a zip. The 49 voter-list fields are in `mi_voter_file/decode.py`. Accepted formats are:

- **Voter list** (required) — the `.csv`, or the state's `.zip` of it.
- **Voter history** (optional) — a `.csv`, or a `.zip` of any number of them. Depending on size, the statewide history comes split into one or more parts, each in its own zip; zip the parts' CSVs together to import them as one.

Both files are read as Windows-1252 and their columns are matched by name from each file's header. Rows whose field count doesn't match the header are skipped and logged (the export very rarely glues two records onto one line). If a voter is listed more than once we keep one record, the latest registration (also rare).

Voter history in Michigan records only the date of each vote: no election type, method, or ballot party, so every entry's method is null. For type, rather than use the file provided by the state (which appears incomplete), we use the calendar. Regular elections fall on the Tuesday after the first Monday of May, August, and November: November is a `general` and August a `primary` in every year, odd years' consolidated local elections included; May's consolidated elections, and February's (its fourth Tuesday, until 2016), are `other`. The presidential primary is the fourth Tuesday of February or the second of March in a presidential year. Any other date is a `special`, except four special primaries the calendar can't tell apart, listed in `MI_SPECIAL_PRIMARIES`.

Age comes from the birth year alone (`year_of_birth`). Jurisdictions (cities, townships) are filtered by the state's five-digit code (`22000` is Detroit), since township names repeat. Precincts are numbered within a jurisdiction (city, township), so they're stored after its statewide code (`22000-00101`); county commissioner districts already carry the county in the code (`3906`). A letter before a house number is an Upper Peninsula grid address and stays on the number (`N1835`), as does a one-letter suffix (`97A`); a `1/2` suffix becomes the half code, and other suffixes are dropped as typos.

### Illinois Voter File (`il_voter_file`)

The State Board of Elections' "Preferred Single File Format" (IVRS), as an election jurisdiction (a county, or a city election commission like Chicago's) distributes it: one quoted CSV with a header row, every row ending in a trailing comma. The fields are in `il_voter_file/decode.py`. Accepted formats are:

- **Voter file** (required) — the `.txt` or `.csv`, or a `.zip` of any number of them. A jurisdiction may ship it inside a `.7z` alongside an Access copy and the layout; extract the text file.

The file is read as UTF-8, or as Windows-1252 if it isn't valid UTF-8, and its columns are matched by name from its header. Rows whose field count doesn't match the header are skipped and logged. Voters whose address is withheld (every address field reads `Redacted`), and the few with no city or ZIP, can't be placed: they're dropped on read and counted in the log.

Each voter carries up to 15 elections of history on their own record, in numbered slots, with the same election in the same slot throughout a file. Each vote has a date, a type code, and for a primary the ballot's party; there's no voting method. History is keyed by date. Even years hold the general primary (`GP`, a `primary`, presidential year or not) and general election (`GE`, a `general`); odd years the consolidated primary (`CP`, a `primary`) and consolidated election (`CE`, a `general`) for local offices. Chicago's city elections are decided in February, with a runoff in April where no candidate won a majority, so in Chicago (jurisdiction `105`) `CP` is a `general` and `CE` a `general_runoff`; `IL_ELECTION_EXCEPTIONS` lists them. History records no jurisdiction of its own, so each vote is typed in the voter's current one. Illinois doesn't register party: `Last Party Voted` is the party of the voter's last primary ballot in history, `none` without one.

Age comes from `Age` alone, as of the file's date (its newest registration), so `year_of_birth` is counted back from that year; an age under 17 or over 115 is left blank. Each voter's county is their jurisdiction's: a county's own code (`016` is Cook), or for a city election commission its county's (Chicago, `105`, is in Cook). Six cities run their own elections (Chicago, `105`, among them), and each voter's `City Election Board` is that commission's code, empty elsewhere. Imports and segments can be limited to a county (Chicago's voters count as Cook's) or to a city election board, by code (`016`, `105`); the segment editor shows their names. Districts arrive as numbered `DistrictTypeN` columns reading `TYPE - VALUE` (`WD - 32`); which types a file carries depends on what was requested, so they're read by type code, and types the importer doesn't read are counted in the log. Wards and precincts are numbered within a jurisdiction, so they're stored after its code, as the file writes them (`105-32`, `105-32-3`); county board districts are numbered within a county, so they're stored after its code (`016-2`). A precinct outside a ward city has no stored form yet.

## Adding an importer

Each importer is a package here: `importer.py` defines the class (the `Importer` protocol in `base.py`), supporting stages sit beside it, and the class is registered in `registry.py`. The class declares its `LABEL`, the files it reads (`SOURCES`, each a key, label, the extensions it reads, and whether it's required), and the columns a dataset may be filtered on (`FILTERS`). The web reads all of this from the data server's `GET /importers`, so the import form, its checks, and the dataset page's labels need no web changes. `load` receives the files as a mapping keyed by `SOURCES` and calls `check_import_inputs` before reading anything.

An importer first reads its source into `persons_raw`, naming each column after the source's own field name via `raw_column_name` in `base.py` (lowercased, with anything but letters and digits as `_`, so `RZIP5` becomes `rzip5`). Its transform is then the only place columns are renamed, onto the `Person` schema. Import filters name these raw columns, from the importer's `FILTERS`; a filter column read in another form, or computed from the raw columns (Illinois's county, from its jurisdiction), carries its SQL as the filter's `expression`, and the importer hands its transform the resulting condition (`filter_predicate`). Every filter value is unique statewide: a code numbered within a place, like a ward, isn't an import filter. When the source records each person's county, the transform fills `county_fips` with the 5-digit Census county code (`36061`), mapped from the source's own county codes; the import then downloads street data for just those counties. Leave it NULL otherwise and the ZIP code stands in.

Each person must come out once: validation rejects repeated IDs. If the source can list someone more than once, the transform picks one record per ID with `one_record_per_id_sql` (`dedupe.py`), ordered by the importer's own preference, before applying the import filter.

Each package must include sample files in `sample_data/`, named after the source they fill: `<source key>.<ext>`. The files that share an extension form one sample, a complete set of sources in one accepted format (New York has three: `file.txt`, `file.csv`, and `file.parquet`; Florida has one: `detail.zip` with `history.zip`). These should be small files with a repeated set of invented people, each in its format's exact layout, all built by a corresponding `make_sample.py`. For testing, `tests/test_importers.py` loads every sample of every registered importer and runs the same checks on each (required columns, unique IDs, filters, repeatable results). It also checks that all of an importer's samples produce identical people. Tests that are unique to a specific format can go in a format-specific test file, like `tests/test_ny_voter_file.py`.

Reading sources is shared: `streams.py` opens local paths and links, finds zip members by name (skipping macOS Finder metadata), and streams text into a table; `tabular.py` reads a CSV-with-header or parquet against a layout; `history.py` turns one row per vote into the canonical `voting_history` list keyed by date, with the election types every importer uses (`ELECTION_TYPES`, each with its stage and whether it's a runoff or a special); `sql.py` holds the transform's value-mapping and import-filter clauses.

### Updates

Each version is built in its own schema, normally from its own sources alone. A source whose state delivery can't be supplied again in full declares what an Update does with it (`SourceSpec.on_update`): `keep` reuses the previous version's copy when left blank, and `add` adds what's supplied to the previous version's. Such a source names the raw table it fills (`table`); every version keeps that table, and the importer calls `carry_forward` (`carry.py`) after reading whatever was supplied. An Update builds on the latest ready version that isn't archived, recorded on the version as `baseVersionNumber`.
