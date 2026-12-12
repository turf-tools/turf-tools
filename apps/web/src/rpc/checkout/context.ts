import { ORPCError, os } from "@orpc/server";
import { and, eq, isNull, type Db } from "@turf-tools/db";
import { campaigns, organizations } from "@turf-tools/db/schema";

export type CheckoutContext = {
  db: Db;
  organizationId: string;
  orgSlug: string;
  campaignId: string;
  campaignName: string;
};

// Resolve an open self-checkout board from the URL's org slug + campaign
// id. Missing / archived / disabled campaigns all read as NOT_FOUND so
// the public surface doesn't advertise which campaigns exist.
export async function buildCheckoutContext(
  db: Db,
  orgSlug: string,
  campaignId: string,
): Promise<CheckoutContext> {
  const rows = await db
    .select({
      organizationId: organizations.organizationId,
      orgSlug: organizations.slug,
      campaignId: campaigns.campaignId,
      campaignName: campaigns.name,
    })
    .from(campaigns)
    .innerJoin(organizations, eq(campaigns.organizationId, organizations.organizationId))
    .where(
      and(
        eq(organizations.slug, orgSlug),
        eq(campaigns.campaignId, campaignId),
        eq(campaigns.selfCheckoutEnabled, true),
        isNull(campaigns.archivedAt),
      ),
    );
  const row = rows[0];
  if (!row) throw new ORPCError("NOT_FOUND", { message: "Self-checkout is closed" });
  return {
    db,
    organizationId: row.organizationId,
    orgSlug: row.orgSlug,
    campaignId: row.campaignId,
    campaignName: row.campaignName,
  };
}

export const checkoutBase = os.$context<CheckoutContext>();
export const checkoutPub = checkoutBase.route({ method: "GET" });
