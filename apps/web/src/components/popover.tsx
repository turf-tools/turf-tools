import * as React from "react";
import { Popover as PopoverPrimitive } from "@base-ui/react/popover";

import { usePointerOpenFocus } from "~/lib/popup-focus";
import { cn } from "~/lib/utils";

// How the open popover was opened, for its content's `finalFocus`.
const PopoverFocusContext = React.createContext<ReturnType<typeof usePointerOpenFocus> | null>(
  null,
);

function Popover({ onOpenChange, ...props }: PopoverPrimitive.Root.Props) {
  const focus = usePointerOpenFocus();
  return (
    <PopoverFocusContext value={focus}>
      <PopoverPrimitive.Root
        data-slot="popover"
        onOpenChange={(open, eventDetails) => {
          focus.onOpenChange(open, eventDetails);
          onOpenChange?.(open, eventDetails);
        }}
        {...props}
      />
    </PopoverFocusContext>
  );
}

function PopoverTrigger({ ...props }: PopoverPrimitive.Trigger.Props) {
  return <PopoverPrimitive.Trigger data-slot="popover-trigger" {...props} />;
}

// Move focus into the popup only on keyboard open — mouse opens leave
// focus alone, so the first tabbable control (e.g. a Toggle) never gets
// auto-focused where a following Escape/Space would visibly act on it.
// On close, focus returns to the trigger, without a ring after a pointer
// open (`usePointerOpenFocus`). Callsites can override either prop.
const INITIAL_FOCUS_KEYBOARD_ONLY = (openType: string): boolean => openType === "keyboard";

function PopoverContent({
  className,
  align = "center",
  alignOffset = 0,
  side = "bottom",
  sideOffset = 4,
  initialFocus = INITIAL_FOCUS_KEYBOARD_ONLY,
  finalFocus,
  ...props
}: PopoverPrimitive.Popup.Props &
  Pick<PopoverPrimitive.Positioner.Props, "align" | "alignOffset" | "side" | "sideOffset">) {
  const focus = React.use(PopoverFocusContext);
  return (
    <PopoverPrimitive.Portal>
      <PopoverPrimitive.Positioner
        align={align}
        alignOffset={alignOffset}
        side={side}
        sideOffset={sideOffset}
        className="isolate z-50"
      >
        <PopoverPrimitive.Popup
          data-slot="popover-content"
          ref={focus?.popupRef}
          initialFocus={initialFocus}
          finalFocus={finalFocus ?? focus?.finalFocus}
          className={cn(
            "z-50 flex w-72 origin-(--transform-origin) flex-col gap-2.5 rounded-lg bg-popover p-2.5 text-sm text-popover-foreground shadow-md ring-1 ring-foreground/10 outline-hidden duration-100 data-[side=bottom]:slide-in-from-top-2 data-[side=inline-end]:slide-in-from-left-2 data-[side=inline-start]:slide-in-from-right-2 data-[side=left]:slide-in-from-right-2 data-[side=right]:slide-in-from-left-2 data-[side=top]:slide-in-from-bottom-2 data-open:animate-in data-open:fade-in-0 data-open:zoom-in-95 data-closed:animate-out data-closed:fade-out-0 data-closed:zoom-out-95",
            className,
          )}
          {...props}
        />
      </PopoverPrimitive.Positioner>
    </PopoverPrimitive.Portal>
  );
}

function PopoverHeader({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="popover-header"
      className={cn("flex flex-col gap-0.5 text-sm", className)}
      {...props}
    />
  );
}

function PopoverTitle({ className, ...props }: PopoverPrimitive.Title.Props) {
  return (
    <PopoverPrimitive.Title
      data-slot="popover-title"
      className={cn("font-medium", className)}
      {...props}
    />
  );
}

function PopoverDescription({ className, ...props }: PopoverPrimitive.Description.Props) {
  return (
    <PopoverPrimitive.Description
      data-slot="popover-description"
      className={cn("text-muted-foreground", className)}
      {...props}
    />
  );
}

export { Popover, PopoverContent, PopoverDescription, PopoverHeader, PopoverTitle, PopoverTrigger };
