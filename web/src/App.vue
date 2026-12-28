<script setup lang="ts">
import { computed, nextTick, ref, toRef, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import AppHeader from "./components/AppHeader.vue";
import ChatPanel from "./components/ChatPanel.vue";
import HumanCheck from "./components/HumanCheck.vue";
import IdleBanner from "./components/IdleBanner.vue";
import { useDocumentTitle } from "./layout/useDocumentTitle";
import { useAuthStore } from "./stores/auth";
import { useChatStore } from "./stores/chat";
import { useMapPickStore } from "./stores/mapPick";
import { useSandboxStore } from "./stores/sandbox";
import { useThemeStore } from "./theme/theme";

const auth = useAuthStore();
const route = useRoute();
const router = useRouter();
const sandbox = useSandboxStore();
const chat = useChatStore();
const mapPick = useMapPickStore();
useThemeStore().init();
useDocumentTitle();

// Token gone (logout, 401, socket auth error): leave any protected page for the login page. That page
// never starts a visitor session by itself (ADR 0019).
watch(
  () => auth.token,
  (token) => {
    if (!token && !route.meta.public) void router.replace({ name: "login" });
  },
);

// The chat drawer belongs to the shell, not to a page: the conversation survives page changes.
const chatOpen = toRef(chat, "drawerOpen");
/** The idle warning's height, 0 when it is not shown: the phone chat drawer starts under it. */
const idleBannerHeight = ref(0);
const header = ref<InstanceType<typeof AppHeader> | null>(null);
const chatNamespace = computed(() =>
  auth.can("sandbox:use") && sandbox.sandbox?.state === "RUNNING" ? sandbox.sandbox.namespace : null,
);

// Conversations and pending requests belong to one account and one running simulation, on any page.
watch(
  [() => auth.user?.id, chatNamespace],
  () => {
    chatOpen.value = false;
    chat.reset();
  },
  { flush: "sync" },
);

async function closeChat(): Promise<void> {
  chatOpen.value = false;
  await nextTick();
  header.value?.focusLauncher();
}

// An empty fleet page asks for New simulation. The drawer makes room, then the header's own dialog opens.
async function newSimulation(): Promise<void> {
  chatOpen.value = false;
  await nextTick();
  header.value?.openNewSimulation();
}

// Picking a point needs the map. Leaving the map page ends a pick that is under way.
const onMap = computed(() => route.name === "fleet" || route.name === "drone");
watch(onMap, (isOnMap) => {
  if (!isOnMap) mapPick.clearPin();
});

const showHeader = computed(() => !route.meta.public);
</script>

<template>
  <div
    data-testid="app-shell"
    class="shell"
    :style="{ '--idle-banner-h': `${idleBannerHeight}px` }"
    :class="{ fill: route.meta.fill }"
  >
    <AppHeader
      v-if="showHeader"
      ref="header"
      :chat-open="chatOpen"
      @toggle-chat="chatOpen = !chatOpen"
    />
    <!-- Shows only for the owner of a running simulation, shortly before it is stopped. -->
    <IdleBanner
      v-if="showHeader"
      @height="idleBannerHeight = $event"
    />
    <!-- The drawer is positioned in this box, so it starts under the header and the idle banner. -->
    <div class="workspace">
      <ChatPanel
        v-if="showHeader && auth.can('sandbox:use') && chatOpen"
        :available="chatNamespace !== null"
        :can-pick="onMap"
        :changing="sandbox.changing"
        :simulation-reason="sandbox.unavailableReason"
        @new-simulation="newSimulation"
        @close="closeChat"
      />
      <!-- A page that has no drones to show can ask for the New simulation dialog. -->
      <RouterView @new-simulation="newSimulation" />
      <!-- A visitor's starts pass Cloudflare's human check when the server wants one (issue #314). -->
      <HumanCheck
        v-if="showHeader && auth.isVisitor && sandbox.challengeSiteKey"
        :site-key="sandbox.challengeSiteKey"
      />
    </div>
  </div>
</template>

<style scoped>
.shell {
  display: flex;
  flex-direction: column;
  min-height: 100vh;
}
/* Fills whatever is left under the header and the idle banner. The chat drawer covers this box only. */
.workspace {
  position: relative;
  display: flex;
  flex-direction: column;
  flex: 1;
  min-height: 0;
}
/* Give sufficiently tall desktop windows fixed-height columns. Short windows scroll the page. */
@media (min-width: 1001px) and (min-height: 600px) {
  .shell.fill {
    height: 100vh;
  }
}
</style>
