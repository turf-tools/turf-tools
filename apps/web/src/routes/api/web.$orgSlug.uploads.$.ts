// tus uploads for an org (lib/server/uploads.ts). Every request is checked for
// the importing permission before tus sees it; downloads aren't served.

import { createFileRoute } from "@tanstack/react-router";
import { db } from "@turf-tools/db";
import { handleUpload } from "~/lib/server/uploads";
import { buildPermittedContext } from "~/rpc/context";

export const Route = createFileRoute("/api/web/$orgSlug/uploads/$")({
  server: {
    handlers: {
      ANY: async ({ request }) => {
        const orgSlug = new URL(request.url).pathname.match(/^\/api\/web\/([^/]+)\/uploads/)?.[1];
        if (!orgSlug) return new Response("Not Found", { status: 404 });
        if (request.method === "GET") return new Response("Method Not Allowed", { status: 405 });
        let organizationId: string;
        try {
          ({ organizationId } = await buildPermittedContext(
            db,
            request.headers,
            orgSlug,
            "datasets.manage",
          ));
        } catch {
          return new Response("Unauthorized", { status: 401 });
        }
        return handleUpload(request, organizationId);
      },
    },
  },
});
