import { useQuery, useSuspenseQuery } from "@tanstack/react-query";
import { createFileRoute } from "@tanstack/react-router";
import type { Feature, FeatureCollection } from "geojson";
import { useEffect, useMemo, useState } from "react";
import { Button } from "~/components/button";
import { Dialog, DialogClose, DialogCloseX, DialogContent, DialogTitle } from "~/components/dialog";
import { EditorHeader } from "~/components/editor-header";
import { Filter } from "~/components/filter";
import { Icon } from "~/components/icon";
import { Map as MapView } from "~/components/map";
import { Page } from "~/components/page";
import { tintStyle } from "~/components/badge";
import { Pill } from "~/components/pill";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "~/components/table";
import { ToggleGroup, ToggleGroupItem } from "~/components/toggle-group";
import { connectBoard, useStreamUp } from "~/lib/board-refresh";
import { formatMonthDay, formatTime } from "~/lib/format";
import {
  checkoutProgressQuery,
  checkoutTurfMapQuery,
  checkoutTurfsQuery,
  checkoutWalksLiveQuery,
  checkoutZoneMapQuery,
} from "~/lib/queries/checkout";
import { loadCheckoutBoard, type CheckoutBoardPayload } from "~/lib/server/checkout";
import { BLUE, progressColor } from "~/lib/palette";
import { createCheckoutClient, type CheckoutClient } from "~/rpc/checkout-client";
import { DEFAULT_DISPLAY_TIMEZONE } from "~/lib/timezones";
import {
  doorLabel,
  groupRows,
  progressPct,
  regionId,
  regionName,
  sortTurfRows,
  summarize,
  turfLabel,
  type BoardTurf,
  type BoardWalk,
  type WalkSummary,
} from "~/lib/turf-board";
import { cn } from "~/lib/utils";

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
  const rows = useMemo(() => {
    const filtered = turfs.filter((t) => zoneId === null || regionId(t) === zoneId);
    return sortTurfRows(filtered);
  }, [turfs, zoneId]);
  const allRows = useMemo(() => sortTurfRows(turfs), [turfs]);
  const summaries = useCheckoutSummaries(client, campaignId);
  const progressByTurf = useCheckoutProgress(client, campaignId);

  const [view, setView] = useState<"cards" | "table">("cards");
  const [walksTurf, setWalksTurf] = useState<BoardTurf | null>(null);
  const [walksOpen, setWalksOpen] = useState(false);
  const [turfMapTurf, setTurfMapTurf] = useState<BoardTurf | null>(null);
  const [turfMapOpen, setTurfMapOpen] = useState(false);
  const [zoneMapGroup, setZoneMapGroup] = useState<{
    zoneId: string | null;
    name: string;
    turfs: BoardTurf[];
  } | null>(null);
  const [zoneMapOpen, setZoneMapOpen] = useState(false);

  const openTurf = (turf: BoardTurf) => {
    if (!turf.turfCode) return;
    window.location.href = `/t/${turf.turfCode}`;
  };

  const regionOptions = useMemo(() => {
    const seen = new Map<string, string>();
    for (const t of allRows) {
      const id = regionId(t);
      const name = regionName(t);
      if (id && name && !seen.has(id)) seen.set(id, name);
    }
    return [...seen].map(([value, label]) => ({ value, label }));
  }, [allRows]);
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

      <div className="md:hidden">
        {view === "cards" ? (
          <CheckoutCards
            rows={rows}
            summaries={summaries}
            progressByTurf={progressByTurf}
            onOpen={openTurf}
            onShowTurfMap={(t) => {
              setTurfMapTurf(t);
              setTurfMapOpen(true);
            }}
            onShowZoneMap={(t) => {
              const region = regionName(t);
              setZoneMapGroup({
                zoneId: t.zoneId,
                name: region ? `${t.campaignName} / ${region}` : t.campaignName,
                turfs: allRows.filter((r) => regionId(r) === regionId(t)),
              });
              setZoneMapOpen(true);
            }}
          />
        ) : (
          <CheckoutCompact
            rows={rows}
            summaries={summaries}
            progressByTurf={progressByTurf}
            onOpen={openTurf}
            onShowWalks={(t) => {
              setWalksTurf(t);
              setWalksOpen(true);
            }}
            onShowTurfMap={(t) => {
              setTurfMapTurf(t);
              setTurfMapOpen(true);
            }}
          />
        )}
      </div>

      <div className="hidden min-h-0 flex-1 flex-col md:flex">
        <CheckoutTable
          rows={rows}
          summaries={summaries}
          progressByTurf={progressByTurf}
          onOpen={openTurf}
          onShowWalks={(t) => {
            setWalksTurf(t);
            setWalksOpen(true);
          }}
          onShowTurfMap={(t) => {
            setTurfMapTurf(t);
            setTurfMapOpen(true);
          }}
          onShowZoneMap={(t) => {
            const region = regionName(t);
            setZoneMapGroup({
              zoneId: t.zoneId,
              name: region ? `${t.campaignName} / ${region}` : t.campaignName,
              turfs: allRows.filter((r) => regionId(r) === regionId(t)),
            });
            setZoneMapOpen(true);
          }}
        />
      </div>

      <WalksDialog
        turf={walksTurf}
        open={walksOpen}
        onOpenChange={setWalksOpen}
        summaries={summaries}
      />
      <TurfMapDialog
        client={client}
        turf={turfMapTurf}
        open={turfMapOpen}
        onOpenChange={setTurfMapOpen}
      />
      <ZoneMapDialog
        client={client}
        campaignId={campaignId}
        group={zoneMapGroup}
        open={zoneMapOpen}
        onOpenChange={setZoneMapOpen}
        summaries={summaries}
        progressByTurf={progressByTurf}
      />
    </Page>
  );
}

function useCheckoutSummaries(client: CheckoutClient, campaignId: string) {
  const streamUp = useStreamUp();
  const { data } = useQuery(checkoutWalksLiveQuery(client, campaignId, streamUp));
  return useMemo(() => {
    const byTurf = new Map<string, BoardWalk[]>();
    for (const w of data?.walks ?? []) {
      const list = byTurf.get(w.turfId);
      if (list) list.push(w);
      else byTurf.set(w.turfId, [w]);
    }
    const scanByTurf = new Map((data?.scans ?? []).map((s) => [s.turfId, s.scannedAt]));
    return (turfId: string) => summarize(byTurf.get(turfId) ?? [], scanByTurf.get(turfId));
  }, [data]);
}

function useCheckoutProgress(client: CheckoutClient, campaignId: string) {
  const { data } = useQuery(checkoutProgressQuery(client, campaignId));
  return useMemo(() => (data ? new Map(data.map((r) => [r.turfId, r.attempted])) : null), [data]);
}

function CheckoutCards({
  rows,
  summaries,
  progressByTurf,
  onOpen,
  onShowTurfMap,
  onShowZoneMap,
}: {
  rows: BoardTurf[];
  summaries: (turfId: string) => WalkSummary;
  progressByTurf: Map<string, number> | null;
  onOpen: (turf: BoardTurf) => void;
  onShowTurfMap: (turf: BoardTurf) => void;
  onShowZoneMap: (turf: BoardTurf) => void;
}) {
  if (rows.length === 0) {
    return (
      <Pill>
        <span>No turfs yet</span>
      </Pill>
    );
  }
  return (
    <div className="flex flex-col gap-6 pb-8">
      {groupRows(rows).map((group) => (
        <div key={group.key} className="flex flex-col gap-3">
          {group.name ? (
            <div className="flex items-baseline gap-6">
              <p className="min-w-0 flex-1 text-muted-foreground leading-5">{group.name}</p>
              <button
                type="button"
                className="flex shrink-0 items-center gap-1.5 text-muted-foreground leading-5"
                onClick={() => onShowZoneMap(group.rows[0]!)}
              >
                View map
                <Icon name="map" className="size-3.5" />
              </button>
            </div>
          ) : null}
          {group.rows.map((t) => {
            const summary = summaries(t.turfId);
            const pct = progressByTurf
              ? progressPct(progressByTurf.get(t.turfId) ?? 0, t.personCount)
              : null;
            return (
              <CheckoutCard
                key={t.turfId}
                turf={t}
                summary={summary}
                pct={pct}
                onOpen={onOpen}
                onShowTurfMap={onShowTurfMap}
              />
            );
          })}
        </div>
      ))}
    </div>
  );
}

function CheckoutCard({
  turf,
  summary,
  pct,
  onOpen,
  onShowTurfMap,
}: {
  turf: BoardTurf;
  summary: WalkSummary;
  pct: number | null;
  onOpen: (turf: BoardTurf) => void;
  onShowTurfMap: (turf: BoardTurf) => void;
}) {
  const { pending } = summary;
  const badge = "flex h-7 items-center gap-1 rounded-md px-2 text-sm";
  return (
    <div
      data-turf-row={turf.turfId}
      className="rounded-lg border border-border bg-white dark:bg-transparent"
    >
      <div className="flex items-center gap-1.5 p-3">
        <span className="w-8 text-[18px] font-bold tabular-nums">{turfLabel(turf.name)}</span>
        <span className="-ml-1 flex items-center gap-1.5">
          {summary.walks.length > 0 ? (
            <span className={cn(badge, "bg-muted")}>
              {summary.walks.length >= 2 ? (
                <Icon name="check-check" className="size-4 [stroke-width:2.5]" />
              ) : (
                <Icon name="check" className="size-4 [stroke-width:2.5]" />
              )}
            </span>
          ) : null}
          {summary.live ? (
            <span className={cn(badge, "badge-tint")} style={tintStyle(BLUE)}>
              <Icon name="radio" className="size-4 [stroke-width:2.5]" />
            </span>
          ) : pending ? (
            <span className={cn(badge, "badge-tint")} style={tintStyle(BLUE)}>
              <Icon name="loader-circle" className="size-4 animate-spin [stroke-width:2.5]" />
            </span>
          ) : null}
        </span>
        <span className="ml-auto flex items-center gap-1.5">
          <span className={cn(badge, "bg-muted font-mono tabular-nums")}>
            <Icon name="user-round" className="size-3.5" />
            {turf.personCount != null ? turf.personCount.toLocaleString() : "—"}
          </span>
          <span className={cn(badge, "bg-muted font-mono tabular-nums")}>
            <Icon name="door-closed" className="size-3.5" />
            {doorLabel(turf.doorCount)}
          </span>
          <span
            className={cn(
              badge,
              "min-w-7 justify-center font-mono tabular-nums",
              pct !== null && pct > 0 ? "badge-tint" : "bg-muted",
            )}
            style={pct !== null && pct > 0 ? tintStyle(progressColor(pct)) : undefined}
          >
            {pct !== null ? <span className="animate-in fade-in duration-100">{pct}%</span> : null}
          </span>
        </span>
      </div>
      <div className="flex items-center gap-3 px-3 pt-1 pb-3">
        <span className={cn(badge, "bg-muted font-mono tabular-nums")}>{turf.turfCode}</span>
        <span className="flex-1" />
        <Button variant="outline" onClick={() => onShowTurfMap(turf)}>
          <Icon name="map" className="size-3.5" />
          Map
        </Button>
        <Button
          variant="outline"
          disabled={!turf.turfCode || turf.status !== "active"}
          onClick={() => onOpen(turf)}
        >
          <Icon name="send" className="size-3.5" />
          Open
        </Button>
      </div>
      {summary.names.length > 0 ? (
        <div className="border-t border-border px-3 py-2 text-sm text-muted-foreground">
          {summary.live
            ? `Out with ${summary.activeNames.join(", ")}`
            : `Walked by ${summary.names.join(", ")}`}
        </div>
      ) : null}
    </div>
  );
}

function CheckoutCompact({
  rows,
  summaries,
  progressByTurf,
  onOpen,
  onShowWalks,
  onShowTurfMap,
}: {
  rows: BoardTurf[];
  summaries: (turfId: string) => WalkSummary;
  progressByTurf: Map<string, number> | null;
  onOpen: (turf: BoardTurf) => void;
  onShowWalks: (turf: BoardTurf) => void;
  onShowTurfMap: (turf: BoardTurf) => void;
}) {
  if (rows.length === 0) {
    return (
      <Pill>
        <span>No turfs yet</span>
      </Pill>
    );
  }
  const cell = "flex h-8 shrink-0 items-center justify-center rounded-md text-sm";
  return (
    <div className="flex flex-col gap-1 pb-8">
      {rows.map((t) => {
        const summary = summaries(t.turfId);
        const pct = progressByTurf
          ? progressPct(progressByTurf.get(t.turfId) ?? 0, t.personCount)
          : null;
        const active = summary.live || summary.pending;
        return (
          <div key={t.turfId} data-turf-row={t.turfId} className="flex items-center gap-1">
            <span className={cn(cell, "w-9 bg-muted font-mono font-semibold tabular-nums")}>
              {turfLabel(t.name)}
            </span>
            <Button
              variant="outline"
              aria-label="Map"
              className="min-w-0 flex-1 px-0"
              onClick={() => onShowTurfMap(t)}
            >
              <Icon name="map" className="size-3.5" />
            </Button>
            <Button
              variant="outline"
              aria-label="Open"
              className="min-w-0 flex-1 px-0"
              disabled={!t.turfCode || t.status !== "active"}
              onClick={() => onOpen(t)}
            >
              <Icon name="send" className="size-3.5" />
            </Button>
            <span className={cn(cell, "w-9 bg-muted")}>
              {summary.walks.length >= 2 ? (
                <Icon name="check-check" className="size-4 [stroke-width:2.5]" />
              ) : summary.walks.length === 1 ? (
                <Icon name="check" className="size-4 [stroke-width:2.5]" />
              ) : null}
            </span>
            <span
              className={cn(cell, "w-9", active ? "badge-tint" : "bg-muted")}
              style={active ? tintStyle(BLUE) : undefined}
            >
              {summary.live ? (
                <Icon name="radio" className="size-4 [stroke-width:2.5]" />
              ) : summary.pending ? (
                <Icon name="loader-circle" className="size-4 animate-spin [stroke-width:2.5]" />
              ) : null}
            </span>
            <span
              className={cn(
                cell,
                "w-14 justify-start px-2 font-mono tabular-nums",
                pct !== null && pct > 0 ? "badge-tint" : "bg-muted",
              )}
              style={pct !== null && pct > 0 ? tintStyle(progressColor(pct)) : undefined}
            >
              {pct !== null ? (
                <span className="animate-in fade-in duration-100">{pct}%</span>
              ) : null}
            </span>
            <Button
              variant="outline"
              aria-label="Canvassers"
              className="min-w-0 flex-1 px-0"
              disabled={summary.walks.length === 0}
              onClick={() => onShowWalks(t)}
            >
              <Icon name="users-round" className="size-3.5" />
            </Button>
          </div>
        );
      })}
    </div>
  );
}

function CheckoutTable({
  rows,
  summaries,
  progressByTurf,
  onOpen,
  onShowWalks,
  onShowTurfMap,
  onShowZoneMap,
}: {
  rows: BoardTurf[];
  summaries: (turfId: string) => WalkSummary;
  progressByTurf: Map<string, number> | null;
  onOpen: (turf: BoardTurf) => void;
  onShowWalks: (turf: BoardTurf) => void;
  onShowTurfMap: (turf: BoardTurf) => void;
  onShowZoneMap: (turf: BoardTurf) => void;
}) {
  const tz = DEFAULT_DISPLAY_TIMEZONE;
  return (
    <Table containerClassName="min-h-0 flex-1 overflow-y-auto" className="table-fixed">
      <TableHeader className="[&_th]:sticky [&_th]:top-0 [&_th]:z-10 [&_th]:bg-background">
        <TableRow>
          <TableHead className="w-20">Turf</TableHead>
          <TableHead className="w-30">Code</TableHead>
          <TableHead className="w-24">Walked</TableHead>
          <TableHead className="w-16">Status</TableHead>
          <TableHead className="w-22">People</TableHead>
          <TableHead className="w-22">Doors</TableHead>
          <TableHead className="w-20">Progress</TableHead>
          <TableHead className="">Canvassers</TableHead>
          <TableHead className="">Zone</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.length === 0 ? (
          <TableRow className="h-10">
            <TableCell colSpan={9}>
              <Pill>
                <span>No turfs yet</span>
              </Pill>
            </TableCell>
          </TableRow>
        ) : null}
        {rows.map((t) => {
          const summary = summaries(t.turfId);
          const pct = progressByTurf
            ? progressPct(progressByTurf.get(t.turfId) ?? 0, t.personCount)
            : null;
          const last = summary.walks[summary.walks.length - 1];
          return (
            <TableRow key={t.turfId} data-turf-row={t.turfId}>
              <TableCell>
                <Button
                  variant="outline"
                  className="w-full justify-start"
                  onClick={() => onShowTurfMap(t)}
                >
                  <Icon name="map" className="size-3.5 shrink-0" />
                  <span className="font-mono tabular-nums">{turfLabel(t.name)}</span>
                </Button>
              </TableCell>
              <TableCell>
                <Button
                  variant="outline"
                  className="w-full justify-start"
                  disabled={!t.turfCode || t.status !== "active"}
                  onClick={() => onOpen(t)}
                >
                  <Icon name="send" className="size-3.5" />
                  <span className="font-mono tabular-nums">{t.turfCode}</span>
                </Button>
              </TableCell>
              <TableCell>
                <Pill className="font-mono tabular-nums">
                  {last ? (
                    <span className="flex items-center gap-1.5">
                      {summary.walks.length >= 2 ? (
                        <Icon name="check-check" className="size-4" />
                      ) : (
                        <Icon name="check" className="size-4" />
                      )}
                      {formatMonthDay(last.openedAt, tz)}
                    </span>
                  ) : null}
                </Pill>
              </TableCell>
              <TableCell>
                {summary.live ? (
                  <Pill className="justify-center" color={BLUE}>
                    <Icon name="radio" className="size-4" />
                  </Pill>
                ) : summary.pending ? (
                  <Pill className="justify-center" color={BLUE}>
                    <Icon name="loader-circle" className="size-4 animate-spin" />
                  </Pill>
                ) : (
                  <Pill />
                )}
              </TableCell>
              <TableCell>
                <Pill variant="number" className="gap-1.5">
                  <Icon name="user-round" className="size-3.5 shrink-0 text-foreground" />
                  {t.personCount != null ? t.personCount.toLocaleString() : "—"}
                </Pill>
              </TableCell>
              <TableCell>
                <Pill variant="number" className="gap-1.5">
                  <Icon name="door-closed" className="size-3.5 shrink-0 text-foreground" />
                  {doorLabel(t.doorCount)}
                </Pill>
              </TableCell>
              <TableCell>
                <Pill
                  variant="number"
                  color={pct !== null && pct > 0 ? progressColor(pct) : undefined}
                >
                  {pct !== null ? (
                    <span className="animate-in fade-in duration-100">{pct}%</span>
                  ) : null}
                </Pill>
              </TableCell>
              <TableCell>
                <Button
                  variant="outline"
                  className="w-full justify-start"
                  disabled={summary.walks.length === 0}
                  onClick={() => onShowWalks(t)}
                >
                  <Icon name="users-round" className="size-3.5 shrink-0" />
                  <span className="min-w-0 truncate">{summary.names.join(", ")}</span>
                </Button>
              </TableCell>
              <TableCell>
                {regionName(t) ? (
                  <Button
                    variant="outline"
                    className="w-full justify-start"
                    onClick={() => onShowZoneMap(t)}
                  >
                    <Icon name="map" className="size-3.5 shrink-0" />
                    <span className="min-w-0 truncate">{regionName(t)}</span>
                  </Button>
                ) : (
                  <Pill className="min-w-0">
                    <span className="truncate">—</span>
                  </Pill>
                )}
              </TableCell>
            </TableRow>
          );
        })}
      </TableBody>
    </Table>
  );
}

function WalksDialog({
  turf,
  open,
  onOpenChange,
  summaries,
}: {
  turf: BoardTurf | null;
  open: boolean;
  onOpenChange: (next: boolean) => void;
  summaries: (turfId: string) => WalkSummary;
}) {
  const tz = DEFAULT_DISPLAY_TIMEZONE;
  const walks = turf ? summaries(turf.turfId).walks : [];
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-[360px] max-w-[90vw]">
        {turf ? (
          <>
            <DialogTitle className="text-sm font-normal tracking-normal text-foreground italic">
              Turf {turfLabel(turf.name)}
              {regionName(turf) ? ` — ${regionName(turf)}` : ""}
            </DialogTitle>
            <div className="flex flex-col gap-2">
              {walks.map((w) => (
                <div
                  key={w.walkId}
                  className="flex items-baseline justify-between gap-3 rounded-lg border border-border px-3 py-2 text-sm"
                >
                  <span className="min-w-0 truncate font-medium">{w.canvasserName}</span>
                  <span className="shrink-0 text-muted-foreground tabular-nums">
                    {formatMonthDay(w.openedAt, tz)} {formatTime(w.openedAt, tz)}
                  </span>
                </div>
              ))}
            </div>
            <div className="mt-2 flex justify-end">
              <DialogClose render={<Button variant="outline" />}>Close</DialogClose>
            </div>
          </>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

function TurfMapDialog({
  client,
  turf,
  open,
  onOpenChange,
}: {
  client: CheckoutClient;
  turf: BoardTurf | null;
  open: boolean;
  onOpenChange: (next: boolean) => void;
}) {
  const { data } = useQuery({
    ...checkoutTurfMapQuery(client, turf?.turfId ?? ""),
    enabled: turf !== null && open,
  });
  const shapes = useMemo(() => {
    if (!turf || !data?.geometry) return undefined;
    const feature: Feature = {
      type: "Feature",
      geometry: data.geometry,
      properties: { zoneId: turf.turfId, opacity: 0.2, lineWidth: 1, lineOpacity: 1 },
    };
    return { type: "FeatureCollection", features: [feature] } as FeatureCollection;
  }, [turf, data]);
  const bounds = useMemo(() => {
    if (!shapes?.features[0]) return null;
    return bboxOfFeature(shapes.features[0]);
  }, [shapes]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[720px]">
        {turf ? (
          <>
            <DialogTitle className="mb-2.5 pr-10 text-sm leading-tight font-normal tracking-normal text-foreground italic">
              Turf {turfLabel(turf.name)}
              {regionName(turf) ? ` — ${regionName(turf)}` : ""}
            </DialogTitle>
            <DialogCloseX />
            <MapView
              className="h-[65dvh] md:h-[60vh]"
              zonePerimeters={shapes}
              fitBounds={bounds}
              loading={!data}
              loadingSpinner
              streetsAlwaysOn
              streetsBelow
            />
          </>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

function ZoneMapDialog({
  client,
  campaignId,
  group,
  open,
  onOpenChange,
  summaries,
  progressByTurf,
}: {
  client: CheckoutClient;
  campaignId: string;
  group: { zoneId: string | null; name: string; turfs: BoardTurf[] } | null;
  open: boolean;
  onOpenChange: (next: boolean) => void;
  summaries: (turfId: string) => WalkSummary;
  progressByTurf: Map<string, number> | null;
}) {
  const { data: zoneData } = useQuery({
    ...checkoutZoneMapQuery(client, campaignId, group?.zoneId ?? null),
    enabled: group !== null && open,
  });
  const shapes = useMemo(() => {
    if (!group || !zoneData) return undefined;
    const geometryByTurf = new Map(zoneData.map((g) => [g.turfId, g.geometry]));
    const features: Feature[] = [];
    for (const t of group.turfs) {
      const geometry = geometryByTurf.get(t.turfId);
      if (!geometry) continue;
      const s = summaries(t.turfId);
      const pct = progressPct(progressByTurf?.get(t.turfId) ?? 0, t.personCount) ?? 0;
      const color = s.live || s.pending ? BLUE : pct > 0 ? progressColor(pct) : null;
      features.push({
        type: "Feature",
        geometry,
        properties: {
          zoneId: t.turfId,
          lineWidth: 1,
          lineOpacity: 1,
          ...(color ? { color, lineColor: color, opacity: 0.4 } : { opacity: 0.2 }),
        },
      });
    }
    return { type: "FeatureCollection", features } as FeatureCollection;
  }, [group, zoneData, summaries, progressByTurf]);
  const bounds = useMemo(() => {
    if (!shapes?.features.length) return null;
    return bboxOfFeatures(shapes.features);
  }, [shapes]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[720px]">
        {group ? (
          <>
            <DialogTitle className="mb-2.5 pr-10 text-sm leading-tight font-normal tracking-normal text-foreground italic">
              {group.name}
            </DialogTitle>
            <DialogCloseX />
            <MapView
              className="h-[65dvh] md:h-[60vh]"
              zonePerimeters={shapes}
              fitBounds={bounds}
              loading={!zoneData}
              loadingSpinner
              streetsAlwaysOn
              streetsBelow
            />
          </>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

function bboxOfFeature(f: Feature): [number, number, number, number] | null {
  return bboxOfFeatures([f]);
}

function bboxOfFeatures(features: Feature[]): [number, number, number, number] | null {
  let minLng = Infinity;
  let minLat = Infinity;
  let maxLng = -Infinity;
  let maxLat = -Infinity;
  const visit = (coords: unknown) => {
    if (!Array.isArray(coords)) return;
    if (typeof coords[0] === "number" && typeof coords[1] === "number") {
      minLng = Math.min(minLng, coords[0]);
      maxLng = Math.max(maxLng, coords[0]);
      minLat = Math.min(minLat, coords[1]);
      maxLat = Math.max(maxLat, coords[1]);
      return;
    }
    for (const c of coords) visit(c);
  };
  for (const f of features) {
    if ("coordinates" in f.geometry) visit(f.geometry.coordinates);
  }
  return minLng === Infinity ? null : [minLng, minLat, maxLng, maxLat];
}
