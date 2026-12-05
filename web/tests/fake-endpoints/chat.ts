import type { components } from "@contracts/api/copilot-api.v1";
import { http, HttpResponse } from "msw";
import { apiUrl } from "../api";
import { fakeDb } from "../fake-db";
import { chatFaketory } from "../faketories";

type Schemas = components["schemas"];
function message(reply: Schemas["MessageReply"], gate?: Promise<void>) {
  return http.post(apiUrl("/copilot/messages"), async ({ request }) => {
    fakeDb.chat.messages.push(await request.json() as Schemas["Message"]);
    if (gate) await gate;
    return HttpResponse.json(reply);
  });
}
function confirm(reply: Schemas["ConfirmReply"]) {
  return http.post(apiUrl("/copilot/proposals/:id/confirm"), ({ params }) => {
    fakeDb.chat.confirms.push(String(params.id));
    return HttpResponse.json(reply);
  });
}
function reject(path: string, status: number, message: string, retryAfter?: number, code = "chat_error") {
  return http.post(apiUrl(path), () => HttpResponse.json<Schemas["Error"]>({
    code, message, request_id: "00000000-0000-4000-8000-000000000000",
  }, { status, headers: retryAfter ? { "Retry-After": String(retryAfter) } : undefined }));
}
export const chatEndpoints = {
  happyPath: [message(chatFaketory.text()), confirm(chatFaketory.confirmed())],
  message,
  confirm,
  rejectMessage: (status: number, message: string, retryAfter?: number) =>
    reject("/copilot/messages", status, message, retryAfter),
  unavailableConfirm: () => reject("/copilot/proposals/:id/confirm", 503, "Chat is unavailable.", undefined, "chat_unavailable"),
  rejectConfirm: (status: number, message: string) => reject("/copilot/proposals/:id/confirm", status, message),
};
