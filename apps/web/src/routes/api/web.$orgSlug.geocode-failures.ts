// Web → data proxy for geocode-failure CSV downloads. A GET so the browser can
// navigate to it directly (Content-Disposition triggers the download). The data
// service's file response streams straight through via `passthrough`.

import { createFileRoute } from "@tanstack/react-router";
import { and, db, eq } from "@turf-tools/db";
import { datasetOrganizations, datasetVersions } from "@turf-tools/db/schema";
import { dataFetch, passthrough } from "~/lib/server/data-proxy";
import { buildPermittedContext } from "~/rpc/context";

export const Route = createFileRoute("/api/web/$orgSlug/geocode-failures")({
  server: {
    handlers: {
      GET: async ({ request }) => {
        const url = new URL(request.url);
        const orgSlug = url.pathname.match(/^\/api\/web\/([^/]+)\/geocode-failures$/)?.[1];
        if (!orgSlug) return new Response("Not Found", { status: 404 });

        let context: Awaited<ReturnType<typeof buildPermittedContext>>;
        try {
          context = await buildPermittedContext(db, request.headers, orgSlug, "datasets.read");
        } catch {
          return new Response("Unauthorized", { status: 401 });
        }

        const versionId = url.searchParams.get("versionId");
        if (!versionId) return new Response("Bad Request", { status: 400 });

        // Confirm the org is granted this version's dataset before proxying —
        // the data service checks too; this keeps a 404 at the edge for
        // versions the org shouldn't see.
        const [granted] = await db
          .select({ versionId: datasetVersions.datasetVersionId })
          .from(datasetVersions)
          .innerJoin(
            datasetOrganizations,
            eq(datasetOrganizations.datasetId, datasetVersions.datasetId),
          )
          .where(
            and(
              eq(datasetVersions.datasetVersionId, versionId),
              eq(datasetOrganizations.organizationId, context.organizationId),
            ),
          );
        if (!granted) return new Response("Not Found", { status: 404 });

        const params = new URLSearchParams({ orgSlug: context.orgSlug });
        const upstream = await dataFetch(
          `/versions/${versionId}/geocode-failures?${params.toString()}`,
        );
        if (!upstream.ok) {
          return new Response(await upstream.text(), { status: upstream.status });
        }

        const date = new Date().toISOString().slice(0, 10);
        return passthrough(upstream, {
          "Content-Disposition": `attachment; filename="geocode-failures-${date}.csv"`,
        });
      },
    },
  },
});
