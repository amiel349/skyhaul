<script setup lang="ts">
// The one 52 px row every signed-in page shares: brand, navigation, a spacer, then the connection, the
// Try this pill, the Ask SkyhaulAI launcher, the Simulation menu, Send feedback and the user menu. The chat drawer's open
// state lives in App.vue (so the conversation survives page changes); the launcher only asks to toggle it.
import { ref } from "vue";
import { useAuthStore } from "../stores/auth";
import AppButton from "./AppButton.vue";
import AppIcon from "./AppIcon.vue";
import AppNav from "./AppNav.vue";
import AppTooltip from "./AppTooltip.vue";
import ConnectionBadge from "./ConnectionBadge.vue";
import FeedbackLauncher from "./FeedbackLauncher.vue";
import FlightNotifications from "./FlightNotifications.vue";
import SimulationMenu from "./SimulationMenu.vue";
import TryThis from "./TryThis.vue";
import UserMenu from "./UserMenu.vue";

defineProps<{ chatOpen: boolean }>();
defineEmits<{ toggleChat: [] }>();

const auth = useAuthStore();
const launcher = ref<InstanceType<typeof AppButton> | null>(null);
const checklist = ref<InstanceType<typeof TryThis> | null>(null);
const replayAvailable = ref(false);
const simulation = ref<InstanceType<typeof SimulationMenu> | null>(null);
defineExpose({
  focusLauncher: (): void => launcher.value?.$el.focus(),
  openNewSimulation: (): void => simulation.value?.openNew(),
});
</script>

<template>
  <header
    class="topbar"
    data-testid="app-header"
  >
    <div class="brand">
      Sky<span>haul</span>
    </div>
    <AppNav />
    <div class="spacer" />
    <ConnectionBadge />
    <TryThis
      ref="checklist"
      @replay-available="replayAvailable = $event"
      @focus-simulation="simulation?.focusTrigger()"
    />
    <AppTooltip
      v-if="auth.can('sandbox:use')"
      class="launcher-tip"
      text="Ask SkyhaulAI"
      testid="chat-open-tooltip"
    >
      <template #default>
        <AppButton
          ref="launcher"
          class="launcher"
          aria-label="Ask SkyhaulAI"
          :aria-expanded="chatOpen"
          :aria-controls="chatOpen ? 'skyhaul-chat-panel' : undefined"
          data-testid="chat-open"
          @click="$emit('toggleChat')"
        >
          <template #icon>
            <AppIcon
              name="spark"
              :size="20"
            />
          </template>
          <span class="launcher-label">Ask SkyhaulAI</span>
        </AppButton>
      </template>
    </AppTooltip>
    <SimulationMenu
      ref="simulation"
      :replay-available="replayAvailable"
      @replay="void checklist?.replay()"
    />
    <FlightNotifications />
    <FeedbackLauncher />
    <UserMenu />
  </header>
</template>

<style scoped>
.topbar {
  position: sticky;
  top: 0;
  z-index: 1100;
  display: flex;
  flex: none;
  align-items: center;
  gap: var(--space-3);
  height: var(--topbar-h);
  padding: 0 var(--space-4);
  background: var(--panel);
  border-bottom: 1px solid var(--line);
}
.brand {
  font-weight: 600;
  font-size: var(--text-lg);
}
.brand span {
  color: var(--accent);
}
.spacer {
  flex: 1;
}
.launcher.btn {
  background: var(--accent-soft);
  color: var(--accent);
  border-color: transparent;
}
.launcher.btn:hover:not(:disabled) {
  background: var(--tint-accent);
}
/* Under 1280 px the launcher drops its text, like Send feedback: between 1100 and 1279 px an admin's six links,
   the simulation menu and the long offline notice leave no room for it (issue 245). The same element keeps its
   name, a tooltip and a 44 px target. Pure CSS, so a focused launcher keeps the focus when the window crosses
   1280 px. */
@media (max-width: 1279px) {
  .launcher.btn {
    width: 44px;
    height: 44px;
    padding: 0;
  }
  .launcher-label {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
  }
}
/* Wide, the label says it already: no tooltip. */
@media (min-width: 1280px) {
  .launcher-tip :deep(.tip) {
    display: none !important;
  }
}
/* Keep the bell and account menu in view alongside the full offline notice. */
@media (max-width: 1359px) {
  .topbar {
    gap: var(--space-1);
  }
}
@media (max-width: 699px) {
  .topbar {
    gap: var(--space-2);
    padding: 0 var(--space-2);
  }
}
/* A phone has no room for the name: the links are in the menu, and the page says where you are. */
@media (max-width: 479px) {
  .brand {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
  }
}
</style>
