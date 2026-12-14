import { afterAll, afterEach, beforeAll } from "vitest";
import { server } from "./node-server";
import { runResets } from "./reset";

beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
afterEach(() => {
  server.resetHandlers();
  runResets(); // fake dbs a unit test imported (sessions, users) start empty again
  globalThis.localStorage?.clear(); // as in the browser setup (scripts/ tests run without one)
});
afterAll(() => server.close());
