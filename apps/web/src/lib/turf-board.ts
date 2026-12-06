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

// How long a scan signal reads as "pending" before it ages out.
export const PENDING_MS = 2 * 60_000;

export function regionId(t: BoardTurf) {
  return t.zoneId ?? (t.segmentId ? `segment:${t.segmentId}` : null);
}

export function regionName(t: BoardTurf) {
  return t.zoneName ?? t.segmentName;
}

export type WalkSummary = {
  walks: BoardWalk[];
  names: string[];
  activeNames: string[];
  live: boolean;
  pending: boolean;
};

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

export function sortTurfRows(rows: BoardTurf[]) {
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

export function groupRows(rows: BoardTurf[]) {
  const groups: { key: string; name: string | null; rows: BoardTurf[] }[] = [];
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

export function turfLabel(name: string) {
  const label = name.replace(/^turf\s+/i, "");
  return /^\d+$/.test(label) ? label.padStart(2, "0") : label;
}

export function doorLabel(count: number | null) {
  if (count == null) return "—";
  return count > 999 ? "1k+" : String(count);
}

export function progressPct(attempted: number, personCount: number | null) {
  if (!personCount) return null;
  return Math.round((attempted / personCount) * 100);
}
