import { createPinia, disposePinia, setActivePinia } from "pinia";
import { afterEach, describe, expect, it } from "vitest";
import { nextTick } from "vue";
import type { Command, User } from "../api/types";
import { commandFaketory, droneFaketory, sandboxFaketory, userFaketory } from "../../tests/faketories";
import { useAuthStore } from "./auth";
import { useChatStore } from "./chat";
import { useCommandsStore } from "./commands";
import { useFirstActionStore } from "./firstAction";
import { useFleetStore } from "./fleet";
import { useSandboxStore } from "./sandbox";
import { useSelectionStore } from "./selection";

const VISITOR = userFaketory.build({ role: "visitor" });
const RUN = sandboxFaketory.build({ drone_count: 2 });
const [FIRST, SECOND] = RUN.drone_ids as [string, string];
let pinia: ReturnType<typeof createPinia> | undefined;
let seq = 0;

/** A page load: fresh stores, the same browser (localStorage stays). */
function load(user: User = VISITOR) {
  if (pinia) disposePinia(pinia);
  pinia = createPinia();
  setActivePinia(pinia);
  useAuthStore().user = user;
  const fleet = useFleetStore();
  for (const id of RUN.drone_ids) fleet.drones.set(id, { ...droneFaketory.build({ id, name: `Sandbox ${id.slice(-1)}` }) });
  return {
    first: useFirstActionStore(),
    chat: useChatStore(),
    commands: useCommandsStore(),
    selection: useSelectionStore(),
  };
}

/** The simulation turns RUNNING on the Map page. */
async function running(): Promise<void> {
  useFirstActionStore().onMap = true;
  useSandboxStore().sandbox = RUN;
  await nextTick();
}

function sent(over: Partial<Command> = {}): Command {
  seq += 1;
  const n = String(seq).padStart(12, "0");
  return commandFaketory.build({
    id: `00000000-0000-4000-8000-${n}`,
    correlation_id: `00000000-0000-4000-8000-1${n.slice(1)}`,
    drone_id: FIRST,
    type: "RETURN_HOME",
    requested_by: VISITOR.id,
    ...over,
  });
}

afterEach(() => {
  if (pinia) disposePinia(pinia);
  pinia = undefined;
});

describe("first-action sequence", () => {
  it("begins once per browser, for a visitor only, by selecting the first drone", async () => {
    const staff = load(userFaketory.build({ role: "dispatcher" }));
    await running();
    expect(staff.first.stage).toBeNull();
    const admin = load(userFaketory.build({ role: "admin" })); // with a sandbox of their own
    await running();
    expect(admin.first.stage).toBeNull();

    const visit = load();
    await running();
    expect(visit.first.stage).toBe("order");
    expect(visit.selection.selectedId).toBe(FIRST);
    expect(visit.selection.follow).toBe(false);

    const again = load();
    await running();
    expect(again.first.stage).toBeNull();
    expect(again.selection.selectedId).toBeNull();
  });

  it("never begins over a selected drone, and hides while the chat is open", async () => {
    const { first, chat, selection } = load();
    selection.select(SECOND);
    await running();
    expect(first.stage).toBeNull();

    selection.select(null);
    chat.openDrawer();
    await nextTick();
    expect(first.stage).toBeNull();

    chat.drawerOpen = false;
    await nextTick();
    expect(first.visible).toBe("order");
    chat.drawerOpen = true;
    expect(first.visible).toBeNull();
  });

  it("goes from the order to its result to the chat card on the visitor's own second accepted command", async () => {
    const { first, commands } = load();
    commands.applyUpdate(sent({ status: "ACKED" })); // before the card: not the visitor's answer to it
    await running();
    commands.applyUpdate(sent({ mission_id: "00000000-0000-4000-8000-0000000000aa", status: "ACKED" })); // a patrol
    commands.applyUpdate(sent({ requested_by: "00000000-0000-4000-8000-0000000000bb", status: "ACKED" }));
    expect(first.stage).toBe("order");

    const home = sent();
    commands.applyUpdate(home);
    expect(first.stage).toBe("result");
    commands.applyUpdate({ ...home, status: "NACKED", nack_reason: "INVALID_STATE" }, true);
    expect(first.latest?.status).toBe("NACKED");
    commands.applyUpdate(sent({ type: "LAND", status: "ACKED" }));
    expect(first.stage).toBe("result");

    commands.applyUpdate(sent({ drone_id: SECOND, status: "ACKED" }));
    await nextTick();
    expect(first.stage).toBe("chat");
  });

  it("skips the chat card when the visitor has already used the chat, also while it is due", async () => {
    const before = load();
    await running();
    before.chat.turns.push({ id: 1, text: "List places", consumed: true });
    before.commands.applyUpdate(sent({ status: "ACKED" }));
    before.commands.applyUpdate(sent({ status: "ACKED" }));
    await nextTick();
    expect(before.first.stage).toBeNull();

    localStorage.clear();
    const during = load(); // the chat card is due, and the visitor opens the chat from the header and uses it
    await running();
    during.commands.applyUpdate(sent({ status: "ACKED" }));
    during.commands.applyUpdate(sent({ status: "ACKED" }));
    await nextTick();
    expect(during.first.visible).toBe("chat");
    during.chat.openDrawer();
    during.chat.turns.push({ id: 2, text: "Where is drone 1?", consumed: true });
    await nextTick();
    during.chat.drawerOpen = false;
    await nextTick();

    expect(during.first.visible).toBeNull();
  });

  it("ends for good when a card is closed, and opens the chat with an example unsent", async () => {
    const closed = load();
    await running();
    closed.selection.goToRequest = FIRST; // a Go to the drone panel never took
    closed.first.end();
    expect(closed.selection.goToRequest).toBeNull();
    expect(closed.first.stage).toBeNull();
    closed.commands.applyUpdate(sent({ status: "ACKED" }));
    closed.commands.applyUpdate(sent({ status: "ACKED" }));
    expect(closed.first.stage).toBeNull();

    localStorage.clear();
    const asked = load();
    await running();
    asked.first.askSkyhaulAI("List places");

    expect(asked.first.stage).toBeNull();
    expect(asked.chat.drawerOpen).toBe(true);
    expect(asked.chat.prefill).toBe("List places");
    expect(asked.chat.turns).toHaveLength(0);
  });
});
