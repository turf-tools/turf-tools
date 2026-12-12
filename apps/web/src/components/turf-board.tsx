import { type QueryKey, type UseQueryOptions, useQuery } from "@tanstack/react-query";
import type { Feature, FeatureCollection, Geometry } from "geojson";
import { useAtomValue } from "jotai";
import polylabel from "polylabel";
import { useMemo, useState } from "react";
import { tintStyle } from "~/components/badge";
import { Button } from "~/components/button";
import { DialogError } from "~/components/callout";
import { Dialog, DialogCloseX, DialogContent, DialogTitle } from "~/components/dialog";
import { Icon } from "~/components/icon";
import { Map as MapView } from "~/components/map";
import { Pill } from "~/components/pill";
import { Switch } from "~/components/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "~/components/table";
import { darkAtom } from "~/lib/atoms/theme";
import { formatMonthDay, formatTime } from "~/lib/format";
import { bboxOfFeatures } from "~/lib/geometry";
import type { IconName } from "~/lib/icon-names";
import { BLUE, progressColor } from "~/lib/palette";
import {
  type BoardTurf,
  type BoardWalk,
  type WalkSummary,
  doorLabel,
  groupRows,
  progressPct,
  regionId,
  regionName,
  turfIsShowable,
  turfLabel,
  turfTitle,
  walkIsLive,
} from "~/lib/turf-board";
import { cn, parseHexRgb } from "~/lib/utils";
import { colorFor } from "~/lib/zone-colors";

// Observable-10 hues — the same categorical palette zones use, so the
// board reads as part of the site rather than the legacy app. Color has
// ONE meaning: blue = happening now (pending/live). Walked history is
// neutral — the check iconography carries it.

export type BoardPrimaryAction = {
  icon: IconName;
  label: string;
  onClick: (turf: BoardTurf) => void;
};

export type Summaries = (turfId: string) => WalkSummary;

// Null until progress loads — a turf absent from a loaded map means
// genuinely zero attempts; a null map means "don't know yet".
export type ProgressByTurf = Map<string, number> | null;

// A refused archive, pinned to the turf whose walk it was so only that
// card or dialog shows it.
export type ArchiveError = { turfId: string; message: string };

export type WalkHistoryMode = "expand" | "summary";

export type TurfMapData = { geometry: Geometry; buildingCoords: [number, number][] } | null;
export type ZoneMapData = {
  turfId: string;
  geometry: Geometry;
  buildingCoords: [number, number][];
}[];

export type TurfMapQuery<TData extends TurfMapData, TKey extends QueryKey> = (
  turfId: string,
) => UseQueryOptions<TData, Error, TData, TKey>;
export type ZoneMapQuery<TData extends ZoneMapData, TKey extends QueryKey> = (
  campaignId: string,
  zoneId: string | null,
) => UseQueryOptions<TData, Error, TData, TKey>;

export type ZoneMapGroup = {
  campaignId: string;
  zoneId: string | null;
  name: string;
  turfs: BoardTurf[];
};

function pctFor(progressByTurf: ProgressByTurf, t: BoardTurf) {
  return progressByTurf ? progressPct(progressByTurf.get(t.turfId) ?? 0, t.personCount) : null;
}

function archiveMessage(error: ArchiveError | null | undefined, turfId: string) {
  return error?.turfId === turfId ? error.message : null;
}

// ---------------------------------------------------------------------------
// Board — mobile cards/compact + desktop table, with the walks and map
// dialogs. Holds only dialog open state; the route supplies all data.
// ---------------------------------------------------------------------------

export function TurfBoard<
  TTurfData extends TurfMapData,
  TTurfKey extends QueryKey,
  TZoneData extends ZoneMapData,
  TZoneKey extends QueryKey,
>({
  rows,
  allRows,
  summaries,
  progressByTurf,
  tz,
  view,
  primaryAction,
  walkHistory,
  showCampaignColumn = true,
  emptyLabel,
  onArchive,
  archiveError,
  turfMapQuery,
  zoneMapQuery,
}: {
  rows: BoardTurf[];
  // Zone-unfiltered rows, so the zone map always shows the whole zone
  // whatever the filter.
  allRows: BoardTurf[];
  summaries: Summaries;
  progressByTurf: ProgressByTurf;
  tz: string;
  // Mobile-only rendering choice; desktop is always the table.
  view: "cards" | "table";
  primaryAction: BoardPrimaryAction;
  walkHistory: WalkHistoryMode;
  showCampaignColumn?: boolean;
  emptyLabel?: string;
  onArchive?: (walk: BoardWalk) => void;
  archiveError?: ArchiveError | null;
  turfMapQuery: TurfMapQuery<TTurfData, TTurfKey>;
  zoneMapQuery: ZoneMapQuery<TZoneData, TZoneKey>;
}) {
  // Dialogs: open flag and snapshot split so the body doesn't flash
  // empty during the close animation.
  const [walksTurf, setWalksTurf] = useState<BoardTurf | null>(null);
  const [walksOpen, setWalksOpen] = useState(false);
  const showWalks = (turf: BoardTurf) => {
    setWalksTurf(turf);
    setWalksOpen(true);
  };
  const [turfMapTurf, setTurfMapTurf] = useState<BoardTurf | null>(null);
  const [turfMapOpen, setTurfMapOpen] = useState(false);
  const showTurfMap = (turf: BoardTurf) => {
    setTurfMapTurf(turf);
    setTurfMapOpen(true);
  };
  // The group is every turf sharing the clicked row's (campaign, region).
  const [zoneMapGroup, setZoneMapGroup] = useState<ZoneMapGroup | null>(null);
  const [zoneMapOpen, setZoneMapOpen] = useState(false);
  const showZoneMap = (turf: BoardTurf) => {
    const region = regionName(turf);
    setZoneMapGroup({
      campaignId: turf.campaignId,
      zoneId: turf.zoneId,
      name: region ? `${turf.campaignName} / ${region}` : turf.campaignName,
      turfs: allRows.filter(
        (r) => r.campaignId === turf.campaignId && regionId(r) === regionId(turf),
      ),
    });
    setZoneMapOpen(true);
  };
  // Both viewport trees stay mounted (CSS-gated), so match by data
  // attribute and take the visible element.
  const scrollToTurf = (turfId: string) => {
    setZoneMapOpen(false);
    requestAnimationFrame(() => {
      const el = Array.from(document.querySelectorAll(`[data-turf-row="${turfId}"]`)).find(
        (node): node is HTMLElement => node instanceof HTMLElement && node.offsetParent !== null,
      );
      el?.scrollIntoView({ behavior: "smooth", block: "center" });
    });
  };

  const shared = { rows, summaries, progressByTurf, primaryAction, emptyLabel };
  return (
    <>
      <div className="md:hidden">
        {view === "cards" ? (
          <TurfCards
            {...shared}
            tz={tz}
            walkHistory={walkHistory}
            onArchive={onArchive}
            archiveError={archiveError}
            onShowZoneMap={showZoneMap}
            onShowTurfMap={showTurfMap}
          />
        ) : (
          <CompactList
            {...shared}
            onShowWalks={showWalks}
            onShowZoneMap={showZoneMap}
            onShowTurfMap={showTurfMap}
          />
        )}
      </div>
      <div className="hidden min-h-0 flex-1 flex-col md:flex">
        <TurfsTable
          {...shared}
          tz={tz}
          showCampaignColumn={showCampaignColumn}
          onShowWalks={showWalks}
          onShowZoneMap={showZoneMap}
          onShowTurfMap={showTurfMap}
        />
      </div>
      <WalksDialog
        turf={walksTurf}
        open={walksOpen}
        onOpenChange={setWalksOpen}
        summaries={summaries}
        tz={tz}
        onArchive={onArchive}
        archiveError={archiveError}
      />
      <ZoneMapDialog
        group={zoneMapGroup}
        open={zoneMapOpen}
        onOpenChange={setZoneMapOpen}
        onSelectTurf={scrollToTurf}
        summaries={summaries}
        progressByTurf={progressByTurf}
        query={zoneMapQuery}
      />
      <TurfMapDialog
        turf={turfMapTurf}
        open={turfMapOpen}
        onOpenChange={setTurfMapOpen}
        query={turfMapQuery}
      />
    </>
  );
}

function EmptyPill({ label = "No results" }: { label?: string }) {
  return (
    <Pill>
      <span>{label}</span>
    </Pill>
  );
}

// ---------------------------------------------------------------------------
// Indicators — badges are non-interactive (Pill); actions are Buttons
// ---------------------------------------------------------------------------

// Check once walked (with the most recent date — useful when scanning
// the table), double check for two or more walks. Blank (not a dash)
// when empty — the legacy card idiom.
export function WalkedBadge({ summary, tz }: { summary: WalkSummary; tz: string }) {
  const last = summary.walks[summary.walks.length - 1];
  // Chrome-first: the pill paints with the table (blank = unwalked or still
  // loading) and stays mounted so its background never blinks; only the
  // content mounts, with a fade.
  return (
    <Pill className="font-mono tabular-nums">
      {last ? (
        <span className="flex items-center gap-1.5 animate-in fade-in duration-100">
          {summary.walks.length >= 2 ? (
            <Icon name="check-check" className="size-4" />
          ) : (
            <Icon name="check" className="size-4" />
          )}
          {formatMonthDay(last.openedAt, tz)}
        </span>
      ) : null}
    </Pill>
  );
}

// Live signal: radio while someone has the turf open; spinner while a
// scan is in flight (code resolved, walk not yet landed).
export function StatusBadge({ summary }: { summary: WalkSummary }) {
  if (summary.live) {
    return (
      <Pill className="justify-center" color={BLUE}>
        <Icon name="radio" className="size-4" />
      </Pill>
    );
  }
  if (summary.pending) {
    return (
      <Pill className="justify-center" color={BLUE}>
        <Icon name="loader-circle" className="size-4 animate-spin" />
      </Pill>
    );
  }
  return <Pill />;
}

export function ProgressPill({ pct }: { pct: number | null }) {
  // Chrome-first like WalkedBadge; the value fades in on arrival. No
  // transition on the tint: its background is 25%-alpha, and interpolating
  // from the opaque gray sags through a washed-out middle.
  return (
    <Pill variant="number" color={pct !== null && pct > 0 ? progressColor(pct) : undefined}>
      {pct !== null ? <span className="animate-in fade-in duration-100">{pct}%</span> : null}
    </Pill>
  );
}

export function CompactStatus({ summary, cell }: { summary: WalkSummary; cell: string }) {
  const active = summary.live || summary.pending;
  return (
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
  );
}

// ---------------------------------------------------------------------------
// Walk table (expanded card + canvassers dialog)
// ---------------------------------------------------------------------------

// Inset mini-table: dividers stop at the container padding rather than
// running edge-to-edge. No End column: audit detail that doesn't earn
// its width (Walked + the live badge carry the story). table-fixed so a
// marathon name truncates instead of scrunching the time column. The
// remove button renders only when `onArchive` is supplied.
export function WalkTable({
  walks,
  tz,
  onArchive,
}: {
  walks: BoardWalk[];
  tz: string;
  onArchive?: (walk: BoardWalk) => void;
}) {
  if (walks.length === 0) {
    return <div className="py-2 text-sm text-muted-foreground">No walks yet</div>;
  }
  return (
    <table className="w-full table-fixed text-sm">
      <thead>
        <tr className="text-left text-muted-foreground">
          <th className="h-8 w-20 md:w-42 font-normal">Walked</th>
          <th className="h-8 font-normal">Canvasser</th>
          <th className="h-8 w-14 font-normal" />
        </tr>
      </thead>
      <tbody>
        {[...walks].reverse().map((w) => (
          <tr key={w.walkId} className="border-t border-border/60">
            <td className="h-9 font-mono tabular-nums">
              {formatMonthDay(w.openedAt, tz)}
              <span className="hidden md:inline"> {formatTime(w.openedAt, tz)}</span>
            </td>
            <td className="h-9 pr-2">
              {w.canvasserPhone ? (
                <Button
                  variant="ghost"
                  size="sm"
                  nativeButton={false}
                  // px tightens the hover wash; -ml matches it so the name
                  // stays flush with the column (and with phone-less rows).
                  // max-w gives back the shift + trailing pad so a truncated
                  // name + icon reaches the column edge instead of stopping
                  // a padding's-width short.
                  className="-ml-1.5 px-1.5 max-w-[calc(100%+0.75rem)] min-w-0 font-normal"
                  render={<a href={`sms:${w.canvasserPhone}`} />}
                >
                  <span className="truncate">{w.canvasserName}</span>
                  <Icon
                    name="phone"
                    className="ml-px size-3.5 shrink-0 text-muted-foreground [stroke-width:2.25]"
                  />
                </Button>
              ) : (
                <span className="block truncate">{w.canvasserName}</span>
              )}
            </td>
            <td className="h-9">
              <span className="flex items-center justify-end gap-1">
                {walkIsLive(w) ? (
                  <Icon
                    name="radio"
                    className="size-4 shrink-0 text-muted-foreground [stroke-width:2.5]"
                  />
                ) : null}
                {onArchive ? (
                  // -mr overhangs the hover wash so the glyph sits on the
                  // column edge (the name button's -ml trick).
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    className="-mr-[8px]"
                    aria-label="Remove sign-out"
                    onClick={() => onArchive(w)}
                  >
                    <Icon name="x" className="size-4 text-muted-foreground [stroke-width:2.5]" />
                  </Button>
                ) : null}
              </span>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

// ---------------------------------------------------------------------------
// Mobile group heading
// ---------------------------------------------------------------------------

// "Campaign / Zone" label with a right-aligned "View map" text action
// (baseline-aligned with the label, no button chrome) that opens the
// whole zone, no turf highlighted. The label gets the remaining width
// and wraps rather than pushing the action off.
export function GroupHeader({
  group,
  onShowZoneMap,
  className,
}: {
  group: { name: string | null; rows: BoardTurf[] };
  onShowZoneMap: (turf: BoardTurf) => void;
  className?: string;
}) {
  return (
    <div className={cn("flex items-baseline gap-6", className)}>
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
  );
}

// ---------------------------------------------------------------------------
// Cards (mobile)
// ---------------------------------------------------------------------------

export function TurfCards({
  rows,
  summaries,
  progressByTurf,
  tz,
  primaryAction,
  walkHistory,
  onArchive,
  archiveError,
  emptyLabel,
  onShowZoneMap,
  onShowTurfMap,
}: {
  rows: BoardTurf[];
  summaries: Summaries;
  progressByTurf: ProgressByTurf;
  tz: string;
  primaryAction: BoardPrimaryAction;
  walkHistory: WalkHistoryMode;
  onArchive?: (walk: BoardWalk) => void;
  archiveError?: ArchiveError | null;
  emptyLabel?: string;
  onShowZoneMap: (turf: BoardTurf) => void;
  onShowTurfMap: (turf: BoardTurf) => void;
}) {
  if (rows.length === 0) return <EmptyPill label={emptyLabel} />;
  return (
    <div className="flex flex-col gap-6 pb-8">
      {groupRows(rows).map((group) => (
        <div key={group.key} className="flex flex-col gap-3">
          {group.name ? <GroupHeader group={group} onShowZoneMap={onShowZoneMap} /> : null}
          {group.rows.map((t) => (
            <TurfCard
              key={t.turfId}
              turf={t}
              summary={summaries(t.turfId)}
              pct={pctFor(progressByTurf, t)}
              tz={tz}
              primaryAction={primaryAction}
              walkHistory={walkHistory}
              onArchive={onArchive}
              archiveError={archiveMessage(archiveError, t.turfId)}
              onShowTurfMap={onShowTurfMap}
            />
          ))}
        </div>
      ))}
    </div>
  );
}

// Layout follows the legacy turf-app card: label + status badges upper
// left; doors / people / progress badges upper right; code lower left,
// map + primary action lower right. History either expands in place
// (caret + walk table) or reads as a names footer.
export function TurfCard({
  turf,
  summary,
  pct,
  tz,
  primaryAction,
  walkHistory,
  onArchive,
  archiveError,
  onShowTurfMap,
}: {
  turf: BoardTurf;
  summary: WalkSummary;
  pct: number | null;
  tz: string;
  primaryAction: BoardPrimaryAction;
  walkHistory: WalkHistoryMode;
  onArchive?: (walk: BoardWalk) => void;
  archiveError?: string | null;
  onShowTurfMap: (turf: BoardTurf) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const expandable = walkHistory === "expand";
  const toggle = () => setExpanded((prev) => !prev);

  const badge = "flex h-7 items-center gap-1 rounded-md px-2 text-sm";
  // In expand mode the whole card is a tap target for expansion;
  // interactive children (map, primary action, the walk table's actions)
  // stop propagation.
  return (
    <div
      data-turf-row={turf.turfId}
      className="rounded-lg border border-border bg-white dark:bg-transparent"
      onClick={expandable ? toggle : undefined}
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
          ) : summary.pending ? (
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
          {/* Chrome renders as a square placeholder until the value lands,
              then the pill hugs its content; the value fades in. */}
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
        {expandable ? (
          // Bare caret: aligned to the label's left edge, no button chrome.
          <button
            type="button"
            aria-label="History"
            onClick={(e) => {
              e.stopPropagation();
              toggle();
            }}
            className="-ml-0.5 flex items-center"
          >
            <Icon
              name="chevron-down"
              className={cn(
                "size-5 text-foreground [stroke-width:2.5] transition-transform duration-150",
                expanded && "scale-y-[-1]",
              )}
            />
          </button>
        ) : null}
        <span className={cn(badge, expandable && "ml-[4px]", "bg-muted font-mono tabular-nums")}>
          {turf.turfCode}
        </span>
        <span className="flex-1" />
        {/* Row-level map: just this turf — boundary + building dots —
            so someone deep in the list can see the turf before taking
            it. The zone-level map lives on the group header. */}
        <Button
          variant="outline"
          onClick={(e) => {
            e.stopPropagation();
            onShowTurfMap(turf);
          }}
        >
          <Icon name="map" className="size-3.5" />
          Map
        </Button>
        <Button
          variant="outline"
          disabled={!turfIsShowable(turf)}
          onClick={(e) => {
            e.stopPropagation();
            primaryAction.onClick(turf);
          }}
        >
          <Icon name={primaryAction.icon} className="size-3.5" />
          {primaryAction.label}
        </Button>
      </div>
      {expandable && expanded ? (
        <div className="px-3 pt-2 pb-3" onClick={(e) => e.stopPropagation()}>
          <WalkTable walks={summary.walks} tz={tz} onArchive={onArchive} />
          {archiveError ? (
            <div className="mt-2">
              <DialogError error={archiveError} />
            </div>
          ) : null}
        </div>
      ) : null}
      {walkHistory === "summary" && summary.names.length > 0 ? (
        <div className="border-t border-border px-3 py-2 text-sm text-muted-foreground">
          {summary.live
            ? `Out with ${summary.activeNames.join(", ")}`
            : `Walked by ${summary.names.join(", ")}`}
        </div>
      ) : null}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Compact list (mobile table view) — the legacy dense-scan mode: no
// headers, icon-only cells, everything fits an iPhone width without
// horizontal scroll.
// ---------------------------------------------------------------------------

export function CompactList({
  rows,
  summaries,
  progressByTurf,
  primaryAction,
  emptyLabel,
  onShowWalks,
  onShowZoneMap,
  onShowTurfMap,
}: {
  rows: BoardTurf[];
  summaries: Summaries;
  progressByTurf: ProgressByTurf;
  primaryAction: BoardPrimaryAction;
  emptyLabel?: string;
  onShowWalks: (turf: BoardTurf) => void;
  onShowZoneMap: (turf: BoardTurf) => void;
  onShowTurfMap: (turf: BoardTurf) => void;
}) {
  if (rows.length === 0) return <EmptyPill label={emptyLabel} />;
  const cell = "flex h-8 shrink-0 items-center justify-center rounded-md text-sm";
  return (
    <div className="flex flex-col gap-5 pb-8">
      {groupRows(rows).map((group) => (
        <div key={group.key} className="flex flex-col gap-1">
          {group.name ? (
            <GroupHeader group={group} onShowZoneMap={onShowZoneMap} className="mb-2" />
          ) : null}
          {group.rows.map((t) => {
            const summary = summaries(t.turfId);
            const pct = pctFor(progressByTurf, t);
            return (
              <div key={t.turfId} data-turf-row={t.turfId} className="flex items-center gap-1">
                <span className={cn(cell, "w-9 bg-muted font-mono font-semibold tabular-nums")}>
                  {turfLabel(t.name)}
                </span>
                {/* px-0 on the icon-only flex buttons: the padding is
                    invisible under justify-center but sets each
                    button's shrink floor — with three of them, default
                    padding overflows 360–375px viewports. */}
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
                  aria-label={primaryAction.label}
                  className="min-w-0 flex-1 px-0"
                  disabled={!turfIsShowable(t)}
                  onClick={() => primaryAction.onClick(t)}
                >
                  <Icon name={primaryAction.icon} className="size-3.5" />
                </Button>
                <span className={cn(cell, "w-9 bg-muted")}>
                  {summary.walks.length >= 2 ? (
                    <Icon name="check-check" className="size-4 [stroke-width:2.5]" />
                  ) : summary.walks.length === 1 ? (
                    <Icon name="check" className="size-4 [stroke-width:2.5]" />
                  ) : null}
                </span>
                <CompactStatus summary={summary} cell={cell} />
                <span
                  className={cn(
                    cell,
                    "w-16 justify-start gap-1 bg-muted px-2 font-mono tabular-nums",
                  )}
                >
                  <Icon name="door-closed" className="size-3.5 shrink-0" />
                  {doorLabel(t.doorCount)}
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
      ))}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Table (desktop)
// ---------------------------------------------------------------------------

export function TurfsTable({
  rows,
  summaries,
  progressByTurf,
  tz,
  primaryAction,
  showCampaignColumn = true,
  emptyLabel,
  onShowWalks,
  onShowZoneMap,
  onShowTurfMap,
}: {
  rows: BoardTurf[];
  summaries: Summaries;
  progressByTurf: ProgressByTurf;
  tz: string;
  primaryAction: BoardPrimaryAction;
  showCampaignColumn?: boolean;
  emptyLabel?: string;
  onShowWalks: (turf: BoardTurf) => void;
  onShowZoneMap: (turf: BoardTurf) => void;
  onShowTurfMap: (turf: BoardTurf) => void;
}) {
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
          {showCampaignColumn ? <TableHead className="">Campaign</TableHead> : null}
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.length === 0 ? (
          <TableRow className="h-10">
            <TableCell colSpan={showCampaignColumn ? 10 : 9}>
              <EmptyPill label={emptyLabel} />
            </TableCell>
          </TableRow>
        ) : null}
        {rows.map((t) => {
          const summary = summaries(t.turfId);
          return (
            <TableRow key={t.turfId} data-turf-row={t.turfId}>
              <TableCell>
                {/* Single-turf map (boundary + building dots); the Zone
                    cell covers the zone-in-context view. */}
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
                  disabled={!turfIsShowable(t)}
                  onClick={() => primaryAction.onClick(t)}
                >
                  <Icon name={primaryAction.icon} className="size-3.5" />
                  <span className="font-mono tabular-nums">{t.turfCode}</span>
                </Button>
              </TableCell>
              <TableCell>
                <WalkedBadge summary={summary} tz={tz} />
              </TableCell>
              <TableCell>
                <StatusBadge summary={summary} />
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
                <ProgressPill pct={pctFor(progressByTurf, t)} />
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
              {showCampaignColumn ? (
                <TableCell>
                  <Pill className="min-w-0">
                    <span className="truncate">{t.campaignName}</span>
                  </Pill>
                </TableCell>
              ) : null}
            </TableRow>
          );
        })}
      </TableBody>
    </Table>
  );
}

// ---------------------------------------------------------------------------
// Dialogs
// ---------------------------------------------------------------------------

export function WalksDialog({
  turf,
  open,
  onOpenChange,
  summaries,
  tz,
  onArchive,
  archiveError,
}: {
  turf: BoardTurf | null;
  open: boolean;
  onOpenChange: (next: boolean) => void;
  summaries: Summaries;
  tz: string;
  onArchive?: (walk: BoardWalk) => void;
  archiveError?: ArchiveError | null;
}) {
  const error = turf ? archiveMessage(archiveError, turf.turfId) : null;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {/* pb offsets the last table row's internal height so the visual
          gap below the text matches the top. */}
      <DialogContent className="pb-3">
        {turf ? (
          <>
            <DialogTitle className="mb-2.5 pr-10 text-sm leading-tight font-normal tracking-normal text-foreground italic tabular-nums">
              {turfTitle(turf)}
            </DialogTitle>
            <DialogCloseX />
            {/* Scrolls instead of pushing the dialog past the viewport
                (it's centered, so overflow clips at both ends).
                overflow-y forces x-clipping too; margin+padding widen the
                clip box past the ✕ overhang without changing the table
                width. */}
            <div className="-mr-[8px] max-h-[min(calc(100dvh-8rem),392px)] overflow-y-auto pr-[8px]">
              <WalkTable walks={summaries(turf.turfId).walks} tz={tz} onArchive={onArchive} />
            </div>
            {error ? (
              <div className="mt-1 mb-2">
                <DialogError error={error} />
              </div>
            ) : null}
          </>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

// Outline weight shared by the zone and single-turf map dialogs.
const TURF_LINE_WIDTH = 1;

// Web Mercator lng/lat → [0,1]² — must match PointsLayer's transform.
function mercatorX(lng: number) {
  return (lng + 180) / 360;
}
function mercatorY(lat: number) {
  return 0.5 - Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360)) / (2 * Math.PI);
}

// Pole of inaccessibility — guaranteed interior, unlike a centroid on
// L-shaped turfs. `badge` requests the map's plate treatment.
function labelPoint(f: Feature, label: string): Feature {
  let coordinates: [number, number];
  if (f.geometry.type === "Polygon") {
    // GeoJSON Position is number[]; polylabel's types want strict pairs.
    const p = polylabel(f.geometry.coordinates as [number, number][][], 0.00001);
    coordinates = [p[0]!, p[1]!];
  } else {
    const b = bboxOfFeatures([f]);
    coordinates = b ? [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2] : [0, 0];
  }
  return {
    type: "Feature",
    geometry: { type: "Point", coordinates },
    // Carries the shape's id so badge taps can resolve back to a turf.
    properties: { label, badge: true, zoneId: f.properties?.zoneId },
  };
}

// A group's turfs on a map — geometry, number badges, and building
// dots, colored by the app palette in row order, or by the board's
// progress colors on toggle. Scoped to one (campaign, region) by
// construction, so overlapping campaigns can't collide here the way
// they can in the full map view.
export function ZoneMapDialog<TData extends ZoneMapData, TKey extends QueryKey>({
  group,
  open,
  onOpenChange,
  onSelectTurf,
  summaries,
  progressByTurf,
  query,
}: {
  group: ZoneMapGroup | null;
  open: boolean;
  onOpenChange: (next: boolean) => void;
  onSelectTurf?: (turfId: string) => void;
  summaries: Summaries;
  progressByTurf: ProgressByTurf;
  query: ZoneMapQuery<TData, TKey>;
}) {
  const isDark = useAtomValue(darkAtom);
  const [byProgress, setByProgress] = useState(false);
  const { data: zoneData } = useQuery({
    ...query(group?.campaignId ?? "", group?.zoneId ?? null),
    enabled: group !== null,
  });

  const { shapes, labels, bounds, points, pointColors } = useMemo(() => {
    const turfs = group?.turfs ?? [];
    // The board's badge rule; null = neutral (theme gray).
    const progressFill = (t: BoardTurf): string | null => {
      const s = summaries(t.turfId);
      if (s.live || s.pending) return BLUE;
      const pct = pctFor(progressByTurf, t) ?? 0;
      return pct > 0 ? progressColor(pct) : null;
    };
    // Palette mode is index-based, so a turf keeps the color the
    // cutter's point clouds gave it while it was drawn.
    const fillFor = (t: BoardTurf, i: number) => (byProgress ? progressFill(t) : colorFor(i));
    const geometryByTurf = new Map((zoneData ?? []).map((g) => [g.turfId, g.geometry]));
    const shapeFeatures: Feature[] = [];
    const labelFeatures: Feature[] = [];
    turfs.forEach((t, i) => {
      const geometry = geometryByTurf.get(t.turfId);
      if (!geometry) return;
      const color = fillFor(t, i);
      const feature: Feature = {
        type: "Feature",
        geometry,
        properties: {
          zoneId: t.turfId,
          lineWidth: TURF_LINE_WIDTH,
          lineOpacity: 1,
          // Light fills so the dots read on top; neutral matches the single-turf view.
          ...(color ? { color, lineColor: color, opacity: 0.4 } : { opacity: 0.2 }),
        },
      };
      shapeFeatures.push(feature);
      labelFeatures.push(labelPoint(feature, turfLabel(t.name)));
    });
    const bounds = bboxOfFeatures(shapeFeatures);

    // Building dots: the turf's hue mixed toward a theme-contrast
    // base. Dots this small are mostly anti-aliased rim, so pure
    // palette colors read inconsistently (light hues wash out against
    // the basemap); the base anchor keeps contrast even across turfs.
    // One merged buffer for the whole zone.
    const HUE_SHARE = 0.7;
    const base = isDark ? 229 : 26; // matches the points layer's theme default
    let points: { deltas: Float32Array; origin: [number, number] } | null = null;
    let pointColors: Uint8Array | null = null;
    if (zoneData && bounds) {
      const coordsByTurf = new Map(zoneData.map((r) => [r.turfId, r.buildingCoords]));
      let total = 0;
      for (const t of turfs) total += (coordsByTurf.get(t.turfId) ?? []).length;
      const origin: [number, number] = [
        mercatorX((bounds[0] + bounds[2]) / 2),
        mercatorY((bounds[1] + bounds[3]) / 2),
      ];
      const deltas = new Float32Array(total * 2);
      const colors = new Uint8Array(total * 3);
      let k = 0;
      turfs.forEach((t, i) => {
        const color = fillFor(t, i);
        const [r, g, b] = (
          color
            ? parseHexRgb(color).map((c) => Math.round(base + (c - base) * HUE_SHARE))
            : [base, base, base]
        ) as [number, number, number];
        for (const [lng, lat] of coordsByTurf.get(t.turfId) ?? []) {
          deltas[k * 2] = mercatorX(lng) - origin[0];
          deltas[k * 2 + 1] = mercatorY(lat) - origin[1];
          colors[k * 3] = r;
          colors[k * 3 + 1] = g;
          colors[k * 3 + 2] = b;
          k += 1;
        }
      });
      points = { deltas, origin };
      pointColors = colors;
    }

    return {
      shapes: { type: "FeatureCollection", features: shapeFeatures } as FeatureCollection,
      labels: { type: "FeatureCollection", features: labelFeatures } as FeatureCollection,
      bounds,
      points,
      pointColors,
    };
  }, [group, zoneData, isDark, byProgress, summaries, progressByTurf]);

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
              shapeLabels={labels}
              points={points}
              pointColors={pointColors}
              fitBounds={bounds}
              loading={!zoneData}
              loadingSpinner
              streetsAlwaysOn
              streetsBelow
              onBadgeClick={onSelectTurf}
            />
            <label className="mt-2.5 -mb-0.5 flex w-fit cursor-pointer items-center gap-3 text-sm">
              <span>Color by progress</span>
              <Switch checked={byProgress} onCheckedChange={setByProgress} />
            </label>
          </>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

// One turf on its own — boundary plus building dots, the hand-off view
// ("this is what you're walking"). Buildings come from the slim
// coordinates-only projection on the turf row and ride the shared WebGL
// points channel.
export function TurfMapDialog<TData extends TurfMapData, TKey extends QueryKey>({
  turf,
  open,
  onOpenChange,
  query,
}: {
  turf: BoardTurf | null;
  open: boolean;
  onOpenChange: (next: boolean) => void;
  query: TurfMapQuery<TData, TKey>;
}) {
  const { data } = useQuery({
    ...query(turf?.turfId ?? ""),
    enabled: turf !== null,
  });

  const { shapes, points, bounds } = useMemo(() => {
    if (!turf || !data?.geometry) {
      return { shapes: undefined, points: null, bounds: null };
    }
    // Neutral fill (no `color` property falls through to the layer's
    // theme gray), solid outline at the turf maps' shared weight.
    const feature: Feature = {
      type: "Feature",
      geometry: data.geometry,
      properties: { zoneId: turf.turfId, opacity: 0.2, lineWidth: TURF_LINE_WIDTH, lineOpacity: 1 },
    };
    const b = bboxOfFeatures([feature]);
    // fp64 origin at the bbox center + fp32 deltas — the same split the
    // segment/campaign point buffers use, computed client-side since a
    // single turf is at most a few hundred buildings.
    const origin: [number, number] = b
      ? [mercatorX((b[0] + b[2]) / 2), mercatorY((b[1] + b[3]) / 2)]
      : [0, 0];
    const coords = data.buildingCoords;
    const deltas = new Float32Array(coords.length * 2);
    coords.forEach(([lng, lat], i) => {
      deltas[i * 2] = mercatorX(lng) - origin[0];
      deltas[i * 2 + 1] = mercatorY(lat) - origin[1];
    });
    return {
      shapes: { type: "FeatureCollection", features: [feature] } as FeatureCollection,
      points: { deltas, origin },
      bounds: b,
    };
  }, [data, turf]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[720px]">
        {turf ? (
          <>
            <DialogTitle className="mb-2.5 pr-10 text-sm leading-tight font-normal tracking-normal text-foreground italic tabular-nums">
              {turfTitle(turf)}
            </DialogTitle>
            <DialogCloseX />
            <MapView
              className="h-[65dvh] md:h-[60vh]"
              zonePerimeters={shapes}
              points={points}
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
