import { type RefObject, useRef } from "react";

// How a popup was opened, as base-ui reports it to `initialFocus`.
export type OpenType = "mouse" | "touch" | "pen" | "keyboard" | "";

type FocusTarget =
  | boolean
  | RefObject<HTMLElement | null>
  | ((openType: OpenType) => void | boolean | HTMLElement | null);

// A pointer open. An unknown one ("") counts as keyboard, so a screen
// reader's activation still gets focus back.
function isPointerOpen(openType: OpenType): boolean {
  return openType === "mouse" || openType === "touch" || openType === "pen";
}

// On close, focus returns to the popup's trigger unless the popup was opened
// with a pointer: keyboard and screen-reader users keep their place, as the
// ARIA practices ask, and a mouse user never gets a focus ring on a trigger
// they clicked. base-ui reports the open type only to `initialFocus`, so
// this wraps it and hands back the matching `finalFocus`.
export function useReturnFocus(initialFocus: FocusTarget) {
  const openedBy = useRef<OpenType>("");
  return {
    initialFocus: (openType: OpenType) => {
      openedBy.current = openType;
      if (typeof initialFocus === "function") return initialFocus(openType);
      if (typeof initialFocus === "boolean") return initialFocus;
      return initialFocus.current;
    },
    finalFocus: () => !isPointerOpen(openedBy.current),
  };
}

// The same test for a menu, which reports how it opened only through its
// root's `onOpenChange` event. A key press, or a click that counted no
// clicks (Enter or Space on the trigger), is a keyboard open.
export function openedWithPointer(event: Event | undefined): boolean {
  if (!event || event instanceof KeyboardEvent) return false;
  if (event instanceof PointerEvent) return event.pointerType !== "";
  if (event instanceof MouseEvent) return event.detail > 0;
  return false;
}
