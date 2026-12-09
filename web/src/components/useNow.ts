import { onBeforeUnmount, onMounted, ref, type Ref } from "vue";
import { serverNow } from "../api/serverClock";

// One timer for every relative time on the page: it ticks while at least one is mounted.
const now = ref(serverNow());
let users = 0;
let timer: ReturnType<typeof setInterval> | undefined;

/** The server's clock as a ref that updates once a second. */
export function useNow(): Ref<number> {
  onMounted(() => {
    now.value = serverNow();
    if (users++ === 0) timer = setInterval(() => (now.value = serverNow()), 1000);
  });
  onBeforeUnmount(() => {
    if (--users === 0) clearInterval(timer);
  });
  return now;
}
