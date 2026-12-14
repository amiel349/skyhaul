import { createPinia, setActivePinia } from "pinia";
import { afterEach, describe, expect, it as base, vi } from "vitest";
import { nextTick } from "vue";
import { noteServerDate, resetServerClock } from "../api/serverClock";
import { fakeDb } from "../../tests/fake-db";
import { chatEndpoints, commandEndpoints } from "../../tests/fake-endpoints";
import { chatFaketory, commandFaketory, userFaketory } from "../../tests/faketories";
import { server } from "../../tests/node-server";
import { useChatStore } from "./chat";
import { useAuthStore } from "./auth";
import { useCommandsStore } from "./commands";
import { useMapPickStore } from "./mapPick";

const text = "Send drone 1 to Azrieli Towers";
const it = base.extend<{
  chat: ReturnType<typeof useChatStore>;
  proposed: number;
  gate: { pending: Promise<void>; release: () => void };
}>({
  chat: async ({}, use) => {
    setActivePinia(createPinia());
    server.use(...chatEndpoints.happyPath, ...commandEndpoints.happyPath);
    const chat = useChatStore();
    await use(chat);
    chat.reset();
  },
  proposed: async ({ chat }, use) => {
    server.use(chatEndpoints.message(chatFaketory.proposal()));
    await chat.send(text);
    const [turn] = chat.turns;
    if (!turn) throw new Error("Expected a proposal");
    await use(turn.id);
  },
  gate: async ({}, use) => {
    let release = () => {};
    const pending = new Promise<void>((resolve) => { release = resolve; });
    await use({ pending, release });
    release();
  },
});

afterEach(resetServerClock);

function signIn(role: "visitor" | "admin"): void {
  useAuthStore().user = userFaketory.build({ role });
}

describe("chat store", () => {
  it("sends only the current message with no consent by default", async ({ chat }) => {
    await chat.send("Hello");
    await chat.send(text);

    expect(fakeDb.chat.messages.at(-1)).toEqual({ text, adult_notice_accepted: false });
  });

  it("does not send another message while a reply is pending", async ({ chat, gate }) => {
    server.use(chatEndpoints.message(chatFaketory.text(), gate.pending));
    const first = chat.send(text);

    await chat.send("Hello again");
    gate.release();
    await first;

    expect(fakeDb.chat.messages).toHaveLength(1);
  });

  it("drops a pending reply when the sandbox is reset", async ({ chat, gate }) => {
    server.use(chatEndpoints.message(chatFaketory.text(), gate.pending));
    const pending = chat.send(text);
    await vi.waitFor(() => expect(fakeDb.chat.messages).toHaveLength(1));

    chat.reset();
    gate.release();
    await pending;

    expect(chat.turns).toEqual([]);
  });

  it("keeps the visitor's consent after a scope change", async ({ chat }) => {
    chat.adultNoticeAccepted = true;

    chat.reset();
    await chat.send(text);

    expect(fakeDb.chat.messages[0]?.adult_notice_accepted).toBe(true);
  });

  it("remembers the consent in this browser, for the next visit", async ({ chat }) => {
    signIn("visitor");
    chat.adultNoticeAccepted = true;
    await nextTick();

    setActivePinia(createPinia());
    signIn("visitor");

    expect(useChatStore().adultNoticeAccepted).toBe(true);
  });

  it("forgets the consent when the visitor unticks it", async ({ chat }) => {
    signIn("visitor");
    chat.adultNoticeAccepted = true;
    await nextTick();
    chat.adultNoticeAccepted = false;
    await nextTick();

    setActivePinia(createPinia());
    signIn("visitor");

    expect(useChatStore().adultNoticeAccepted).toBe(false);
  });

  it("does not hand one role's consent to another on the same browser", async ({ chat }) => {
    signIn("visitor");
    chat.adultNoticeAccepted = true;
    await nextTick();

    signIn("admin");

    expect(chat.adultNoticeAccepted).toBe(false);
  });

  it("stops sending to Google when the consent is withdrawn in another tab", async ({ chat }) => {
    signIn("visitor");
    chat.adultNoticeAccepted = true;
    await nextTick();

    localStorage.removeItem("skyhaul.chat.googleNotice.v1.visitor"); // what the other tab did
    window.dispatchEvent(new StorageEvent("storage", { key: "skyhaul.chat.googleNotice.v1.visitor" }));
    await chat.send(text);

    expect(fakeDb.chat.messages[0]?.adult_notice_accepted).toBe(false);
  });

  it("sends the displayed proposal ID only once", async ({ chat, proposed }) => {
    await Promise.all([chat.confirm(proposed), chat.confirm(proposed)]);

    expect(fakeDb.chat.confirms).toEqual([chatFaketory.proposal().proposal_id]);
  });

  it("declines an expired card without sending it to the fleet", async ({ chat }) => {
    server.use(chatEndpoints.message(chatFaketory.proposal({ expires_at: "2000-01-01T00:00:00Z" })));
    await chat.send(text);

    const [turn] = chat.turns;
    if (!turn) throw new Error("Expected an expired proposal");
    await chat.confirm(turn.id);

    expect(fakeDb.chat.confirms).toEqual([]);
    expect(chat.turns[0]?.error).toBe("Things changed. Please ask again.");
  });

  it("keeps an early acknowledgement when the confirm reply arrives", async ({ chat, proposed }) => {
    const accepted = chatFaketory.accepted();
    const commands = useCommandsStore();
    const command = commandFaketory.build({ id: accepted.command_ids[0], drone_id: accepted.step.drone_id, status: "ACKED" });
    commands.applyUpdate(command);

    await chat.confirm(proposed);

    expect(commands.forDrone(accepted.step.drone_id)).toEqual([command]);
  });

  it("recovers a missed NACK after FAILED for a partial launch", async ({ chat, proposed }) => {
    const accepted = chatFaketory.accepted();
    const failed = chatFaketory.failed({ uncertain: true, command_ids: accepted.command_ids });
    server.use(chatEndpoints.confirm(chatFaketory.confirmed({ accepted: [], failed })));
    const command = commandFaketory.build({ id: accepted.command_ids[0], drone_id: failed.step.drone_id, status: "FAILED" });
    fakeDb.commands.add(command);
    await chat.confirm(proposed);
    const commands = useCommandsStore();
    await vi.waitFor(() => expect(commands.forDrone(command.drone_id)[0]?.status).toBe("FAILED"));
    const nacked = commandFaketory.build({ ...command, status: "NACKED" });
    fakeDb.commands.commands = [nacked];

    await chat.reloadPendingCommands();

    expect(commands.forDrone(failed.step.drone_id)).toEqual([nacked]);
  });

  it("reports a known pre-dispatch outage without suggesting a command was sent", async ({ chat, proposed }) => {
    server.use(chatEndpoints.unavailableConfirm());

    await chat.confirm(proposed);

    expect(chat.turns[0]?.error).toBe("Chat is unavailable. Please ask again.");
  });

  it("keeps the thread and says so when the server cannot start a new chat", async ({ chat }) => {
    server.use(chatEndpoints.unavailableClear());
    await chat.send(text);

    await chat.newChat();

    expect(chat.turns).toHaveLength(1);
    expect(chat.newChatError).toBe("Could not start a new chat. Please try again.");
  });

  it("sends a picked map point with the next message only", async ({ chat }) => {
    const point = { lat: 32.08, lon: 34.8 };
    useMapPickStore().startPin();
    useMapPickStore().pick(point.lat, point.lon);

    await chat.send(text);
    await chat.send("Hello");

    expect(fakeDb.chat.messages.map((message) => message.map_point)).toEqual([point, undefined]);
    expect(chat.turns[0]?.mapPoint).toEqual(point);
    expect(useMapPickStore().pin).toBeNull();
  });

  it("drops a pending map point when the chat is reset", ({ chat }) => {
    useMapPickStore().startPin();
    useMapPickStore().pick(32.08, 34.8);

    chat.reset();

    expect(useMapPickStore().pin).toBeNull();
  });

  it("keeps a picked map point when the send fails, so a retry carries it", async ({ chat }) => {
    const point = { lat: 32.08, lon: 34.8 };
    server.use(chatEndpoints.rejectMessage(503, "Chat is unavailable."));
    useMapPickStore().startPin();
    useMapPickStore().pick(point.lat, point.lon);

    await chat.send(text);

    expect(chat.turns[0]?.error).toBe("Chat is unavailable.");
    expect(useMapPickStore().pin).toEqual(point);
  });

  it("marks a turn refused with 429 with the time to try again", async ({ chat }) => {
    server.use(chatEndpoints.rejectMessage(429, "Chat limit reached.", 60));
    const before = Date.now();

    await chat.send(text);

    const until = chat.turns[0]?.limit?.until ?? 0;
    expect(until).toBeGreaterThanOrEqual(before + 60_000);
  });

  it("counts the time to try again on the server's clock, not the browser's", async ({ chat }) => {
    noteServerDate(new Response(null, { headers: { Date: new Date(Date.now() + 600_000).toUTCString() } })); // server 10 min ahead
    server.use(chatEndpoints.rejectMessage(429, "Chat limit reached.", 60));

    await chat.send(text);

    const until = chat.turns[0]?.limit?.until ?? 0;
    expect(until).toBeGreaterThanOrEqual(Date.now() + 600_000 + 58_000);
  });

  it("marks a refusal without Retry-After as a limit with no time", async ({ chat }) => {
    server.use(chatEndpoints.rejectMessage(429, "Chat limit reached."));

    await chat.send(text);

    expect(chat.turns[0]?.limit).toEqual({ until: null });
  });

  it("does not mark other failures as a limit", async ({ chat }) => {
    server.use(chatEndpoints.rejectMessage(503, "Chat is unavailable."));

    await chat.send(text);

    expect(chat.turns[0]?.limit).toBeUndefined();
  });
});
