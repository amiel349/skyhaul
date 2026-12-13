// Feedback (issue 230): any signed-in user sends a rating, a message or both; the admin reads and deletes
// them on the Feedback page. The server keeps no user id, email or IP with a feedback, and checks every call.
import { defineStore } from "pinia";
import { ref } from "vue";
import { api } from "../api/client";
import type { components } from "../api/types";

export type Feedback = components["schemas"]["Feedback"];
export type FeedbackContext = components["schemas"]["FeedbackContext"];

export const MESSAGE_MAX = 1000;

export type SendResult = { ok: true } | { ok: false; message: string };
export type RemoveResult = { ok: true } | { ok: false; message: string };

const UNREACHABLE = "Could not reach the server";

/** The wait a 429 asks for, in seconds (undefined when the server named none). */
function retryAfter(response: Response): number | undefined {
  const wait = Number(response.headers.get("Retry-After"));
  return Number.isFinite(wait) && wait > 0 ? wait : undefined;
}

function waitText(seconds: number): string {
  if (seconds < 90) return `${seconds} s`;
  const minutes = Math.ceil(seconds / 60);
  return minutes < 90 ? `${minutes} min` : `${Math.ceil(minutes / 60)} h`;
}

function failureMessage(response: Response, general: string): string {
  if (response.status === 429) {
    const wait = retryAfter(response);
    return wait ? `You sent a lot of feedback. Try again in ${waitText(wait)}.` : "You sent a lot of feedback. Try again later.";
  }
  return response.status === 403 ? "Not allowed" : general;
}

export const useFeedbackStore = defineStore("feedback", () => {
  const items = ref<Feedback[]>([]);
  const cursor = ref<string | null>(null);
  const loading = ref(false);
  const loaded = ref(false);
  const loadError = ref<string | null>(null);

  async function send(rating: number | null, message: string, context: FeedbackContext): Promise<SendResult> {
    const text = message.trim();
    try {
      const { response } = await api.POST("/feedback", {
        body: { rating, message: text === "" ? null : text, context },
      });
      return response.ok ? { ok: true } : { ok: false, message: failureMessage(response, "Could not send it") };
    } catch {
      return { ok: false, message: UNREACHABLE };
    }
  }

  async function page(after: string | null): Promise<void> {
    loading.value = true;
    loadError.value = null;
    try {
      const { data, response } = await api.GET("/feedback", {
        params: { query: { limit: 50, ...(after ? { cursor: after } : {}) } },
      });
      if (data) {
        items.value = after ? [...items.value, ...data.items] : data.items;
        cursor.value = data.next_cursor ?? null;
        loaded.value = true;
      } else {
        loadError.value = failureMessage(response, "Could not load the feedback");
      }
    } catch {
      loadError.value = UNREACHABLE;
    } finally {
      loading.value = false;
    }
  }

  /** The newest page again, from the top. */
  const load = (): Promise<void> => page(null);
  const loadMore = (): Promise<void> => (cursor.value ? page(cursor.value) : Promise.resolve());

  async function remove(id: string): Promise<RemoveResult> {
    try {
      const { response } = await api.DELETE("/feedback/{feedback_id}", { params: { path: { feedback_id: id } } });
      // Gone already (404) is gone all the same: the row leaves the list either way.
      if (response.ok || response.status === 404) {
        items.value = items.value.filter((item) => item.id !== id);
        return { ok: true };
      }
      return { ok: false, message: failureMessage(response, "Could not delete it") };
    } catch {
      return { ok: false, message: UNREACHABLE };
    }
  }

  return { items, cursor, loading, loaded, loadError, send, load, loadMore, remove };
});
