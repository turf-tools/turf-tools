// Inspect a tabular import upload: raw body → column names (any width).
// Used by the generic-CSV import form to offer unmatched columns as custom
// fields. CSVs send a head slice; parquet footers are read client-side.

import { createFileRoute } from "@tanstack/react-router";
import { db } from "@turf-tools/db";
import { dataFetch } from "~/lib/server/data-proxy";
import { buildPermittedContext } from "~/rpc/context";

export const Route = createFileRoute("/api/web/$orgSlug/tabular-inspect")({
  server: {
    handlers: {
      POST: async ({ request }) => {
        const url = new URL(request.url);
        const orgSlug = url.pathname.match(/^\/api\/web\/([^/]+)\/tabular-inspect$/)?.[1];
        if (!orgSlug) return new Response("Not Found", { status: 404 });
        try {
          await buildPermittedContext(db, request.headers, orgSlug, "datasets.manage");
        } catch {
          return new Response("Unauthorized", { status: 401 });
        }
        const body = await request.arrayBuffer();
        if (body.byteLength === 0) return new Response("Empty upload.", { status: 400 });
        const upstream = await dataFetch("/tabular-inspect", { method: "POST", body });
        const text = await upstream.text();
        if (!upstream.ok) {
          try {
            const parsed = JSON.parse(text) as { detail?: string };
            return new Response(parsed.detail ?? text, { status: upstream.status });
          } catch {
            return new Response(text, { status: upstream.status });
          }
        }
        return new Response(text, {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      },
    },
  },
});
