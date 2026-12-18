"""Read path over the canvass event log (app.canvass_events).

Two reduction rules shared by every reporting surface, both "latest
result by event sequence": per person within the requested date window
(the current-state grain behind funnel stages and response counts) and
per (person, walk) over the full campaign scope (the attempt grain
behind the row-level reports; date filters select among the reduced
attempts). The
person grain is the attempt grain reduced once more, so counts derived
from either reconcile by construction. Notes aren't reduced: every note
event is kept, keyed to the same visit as the attempt it was written
beside (`notes_cte`, `visit_key_sql`), and a clear erases attempts but
not notes. The other `*_cte` builders produce the reductions; the
aggregate builders read a materialized relation by name
(src.duckdb.materialize), so each request reduces the log once.
Builders name operational Postgres through OPERATIONAL_PG_ALIAS, so
tests attach a synthetic in-memory catalog under the same alias and run
the exact production SQL.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from src.duckdb import OPERATIONAL_PG_ALIAS


@dataclass
class EventScope:
    """Event-log WHERE fragments, split in two: `base` (org + campaigns)
    scopes the attempt-grain reduction, which is deliberately date-free
    — the day chip selects among reduced attempts afterward; `event`
    adds the date window for the Results person-grain reduction, whose
    question is "latest result within this window". `note_filters` is
    `base` over note events instead of results; it binds base_params."""

    base_filters: list[str]
    base_params: list[Any]
    event_filters: list[str]
    event_params: list[Any]
    note_filters: list[str]


def event_scope(
    org_slug: str,
    campaign_ids: list[str] | None = None,
    start: str | None = None,
    end: str | None = None,
    day: str | None = None,
    tz: str = "America/New_York",
) -> EventScope:
    scope_filters = ["e.person_id IS NOT NULL", "o.slug = ?"]
    base_params: list[Any] = [org_slug]
    if campaign_ids:
        scope_filters.append("c.campaign_id::VARCHAR IN (SELECT unnest(?))")
        base_params.append(list(campaign_ids))
    base_filters = ["e.kind = 'result'", *scope_filters]
    event_filters = [*base_filters]
    event_params: list[Any] = [*base_params]
    if start:
        event_filters.append("e.created_at >= ?::TIMESTAMPTZ")
        event_params.append(start)
    if end:
        event_filters.append("e.created_at <= ?::TIMESTAMPTZ")
        event_params.append(end)
    if day:
        # Day boundaries in the display timezone so DST can't shift them.
        event_filters.append("(e.created_at AT TIME ZONE ?)::DATE = ?::DATE")
        event_params.extend([tz, day])
    return EventScope(
        base_filters,
        base_params,
        event_filters,
        event_params,
        note_filters=["e.kind = 'note'", *scope_filters],
    )


def latest_results_cte(persons_fqn: str, where: str, event_filters: list[str]) -> str:
    """WITH block reducing events to each person's latest result, joined
    to the conditioned population (`where` over `persons_fqn`; empty =
    everyone). Queries built on it bind the event params first, then the
    criteria params."""
    return f"""
        WITH latest AS (
            SELECT * FROM (
                SELECT
                    e.person_id,
                    json_extract_string(CAST(e.payload AS VARCHAR), '$.outcome') AS outcome,
                    json_extract(CAST(e.payload AS VARCHAR), '$.responses') AS responses,
                    t.zone_id::VARCHAR AS zone_id,
                    t.zone_name,
                    t.segment_id::VARCHAR AS segment_id,
                    s.name AS segment_name,
                    e.sequence
                FROM {OPERATIONAL_PG_ALIAS}.app.canvass_events e
                JOIN {OPERATIONAL_PG_ALIAS}.app.turfs t ON t.turf_id = e.turf_id
                JOIN {OPERATIONAL_PG_ALIAS}.app.campaigns c ON c.campaign_id = t.campaign_id
                JOIN {OPERATIONAL_PG_ALIAS}.app.organizations o
                    ON o.organization_id = c.organization_id
                LEFT JOIN {OPERATIONAL_PG_ALIAS}.app.segments s ON s.segment_id = t.segment_id
                WHERE {" AND ".join(event_filters)}
                QUALIFY row_number() OVER (
                    PARTITION BY e.person_id ORDER BY e.sequence DESC
                ) = 1
            )
        ),
        pop AS (
            SELECT external_id FROM {persons_fqn} {where}
        ),
        joined AS (
            SELECT l.* FROM latest l JOIN pop p ON p.external_id = l.person_id
        )
    """


# Zoned rows group by zone alone (a zone shared across campaigns stays
# one row); zoneless (null-zone) rows split per segment, so disjoint
# full-segment campaigns don't collapse into one row.
REGION_SEGMENT_EXPR = "CASE WHEN zone_id IS NULL THEN segment_id END"


def stages_sql(rel: str) -> str:
    """Per-region funnel stages over `rel`, a materialized latest-result
    relation (see `latest_results_cte` + `materialize`)."""
    return f"""
        SELECT
            zone_id,
            {REGION_SEGMENT_EXPR} AS segment_id,
            any_value(zone_name) AS zone_name,
            any_value(CASE WHEN zone_id IS NULL THEN segment_name END) AS segment_name,
            count(*) FILTER (WHERE outcome IS NOT NULL) AS attempted,
            count(*) FILTER (WHERE outcome = 'canvassed') AS contacted
        FROM {rel}
        GROUP BY 1, 2
        """


def responses_sql(rel: str) -> str:
    """Per-zone option counts among the contacted, over a materialized
    latest-result relation."""
    return f"""
        SELECT zone_id, {REGION_SEGMENT_EXPR} AS segment_id,
               q.question_id, o.option_id, count(*) AS n
        FROM {rel},
             UNNEST(json_keys(responses)) AS q(question_id),
             UNNEST(CAST(json_extract(responses,
                 '$."' || q.question_id || '".optionIds') AS VARCHAR[])) AS o(option_id)
        WHERE outcome = 'canvassed'
        GROUP BY 1, 2, 3, 4
        """


def answered_sql(rel: str) -> str:
    """Per-zone count of contacted people who answered each question at
    all — non-empty optionIds or text. The completion stat for questions
    whose answers aren't option counts (open-ended). Reads a materialized
    latest-result relation."""
    return f"""
        SELECT zone_id, {REGION_SEGMENT_EXPR} AS segment_id, q.question_id, count(*) AS n
        FROM {rel},
             UNNEST(json_keys(responses)) AS q(question_id)
        WHERE outcome = 'canvassed'
          AND (
            len(CAST(json_extract(responses,
                '$."' || q.question_id || '".optionIds') AS VARCHAR[])) > 0
            OR coalesce(json_extract_string(responses,
                '$."' || q.question_id || '".text'), '') <> ''
          )
        GROUP BY 1, 2, 3
        """


def visit_key_sql(alias: str) -> str:
    """The visit an event belongs to: its walk, or for events without a
    walk_id (pre-stamp clients) its canvass day in the display
    timezone. Attempts are the latest result per (person, visit), and
    notes join them on the same key. Binds [tz]."""
    return f"coalesce({alias}.walk_id::VARCHAR, (({alias}.created_at AT TIME ZONE ?)::DATE)::VARCHAR)"


def attempts_cte(persons_fqn: str, where: str, event_filters: list[str]) -> str:
    """WITH block reducing events to attempts — the latest result per
    (person, walk) — joined to the conditioned population. Events
    without a walk_id (pre-stamp clients) group by canvass day in the
    display timezone instead. A person whose scope-wide latest result
    is a clear contributes no attempts: a clear is an edit to the
    turf's shared canvass record — the record was a mistake, erasing
    attempt history too — so attempt-derived counts match the person
    grain by construction. Callers pass date-free scope filters: the
    reduction is global per campaign scope, and date selection happens
    afterward on the reduced attempts, so a clear erases everywhere
    rather than resurrecting in historical day views. Queries built on
    it bind the event params, then the fallback tz, then the criteria
    params."""
    return f"""
        WITH attempt_latest AS (
            SELECT * FROM (
                SELECT
                    e.person_id,
                    e.walk_id::VARCHAR AS walk_id,
                    e.canvasser_name,
                    e.canvasser_phone,
                    json_extract_string(CAST(e.payload AS VARCHAR), '$.outcome') AS outcome,
                    json_extract(CAST(e.payload AS VARCHAR), '$.responses') AS responses,
                    t.zone_id::VARCHAR AS zone_id,
                    t.zone_name,
                    t.name AS turf_name,
                    c.name AS campaign,
                    c.organization_id,
                    e.created_at,
                    e.sequence,
                    first_value(json_extract_string(CAST(e.payload AS VARCHAR), '$.outcome'))
                        OVER (PARTITION BY e.person_id ORDER BY e.sequence DESC)
                        AS current_outcome
                FROM {OPERATIONAL_PG_ALIAS}.app.canvass_events e
                JOIN {OPERATIONAL_PG_ALIAS}.app.turfs t ON t.turf_id = e.turf_id
                JOIN {OPERATIONAL_PG_ALIAS}.app.campaigns c ON c.campaign_id = t.campaign_id
                JOIN {OPERATIONAL_PG_ALIAS}.app.organizations o
                    ON o.organization_id = c.organization_id
                WHERE {" AND ".join(event_filters)}
                QUALIFY row_number() OVER (
                    PARTITION BY e.person_id, {visit_key_sql("e")}
                    ORDER BY e.sequence DESC
                ) = 1
            )
        ),
        attempt_pop AS (
            SELECT external_id FROM {persons_fqn} {where}
        ),
        attempts AS (
            SELECT a.* FROM attempt_latest a
            JOIN attempt_pop p ON p.external_id = a.person_id
            WHERE a.outcome IS NOT NULL AND a.current_outcome IS NOT NULL
        )
    """


def notes_cte(persons_fqn: str, where: str, note_filters: list[str]) -> str:
    """WITH block of note events joined to the conditioned population,
    each keyed to its visit (`visit_key_sql`) so it lines up with the
    attempt from the same visit. Notes are append-only and never
    reduced: a clear erases a person's attempts but not their notes.
    Binds the fallback tz, then the event params, then the criteria
    params."""
    return f"""
        WITH note_events AS (
            SELECT
                e.person_id,
                e.walk_id::VARCHAR AS walk_id,
                {visit_key_sql("e")} AS visit_key,
                e.canvasser_name,
                json_extract_string(CAST(e.payload AS VARCHAR), '$.text') AS note,
                t.zone_name,
                t.name AS turf_name,
                c.name AS campaign,
                e.created_at,
                e.sequence
            FROM {OPERATIONAL_PG_ALIAS}.app.canvass_events e
            JOIN {OPERATIONAL_PG_ALIAS}.app.turfs t ON t.turf_id = e.turf_id
            JOIN {OPERATIONAL_PG_ALIAS}.app.campaigns c ON c.campaign_id = t.campaign_id
            JOIN {OPERATIONAL_PG_ALIAS}.app.organizations o
                ON o.organization_id = c.organization_id
            WHERE {" AND ".join(note_filters)}
        ),
        note_pop AS (
            SELECT external_id FROM {persons_fqn} {where}
        ),
        notes AS (
            SELECT n.* FROM note_events n
            JOIN note_pop p ON p.external_id = n.person_id
        )
    """


def walk_stats_sql(rel: str) -> str:
    """Per-walk tallies over `rel`, a materialized attempt-grain relation
    (see `attempts_cte` + `materialize`; attempts are already
    outcome-bearing, so attempted = row count). Walkless attempts from
    pre-stamp clients have no walk to attribute to and are absent; walk
    rows and their sign-out lookups join in at the endpoint, so
    sign-outs with no attempts zero-fill there. Activity timestamps
    come back as UTC ISO strings (display-tz formatting is the
    endpoint's job)."""
    return f"""
        SELECT
            walk_id,
            count(*) AS attempted,
            count(*) FILTER (WHERE outcome = 'canvassed') AS contacted,
            min(created_at)::VARCHAR AS first_activity,
            max(created_at)::VARCHAR AS last_activity
        FROM {rel}
        WHERE walk_id IS NOT NULL
        GROUP BY walk_id
        """


def canvasser_stats_sql(rel: str) -> str:
    """Per-canvasser tallies over a materialized attempt-grain relation.
    Identity is the claimed attestation — phone where present, else name
    — and the display name is the most recently claimed one. Everything
    derives from attempts, so a canvasser exists only with ≥1 attempt
    and sign-outs with no attempts don't count as walks."""
    return f"""
        SELECT
            coalesce(canvasser_phone, canvasser_name) AS canvasser_key,
            arg_max(canvasser_name, sequence) AS canvasser_name,
            arg_max(canvasser_phone, sequence) AS canvasser_phone,
            count(DISTINCT walk_id) AS walks,
            count(*) AS attempted,
            count(*) FILTER (WHERE outcome = 'canvassed') AS contacted,
            min(created_at)::VARCHAR AS first_active,
            max(created_at)::VARCHAR AS last_active
        FROM {rel}
        GROUP BY 1
        """


def attempt_days_sql(rel: str) -> str:
    """Distinct attempt days over a materialized attempt-grain relation,
    newest first — the reports day picker. Days whose only activity was
    later cleared or superseded list nothing and are deliberately
    absent. Binds [tz]."""
    return f"""
        SELECT DISTINCT ((created_at AT TIME ZONE ?)::DATE)::VARCHAR AS day
        FROM {rel}
        ORDER BY day DESC
    """


def canvass_days_sql(base_filters: list[str]) -> str:
    """Distinct canvass days in the display timezone, newest first — the
    results day picker. A cleared disposition is a result event with a null
    outcome and never counts as an attempt, so a day with nothing else lists
    nothing and is left out, matching `attempt_days_sql`. Binds [tz,
    *base_params]."""
    return f"""
        SELECT DISTINCT ((e.created_at AT TIME ZONE ?)::DATE)::VARCHAR AS day
        FROM {OPERATIONAL_PG_ALIAS}.app.canvass_events e
        JOIN {OPERATIONAL_PG_ALIAS}.app.turfs t ON t.turf_id = e.turf_id
        JOIN {OPERATIONAL_PG_ALIAS}.app.campaigns c ON c.campaign_id = t.campaign_id
        JOIN {OPERATIONAL_PG_ALIAS}.app.organizations o
            ON o.organization_id = c.organization_id
        WHERE {" AND ".join(base_filters)}
          AND json_extract_string(CAST(e.payload AS VARCHAR), '$.outcome') IS NOT NULL
        ORDER BY day DESC
    """


def assemble_zone_rows(
    zone_rows: list[tuple[Any, ...]],
    stage_rows: list[tuple[Any, ...]],
    response_rows: list[tuple[Any, ...]],
    answered_rows: list[tuple[Any, ...]],
) -> list[dict[str, Any]]:
    """Merge the zone list with the stage, response, and answered
    aggregates: every zone gets a row (zeros when unwalked), sorted by
    name. Rows key on (zone_id, segment_id) — segment_id is set only for
    null-zone rows, one per full-segment campaign's segment."""

    def empty_row(
        zone_id: str | None,
        zone_name: str | None,
        segment_id: str | None = None,
        segment_name: str | None = None,
    ) -> dict[str, Any]:
        return {
            "zoneId": zone_id,
            "zoneName": zone_name,
            "segmentId": segment_id,
            "segmentName": segment_name,
            "attempted": 0,
            "contacted": 0,
            "responses": {},
            "answered": {},
        }

    by_region: dict[tuple[str | None, str | None], dict[str, Any]] = {}
    for zone_id, zone_name in zone_rows:
        by_region[(zone_id, None)] = empty_row(zone_id, zone_name)
    for zone_id, segment_id, zone_name, segment_name, att, con in stage_rows:
        entry = by_region.setdefault((zone_id, segment_id), empty_row(zone_id, zone_name, segment_id, segment_name))
        entry.update(
            {
                # Prefer the publish-time stamp over the zone's current name.
                "zoneName": zone_name,
                "segmentName": segment_name,
                "attempted": att,
                "contacted": con,
            }
        )
    for zone_id, segment_id, question_id, option_id, n in response_rows:
        region = by_region.get((zone_id, segment_id))
        if region is None:
            continue
        region["responses"].setdefault(question_id, {})[option_id] = n
    for zone_id, segment_id, question_id, n in answered_rows:
        region = by_region.get((zone_id, segment_id))
        if region is None:
            continue
        region["answered"][question_id] = n
    return sorted(by_region.values(), key=lambda r: r["zoneName"] or r["segmentName"] or "")
