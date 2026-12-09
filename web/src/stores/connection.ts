import { defineStore } from "pinia";
import { ref } from "vue";
import { serverNow } from "../api/serverClock";

export type ConnectionStatus = "offline" | "connecting" | "live" | "reconnecting";

export const useConnectionStore = defineStore("connection", () => {
  const status = ref<ConnectionStatus>("offline");
  /** When the socket last brought data (server clock, ms), or null if it never did. The offline chip shows its age. */
  const lastUpdateAt = ref<number | null>(null);
  function set(next: ConnectionStatus): void {
    status.value = next;
  }
  /** Data arrived over the socket (the connect itself, a state, an alert, a command, ...). */
  function touch(): void {
    lastUpdateAt.value = serverNow();
  }
  return { status, lastUpdateAt, set, touch };
});
