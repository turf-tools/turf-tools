// Web → data proxy for an importer source's downloadable example/template file.

import { createFileRoute } from "@tanstack/react-router";
import { db } from "@turf-tools/db";
import { dataFetch, passthrough } from "~/lib/server/data-proxy";
import { buildPermittedContext } from "~/rpc/context";

export const Route = createFileRoute("/api/web/$orgSlug/importer-example")({
  server: {
    handlers: {
      GET: async ({ request }) => {
        const url = new URL(request.url);
        const orgSlug = url.pathname.match(/^\/api\/web\/([^/]+)\/importer-example$/)?.[1];
        if (!orgSlug) return new Response("Not Found", { status: 404 });

        try {
          await buildPermittedContext(db, request.headers, orgSlug, "datasets.read");
        } catch {
          return new Response("Unauthorized", { status: 401 });
        }

        const importer = url.searchParams.get("importer");
        const source = url.searchParams.get("source");
        if (!importer || !source) return new Response("Bad Request", { status: 400 });

        const upstream = await dataFetch(
          `/importers/${encodeURIComponent(importer)}/sources/${encodeURIComponent(source)}/example`,
        );
        if (!upstream.ok) {
          return new Response(await upstream.text(), { status: upstream.status });
        }
        const filename =
          upstream.headers.get("content-disposition")?.match(/filename="?([^";]+)"?/)?.[1] ??
          `${source}-example.csv`;
        return passthrough(upstream, {
          "Content-Disposition": `attachment; filename="${filename}"`,
        });
      },
    },
  },
});
