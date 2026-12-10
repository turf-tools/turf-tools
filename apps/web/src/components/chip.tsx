import { Icon } from "~/components/icon";
import type { IconName } from "~/lib/icon-names";
import { cn } from "~/lib/utils";

// A chip with the small outline Toggle's look, built from parts: a label,
// then a 16px trailing icon slot. Every chip lays out the same way whether
// the slot holds a button (remove) or a plain icon (search), so spacing
// matches by construction.

// The chip itself. Its focus ring shows when it's focused (a chip that is
// one button) or when its label part is (`data-chip-label` on a button
// inside a chip of several).
export function chipClass(on = false): string {
  return cn(
    "flex h-7 shrink-0 items-center",
    "rounded-[min(var(--radius-md),12px)] border text-[0.8rem] whitespace-nowrap",
    "cursor-pointer outline-none hover:bg-muted",
    on ? "border-muted-foreground bg-muted" : "border-input",
    "focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50",
    "has-[[data-chip-label]:focus-visible]:border-ring",
    "has-[[data-chip-label]:focus-visible]:ring-[3px] has-[[data-chip-label]:focus-visible]:ring-ring/50",
  );
}

// The label's padding.
export const CHIP_LABEL = "pr-1 pl-2.5";

// The trailing icon slot: the 12px icon with 2px around it on every side.
export const CHIP_ICON_SLOT = "mr-1 flex size-4 shrink-0 items-center justify-center rounded-sm";

export function ChipIcon({ name }: { name: IconName }) {
  return <Icon name={name} className="size-3" strokeWidth={2.25} />;
}
