// Fake endpoints for feedback (issue 230): POST /feedback stores the body, GET /feedback lists newest first,
// DELETE /feedback/{id} removes one (404 when gone). The fake does not know roles.
import { http, HttpResponse } from "msw";
import type { ApiError } from "../../src/api/types";
import type { Feedback } from "../../src/stores/feedback";
import { apiUrl, type Ok } from "../api";
import { fakeDb } from "../fake-db";

const listPath = apiUrl("/feedback");
const onePath = apiUrl("/feedback/:feedback_id");

const failure = (status: number, headers: Record<string, string> = {}): Response =>
  HttpResponse.json<ApiError>(
    {
      error: status === 429 ? "rate_limited" : status === 404 ? "not_found" : "internal_error",
      detail: "Error",
      request_id: "00000000-0000-4000-8000-0000000000f7",
    },
    { status, headers },
  );

const newestFirst = (items: Feedback[]): Feedback[] =>
  [...items].sort((a, b) => (a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : 0));

export const feedbackEndpoints = {
  /** Registered once for every test by the browser setup. */
  happyPath: [
    http.post(listPath, async ({ request }) => {
      const body = (await request.json()) as (typeof fakeDb.feedback.sent)[number];
      fakeDb.feedback.sent.push(body);
      const stored: Feedback = {
        id: `00000000-0000-4000-8000-${String(fakeDb.feedback.sent.length).padStart(12, "0")}`,
        created_at: new Date().toISOString(),
        rating: body.rating ?? null,
        message: body.message ?? null,
        role: "visitor",
        context: {
          route: body.context?.route ?? null,
          app_version: body.context?.app_version ?? null,
          copilot_mode: body.context?.copilot_mode ?? null,
          sandbox_state: body.context?.sandbox_state ?? null,
        },
      };
      fakeDb.feedback.add(stored);
      return HttpResponse.json<Ok<"/feedback", "post", 201>>(stored, { status: 201 });
    }),
    http.get(listPath, () =>
      HttpResponse.json<Ok<"/feedback", "get">>({ items: newestFirst(fakeDb.feedback.items), next_cursor: null }),
    ),
    http.delete(onePath, ({ params }) => {
      const before = fakeDb.feedback.items.length;
      fakeDb.feedback.items = fakeDb.feedback.items.filter((item) => item.id !== params.feedback_id);
      return fakeDb.feedback.items.length < before ? new HttpResponse(null, { status: 204 }) : failure(404);
    }),
  ],
  /** Override: POST /feedback answers `status` (429 carries `Retry-After: retryAfter` when given). */
  sendFailsWith(status: number, retryAfter?: number) {
    return http.post(listPath, () => failure(status, retryAfter ? { "Retry-After": String(retryAfter) } : {}));
  },
  /** Override: GET /feedback answers `status`. */
  listFailsWith(status: number) {
    return http.get(listPath, () => failure(status));
  },
};
