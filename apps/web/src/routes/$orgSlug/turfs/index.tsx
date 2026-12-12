import { useMutation, useQuery, useQueryClient, useSuspenseQuery } from "@tanstack/react-query";
import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { QRCodeSVG } from "qrcode.react";
import { useEffect, useMemo, useState } from "react";
import { tintStyle } from "~/components/badge";
import { Button } from "~/components/button";
import { Dialog, DialogClose, DialogContent, DialogTitle } from "~/components/dialog";
import { EditorHeader } from "~/components/editor-header";
import { Filter } from "~/components/filter";
import { Icon } from "~/components/icon";
import { Page } from "~/components/page";
import { ToggleGroup, ToggleGroupItem } from "~/components/toggle-group";
import { type ArchiveError, TurfBoard } from "~/components/turf-board";
import { connectBoard, useStreamUp } from "~/lib/board-refresh";
import { BLUE } from "~/lib/palette";
import { campaignsListQuery } from "~/lib/queries/campaigns";
import { progressQuery } from "~/lib/queries/progress";
import { turfMapDataQuery, turfsListQuery, zoneMapDataQuery } from "~/lib/queries/turfs";
import { walksListQuery, walksLiveQuery } from "~/lib/queries/walks";
import { DEFAULT_DISPLAY_TIMEZONE } from "~/lib/timezones";
import {
  type BoardTurf,
  type BoardWalk,
  type WalkSummary,
  filterTurfsByZone,
  regionOptions as regionOptionsOf,
  sortTurfRows,
  summariesFromPayload,
  turfIsShowable,
  turfTitle,
} from "~/lib/turf-board";
import { buildTurfLink } from "~/lib/turf-link";
import { useFadeOnce } from "~/lib/use-fade-once";
import { cn } from "~/lib/utils";
import { client } from "~/rpc/client";

type TurfsSearch = {
  campaignId: string | null;
  zoneId: string | null;
};

export const Route = createFileRoute("/$orgSlug/turfs/")({
  validateSearch: (search): TurfsSearch => ({
    campaignId: typeof search.campaignId === "string" ? search.campaignId : null,
    zoneId: typeof search.zoneId === "string" ? search.zoneId : null,
  }),
  loaderDeps: ({ search }) => ({ campaignId: search.campaignId }),
  loader: ({ context: { queryClient }, deps }) =>
    Promise.all([
      queryClient.fetchQuery(turfsListQuery(deps.campaignId)),
      queryClient.fetchQuery(walksListQuery(deps.campaignId)),
      queryClient.fetchQuery(progressQuery(deps.campaignId)),
      queryClient.fetchQuery(campaignsListQuery()),
    ]),
  component: TurfsIndex,
});

// Instant board updates: the server publishes an SSE nudge when a scan
// or walk mutation lands, and the board refetches immediately instead of
// waiting out the poll. Nudges aren't replayed, so a (re)connect
// refetches too.
function useLiveRefresh() {
  const { orgSlug } = Route.useParams();
  const queryClient = useQueryClient();
  useEffect(() => connectBoard(`/api/web/${orgSlug}/live`, queryClient), [orgSlug, queryClient]);
}

function TurfsIndex() {
  const { campaignId, zoneId } = Route.useSearch();
  const navigate = useNavigate({ from: Route.fullPath });
  const shouldFade = useFadeOnce("/turfs");
  const { session } = Route.useRouteContext();
  const tz = session?.user.displayTimezone ?? DEFAULT_DISPLAY_TIMEZONE;
  useLiveRefresh();

  // SPA-shell cold boots skip route loaders, so data arrives via component
  // mount; suspending keeps the campaign filter from painting label-less.
  const { data: campaigns } = useSuspenseQuery(campaignsListQuery());
  const allRows = useTurfRows(campaignId);
  const rows = useMemo(() => filterTurfsByZone(allRows, zoneId), [allRows, zoneId]);
  const summaries = useWalkSummaries(campaignId);
  const progressByTurf = useProgressByTurf(campaignId);
  const { archiveWalk, error: archiveError } = useArchiveWalk();

  const [view, setView] = useState<"cards" | "table">("cards");

  // Open flag and turf snapshot split so the body doesn't flash empty
  // during the close animation.
  const [qrTurf, setQrTurf] = useState<BoardTurf | null>(null);
  const [qrOpen, setQrOpen] = useState(false);
  const showQr = (turf: BoardTurf) => {
    setQrTurf(turf);
    setQrOpen(true);
  };

  // Back/Next page the QR dialog through the current filter's rows in
  // display order — show, scan, next, without leaving the dialog (Back
  // covers "did the previous one actually finish?"). Both stop at the
  // ends (no wrap: silently returning to turf 01 mid-run would be worse
  // than a disabled button) and skip codeless/archived turfs.
  const [prevQrTurf, nextQrTurf] = useMemo(() => {
    if (!qrTurf) return [null, null];
    const i = rows.findIndex((t) => t.turfId === qrTurf.turfId);
    if (i < 0) return [null, null];
    return [
      rows.slice(0, i).reverse().find(turfIsShowable) ?? null,
      rows.slice(i + 1).find(turfIsShowable) ?? null,
    ];
  }, [rows, qrTurf]);

  const onSearchChange = (patch: Partial<TurfsSearch>, replace = false) => {
    void navigate({ search: (prev) => ({ ...prev, ...patch }), replace });
  };

  const campaignOptions =
    campaigns?.filter((c) => !c.isArchived).map((c) => ({ value: c.campaignId, label: c.name })) ??
    [];
  const campaignName =
    campaignId === null
      ? null
      : (campaigns?.find((c) => c.campaignId === campaignId)?.name ?? null);

  // Region options come from the turfs in view (already campaign-scoped).
  // Zoneless campaigns cut against the whole segment, so the segment
  // stands in as the region — organizers think in zones, and a second
  // segment column (or filter) would be noise.
  const regionOptions = useMemo(() => regionOptionsOf(allRows), [allRows]);
  const regionLabel =
    zoneId === null ? "All zones" : (regionOptions.find((z) => z.value === zoneId)?.label ?? null);

  // Same filters on every viewport, "All" available and default — no
  // per-viewport conditioning. Changing the campaign resets the zone,
  // full stop — one predictable rule in every direction. Anything
  // cleverer breaks: a held-over zone can be invalid for the new
  // campaign (different zone group, or a same-named zone under a
  // different id), and zone validity is only provable from the All
  // view's rows, so a conditional hold acts differently depending on
  // where you came from.
  const campaignFilter = (
    <Filter
      icon={<Icon name="megaphone" className="size-3.5" />}
      label={campaignId === null ? "All campaigns" : campaignName}
      value={campaignId}
      options={campaignOptions}
      allLabel="All campaigns"
      onChange={(next) => onSearchChange({ campaignId: next, zoneId: null })}
    />
  );
  const zoneFilter = (
    <Filter
      icon={<Icon name="waypoints" className="size-3.5" />}
      label={regionLabel}
      value={zoneId}
      options={regionOptions}
      allLabel="All zones"
      onChange={(next) => onSearchChange({ zoneId: next })}
    />
  );

  return (
    <Page className={cn("md:flex md:h-[calc(100vh-3.5rem)] md:flex-col", shouldFade)}>
      <EditorHeader title="Turfs" subtitle="Sign out and track">
        <div className="flex w-full items-center gap-2 md:w-auto">
          {campaignFilter}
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
        {zoneFilter}
      </EditorHeader>
      <TurfBoard
        rows={rows}
        allRows={allRows}
        summaries={summaries}
        progressByTurf={progressByTurf}
        tz={tz}
        view={view}
        primaryAction={{ icon: "qr-code", label: "Scan", onClick: showQr }}
        walkHistory="expand"
        showCampaignColumn
        onArchive={archiveWalk}
        archiveError={archiveError}
        turfMapQuery={turfMapDataQuery}
        zoneMapQuery={zoneMapDataQuery}
      />
      <QrDialog
        turf={qrTurf}
        summary={qrTurf ? summaries(qrTurf.turfId) : null}
        open={qrOpen}
        onOpenChange={setQrOpen}
        onBack={prevQrTurf ? () => setQrTurf(prevQrTurf) : null}
        onNext={nextQrTurf ? () => setQrTurf(nextQrTurf) : null}
      />
    </Page>
  );
}

// Campaign-scoped rows in board order; the zone filter applies on top so
// the zone map and zone menu always see the whole campaign.
function useTurfRows(campaignId: string | null) {
  const { data } = useSuspenseQuery(turfsListQuery(campaignId));
  return useMemo(() => sortTurfRows(data), [data]);
}

function useWalkSummaries(campaignId: string | null) {
  const streamUp = useStreamUp();
  const { data } = useQuery(walksLiveQuery(campaignId, streamUp));
  return useMemo(() => summariesFromPayload(data?.walks ?? [], data?.scans ?? []), [data]);
}

// Null until progress loads — a turf absent from a loaded result means
// genuinely zero attempts; an absent result means "don't know yet".
function useProgressByTurf(campaignId: string | null) {
  const { data } = useQuery(progressQuery(campaignId));
  return useMemo(() => (data ? new Map(data.map((r) => [r.turfId, r.attempted])) : null), [data]);
}

// Archive a walk, with a self-clearing error for the refusal case.
function useArchiveWalk() {
  const queryClient = useQueryClient();
  const [error, setError] = useState<ArchiveError | null>(null);
  useEffect(() => {
    if (!error) return;
    const id = setTimeout(() => setError(null), 4_000);
    return () => clearTimeout(id);
  }, [error]);
  const archive = useMutation({
    mutationFn: (walk: BoardWalk) => client.walks.archive({ walkId: walk.walkId }),
    onSuccess: () => {
      setError(null);
      void queryClient.invalidateQueries({ queryKey: ["walks"] });
    },
    onError: (e, walk) => setError({ turfId: walk.turfId, message: e.message }),
  });
  return { archiveWalk: (walk: BoardWalk) => archive.mutate(walk), error };
}

// ---------------------------------------------------------------------------
// QR dialog
// ---------------------------------------------------------------------------

// QR codes carry the deployment's own URL, which every shipped scanner
// reads; the copyable link takes the resolver form that opens the app
// from a tap.
function qrValue(code: string) {
  return `${window.location.origin}/t/${code}`;
}
function turfLink(code: string) {
  return buildTurfLink(window.location.host, code);
}

// "Prefix First Last +N": the first name truncates to the available
// space; the overflow count is pinned and never clipped, so multiple
// walkers always register even at dialog width.
function NamesLine({ prefix, names }: { prefix: string; names: string[] }) {
  return (
    <span className="flex min-w-0 items-baseline gap-1">
      <span className="truncate">
        {prefix} {names[0]}
      </span>
      {names.length > 1 ? <span className="shrink-0">+{names.length - 1}</span> : null}
    </span>
  );
}

// Walk state inside the dialog, so a lead flipping through with Next
// can't accidentally re-hand-out a turf that's already pending, out, or
// walked. Rendered as an inset card matching the QR/code plates: white
// for the calm state, blue for now-activity. Live via the same summaries
// the board uses — a scan landing while the dialog is open flips this
// card in front of the lead.
function QrStatus({ summary }: { summary: WalkSummary }) {
  const card = "flex items-center gap-2 rounded-lg border p-2.5 text-sm shadow-inner";
  if (summary.live) {
    return (
      <div
        className={cn(card, "badge-tint border-black/15 dark:border-white/18")}
        style={tintStyle(BLUE)}
      >
        <Icon name="radio" className="size-4 shrink-0 [stroke-width:2.5]" />
        <NamesLine prefix="Out with" names={summary.activeNames} />
      </div>
    );
  }
  if (summary.pending) {
    return (
      <div
        className={cn(card, "badge-tint border-black/15 dark:border-white/18")}
        style={tintStyle(BLUE)}
      >
        <Icon name="loader-circle" className="size-4 shrink-0 animate-spin [stroke-width:2.5]" />
        <span>Signing out…</span>
      </div>
    );
  }
  if (summary.walks.length > 0) {
    return (
      <div className={cn(card, "border-border bg-white text-foreground dark:bg-transparent")}>
        {summary.walks.length >= 2 ? (
          <Icon name="check-check" className="size-4 shrink-0 [stroke-width:2.5]" />
        ) : (
          <Icon name="check" className="size-4 shrink-0 [stroke-width:2.5]" />
        )}
        <NamesLine prefix="Walked by" names={summary.names} />
      </div>
    );
  }
  return (
    <div className={cn(card, "border-border bg-white text-muted-foreground dark:bg-transparent")}>
      Needs to be signed out
    </div>
  );
}

function QrDialog({
  turf,
  summary,
  open,
  onOpenChange,
  onBack,
  onNext,
}: {
  turf: BoardTurf | null;
  summary: WalkSummary | null;
  open: boolean;
  onOpenChange: (next: boolean) => void;
  onBack: (() => void) | null;
  onNext: (() => void) | null;
}) {
  // Copy feedback: the icon inside the code plate flips to a check for a
  // beat. Reset whenever the dialog moves to another turf.
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    setCopied(false);
  }, [turf?.turfId]);
  useEffect(() => {
    if (!copied) return;
    const id = setTimeout(() => setCopied(false), 1_500);
    return () => clearTimeout(id);
  }, [copied]);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-[300px] max-w-[80vw]">
        {turf?.turfCode && summary ? (
          <>
            <DialogTitle className="text-sm font-normal tracking-normal text-foreground italic tabular-nums">
              {turfTitle(turf)}
            </DialogTitle>
            <div className="flex flex-col gap-3">
              <QrStatus summary={summary} />
              {/* QR plate stays white in dark mode — inverted codes are
                  off-spec and many scanners can't read them. */}
              <div className="rounded-lg border border-border bg-white p-4 shadow-inner">
                <QRCodeSVG
                  value={qrValue(turf.turfCode)}
                  size={512}
                  marginSize={0}
                  className="h-auto w-full"
                />
              </div>
              {/* The whole plate copies the turf's link: it carries the
                  web address too and opens the app from a tap. The icon is
                  the affordance (and flips to a check as feedback). */}
              <button
                type="button"
                aria-label="Copy link"
                onClick={() => {
                  void navigator.clipboard.writeText(turfLink(turf.turfCode!));
                  setCopied(true);
                }}
                className={cn(
                  "flex w-full items-center justify-center gap-2.5",
                  "rounded-lg border border-border bg-white py-2 shadow-inner dark:bg-transparent",
                )}
              >
                <span className="font-mono text-2xl tracking-widest text-foreground tabular-nums">
                  {turf.turfCode}
                </span>
                {copied ? (
                  <Icon
                    name="check"
                    className="size-4 shrink-0 text-foreground [stroke-width:2.5] animate-in fade-in duration-300"
                  />
                ) : (
                  <Icon
                    name="copy"
                    className="size-4 shrink-0 text-foreground [stroke-width:2.5] animate-in fade-in duration-300"
                  />
                )}
              </button>
              <div className="mt-1 flex items-center justify-between">
                <DialogClose render={<Button variant="outline" />}>Close</DialogClose>
                <span className="flex items-center gap-2">
                  <Button variant="outline" disabled={!onBack} onClick={() => onBack?.()}>
                    Back
                  </Button>
                  <Button disabled={!onNext} onClick={() => onNext?.()}>
                    Next
                  </Button>
                </span>
              </div>
            </div>
          </>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}
