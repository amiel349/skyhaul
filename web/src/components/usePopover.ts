import { nextTick, onBeforeUnmount, ref, watch, type Ref } from "vue";

/**
 * The open state of a header popover (Simulation, Try this, the narrow navigation): Escape closes it and
 * returns focus to the button, a press outside or tabbing out closes it. Focus stays on the button when
 * it opens; the popover follows it in the tab order. An Escape inside a dialog belongs to the dialog.
 * `root` holds the button and the popover (and any dialog the popover opens).
 */
export function usePopover(root: Ref<HTMLElement | null>, focusButton: () => void) {
  const open = ref(false);

  function close(refocus = false): void {
    open.value = false;
    if (refocus) void nextTick(focusButton);
  }
  function toggle(): void {
    open.value = !open.value;
  }

  function onOutside(event: Event): void {
    if (root.value && !root.value.contains(event.target as Node)) close();
  }
  watch(open, (isOpen) => {
    if (isOpen) document.addEventListener("pointerdown", onOutside);
    else document.removeEventListener("pointerdown", onOutside);
  });
  onBeforeUnmount(() => document.removeEventListener("pointerdown", onOutside));

  const handlers = {
    keydown(event: KeyboardEvent): void {
      if (!open.value || event.key !== "Escape") return;
      if ((event.target as Element | null)?.closest("dialog")) return;
      event.preventDefault();
      event.stopPropagation();
      close(true);
    },
    focusout(event: FocusEvent): void {
      const next = event.relatedTarget as Node | null;
      if (open.value && next && root.value && !root.value.contains(next)) close();
    },
  };

  return { open, toggle, close, handlers };
}
