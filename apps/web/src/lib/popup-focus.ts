import { useRef } from "react";

// What a popover's or menu's root `onOpenChange` receives on a trigger press:
// base-ui reports the trigger element and the native event that pressed it.
type OpenChangeDetails = { trigger?: Element | null; event?: Event };

// Return focus to the trigger without a ring after a pointer open. Focus
// always returns (base-ui's default), but the Escape that closes the popup
// would make the browser draw a ring on the button the user clicked. Keyboard
// opens keep base-ui's return, ring included.
//
// The root forwards its `onOpenChange` here; the popup takes `popupRef` and
// `finalFocus`.
export function usePointerOpenFocus() {
  const openedBy = useRef<{ trigger: HTMLElement | null; pointer: boolean }>({
    trigger: null,
    pointer: false,
  });
  const popupRef = useRef<HTMLDivElement | null>(null);
  return {
    popupRef,
    onOpenChange: (open: boolean, details: OpenChangeDetails) => {
      if (open) {
        openedBy.current = {
          trigger: details.trigger instanceof HTMLElement ? details.trigger : null,
          pointer: openedWithPointer(details.event),
        };
        return;
      }
      // Focus never left the trigger (nothing inside took it): clear the ring
      // the closing key press put on it now, not after the close animation.
      const { trigger, pointer } = openedBy.current;
      if (pointer && trigger && document.activeElement === trigger) focusQuietly(trigger);
    },
    // base-ui `finalFocus`: `true` leaves the return to base-ui; `false` means
    // we move focus ourselves.
    finalFocus: () => {
      const { trigger, pointer } = openedBy.current;
      if (!pointer || !trigger?.isConnected) return true;
      const popup = popupRef.current;
      queueMicrotask(() => {
        const active = document.activeElement;
        if (active === trigger) return;
        // Leave focus alone if something outside the popup took it on close,
        // e.g. a dialog opened from a menu item.
        if (active && active !== document.body && !popup?.contains(active)) return;
        focusQuietly(trigger);
      });
      return false;
    },
  };
}

// Focus without a ring. Refocusing is the only way to clear one the browser
// already drew, so an element that has focus is blurred first.
function focusQuietly(el: HTMLElement) {
  if (document.activeElement === el) el.blur();
  // `focusVisible` isn't in TypeScript's DOM types yet.
  el.focus({ preventScroll: true, focusVisible: false } as FocusOptions);
}

// A key press, or a click that counted no clicks (Enter or Space on a
// button), is a keyboard open.
function openedWithPointer(event: Event | undefined): boolean {
  if (!event || event instanceof KeyboardEvent) return false;
  if (event instanceof PointerEvent) return event.pointerType !== "";
  if (event instanceof MouseEvent) return event.detail > 0;
  return false;
}
