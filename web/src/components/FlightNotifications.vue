<script setup lang="ts">
import { ref, useId, watch } from "vue";
import { useFleetStore } from "../stores/fleet";
import { OUTCOMES, useFlightOutcomesStore } from "../stores/flightOutcomes";
import AppButton from "./AppButton.vue";
import EmptyState from "./EmptyState.vue";
import IconButton from "./IconButton.vue";
import RelTime from "./RelTime.vue";
import StatusChip from "./StatusChip.vue";
import { usePopover } from "./usePopover";

const fleet = useFleetStore();
const outcomes = useFlightOutcomesStore();
const root = ref<HTMLElement | null>(null);
const trigger = ref<InstanceType<typeof IconButton> | null>(null);
const { open, toggle, close, handlers } = usePopover(root, () => trigger.value?.focus());
const panelId = useId();
const nameOf = (id: string) => fleet.drones.get(id)?.name ?? id;

watch([open, () => outcomes.unread], ([isOpen]) => {
  if (isOpen) outcomes.markRead();
});

function clearAll(): void {
  outcomes.clear();
  // The button goes away with the list: keep focus in the popover, on the bell.
  trigger.value?.focus();
}
</script>

<template>
  <div
    ref="root"
    class="notifications"
    v-on="handlers"
  >
    <IconButton
      ref="trigger"
      icon="bell"
      :label="outcomes.unread ? `Notifications, ${outcomes.unread} unread` : 'Notifications'"
      :tooltip="!open"
      :aria-expanded="open"
      :aria-controls="open ? panelId : undefined"
      @click="toggle"
    />
    <span
      v-if="outcomes.unread"
      class="count"
      aria-hidden="true"
    >{{ outcomes.unread }}</span>
    <section
      v-if="open"
      :id="panelId"
      class="history"
      aria-label="Recent notifications"
    >
      <div class="head">
        <h2>Notifications</h2>
        <AppButton
          v-if="outcomes.recent.length"
          variant="ghost"
          size="sm"
          @click="clearAll"
        >
          Clear all
        </AppButton>
      </div>
      <ol v-if="outcomes.recent.length">
        <li
          v-for="event in outcomes.recent"
          :key="event.id"
        >
          <RouterLink
            :to="{ name: 'drone', params: { id: event.droneId } }"
            @click="close()"
          >{{ event.text ?? nameOf(event.droneId) }}</RouterLink>
          <ul
            v-if="event.details?.length"
            class="details"
          >
            <li
              v-for="line in event.details"
              :key="line"
            >
              {{ line }}
            </li>
          </ul>
          <div class="event">
            <StatusChip
              :state="event.kind"
              :tone="OUTCOMES[event.kind].tone"
              :text="OUTCOMES[event.kind].text"
            />
            <RelTime :iso="event.at" />
          </div>
        </li>
      </ol>
      <EmptyState
        v-else
        icon="bell"
        text="No notifications yet"
      />
    </section>
  </div>
  <Teleport to="body">
    <div
      class="toast"
      :class="{ visible: outcomes.toast, crit: outcomes.toast?.text }"
    >
      <StatusChip
        v-if="outcomes.toast?.text"
        :state="outcomes.toast.kind"
        :tone="OUTCOMES[outcomes.toast.kind].tone"
        :text="OUTCOMES[outcomes.toast.kind].text"
      />
      <span
        aria-live="polite"
        aria-atomic="true"
        data-testid="flight-announcement"
      ><span
        v-if="outcomes.toast"
        :key="outcomes.toast.id"
      >{{ outcomes.toast.text ?? `${OUTCOMES[outcomes.toast.kind].text} · ${nameOf(outcomes.toast.droneId)}` }}</span></span>
      <RouterLink
        v-if="outcomes.toast"
        :key="outcomes.toast.id"
        :to="{ name: 'drone', params: { id: outcomes.toast.droneId } }"
        :aria-label="`Show ${nameOf(outcomes.toast.droneId)}`"
        @click="outcomes.dismissToast()"
      >Show</RouterLink>
    </div>
  </Teleport>
</template>

<style scoped>
.notifications {
  position: relative;
}
.count {
  position: absolute;
  top: -3px;
  right: -4px;
  min-width: 16px;
  border-radius: var(--radius-sm);
  padding-inline: var(--space-1);
  background: var(--accent);
  color: var(--on-accent);
  font-size: var(--text-xs);
  text-align: center;
  pointer-events: none;
}
.history {
  position: fixed;
  top: 52px;
  right: var(--space-2);
  width: min(340px, calc(100vw - 2 * var(--space-2)));
  max-height: min(450px, calc(100dvh - 52px - var(--space-2)));
  overflow: auto;
  overscroll-behavior: contain;
  padding: var(--space-3);
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-pop);
}
.head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  min-height: 28px;
  margin-bottom: var(--space-2);
}
h2 {
  margin: 0;
  font-size: var(--text-lg);
}
ol {
  margin: 0;
  padding: 0;
  list-style: none;
}
li {
  padding: var(--space-2) 0;
  border-top: 1px solid var(--line);
}
.event {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2);
  margin-top: var(--space-1);
  color: var(--muted);
  font-size: var(--text-xs);
}
.details {
  list-style: none;
  margin: var(--space-1) 0 0;
  padding: 0;
  color: var(--muted);
  font-size: var(--text-xs);
}
.details li {
  padding: 0;
  border: 0;
}
.toast {
  position: fixed;
  z-index: 1150;
  inset-inline: 0;
  bottom: max(var(--space-4), env(safe-area-inset-bottom));
  width: max-content;
  max-width: calc(100vw - 2 * var(--space-2));
  margin-inline: auto;
  display: flex;
  align-items: center;
  gap: var(--space-3);
}
.toast.visible {
  padding: var(--space-2) var(--space-3);
  background: var(--panel);
  border: 1px solid var(--control-line);
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-pop);
  overflow-wrap: anywhere;
}
.toast.visible.crit {
  border-color: var(--crit);
}
</style>
