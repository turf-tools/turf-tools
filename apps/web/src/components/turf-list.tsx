import { Icon } from "~/components/icon";
import { memo, type Ref } from "react";
import { Button } from "~/components/button";
import { Pill } from "~/components/pill";
import { Swatch } from "~/components/swatch";
import { cn } from "~/lib/utils";
import { colorFor } from "~/lib/zone-colors";

// Sidebar list of turfs the user has cut in the current zone.
// Names are auto-numbered "Turf 1..N" — turfs aren't worth letting
// users name; only zones are. Colors cycle through the categorical
// palette by index, deliberately *not* tied to the owning zone's
// color so multiple turfs in the same zone are visually distinct.
//
// Selection is bidirectional with the map: clicking a row sets
// `selectedTurfId`, which the TurfDrawer reads to decide whose
// vertex handles to render. Clicking a turf polygon on the map
// flips the selection back here.
//
// Trash button removes the turf entirely. If the removed turf was
// the selected one, the parent's `setSelectedTurfId` should clear
// the selection (we don't auto-fall-back to a neighbor).

export type TurfRow = {
  id: string;
  // Per-turf aggregates over the segment buildings inside the
  // polygon. Undefined while still in `drawing` mode (the polygon
  // isn't a closed shape yet).
  counts: { doors: number; people: number } | undefined;
};

type Props = {
  turfs: ReadonlyArray<TurfRow>;
  selectedTurfId: string | null;
  onSelect: (id: string) => void;
  onRemove: (id: string) => void;
  // Optional placeholder shown only when the list is empty. Caller
  // should leave this `undefined` while data is still loading so the
  // sidebar stays blank during the curtain — passing it in prematurely
  // makes the empty-state row flash before the user has any reason
  // to know the list is genuinely empty.
  emptyMessage?: string;
  // Scroll container ref, so the parent can auto-scroll to a newly added turf.
  scrollRef?: Ref<HTMLDivElement>;
};

// One row, memoized so editing a single turf — which rebuilds the whole
// `turfs` array on every pointer-move — only re-renders the row whose
// counts actually changed. Props are primitives + stable callbacks so the
// shallow compare skips the unchanged rows; `onSelect`/`onRemove` must be
// referentially stable in the parent.
const Row = memo(function Row({
  id,
  index,
  selected,
  doors,
  people,
  onSelect,
  onRemove,
}: {
  id: string;
  index: number;
  selected: boolean;
  doors: number | undefined;
  people: number | undefined;
  onSelect: (id: string) => void;
  onRemove: (id: string) => void;
}) {
  return (
    <div
      role="button"
      tabIndex={0}
      data-turf-row={id}
      onClick={() => onSelect(id)}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onSelect(id);
        }
      }}
      className={cn(
        "outline-none focus-visible:focus-ring",
        "h-11 flex items-center gap-2 rounded-md border bg-card py-2 pr-2 pl-3 text-left",
        selected ? "border-foreground" : "border-border hover:border-muted-foreground",
      )}
    >
      <Swatch color={colorFor(index)} className="mr-1" />
      <span className="flex-1 truncate text-sm">Turf {index + 1}</span>
      {doors !== undefined && people !== undefined ? (
        <div className="flex shrink-0 items-center gap-2">
          <Pill
            variant="number"
            className="!w-fit shrink-0 gap-1.5 animate-in fade-in duration-100"
          >
            <Icon name="user-round" className="size-3.5 text-foreground" />
            {people.toLocaleString()}
          </Pill>
          <Pill
            variant="number"
            className="!w-fit shrink-0 gap-1.5 animate-in fade-in duration-100"
          >
            <Icon name="door-closed" className="size-3.5 text-foreground" />
            {doors.toLocaleString()}
          </Pill>
        </div>
      ) : null}
      <Button
        size="icon-sm"
        variant="ghost"
        // bg-clip-padding: the hover wash clips 1px inside the (transparent)
        // border, matching the adjacent pills' visible height.
        className="-ml-[1px] h-8 bg-clip-padding"
        aria-label={`Remove turf ${index + 1}`}
        onClick={(e) => {
          e.stopPropagation();
          onRemove(id);
        }}
      >
        <Icon name="trash-2" className="size-4" />
      </Button>
    </div>
  );
});

export function TurfList({
  turfs,
  selectedTurfId,
  onSelect,
  onRemove,
  emptyMessage,
  scrollRef,
}: Props) {
  if (turfs.length === 0) {
    if (!emptyMessage) return <div className="h-full" />;
    return (
      <div className="flex h-full flex-col gap-2 overflow-y-auto">
        <div
          className={cn(
            // Pinned to match a populated row's natural height so the
            // placeholder sits in the same slot.
            "flex h-[46px] items-center rounded-md border border-border bg-card",
            "py-2 pr-2 pl-3 text-sm",
          )}
        >
          {emptyMessage}
        </div>
      </div>
    );
  }
  return (
    <div ref={scrollRef} className="flex h-full flex-col gap-2 overflow-y-auto">
      {turfs.map((turf, idx) => (
        <Row
          key={turf.id}
          id={turf.id}
          index={idx}
          selected={turf.id === selectedTurfId}
          doors={turf.counts?.doors}
          people={turf.counts?.people}
          onSelect={onSelect}
          onRemove={onRemove}
        />
      ))}
    </div>
  );
}
