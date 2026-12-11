import { queryOptions } from "@tanstack/react-query";
import { boardRefreshOptions } from "~/lib/board-refresh";
import type { CheckoutClient } from "~/rpc/checkout-client";

export const checkoutMetaQuery = (client: CheckoutClient) =>
  queryOptions({
    queryKey: ["checkout-meta"] as const,
    queryFn: () => client.meta(),
  });

export const checkoutTurfsQuery = (client: CheckoutClient, campaignId: string) =>
  queryOptions({
    queryKey: ["checkout-turfs", campaignId] as const,
    queryFn: () => client.listTurfs(),
  });

export const checkoutWalksListQuery = (client: CheckoutClient, campaignId: string) =>
  queryOptions({
    queryKey: ["walks", "checkout", campaignId] as const,
    queryFn: () => client.listWalks(),
    refetchInterval: 30_000,
    refetchOnWindowFocus: true,
  });

export const checkoutWalksLiveQuery = (
  client: CheckoutClient,
  campaignId: string,
  streamUp: boolean,
) =>
  queryOptions({
    ...checkoutWalksListQuery(client, campaignId),
    ...boardRefreshOptions((signal) => client.listWalks(undefined, { signal }), streamUp),
  });

export const checkoutProgressQuery = (client: CheckoutClient, campaignId: string) =>
  queryOptions({
    queryKey: ["checkout-progress", campaignId] as const,
    queryFn: () => client.progress(),
    refetchInterval: 30_000,
  });

export const checkoutTurfMapQuery = (client: CheckoutClient, turfId: string) =>
  queryOptions({
    queryKey: ["checkout-turf-map", turfId] as const,
    queryFn: () => client.turfMapData({ turfId }),
  });

export const checkoutZoneMapQuery = (
  client: CheckoutClient,
  campaignId: string,
  zoneId: string | null,
) =>
  queryOptions({
    queryKey: ["checkout-zone-map", campaignId, zoneId] as const,
    queryFn: () => client.zoneMapData({ zoneId }),
  });
