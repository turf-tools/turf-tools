import { and, asc, eq, exists, isNull, or, sql } from "@turf-tools/db";
import { campaigns, segments, turfs, walks, zones } from "@turf-tools/db/schema";
import { z } from "zod";
import { scansForOrg } from "~/lib/server/scans";
import { walkEvents } from "../web/walks";
import { checkoutPub } from "./context";

const empty = z.object({}).optional();

// Campaign chrome for the public board header.
export const meta = checkoutPub.input(empty).handler(async ({ context }) => ({
  orgSlug: context.orgSlug,
  campaignId: context.campaignId,
  campaignName: context.campaignName,
}));

// Active turfs for this campaign — same row shape as turfs.listForOrg so
// the public board can share presentation with the admin page.
export const listTurfs = checkoutPub.input(empty).handler(async ({ context }) => {
  return context.db
    .select({
      turfId: turfs.turfId,
      name: turfs.name,
      turfCode: turfs.turfCode,
      status: turfs.status,
      doorCount: turfs.doorCount,
      personCount: turfs.personCount,
      campaignId: turfs.campaignId,
      campaignName: campaigns.name,
      segmentId: turfs.segmentId,
      segmentName: segments.name,
      zoneId: turfs.zoneId,
      zoneName: turfs.zoneName,
      zoneOrder: zones.order,
      createdAt: turfs.createdAt,
    })
    .from(turfs)
    .innerJoin(campaigns, eq(turfs.campaignId, campaigns.campaignId))
    .leftJoin(segments, eq(turfs.segmentId, segments.segmentId))
    .leftJoin(zones, eq(turfs.zoneId, zones.zoneId))
    .where(
      and(
        eq(turfs.campaignId, context.campaignId),
        eq(campaigns.organizationId, context.organizationId),
        isNull(campaigns.archivedAt),
        eq(turfs.status, "active"),
      ),
    )
    .orderBy(asc(turfs.createdAt));
});

// Walks + scan signals for the campaign — same payload as walks.listForOrg.
export const listWalks = checkoutPub.input(empty).handler(async ({ context }) => {
  const walkRows = await context.db
    .select({
      walkId: walks.walkId,
      turfId: walks.turfId,
      canvasserName: walks.canvasserName,
      canvasserPhone: walks.canvasserPhone,
      openedAt: walks.openedAt,
      closedAt: walks.closedAt,
    })
    .from(walks)
    .innerJoin(turfs, eq(walks.turfId, turfs.turfId))
    .innerJoin(campaigns, eq(turfs.campaignId, campaigns.campaignId))
    .where(
      and(
        eq(turfs.campaignId, context.campaignId),
        eq(campaigns.organizationId, context.organizationId),
        or(isNull(walks.archivedAt), exists(walkEvents(context.db))),
      ),
    )
    .orderBy(asc(walks.openedAt));
  const scans = scansForOrg(context.organizationId, context.campaignId);
  return { walks: walkRows, scans };
});

// Per-turf attempted counts — same aggregation as progress.forOrg, but
// always campaign-scoped and ungated by the active-dataset pointer
// (published turfs ignore the active dataset).
export const progress = checkoutPub.input(empty).handler(async ({ context }) => {
  const result = await context.db.execute(sql`
    SELECT turf_id, count(*)::int AS attempted FROM (
      SELECT DISTINCT ON (e.turf_id, e.person_id)
        e.turf_id,
        e.payload->>'outcome' AS outcome
      FROM app.canvass_events e
      JOIN app.turfs t ON t.turf_id = e.turf_id
      JOIN app.campaigns c ON c.campaign_id = t.campaign_id
      WHERE e.kind = 'result'
        AND e.person_id IS NOT NULL
        AND c.organization_id = ${context.organizationId}
        AND t.campaign_id = ${context.campaignId}
      ORDER BY e.turf_id, e.person_id, e.sequence DESC
    ) latest
    WHERE outcome IS NOT NULL
    GROUP BY turf_id
  `);
  return (result as unknown as Array<{ turf_id: string; attempted: number }>).map((r) => ({
    turfId: r.turf_id,
    attempted: r.attempted,
  }));
});

export const turfMapData = checkoutPub
  .input(z.object({ turfId: z.string().uuid() }))
  .handler(async ({ context, input }) => {
    const rows = await context.db
      .select({ geometry: turfs.geometry, buildingCoords: turfs.buildingCoords })
      .from(turfs)
      .innerJoin(campaigns, eq(turfs.campaignId, campaigns.campaignId))
      .where(
        and(
          eq(turfs.turfId, input.turfId),
          eq(turfs.campaignId, context.campaignId),
          eq(campaigns.organizationId, context.organizationId),
          eq(turfs.status, "active"),
        ),
      );
    return rows[0] ?? null;
  });

export const zoneMapData = checkoutPub
  .input(z.object({ zoneId: z.string().uuid().nullable() }))
  .handler(async ({ context, input }) => {
    return context.db
      .select({
        turfId: turfs.turfId,
        geometry: turfs.geometry,
        buildingCoords: turfs.buildingCoords,
      })
      .from(turfs)
      .innerJoin(campaigns, eq(turfs.campaignId, campaigns.campaignId))
      .where(
        and(
          eq(campaigns.organizationId, context.organizationId),
          eq(turfs.campaignId, context.campaignId),
          input.zoneId ? eq(turfs.zoneId, input.zoneId) : isNull(turfs.zoneId),
          eq(turfs.status, "active"),
        ),
      );
  });
