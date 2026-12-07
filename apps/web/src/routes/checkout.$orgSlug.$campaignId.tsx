import { useQuery, useSuspenseQuery } from "@tanstack/react-query";
import { createFileRoute } from "@tanstack/react-router";
import { useEffect, useMemo, useState } from "react";
import { EditorHeader } from "~/components/editor-header";
import { Filter } from "~/components/filter";
import { Icon } from "~/components/icon";
import { Page } from "~/components/page";
import { ToggleGroup, ToggleGroupItem } from "~/components/toggle-group";
import { TurfBoard } from "~/components/turf-board";
import { connectBoard, useStreamUp } from "~/lib/board-refresh";
import {
  checkoutProgressQuery,
  checkoutTurfMapQuery,
  checkoutTurfsQuery,
  checkoutWalksLiveQuery,
  checkoutZoneMapQuery,
} from "~/lib/queries/checkout";
import { loadCheckoutBoard, type CheckoutBoardPayload } from "~/lib/server/checkout";
import { DEFAULT_DISPLAY_TIMEZONE } from "~/lib/timezones";
import {
  type BoardTurf,
  filterTurfsByZone,
  regionOptions as regionOptionsOf,
  sortTurfRows,
  summariesFromPayload,
} from "~/lib/turf-board";
import { createCheckoutClient, type CheckoutClient } from "~/rpc/checkout-client";

type CheckoutSearch = { zoneId: string | null };

type CheckoutLoaderData = CheckoutBoardPayload;

export const Route = createFileRoute("/checkout/$orgSlug/$campaignId")({
  validateSearch: (search): CheckoutSearch => ({
    zoneId: typeof search.zoneId === "string" ? search.zoneId : null,
  }),
  head: ({ loaderData }: { loaderData?: CheckoutLoaderData }) => ({
    meta: [
      {
        title: loaderData?.open
          ? `${loaderData.campaignName} · Self-checkout`
          : "Self-checkout closed",
      },
    ],
  }),
  loader: async ({ context: { queryClient }, params }): Promise<CheckoutLoaderData> => {
    const data = await loadCheckoutBoard({
      data: { orgSlug: params.orgSlug, campaignId: params.campaignId },
    });
    if (!data.open) return data;
    queryClient.setQueryData(["checkout-turfs", params.campaignId], data.turfs);
    queryClient.setQueryData(["walks", "checkout", params.campaignId], data.walks);
    queryClient.setQueryData(["checkout-progress", params.campaignId], data.progress);
    return data;
  },
  component: CheckoutPage,
});

function CheckoutPage() {
  const { open, campaignName } = Route.useLoaderData();
  if (!open) return <ClosedBoard />;
  return <OpenBoard campaignName={campaignName} />;
}

function ClosedBoard() {
  return (
    <div className="flex min-h-dvh items-center justify-center px-4">
      <div className="w-full max-w-sm text-center text-[16px] leading-[1.35]">
        <h1 className="mb-5 text-5xl italic font-bold tracking-tight">Turf Tools</h1>
        <p className="text-muted-foreground">
          Self-checkout is closed for this campaign. Ask a lead when the board will reopen.
        </p>
      </div>
    </div>
  );
}

function OpenBoard({ campaignName }: { campaignName: string }) {
  const { orgSlug, campaignId } = Route.useParams();
  const { zoneId } = Route.useSearch();
  const navigate = Route.useNavigate();
  const client = useMemo(() => createCheckoutClient(orgSlug, campaignId), [orgSlug, campaignId]);
  const queryClient = Route.useRouteContext().queryClient;

  useEffect(
    () => connectBoard(`/api/checkout/${orgSlug}/${campaignId}/live`, queryClient),
    [orgSlug, campaignId, queryClient],
  );

  const { data: turfs } = useSuspenseQuery(checkoutTurfsQuery(client, campaignId));
  const allRows = useMemo(() => sortTurfRows(turfs), [turfs]);
  const rows = useMemo(() => filterTurfsByZone(allRows, zoneId), [allRows, zoneId]);
  const summaries = useCheckoutSummaries(client, campaignId);
  const progressByTurf = useCheckoutProgress(client, campaignId);

  const [view, setView] = useState<"cards" | "table">("cards");

  const turfMapQuery = useMemo(
    () => (turfId: string) => checkoutTurfMapQuery(client, turfId),
    [client],
  );
  const zoneMapQuery = useMemo(
    () => (_campaignId: string, zone: string | null) =>
      checkoutZoneMapQuery(client, campaignId, zone),
    [client, campaignId],
  );

  const openTurf = (turf: BoardTurf) => {
    if (!turf.turfCode) return;
    window.location.href = `/t/${turf.turfCode}`;
  };

  const regionOptions = useMemo(() => regionOptionsOf(allRows), [allRows]);
  const regionLabel =
    zoneId === null ? "All zones" : (regionOptions.find((z) => z.value === zoneId)?.label ?? null);

  return (
    <Page className="md:flex md:h-dvh md:flex-col">
      <EditorHeader title={campaignName} subtitle="Self-checkout">
        <div className="flex w-full items-center gap-2 md:w-auto">
          <Filter
            icon={<Icon name="waypoints" className="size-3.5" />}
            label={regionLabel}
            value={zoneId}
            options={regionOptions}
            allLabel="All zones"
            onChange={(next) =>
              void navigate({ search: (prev) => ({ ...prev, zoneId: next }), replace: true })
            }
          />
          <span className="flex-1 md:hidden" />
          <ToggleGroup
            variant="outline"
            className="md:hidden"
            value={[view]}
            onValueChange={(values) => {
              const next = values[0];
              if (next === "cards" || next === "table") setView(next);
            }}
          >
            <ToggleGroupItem value="cards" aria-label="Cards">
              <Icon name="layout-grid" className="size-3.5" />
            </ToggleGroupItem>
            <ToggleGroupItem value="table" aria-label="Table">
              <Icon name="rows-3" className="size-3.5" />
            </ToggleGroupItem>
          </ToggleGroup>
        </div>
      </EditorHeader>
      <TurfBoard
        rows={rows}
        allRows={allRows}
        summaries={summaries}
        progressByTurf={progressByTurf}
        tz={DEFAULT_DISPLAY_TIMEZONE}
        view={view}
        primaryAction={{ icon: "send", label: "Open", onClick: openTurf }}
        walkHistory="summary"
        showCampaignColumn={false}
        emptyLabel="No turfs yet"
        turfMapQuery={turfMapQuery}
        zoneMapQuery={zoneMapQuery}
      />
    </Page>
  );
}

function useCheckoutSummaries(client: CheckoutClient, campaignId: string) {
  const streamUp = useStreamUp();
  const { data } = useQuery(checkoutWalksLiveQuery(client, campaignId, streamUp));
  return useMemo(() => summariesFromPayload(data?.walks ?? [], data?.scans ?? []), [data]);
}

function useCheckoutProgress(client: CheckoutClient, campaignId: string) {
  const { data } = useQuery(checkoutProgressQuery(client, campaignId));
  return useMemo(() => (data ? new Map(data.map((r) => [r.turfId, r.attempted])) : null), [data]);
}
