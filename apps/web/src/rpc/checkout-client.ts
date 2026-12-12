import { createORPCClient } from "@orpc/client";
import { RPCLink } from "@orpc/client/fetch";
import type { RouterClient } from "@orpc/server";
import type { CheckoutRouter } from ".";

// Browser RPC client for the public self-checkout board. Server loaders
// use `loadCheckoutBoard` so `@turf-tools/db` never enters this module.
// `url` is a thunk so constructing the client during SSR (useMemo) is safe
// — window is only read when a request actually fires.
export function createCheckoutClient(orgSlug: string, campaignId: string) {
  const link = new RPCLink({
    url: () => `${window.location.origin}/api/checkout/${orgSlug}/${campaignId}/rpc`,
  });
  return createORPCClient(link) as RouterClient<CheckoutRouter>;
}

export type CheckoutClient = RouterClient<CheckoutRouter>;
