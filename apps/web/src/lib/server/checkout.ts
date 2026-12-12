import { createServerFn } from "@tanstack/react-start";
import { createRouterClient, type RouterClient } from "@orpc/server";
import { db } from "@turf-tools/db";
import { z } from "zod";
import { checkoutRouter, type CheckoutRouter } from "~/rpc";
import { buildCheckoutContext } from "~/rpc/checkout/context";

type CheckoutClient = RouterClient<CheckoutRouter>;

export type CheckoutBoardPayload =
  | {
      open: true;
      campaignName: string;
      turfs: Awaited<ReturnType<CheckoutClient["listTurfs"]>>;
      walks: Awaited<ReturnType<CheckoutClient["listWalks"]>>;
      progress: Awaited<ReturnType<CheckoutClient["progress"]>>;
    }
  | { open: false; campaignName: null };

// Server-only bootstrap for the public board: gate check + first paint
// data in one round-trip. Kept out of the route module so postgres/Buffer
// never lands in the client bundle.
export const loadCheckoutBoard = createServerFn({ method: "GET" })
  .inputValidator(z.object({ orgSlug: z.string(), campaignId: z.string().uuid() }))
  .handler(async ({ data }): Promise<CheckoutBoardPayload> => {
    let context;
    try {
      context = await buildCheckoutContext(db, data.orgSlug, data.campaignId);
    } catch {
      return { open: false, campaignName: null };
    }
    const client = createRouterClient(checkoutRouter, {
      context: async () => context,
    });
    const [turfs, walks, progress] = await Promise.all([
      client.listTurfs(),
      client.listWalks(),
      client.progress(),
    ]);
    return {
      open: true,
      campaignName: context.campaignName,
      turfs,
      walks,
      progress,
    };
  });
