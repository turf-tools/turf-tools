import { createFileRoute } from "@tanstack/react-router";
import { RPCHandler } from "@orpc/server/fetch";
import { db } from "@turf-tools/db";
import { checkoutRouter } from "../../rpc";
import { buildCheckoutContext } from "../../rpc/checkout/context";

const handler = new RPCHandler(checkoutRouter);

export const Route = createFileRoute("/api/checkout/$orgSlug/$campaignId/rpc/$")({
  server: {
    handlers: {
      ANY: async ({ request, params }) => {
        let context;
        try {
          context = await buildCheckoutContext(db, params.orgSlug, params.campaignId);
        } catch {
          return new Response("Not Found", { status: 404 });
        }

        const { response } = await handler.handle(request, {
          prefix: `/api/checkout/${params.orgSlug}/${params.campaignId}/rpc`,
          context,
        });
        return response ?? new Response("Not Found", { status: 404 });
      },
    },
  },
});
