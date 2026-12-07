import { WALK_LIVE_MS } from "~/lib/walks";

// Shared board derivations for the admin turfs page and the public
// self-checkout board. Keep these pure so both surfaces stay in sync.

export type BoardTurf = {
  turfId: string;
  name: string;
  turfCode: string | null;
  status: string;
  doorCount: number | null;
  personCount: number | null;
  campaignId: string;
  campaignName: string;
  segmentId: string | null;
  segmentName: string | null;
  zoneId: string | null;
  zoneName: string | null;
  zoneOrder: number | null;
  createdAt: Date | string;
};

export type BoardWalk = {
  walkId: string;
  turfId: string;
  canvasserName: string;
  canvasserPhone: string | null;
  openedAt: Date | string;
  closedAt: Date | string | null;
};

export type BoardScan = { turfId: string; scannedAt: Date | string };

// How long a scan signal reads as "pending" before it ages out (a scan
// that never converts to a walk was a failed handoff, not an
// assignment). Long enough for a first-time canvasser to type name +
// phone into the attestation sheet; short enough that a failed handoff
// clears while the lead is still at the table.
export const PENDING_MS = 2 * 60_000;

// Zoneless campaigns cut against the whole segment; the segment is the
// region there.
export function regionId(t: BoardTurf) {
  return t.zoneId ?? (t.segmentId ? `segment:${t.segmentId}` : null);
}

export function regionName(t: BoardTurf) {
  return t.zoneName ?? t.segmentName;
}

// Everything the board needs, derived from a turf's walks plus its scan
// signal. There are no lead-written states — the lead only shows codes:
// `pending` means a code resolution happened recently but no walk has
// landed yet (attestation typing, slow network — or a handoff that will
// quietly fail and age out), `live` means a walk is open right now.
// Both decay by display rule rather than mutation: a walk open past
// WALK_LIVE_MS stops reading as live (the canvasser went home without
// closing), while its row stays honestly open in the data.
export type WalkSummary = {
  walks: BoardWalk[];
  names: string[]; // distinct canvassers who ever signed it out
  activeNames: string[]; // distinct canvassers out right now
  live: boolean;
  // A scan is only recorded for unattributed devices (identity sheet in
  // progress), so pending is a hard state — no display debouncing needed.
  pending: boolean;
};

// Open and recent enough to still be the same outing — the board's
// live horizon.
export function walkIsLive(w: BoardWalk) {
  return !w.closedAt && Date.now() - new Date(w.openedAt).getTime() < WALK_LIVE_MS;
}

export function summarize(walks: BoardWalk[], scannedAt: Date | string | undefined): WalkSummary {
  const names: string[] = [];
  const activeNames: string[] = [];
  for (const w of walks) {
    if (!names.includes(w.canvasserName)) names.push(w.canvasserName);
    if (walkIsLive(w) && !activeNames.includes(w.canvasserName)) activeNames.push(w.canvasserName);
  }
  const live = activeNames.length > 0;
  let pending = false;
  if (scannedAt && !live) {
    const t = new Date(scannedAt).getTime();
    pending =
      Date.now() - t < PENDING_MS && !walks.some((w) => new Date(w.openedAt).getTime() >= t);
  }
  return { walks, names, activeNames, live, pending };
}

// Per-turf summary lookup over a walks payload (walks + scan signals).
export function summariesFromPayload(
  walks: BoardWalk[],
  scans: BoardScan[],
): (turfId: string) => WalkSummary {
  const byTurf = new Map<string, BoardWalk[]>();
  for (const w of walks) {
    const list = byTurf.get(w.turfId);
    if (list) list.push(w);
    else byTurf.set(w.turfId, [w]);
  }
  const scanByTurf = new Map(scans.map((s) => [s.turfId, s.scannedAt]));
  return (turfId) => summarize(byTurf.get(turfId) ?? [], scanByTurf.get(turfId));
}

// Row order drives everything downstream — the desktop table, the mobile
// group headers (first-seen), and the zone filter menu. Campaigns cluster
// in publish-time order; zones within a campaign follow the zone editor's
// drag order (regions with no live zone — segment-cut or deleted — sort
// last, by name). Within a zone: bulk publish writes all rows in a single
// statement, so they share a created_at; name (natural-numeric) breaks
// the tie so "Turf 2" stays ahead of "Turf 10" within a publish batch.
export function sortTurfRows<T extends BoardTurf>(rows: T[]): T[] {
  const campaignStart = new Map<string, number>();
  for (const t of rows) {
    const ts = new Date(t.createdAt).getTime();
    const cur = campaignStart.get(t.campaignId);
    if (cur === undefined || ts < cur) campaignStart.set(t.campaignId, ts);
  }
  return [...rows].sort((a, b) => {
    if (a.campaignId !== b.campaignId) {
      const c = (campaignStart.get(a.campaignId) ?? 0) - (campaignStart.get(b.campaignId) ?? 0);
      if (c !== 0) return c;
      return a.campaignId.localeCompare(b.campaignId);
    }
    // Compared, not subtracted: Infinity - Infinity is NaN.
    const ao = a.zoneOrder ?? Infinity;
    const bo = b.zoneOrder ?? Infinity;
    if (ao !== bo) return ao < bo ? -1 : 1;
    const r = (regionName(a) ?? "").localeCompare(regionName(b) ?? "", undefined, {
      numeric: true,
    });
    if (r !== 0) return r;
    const t = new Date(a.createdAt).getTime() - new Date(b.createdAt).getTime();
    if (t !== 0) return t;
    return a.name.localeCompare(b.name, undefined, { numeric: true });
  });
}

export function filterTurfsByZone<T extends BoardTurf>(rows: T[], zoneId: string | null): T[] {
  return zoneId === null ? rows : rows.filter((t) => regionId(t) === zoneId);
}

// Zone filter options, first-seen over the (sorted) rows so the menu
// lists zones in the same order the board does. Built from the turfs in
// view, so the filter never offers a region with nothing behind it.
export function regionOptions(rows: BoardTurf[]) {
  const seen = new Map<string, string>();
  for (const t of rows) {
    const id = regionId(t);
    const name = regionName(t);
    if (id && name && !seen.has(id)) seen.set(id, name);
  }
  return [...seen].map(([value, label]) => ({ value, label }));
}

// Region-grouped rendering for the mobile views: one group per
// (campaign, region) in row order — keyed on both because zone groups
// can be shared across campaigns — headed "Campaign / Zone". Always on,
// even filtered to a single zone: the heading anchors context once the
// filters scroll away, and the layout stays put across filter changes.
export function groupRows<T extends BoardTurf>(rows: T[]) {
  const groups: { key: string; name: string | null; rows: T[] }[] = [];
  const index = new Map<string, number>();
  for (const t of rows) {
    const key = `${t.campaignId}:${regionId(t) ?? "none"}`;
    let i = index.get(key);
    if (i === undefined) {
      i = groups.length;
      index.set(key, i);
      const region = regionName(t);
      groups.push({
        key,
        name: region ? `${t.campaignName} / ${region}` : t.campaignName,
        rows: [],
      });
    }
    groups[i]!.rows.push(t);
  }
  return groups;
}

// "01" — the label is the number; the word is the column header's job.
export function turfLabel(name: string) {
  const label = name.replace(/^turf\s+/i, "");
  return /^\d+$/.test(label) ? label.padStart(2, "0") : label;
}

// "Turf 01 — Zone" title for the per-turf dialogs.
export function turfTitle(t: BoardTurf) {
  const region = regionName(t);
  return `Turf ${turfLabel(t.name)}${region ? ` — ${region}` : ""}`;
}

// Door counts get three characters: past 999 the exact number stops
// mattering on the board, and "1k+" keeps the cell width fixed.
export function doorLabel(count: number | null) {
  if (count == null) return "—";
  return count > 999 ? "1k+" : String(count);
}

export function progressPct(attempted: number, personCount: number | null) {
  if (!personCount) return null;
  return Math.round((attempted / personCount) * 100);
}

// Whether a turf can be handed out — codeless or archived turfs can't.
export function turfIsShowable(t: BoardTurf) {
  return Boolean(t.turfCode) && t.status === "active";
}
