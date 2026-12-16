import { Icon } from "~/components/icon";
import { useQuery } from "@tanstack/react-query";
import { Fragment, type ReactNode, useEffect, useId, useMemo, useRef, useState } from "react";
import { Button } from "~/components/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "~/components/dropdown-menu";
import { Calendar } from "~/components/calendar";
import { Input } from "~/components/input";
import { NumberInput } from "~/components/number-input";
import { Popover, PopoverContent, PopoverTrigger } from "~/components/popover";
import { CHIP_ICON_SLOT, CHIP_LABEL, ChipIcon, chipClass } from "~/components/chip";
import { Toggle } from "~/components/toggle";
import {
  type AddressFilter,
  type AgeRangeFilter,
  type CanvassResponseFilter,
  type CanvassOutcomeFilter,
  type Criteria,
  type DateRangeFilter,
  type EmailFilter,
  type EnumFilter,
  type Filter,
  type FilterDef,
  type NumberRangeFilter,
  type HouseholdFilter,
  type PhoneFilter,
  type SegmentFilter,
  type TextFilter,
  type TextMultiFilter,
  type Verb,
  VERB_META,
  type VotingHistoryCountFilter,
  type VotingHistoryDetailFilter,
  type BallotParty,
} from "~/lib/filters";
import { electionsQuery } from "~/lib/queries/elections";
import { manifestQuery } from "~/lib/queries/manifest";
import { textMultiNormalizer } from "~/lib/filter-normalizers";
import { questionsWithOptionsQuery } from "~/lib/queries/questions";
import { findCyclicSegmentIds, type SegmentLike } from "~/lib/segment-refs";
import { titleCase } from "~/lib/display-case";
import { cn } from "~/lib/utils";
import type { Election } from "~/rpc/web/datasets";

// Value editors for every filter-leaf kind, shared by the segment editor
// and the Results condition chips. Each is a controlled component over
// one leaf; `FilterValueEditor` dispatches by kind.
export function FilterValueEditor({
  filter,
  def,
  onChange,
  currentSegmentId,
  allSegments,
}: {
  filter: Filter;
  def: FilterDef | undefined;
  onChange: (next: Filter) => void;
  // Cycle exclusion for segment refs; pass "" outside the segment editor.
  currentSegmentId: string;
  allSegments: ReadonlyArray<{
    segmentId: string;
    name: string;
    criteria: unknown;
    isArchived: boolean;
  }>;
}) {
  return (
    <>
      {filter.kind === "enum" && def?.kind === "enum" ? (
        <EnumFilterEditor filter={filter} def={def} onChange={onChange} />
      ) : null}
      {filter.kind === "age-range" && def?.kind === "age-range" ? (
        <AgeRangeFilterEditor filter={filter} onChange={onChange} />
      ) : null}
      {filter.kind === "text" && def?.kind === "text" ? (
        <TextFilterEditor filter={filter} onChange={onChange} />
      ) : null}
      {filter.kind === "text-multi" && def?.kind === "text-multi" ? (
        <TextMultiFilterEditor filter={filter} onChange={onChange} />
      ) : null}
      {(filter.kind === "phone" && def?.kind === "phone") ||
      (filter.kind === "email" && def?.kind === "email") ? (
        <ContactFilterEditor filter={filter} onChange={onChange} />
      ) : null}
      {filter.kind === "date-range" && def?.kind === "date-range" ? (
        <DateRangeFilterEditor filter={filter} onChange={onChange} />
      ) : null}
      {filter.kind === "voting-history-count" && def?.kind === "voting-history-count" ? (
        <VotingHistoryCountEditor filter={filter} onChange={onChange} />
      ) : null}
      {filter.kind === "voting-history-detail" && def?.kind === "voting-history-detail" ? (
        <VotingHistoryDetailEditor filter={filter} onChange={onChange} />
      ) : null}
      {filter.kind === "address" && def?.kind === "address" ? (
        <AddressFilterEditor filter={filter} onChange={onChange} />
      ) : null}
      {filter.kind === "number-range" && def?.kind === "number-range" ? (
        <NumberRangeFilterEditor filter={filter} onChange={onChange} />
      ) : null}
      {filter.kind === "canvass-outcome" && def?.kind === "canvass-outcome" ? (
        <CanvassOutcomeEditor filter={filter} def={def} onChange={onChange} />
      ) : null}
      {filter.kind === "canvass-response" && def?.kind === "canvass-response" ? (
        <CanvassResponseEditor filter={filter} onChange={onChange} />
      ) : null}
      {filter.kind === "segment" && def?.kind === "segment" ? (
        <SegmentFilterEditor
          filter={filter}
          onChange={onChange}
          currentSegmentId={currentSegmentId}
          allSegments={allSegments}
        />
      ) : null}
      {filter.kind === "household" ? <HouseholdEditor filter={filter} onChange={onChange} /> : null}
    </>
  );
}

function TextFilterEditor({
  filter,
  onChange,
}: {
  filter: TextFilter;
  onChange: (next: Filter) => void;
}) {
  // Local input state so typing doesn't fire onChange per keystroke
  // (which would refetch on every character). Committed value lives in
  // the segment cache; sync down on prop change, commit up on blur/Enter.
  const [local, setLocal] = useState(filter.value);
  useEffect(() => setLocal(filter.value), [filter.value]);
  const commit = () => {
    if (local !== filter.value) onChange({ ...filter, value: local });
  };
  return (
    <div className="flex items-center gap-2 text-sm">
      <span className="text-muted-foreground">Contains</span>
      <Input
        value={local}
        onChange={(e) => setLocal(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            commit();
          }
        }}
        className="h-7 px-2"
        placeholder="any substring"
      />
    </div>
  );
}

// Phone / email: an Exists Yes/No row (neither pressed = either) over a match
// input (phone matches digits from the start, email anywhere). "No" disables the
// match — a missing value can't match anything. Same commit-on-blur pattern as
// TextFilterEditor.
function ContactFilterEditor({
  filter,
  onChange,
}: {
  filter: PhoneFilter | EmailFilter;
  onChange: (next: Filter) => void;
}) {
  const [local, setLocal] = useState(filter.value);
  useEffect(() => setLocal(filter.value), [filter.value]);
  const commit = () => {
    if (local !== filter.value) onChange({ ...filter, value: local });
  };
  const phone = filter.kind === "phone";
  return (
    <div className="flex flex-col gap-2 text-sm">
      <div className="flex items-center gap-1.5">
        <span className="text-muted-foreground">Exists</span>
        {[
          { exists: true, label: "Yes" },
          { exists: false, label: "No" },
        ].map((o) => (
          <Toggle
            key={o.label}
            size="sm"
            variant="outline"
            pressed={filter.exists === o.exists}
            onPressedChange={(pressed) =>
              onChange({ ...filter, exists: pressed ? o.exists : null })
            }
            className="aria-pressed:border-muted-foreground data-[state=on]:border-muted-foreground"
          >
            {o.label}
          </Toggle>
        ))}
      </div>
      <div className="flex items-center gap-2">
        <span className="shrink-0 text-muted-foreground">{phone ? "Starts with" : "Contains"}</span>
        <Input
          disabled={filter.exists === false}
          value={local}
          onChange={(e) => setLocal(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              commit();
            }
          }}
          inputMode={phone ? "tel" : "email"}
          className="h-7 px-2"
          placeholder={phone ? "leading digits" : "any substring"}
        />
      </div>
    </div>
  );
}

function TextMultiFilterEditor({
  filter,
  onChange,
}: {
  filter: TextMultiFilter;
  onChange: (next: Filter) => void;
}) {
  // Local input state — same commit-on-blur/Enter pattern as TextFilterEditor.
  // Parse on commit: split on comma, trim, normalize, drop empties, dedupe
  // (preserve order).
  const [local, setLocal] = useState(filter.values.join(", "));
  useEffect(() => setLocal(filter.values.join(", ")), [filter.values]);
  const { data: active } = useQuery(manifestQuery());
  const normalize = textMultiNormalizer(active?.importer, filter.key);
  const commit = () => {
    const tokens = local
      .split(",")
      .map((t) => normalize(t.trim()))
      .filter((t) => t.length > 0);
    const next = Array.from(new Set(tokens));
    const same =
      next.length === filter.values.length && next.every((v, i) => v === filter.values[i]);
    if (!same) onChange({ ...filter, values: next });
    else setLocal(next.join(", "));
  };
  return (
    <div className="flex items-center gap-2 text-sm">
      <span className="text-muted-foreground">Equals</span>
      <Input
        value={local}
        onChange={(e) => setLocal(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            commit();
          }
        }}
        className="h-7 px-2"
        placeholder="single or comma-separated"
      />
    </div>
  );
}

function EnumFilterEditor({
  filter,
  def,
  onChange,
}: {
  filter: EnumFilter;
  def: Extract<FilterDef, { kind: "enum" }>;
  onChange: (next: Filter) => void;
}) {
  const toggle = (value: string) => {
    const next = filter.values.includes(value)
      ? filter.values.filter((v) => v !== value)
      : [...filter.values, value];
    onChange({ ...filter, values: next });
  };
  // Render selected values even when the option set no longer carries them
  // (custom-field re-derives and manifest drift across versions both retire
  // values) — a stale selection stays visible and untogglable-away instead of
  // silently constraining the query. Once untoggled, a short list drops it for
  // good; a long list's row keeps it until it's removed.
  const options: Array<{ value: string; label?: string }> = [
    ...def.values,
    ...[...new Set([...filter.values, ...(filter.shown ?? [])])]
      .filter((v) => !def.values.some((o) => o.value === v))
      .map((v) => ({ value: v })),
  ];
  if (options.length > MAX_ENUM_TOGGLES) {
    return <EnumPicker filter={filter} options={options} onChange={onChange} />;
  }
  return (
    <div className="flex flex-wrap gap-1.5">
      {options.map((v) => (
        <Toggle
          key={v.value}
          size="sm"
          variant="outline"
          pressed={filter.values.includes(v.value)}
          onPressedChange={() => toggle(v.value)}
          className="aria-pressed:border-muted-foreground data-[state=on]:border-muted-foreground"
        >
          {v.label ?? v.value}
        </Toggle>
      ))}
    </div>
  );
}

// Past this many choices, an enum filter shows only the values in play as
// toggles, with Search to find and add another.
const MAX_ENUM_TOGGLES = 10;

function EnumPicker({
  filter,
  options,
  onChange,
}: {
  filter: EnumFilter;
  options: ReadonlyArray<{ value: string; label?: string }>;
  onChange: (next: Filter) => void;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  // The highlighted match, moved by the arrow keys and the mouse alike; the
  // search box keeps focus and announces it (`aria-activedescendant`).
  const [active, setActive] = useState(0);
  const searchRef = useRef<HTMLInputElement>(null);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const listId = useId();
  const { values } = filter;
  // The row, in the order its chips were added: saved on the filter, so it
  // survives reloads; a filter saved without one shows its selected values.
  const row = [...(filter.shown ?? []), ...values.filter((v) => !(filter.shown ?? []).includes(v))];
  const labels = new Map(options.map((o) => [o.value, o.label ?? o.value]));
  const needle = query.trim().toLowerCase();
  const matches = options.filter(
    (o) => !values.includes(o.value) && (o.label ?? o.value).toLowerCase().includes(needle),
  );
  const highlighted = Math.min(active, Math.max(matches.length - 1, 0));
  const set = (nextRow: string[], nextValues: string[]) =>
    onChange({ ...filter, shown: nextRow, values: nextValues });
  const toggle = (value: string) =>
    set(row, values.includes(value) ? values.filter((v) => v !== value) : [...values, value]);
  const add = (value: string) => {
    set(
      row.includes(value) ? row : [...row, value],
      values.includes(value) ? [...values] : [...values, value],
    );
    setOpen(false);
    setQuery("");
  };
  const remove = (value: string) =>
    set(
      row.filter((v) => v !== value),
      values.filter((v) => v !== value),
    );
  return (
    <div className="flex flex-wrap gap-1.5">
      {row.map((value) => {
        const label = labels.get(value) ?? value;
        const on = values.includes(value);
        // The label toggles the value and the × takes the chip off the row.
        // Pressing shifts the chip, as a Toggle does; Search doesn't, so its
        // menu stays put.
        return (
          <div key={value} className={cn(chipClass(on), "active:translate-y-px")}>
            <button
              type="button"
              data-chip-label=""
              aria-pressed={on}
              onClick={() => toggle(value)}
              className={cn("h-full outline-none", CHIP_LABEL)}
            >
              {label}
            </button>
            <button
              type="button"
              aria-label={`Remove ${label}`}
              onClick={() => remove(value)}
              className={cn(
                CHIP_ICON_SLOT,
                "opacity-50 outline-none hover:opacity-100",
                "focus-visible:opacity-100 focus-visible:focus-ring",
                // A 3px target around the icon, past the slot without moving it.
                "relative after:absolute after:-inset-px after:content-['']",
              )}
            >
              <ChipIcon name="x" />
            </button>
          </div>
        );
      })}
      <Popover
        open={open}
        onOpenChange={(next) => {
          setOpen(next);
          setActive(0);
          if (!next) setQuery("");
        }}
      >
        <PopoverTrigger className={chipClass()}>
          <span className={CHIP_LABEL}>Search</span>
          <span className={CHIP_ICON_SLOT}>
            <ChipIcon name="search" />
          </span>
        </PopoverTrigger>
        <PopoverContent
          align="start"
          initialFocus={searchRef}
          className={cn(
            "w-56 gap-1 p-1 text-[0.8rem]",
            // `!`: the popover's own animate-in/out classes otherwise win.
            "data-open:animate-none! data-closed:animate-none!",
          )}
        >
          <Input
            ref={searchRef}
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setActive(0);
            }}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                e.preventDefault();
                if (matches.length === 0) return;
                const step = e.key === "ArrowDown" ? 1 : -1;
                const next = (highlighted + step + matches.length) % matches.length;
                setActive(next);
                itemRefs.current[next]?.scrollIntoView({ block: "nearest" });
              } else if (e.key === "Enter" && matches[highlighted]) {
                // Enter that confirms an IME composition isn't a pick.
                if (e.nativeEvent.isComposing) return;
                e.preventDefault();
                add(matches[highlighted].value);
              }
            }}
            role="combobox"
            aria-expanded={open}
            aria-controls={listId}
            aria-autocomplete="list"
            aria-activedescendant={matches.length > 0 ? `${listId}-${highlighted}` : undefined}
            placeholder="Search"
            className="h-7 px-2 text-[0.8rem]"
          />
          {/* Nine rows exactly (h-7 each): shorter lists never get this picker. */}
          <div
            id={listId}
            role="listbox"
            className="flex max-h-[calc(9*1.75rem)] flex-col overflow-y-auto"
          >
            {matches.length === 0 ? (
              <p className="px-1.5 py-1 text-muted-foreground">No matches</p>
            ) : (
              matches.map((o, i) => (
                <button
                  key={o.value}
                  ref={(el) => {
                    itemRefs.current[i] = el;
                  }}
                  id={`${listId}-${i}`}
                  type="button"
                  role="option"
                  aria-selected={i === highlighted}
                  tabIndex={-1}
                  // Keep focus in the search box.
                  onMouseDown={(e) => e.preventDefault()}
                  // Movement, not entry: a row scrolling under a resting
                  // pointer doesn't take the highlight from the keyboard.
                  onMouseMove={() => setActive(i)}
                  onClick={() => add(o.value)}
                  className={cn(
                    "flex h-7 w-full shrink-0 items-center rounded-md px-1.5",
                    "text-left text-[0.8rem] outline-hidden",
                    i === highlighted && "bg-accent text-accent-foreground",
                  )}
                >
                  {o.label ?? o.value}
                </button>
              ))
            )}
          </div>
        </PopoverContent>
      </Popover>
    </div>
  );
}

function CanvassOutcomeEditor({
  filter,
  def,
  onChange,
}: {
  filter: CanvassOutcomeFilter;
  def: Extract<FilterDef, { kind: "canvass-outcome" }>;
  onChange: (next: Filter) => void;
}) {
  const toggle = (value: string) => {
    const next = filter.outcomes.includes(value)
      ? filter.outcomes.filter((v) => v !== value)
      : [...filter.outcomes, value];
    onChange({ ...filter, outcomes: next });
  };
  return (
    <div className="flex flex-wrap gap-1.5">
      {def.values.map((v) => (
        <Toggle
          key={v.value}
          size="sm"
          variant="outline"
          pressed={filter.outcomes.includes(v.value)}
          onPressedChange={() => toggle(v.value)}
          className="aria-pressed:border-muted-foreground data-[state=on]:border-muted-foreground"
        >
          {v.label ?? v.value}
        </Toggle>
      ))}
    </div>
  );
}

function CanvassResponseEditor({
  filter,
  onChange,
}: {
  filter: CanvassResponseFilter;
  onChange: (next: Filter) => void;
}) {
  // Names + options in one query, so the dropdown and toggles render off the
  // same data (no per-question fetch).
  const { data: questions } = useQuery(questionsWithOptionsQuery());

  // Mirror the selection locally so the options swap in the same frame the
  // dropdown closes, not a tick later when the criteria write notifies.
  const [localQuestionId, setLocalQuestionId] = useState(filter.questionId);
  useEffect(() => setLocalQuestionId(filter.questionId), [filter.questionId]);
  const [showArchived, setShowArchived] = useState(false);
  const [showArchivedQuestions, setShowArchivedQuestions] = useState(false);

  const selected = questions?.find((q) => q.questionId === localQuestionId);
  const triggerLabel = selected
    ? selected.archived
      ? `${selected.name} (archived)`
      : selected.name
    : localQuestionId && questions
      ? "(deleted)"
      : "Select question…";
  // Open-ended questions have no options to filter on — offer only select
  // types (keep a referenced one visible so a saved filter stays editable).
  const filterable =
    questions?.filter((q) => q.responseType !== "open_ended" || q.questionId === localQuestionId) ??
    [];
  const activeQuestions = filterable.filter((q) => !q.archived);
  const archivedQuestions = filterable.filter((q) => q.archived);
  // Keep the selected question in the menu even if it's archived (so a saved
  // filter's question doesn't vanish on load); "Show archived" reveals the rest.
  const visibleArchivedQuestions = showArchivedQuestions
    ? archivedQuestions
    : archivedQuestions.filter((q) => q.questionId === localQuestionId);
  const archivedQuestionsHidden = archivedQuestions.some((q) => q.questionId !== localQuestionId);
  const options = selected?.options ?? [];
  // Show active options; keep a referenced archived option visible (so it can
  // be removed), and reveal the rest when "Show archived" is on.
  const visibleOptions = options.filter(
    (o) => showArchived || !o.archived || filter.optionIds.includes(o.responseOptionId),
  );
  // Only offer the toggle when there's a hidden archived option to reveal.
  const archivedHidden = options.some(
    (o) => o.archived && !filter.optionIds.includes(o.responseOptionId),
  );

  const toggle = (optionId: string) => {
    const next = filter.optionIds.includes(optionId)
      ? filter.optionIds.filter((v) => v !== optionId)
      : [...filter.optionIds, optionId];
    onChange({ ...filter, optionIds: next });
  };

  // Switching questions clears the now-irrelevant option set.
  const selectQuestion = (questionId: string) => {
    setLocalQuestionId(questionId);
    setShowArchived(false);
    onChange({ ...filter, questionId, optionIds: [] });
  };

  return (
    <div className="flex flex-col gap-2">
      <DropdownMenu>
        <DropdownMenuTrigger
          render={
            <Button variant="outline" size="sm" className="w-full justify-between font-normal" />
          }
        >
          <span className={cn("truncate", !selected ? "text-muted-foreground" : null)}>
            {triggerLabel}
          </span>
          <Icon name="chevron-down" className="text-muted-foreground" />
        </DropdownMenuTrigger>
        <DropdownMenuContent className="min-w-48 max-h-[291px] overflow-y-auto">
          {!questions ? null : questions.length === 0 ? (
            <DropdownMenuItem disabled>No questions available</DropdownMenuItem>
          ) : (
            <>
              {activeQuestions.map((q) => (
                <DropdownMenuItem key={q.questionId} onClick={() => selectQuestion(q.questionId)}>
                  {q.name}
                </DropdownMenuItem>
              ))}
              {visibleArchivedQuestions.map((q) => (
                <DropdownMenuItem key={q.questionId} onClick={() => selectQuestion(q.questionId)}>
                  {q.name}
                  {" (archived)"}
                </DropdownMenuItem>
              ))}
              {archivedQuestionsHidden ? (
                <DropdownMenuItem
                  className="text-muted-foreground"
                  closeOnClick={false}
                  onClick={() => setShowArchivedQuestions((v) => !v)}
                >
                  {showArchivedQuestions ? "Hide archived" : "Show archived"}
                </DropdownMenuItem>
              ) : null}
            </>
          )}
        </DropdownMenuContent>
      </DropdownMenu>
      {localQuestionId && (visibleOptions.length > 0 || archivedHidden) ? (
        <div className="flex flex-wrap items-center gap-1.5">
          {visibleOptions.map((o) => (
            <Toggle
              key={o.responseOptionId}
              size="sm"
              variant="outline"
              pressed={filter.optionIds.includes(o.responseOptionId)}
              onPressedChange={() => toggle(o.responseOptionId)}
              className="aria-pressed:border-muted-foreground data-[state=on]:border-muted-foreground"
            >
              {o.text.trim() ? (
                o.text
              ) : (
                <span className="italic text-muted-foreground">Empty option</span>
              )}
              {o.archived ? " (archived)" : null}
            </Toggle>
          ))}
          {archivedHidden ? (
            <Button
              variant="outline"
              size="sm"
              className="text-[0.8rem] text-muted-foreground"
              onClick={() => setShowArchived((v) => !v)}
            >
              {showArchived ? "Hide archived" : "Show archived"}
            </Button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function AgeRangeFilterEditor({
  filter,
  onChange,
}: {
  filter: AgeRangeFilter;
  onChange: (next: Filter) => void;
}) {
  // Same commit-on-blur/Enter pattern as text.
  const [localMin, setLocalMin] = useState(filter.min == null ? "" : String(filter.min));
  const [localMax, setLocalMax] = useState(filter.max == null ? "" : String(filter.max));
  useEffect(() => setLocalMin(filter.min == null ? "" : String(filter.min)), [filter.min]);
  useEffect(() => setLocalMax(filter.max == null ? "" : String(filter.max)), [filter.max]);
  const commit = () => {
    const min = localMin === "" ? null : Number(localMin);
    const max = localMax === "" ? null : Number(localMax);
    if (min !== filter.min || max !== filter.max) onChange({ ...filter, min, max });
  };
  return (
    <div className="flex items-center gap-2 text-sm">
      <span className="text-muted-foreground">Between</span>
      <NumberInput
        value={localMin}
        onChange={setLocalMin}
        onCommit={commit}
        min={0}
        max={120}
        className="h-7 w-16 px-2"
        placeholder="min"
      />
      <span className="text-muted-foreground">and</span>
      <NumberInput
        value={localMax}
        onChange={setLocalMax}
        onCommit={commit}
        min={0}
        max={120}
        className="h-7 w-16 px-2"
        placeholder="max"
      />
      <span className="text-muted-foreground">years</span>
    </div>
  );
}

// ISO 8601 YYYY-MM-DD ↔ Date helpers. Treat the string as a *local* date —
// date-only values are inherently timezone-naïve. Round-trip stays consistent
// with what react-day-picker shows the user.
function isoToDate(s: string | null): Date | undefined {
  if (!s) return undefined;
  const [y, m, d] = s.split("-").map(Number);
  if (!y || !m || !d) return undefined;
  return new Date(y, m - 1, d);
}
function dateToIso(d: Date | undefined): string | null {
  if (!d) return null;
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}
function formatHuman(s: string | null): string {
  const d = isoToDate(s);
  if (!d) return "";
  return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

function DatePickerInput({
  value,
  onChange,
  placeholder,
}: {
  value: string | null;
  onChange: (next: string | null) => void;
  placeholder: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="flex items-center gap-1">
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger
          render={
            <Button variant="outline" size="sm" className="h-7 px-2 font-normal">
              <Icon name="calendar" className="size-3.5" />
              <span className={cn(!value && "text-muted-foreground")}>
                {value ? formatHuman(value) : placeholder}
              </span>
            </Button>
          }
        />
        <PopoverContent
          align="start"
          // Skip the fade/zoom animation so the close doesn't visually
          // overlap the map refetch that follows a date selection. `!`: the
          // popover's own animate-in/out classes otherwise win.
          className="w-auto p-0 data-open:animate-none! data-closed:animate-none!"
        >
          <Calendar
            mode="single"
            selected={isoToDate(value)}
            onSelect={(d) => {
              onChange(dateToIso(d));
              setOpen(false);
            }}
            captionLayout="dropdown"
          />
        </PopoverContent>
      </Popover>
      {value ? (
        <Button
          variant="outline"
          size="icon-sm"
          onClick={() => onChange(null)}
          aria-label="Clear date"
        >
          <Icon name="x" className="size-4" />
        </Button>
      ) : null}
    </div>
  );
}

function AddressFilterEditor({
  filter,
  onChange,
}: {
  filter: AddressFilter;
  onChange: (next: Filter) => void;
}) {
  // Commit-on-blur for each sub-field — same pattern as TextFilterEditor.
  // All fields optional; each non-empty one ANDs into the WHERE clause.
  type SubKey = "line1" | "city" | "state" | "zip";
  const subField = (key: SubKey, placeholder: string, width: string) => (
    <SubTextInput
      value={filter[key]}
      placeholder={placeholder}
      className={cn("h-7 px-2", width)}
      onCommit={(v) => {
        if (v !== filter[key]) onChange({ ...filter, [key]: v });
      }}
    />
  );
  return (
    <div className="flex flex-col gap-2 text-sm">
      {subField("line1", "street", "w-full")}
      <div className="flex items-center gap-2">
        {subField("city", "city", "flex-1")}
        {subField("state", "state", "w-14")}
        {subField("zip", "zip", "w-20")}
      </div>
    </div>
  );
}

// Small local helper — text input with commit-on-blur/Enter.
function SubTextInput({
  value,
  placeholder,
  className,
  onCommit,
}: {
  value: string;
  placeholder: string;
  className?: string;
  onCommit: (next: string) => void;
}) {
  const [local, setLocal] = useState(value);
  useEffect(() => setLocal(value), [value]);
  const commit = () => onCommit(local);
  return (
    <Input
      value={local}
      placeholder={placeholder}
      className={className}
      onChange={(e) => setLocal(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          commit();
        }
      }}
    />
  );
}

function DateRangeFilterEditor({
  filter,
  onChange,
}: {
  filter: DateRangeFilter;
  onChange: (next: Filter) => void;
}) {
  return (
    <div className="flex flex-col gap-2 text-sm">
      <div className="flex items-center gap-2">
        <span className="text-muted-foreground">Between</span>
        <DatePickerInput
          value={filter.min}
          onChange={(min) => onChange({ ...filter, min })}
          placeholder="any date"
        />
      </div>
      <div className="flex items-center gap-2">
        <span className="text-muted-foreground">and</span>
        <DatePickerInput
          value={filter.max}
          onChange={(max) => onChange({ ...filter, max })}
          placeholder="any date"
        />
      </div>
    </div>
  );
}

// Party ballots, in the order the party choice lists them.
const PARTY_LABELS: Record<BallotParty, string> = {
  democratic: "Democratic",
  republican: "Republican",
  non_partisan: "Non-partisan",
};

// The parties the dataset's history records primary ballots for; none for a
// dataset whose history records no ballot party.
function ballotParties(elections: readonly Election[]): BallotParty[] {
  return (Object.keys(PARTY_LABELS) as BallotParty[]).filter((p) =>
    elections.some((e) => e.party === p),
  );
}

// Pressed styling for the voting-history choice toggles. Mirrors
// EnumFilterEditor so these read as the same kind of choice control.
const radioClass = "aria-pressed:border-muted-foreground data-[state=on]:border-muted-foreground";

// Radio-style toggle: clicking an already-pressed item is a no-op (we never
// want zero selected).
function RadioToggle({
  pressed,
  onSelect,
  children,
}: {
  pressed: boolean;
  onSelect: () => void;
  children: ReactNode;
}) {
  return (
    <Toggle
      size="sm"
      variant="outline"
      pressed={pressed}
      onPressedChange={(p) => p && onSelect()}
      className={radioClass}
    >
      {children}
    </Toggle>
  );
}

// One party choice for a whole voting-history filter. Elections without party
// ballots ignore it.
function PartyChoice({
  label,
  parties,
  value,
  onChange,
}: {
  label: string;
  parties: BallotParty[];
  value: BallotParty | null | undefined;
  onChange: (next: BallotParty | null) => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <span className="text-muted-foreground">{label}</span>
      <RadioToggle pressed={value == null} onSelect={() => onChange(null)}>
        Any
      </RadioToggle>
      {parties.map((p) => (
        <RadioToggle key={p} pressed={value === p} onSelect={() => onChange(p)}>
          {PARTY_LABELS[p]}
        </RadioToggle>
      ))}
    </div>
  );
}

const ELECTION_GROUPS: Array<{ value: VotingHistoryCountFilter["type"]; label: string }> = [
  { value: "primary", label: "Primaries" },
  { value: "general", label: "Generals" },
  { value: "runoff", label: "Runoffs" },
  { value: "special", label: "Specials" },
];

function VotingHistoryCountEditor({
  filter,
  onChange,
}: {
  filter: VotingHistoryCountFilter;
  onChange: (next: Filter) => void;
}) {
  const { data } = useQuery(electionsQuery());
  const parties = useMemo(() => ballotParties(data?.elections ?? []), [data]);
  const [localCount, setLocalCount] = useState(String(filter.count));
  const [localWindow, setLocalWindow] = useState(String(filter.windowYears));
  useEffect(() => setLocalCount(String(filter.count)), [filter.count]);
  useEffect(() => setLocalWindow(String(filter.windowYears)), [filter.windowYears]);
  const commitCount = () => {
    const n = Number(localCount);
    if (Number.isFinite(n) && n !== filter.count) onChange({ ...filter, count: n });
  };
  const commitWindow = () => {
    const n = Number(localWindow);
    if (Number.isFinite(n) && n !== filter.windowYears) onChange({ ...filter, windowYears: n });
  };
  return (
    <div className="flex flex-col gap-2 text-sm">
      <div className="flex items-center gap-1.5">
        <span className="text-muted-foreground">Voted in</span>
        <RadioToggle
          pressed={filter.comparator === "at_least"}
          onSelect={() => onChange({ ...filter, comparator: "at_least" })}
        >
          At least
        </RadioToggle>
        <RadioToggle
          pressed={filter.comparator === "exactly"}
          onSelect={() => onChange({ ...filter, comparator: "exactly" })}
        >
          Exactly
        </RadioToggle>
        <NumberInput
          value={localCount}
          onChange={setLocalCount}
          onCommit={commitCount}
          min={0}
          className="h-7 w-12 px-2"
        />
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-muted-foreground">of</span>
        {ELECTION_GROUPS.map((g) => (
          <RadioToggle
            key={g.value}
            pressed={filter.type === g.value}
            onSelect={() => onChange({ ...filter, type: g.value })}
          >
            {g.label}
          </RadioToggle>
        ))}
      </div>
      {parties.length > 0 ? (
        <PartyChoice
          label="with party"
          parties={parties}
          value={filter.party}
          onChange={(party) => onChange({ ...filter, party })}
        />
      ) : null}
      <div className="flex items-center gap-1.5">
        <span className="text-muted-foreground">in last</span>
        <NumberInput
          value={localWindow}
          onChange={setLocalWindow}
          onCommit={commitWindow}
          min={1}
          className="h-7 w-12 px-2"
        />
        <span className="text-muted-foreground">years</span>
      </div>
    </div>
  );
}

function NumberRangeFilterEditor({
  filter,
  onChange,
}: {
  filter: NumberRangeFilter;
  onChange: (next: Filter) => void;
}) {
  // Same commit-on-blur/Enter pattern as text. Plain Inputs (not NumberInput,
  // which is digit-only) — scores are often decimals.
  const [localMin, setLocalMin] = useState(filter.min == null ? "" : String(filter.min));
  const [localMax, setLocalMax] = useState(filter.max == null ? "" : String(filter.max));
  useEffect(() => setLocalMin(filter.min == null ? "" : String(filter.min)), [filter.min]);
  useEffect(() => setLocalMax(filter.max == null ? "" : String(filter.max)), [filter.max]);
  const parse = (v: string) => {
    if (v.trim() === "") return null;
    const n = Number(v);
    return Number.isFinite(n) ? n : null;
  };
  const commit = () => {
    const min = parse(localMin);
    const max = parse(localMax);
    if (min !== filter.min || max !== filter.max) onChange({ ...filter, min, max });
  };
  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") {
      e.preventDefault();
      commit();
    }
  };
  return (
    <div className="flex items-center gap-2 text-sm">
      <span className="text-muted-foreground">Between</span>
      <Input
        value={localMin}
        onChange={(e) => setLocalMin(e.target.value)}
        onBlur={commit}
        onKeyDown={onKeyDown}
        className="h-7 w-20 px-2"
        placeholder="min"
      />
      <span className="text-muted-foreground">and</span>
      <Input
        value={localMax}
        onChange={(e) => setLocalMax(e.target.value)}
        onBlur={commit}
        onKeyDown={onKeyDown}
        className="h-7 w-20 px-2"
        placeholder="max"
      />
    </div>
  );
}

type ElectionRow = { election: string; label: string };

// "Dec 2, 2025 General Runoff" for an election identified by date, else
// "2025 General Runoff".
function electionLabel(e: Election): string {
  const type = titleCase(e.type.replace(/_/g, " "));
  if (!e.date) return `${e.year} ${type}`;
  const [y, m, d] = e.date.split("-").map(Number);
  const day = new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  });
  return `${day} ${type}`;
}

// One row per election, newest first: a primary's party ballots share a row.
function electionRows(elections: readonly Election[]): ElectionRow[] {
  const rows = new Map<string, ElectionRow>();
  for (const e of elections) {
    if (!rows.has(e.election))
      rows.set(e.election, { election: e.election, label: electionLabel(e) });
  }
  return [...rows.values()];
}

function VotingHistoryDetailEditor({
  filter,
  onChange,
}: {
  filter: VotingHistoryDetailFilter;
  onChange: (next: Filter) => void;
}) {
  // Elections are precomputed per active dataset (immutable, cached hard). Gate
  // on data so first load doesn't flash the empty state; the global spinner
  // covers the wait.
  const { data } = useQuery(electionsQuery());
  const rows = useMemo(() => electionRows(data?.elections ?? []), [data]);
  const parties = useMemo(() => ballotParties(data?.elections ?? []), [data]);
  const toggle = (value: string) => {
    const next = filter.elections.includes(value)
      ? filter.elections.filter((v) => v !== value)
      : [...filter.elections, value];
    onChange({ ...filter, elections: next });
  };
  if (!data) return null;
  if (rows.length === 0) {
    return <p className="text-sm text-muted-foreground">No elections in this dataset.</p>;
  }
  // A stored selection that names no election in this dataset matches nobody;
  // it's shown under its key so it can be seen and removed.
  const known = new Set(rows.map((r) => r.election));
  const stale = filter.elections.filter((v) => !known.has(v));
  const option = (value: string, label: string) => (
    <Toggle
      key={value}
      size="sm"
      variant="outline"
      pressed={filter.elections.includes(value)}
      onPressedChange={() => toggle(value)}
      className={cn("h-7 w-full shrink-0 justify-start", radioClass)}
    >
      {label}
    </Toggle>
  );
  return (
    <div className="flex flex-col gap-2 text-sm">
      <div className="flex items-center gap-1.5">
        <span className="text-muted-foreground">Voted in</span>
        <RadioToggle
          pressed={filter.mode === "any"}
          onSelect={() => onChange({ ...filter, mode: "any" })}
        >
          Any
        </RadioToggle>
        <RadioToggle
          pressed={filter.mode === "all"}
          onSelect={() => onChange({ ...filter, mode: "all" })}
        >
          All
        </RadioToggle>
        <span className="text-muted-foreground">of:</span>
      </div>
      {/* Six rows exactly: h-7 options with gap-1.5 between them, plus the
          padding that keeps the scroll edge from clipping focus rings. */}
      <div className="-m-0.5 flex max-h-[calc(6*1.75rem+5*0.375rem+4px)] flex-col gap-1.5 overflow-y-auto p-0.5">
        {stale.map((v) => option(v, v))}
        {rows.map((r) => option(r.election, r.label))}
      </div>
      {parties.length > 0 ? (
        <PartyChoice
          label="with party"
          parties={parties}
          value={filter.party}
          onChange={(party) => onChange({ ...filter, party })}
        />
      ) : null}
    </div>
  );
}

function SegmentFilterEditor({
  filter,
  onChange,
  currentSegmentId,
  allSegments,
}: {
  filter: SegmentFilter;
  onChange: (next: Filter) => void;
  currentSegmentId: string;
  allSegments: ReadonlyArray<{
    segmentId: string;
    name: string;
    criteria: unknown;
    isArchived: boolean;
  }>;
}) {
  // Segments that would form a cycle if selected — current segment plus
  // any that transitively reference it. The set is content-dependent;
  // re-derive whenever the segments list changes.
  const cyclic = useMemo<Set<string>>(() => {
    const entries: Array<[string, SegmentLike]> = allSegments.map((s) => [
      s.segmentId,
      { segmentId: s.segmentId, name: s.name, criteria: s.criteria as Criteria },
    ]);
    return findCyclicSegmentIds(currentSegmentId, new globalThis.Map(entries));
  }, [allSegments, currentSegmentId]);

  const selectable = [...allSegments]
    // Archived segments can't be newly referenced, but an existing
    // reference to one keeps resolving (the `selected` lookup below
    // reads the unfiltered list).
    .filter((s) => !cyclic.has(s.segmentId) && !s.isArchived)
    .sort((a, b) => a.name.localeCompare(b.name));
  const selected = filter.segmentId
    ? allSegments.find((s) => s.segmentId === filter.segmentId)
    : null;
  const triggerLabel = selected
    ? selected.name
    : filter.segmentId
      ? "(deleted)"
      : "Select segment…";

  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        render={
          <Button variant="outline" size="sm" className="w-full justify-between font-normal" />
        }
      >
        <span className={cn("truncate", !selected ? "text-muted-foreground" : null)}>
          {triggerLabel}
        </span>
        <Icon name="chevron-down" className="text-muted-foreground" />
      </DropdownMenuTrigger>
      <DropdownMenuContent className="min-w-48 max-h-[291px] overflow-y-auto">
        {selectable.length === 0 ? (
          <DropdownMenuItem disabled>No other segments available</DropdownMenuItem>
        ) : (
          selectable.map((s) => (
            <DropdownMenuItem
              key={s.segmentId}
              onClick={() => onChange({ ...filter, segmentId: s.segmentId })}
            >
              {s.name}
            </DropdownMenuItem>
          ))
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function HouseholdEditor({
  filter,
  onChange,
}: {
  filter: HouseholdFilter;
  onChange: (next: Filter) => void;
}) {
  return (
    <div className="flex items-center gap-1.5 text-sm">
      <span className="text-muted-foreground">By</span>
      {[
        { building: false, label: "Door" },
        { building: true, label: "Building" },
      ].map((o) => (
        <Toggle
          key={o.label}
          size="sm"
          variant="outline"
          pressed={filter.building === o.building}
          onPressedChange={() => onChange({ ...filter, building: o.building })}
          className="aria-pressed:border-muted-foreground data-[state=on]:border-muted-foreground"
        >
          {o.label}
        </Toggle>
      ))}
    </div>
  );
}

export function AddStepMenu({
  sections,
  isFirstStep,
  onAdd,
}: {
  sections: ReadonlyArray<ReadonlyArray<FilterDef>>;
  isFirstStep: boolean;
  onAdd: (verb: Verb, def: FilterDef) => void;
}) {
  const verbIcons: Record<Verb, ReactNode> = {
    narrow: <Icon name="funnel" className="size-3" strokeWidth={2.5} />,
    add: <Icon name="plus" className="size-3" strokeWidth={2.5} />,
    remove: <Icon name="minus" className="size-3" strokeWidth={2.5} />,
  };

  const allVerbs: Verb[] = ["narrow", "remove", "add"];

  return (
    <div className="flex gap-2">
      {allVerbs.map((verb) => {
        const { label } = VERB_META[verb];
        const disabled = isFirstStep && verb === "add"; // add only makes sense after a first step
        // Household Members adds to the running set, so it's only offered under Add.
        const visibleSections =
          verb === "add"
            ? sections
            : sections
                .map((section) => section.filter((def) => def.kind !== "household"))
                .filter((section) => section.length > 0);
        return (
          <div key={verb} className="flex-1">
            <DropdownMenu>
              <DropdownMenuTrigger
                render={
                  <Button
                    variant="outline"
                    disabled={disabled}
                    className="w-full gap-1.5 text-sm"
                  />
                }
              >
                {verbIcons[verb]}
                {label}
              </DropdownMenuTrigger>
              <DropdownMenuContent align={verb === "add" ? "end" : "start"} className="min-w-48">
                {visibleSections.map((section, sectionIdx) => (
                  <Fragment key={sectionIdx}>
                    {sectionIdx > 0 ? <DropdownMenuSeparator /> : null}
                    {section.map((def) => (
                      <DropdownMenuItem key={def.key} onClick={() => onAdd(verb, def)}>
                        {def.kind === "segment" ? "Other Segment" : def.label}
                      </DropdownMenuItem>
                    ))}
                  </Fragment>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        );
      })}
    </div>
  );
}
