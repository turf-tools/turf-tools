// Public SSE nudge for a campaign's self-checkout board. Same org-channel
// pub/sub as the admin board; gated on the campaign still being open for
// self-checkout so a flipped-off toggle stops new streams.

import { createFileRoute } from "@tanstack/react-router";
import { db } from "@turf-tools/db";
import { subscribe, subscriberCount } from "~/lib/server/live";
import { buildCheckoutContext } from "~/rpc/checkout/context";

const HEARTBEAT_MS = 25_000;

export const Route = createFileRoute("/api/checkout/$orgSlug/$campaignId/live")({
  server: {
    handlers: {
      GET: async ({ request, params }) => {
        let context;
        try {
          context = await buildCheckoutContext(db, params.orgSlug, params.campaignId);
        } catch {
          return new Response("Not Found", { status: 404 });
        }

        const organizationId = context.organizationId;
        const openedAt = Date.now();
        const encoder = new TextEncoder();
        const stream = new ReadableStream({
          start(controller) {
            let closed = false;
            const send = (chunk: string) => {
              if (closed) return;
              try {
                controller.enqueue(encoder.encode(chunk));
              } catch {
                closed = true;
              }
            };
            send("retry: 3000\n\n");
            const unsubscribe = subscribe(organizationId, () => send("data: refresh\n\n"));
            console.log(
              `[live] open checkout org=${organizationId} campaign=${context.campaignId} subs=${subscriberCount(organizationId)}`,
            );
            const heartbeat = setInterval(() => send("event: ping\ndata: 1\n\n"), HEARTBEAT_MS);
            request.signal.addEventListener("abort", () => {
              closed = true;
              clearInterval(heartbeat);
              unsubscribe();
              const secs = Math.round((Date.now() - openedAt) / 1000);
              console.log(
                `[live] close checkout org=${organizationId} campaign=${context.campaignId} subs=${subscriberCount(organizationId)} dur=${secs}s`,
              );
              try {
                controller.close();
              } catch {
                // Already closed by the runtime.
              }
            });
          },
        });
        return new Response(stream, {
          headers: {
            "Content-Type": "text/event-stream",
            "Cache-Control": "no-cache",
            Connection: "keep-alive",
          },
        });
      },
    },
  },
});
