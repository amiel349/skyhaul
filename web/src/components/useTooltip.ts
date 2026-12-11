import { onBeforeUnmount, ref, useId, watch, type Ref } from "vue";

/**
 * The behaviour of a tooltip, shared by AppTooltip (a wrapper), AppButton (a reason) and IconButton (its label):
 * a mouse hovers, a finger taps (toggles), a keyboard focuses, and Escape closes it. Only a focused trigger
 * keeps that key from what is behind the tooltip (a dialog or a popover). A tooltip that is only hovered
 * or tapped does not. `host` is the element the tooltip belongs to; the handlers go on it with `v-on`.
 * The bubble is `.tip` (global.css), `id` goes on it and in the trigger's `aria-describedby`.
 */
export function useTooltip(host: Ref<HTMLElement | null>, enabled: () => boolean = () => true) {
  const id = useId();
  const open = ref(false);
  const bubble = ref<HTMLElement | null>(null);

  const show = (): void => {
    if (enabled()) open.value = true;
  };
  const hide = (): void => {
    open.value = false;
  };

  const handlers = {
    pointerenter: (event: PointerEvent): void => {
      if (event.pointerType !== "touch") show();
    },
    pointerleave: (event: PointerEvent): void => {
      if (event.pointerType !== "touch" && !host.value?.contains(document.activeElement)) hide();
    },
    pointerdown: (event: PointerEvent): void => {
      if (event.pointerType === "touch" && enabled()) open.value = !open.value;
    },
    focusin: show,
    focusout: (event: FocusEvent): void => {
      if (!host.value?.contains(event.relatedTarget as Node | null)) hide();
    },
  };

  // While open: Escape closes it. A focused trigger owns that key, so a dialog behind it stays
  // open. A tooltip that is only hovered must not take the key from the field that has focus.
  function onDocumentKeydown(event: KeyboardEvent): void {
    if (event.key !== "Escape") return;
    if (host.value?.contains(document.activeElement)) {
      event.preventDefault();
      event.stopPropagation();
    }
    hide();
  }
  function onDocumentPointerDown(event: PointerEvent): void {
    if (!host.value?.contains(event.target as Node)) hide();
  }
  // A manual popover stays in the trigger's DOM subtree but paints in the top layer,
  // outside scrolling panels and above the map. Measure the visible bubble before placing it.
  function position(): void {
    const anchor = host.value?.getBoundingClientRect();
    const dialog = host.value?.closest("dialog")?.getBoundingClientRect();
    if (!anchor || !bubble.value || !bubble.value.matches(":popover-open")) return;
    const gap = 4;
    const width = document.documentElement.clientWidth;
    const height = document.documentElement.clientHeight;
    const box = bubble.value.getBoundingClientRect();
    const rightEdge = Math.min(width, dialog?.right ?? width);
    const bottomEdge = Math.min(height, dialog?.bottom ?? height);
    const leftEdge = Math.max(0, Math.min(dialog?.left ?? 0, rightEdge - box.width - 2 * gap));
    const topEdge = Math.max(0, Math.min(dialog?.top ?? 0, bottomEdge - box.height - 2 * gap));
    const below = bottomEdge - anchor.bottom;
    const above = below < box.height + gap && anchor.top - topEdge > below;
    const left = Math.min(rightEdge - box.width - gap, anchor.left + (anchor.width - box.width) / 2);
    const top = above ? anchor.top - box.height - gap : anchor.bottom + gap;
    bubble.value.style.left = Math.max(leftEdge + gap, left) + "px";
    bubble.value.style.top = Math.max(topEdge + gap, Math.min(bottomEdge - box.height - gap, top)) + "px";
    bubble.value.classList.toggle("above", above);
  }
  let visibility: IntersectionObserver | undefined;
  function onScroll(): void {
    const trigger = host.value;
    const box = trigger?.getBoundingClientRect();
    if (trigger && box) {
      const hits = document.elementsFromPoint(box.x + box.width / 2, box.y + box.height / 2);
      const top = hits.find((hit) => !bubble.value?.contains(hit));
      if (hits.includes(trigger) && top && !trigger.contains(top)) {
        hide();
        return;
      }
    }
    position();
  }
  function listen(on: boolean): void {
    if (on) {
      bubble.value?.showPopover();
      if (host.value) {
        visibility = new IntersectionObserver(([entry]) => {
          if (entry && !entry.isIntersecting) hide();
        });
        visibility.observe(host.value);
      }
      position();
      window.addEventListener("resize", position);
      document.addEventListener("scroll", onScroll, true);
      document.addEventListener("keydown", onDocumentKeydown, true);
      document.addEventListener("pointerdown", onDocumentPointerDown, true);
    } else {
      visibility?.disconnect();
      bubble.value?.hidePopover();
      window.removeEventListener("resize", position);
      document.removeEventListener("scroll", onScroll, true);
      document.removeEventListener("keydown", onDocumentKeydown, true);
      document.removeEventListener("pointerdown", onDocumentPointerDown, true);
    }
  }
  watch(open, listen, { flush: "post" });
  watch(enabled, (on) => {
    if (!on) hide();
  });
  onBeforeUnmount(() => listen(false));

  return { id, bubble, handlers };
}
