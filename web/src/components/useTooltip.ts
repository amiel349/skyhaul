import { onBeforeUnmount, ref, useId, watch, type Ref } from "vue";

/**
 * The behaviour of a tooltip, shared by AppTooltip (a wrapper), AppButton (a reason) and IconButton (its label):
 * a mouse hovers, a finger taps (toggles), a keyboard focuses, Escape closes any of them. `host` is the
 * element the tooltip belongs to; the handlers go on it with `v-on`. The bubble is `.tip` (global.css),
 * `id` goes on it and in the trigger's `aria-describedby`.
 */
export function useTooltip(host: Ref<HTMLElement | null>, enabled: () => boolean = () => true) {
  const id = useId();
  const open = ref(false);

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

  // While open: Escape closes it (before a dialog behind it can react), and a press elsewhere closes it.
  function onDocumentKeydown(event: KeyboardEvent): void {
    if (event.key !== "Escape") return;
    event.preventDefault();
    event.stopPropagation();
    hide();
  }
  function onDocumentPointerDown(event: PointerEvent): void {
    if (!host.value?.contains(event.target as Node)) hide();
  }
  function listen(on: boolean): void {
    if (on) {
      document.addEventListener("keydown", onDocumentKeydown, true);
      document.addEventListener("pointerdown", onDocumentPointerDown, true);
    } else {
      document.removeEventListener("keydown", onDocumentKeydown, true);
      document.removeEventListener("pointerdown", onDocumentPointerDown, true);
    }
  }
  watch(open, listen);
  watch(enabled, (on) => {
    if (!on) hide();
  });
  onBeforeUnmount(() => listen(false));

  return { id, open, handlers };
}
