// @vitest-environment node
import { describe, expect, it } from "vitest";
// @ts-expect-error plain Node script without types
import { handlersInTests, missingTests, templateOf, testFileFor, timestampInTemplate } from "./check-component-tests.mjs";

describe("check-component-tests", () => {
  it("names every .vue file that has no sibling test file", () => {
    const tests = new Set(["src/components/A.test.ts"]);
    const missing = missingTests(["src/components/A.vue", "src/views/B.vue"], (file: string) => tests.has(file));

    expect(missing).toEqual(["src/views/B.vue"]);
    expect(testFileFor("src/views/B.vue")).toBe("src/views/B.test.ts");
  });

  it("finds a formatTimestamp call in a template, but not in the script, and skips the allowed files", () => {
    const sources: Record<string, string> = {
      "src/views/Allowed.vue": "<template>\n  {{ formatTimestamp(a) }}\n</template>",
      "src/views/Bad.vue": "<template>\n  <p>{{ formatTimestamp(a) }}</p>\n</template>",
      "src/views/Script.vue": "<script setup>\nconst t = formatTimestamp(a);\n</script>\n<template>\n  {{ t }}\n</template>",
    };
    const read = (file: string) => sources[file] ?? "";

    const found = timestampInTemplate(Object.keys(sources), read, { "src/views/Allowed.vue": "UI-9" });

    expect(found).toEqual(["src/views/Bad.vue"]);
    expect(templateOf(sources["src/views/Script.vue"] ?? "")).not.toContain("formatTimestamp");
  });

  it("finds a component test that reads the socket fake's handlers, not one that pushes", () => {
    const sources: Record<string, string> = {
      "src/views/Bad.test.ts": "fake.handlers?.onDroneState(event);",
      "src/views/Good.test.ts": 'fakeSocket.push("drone.state", event);',
    };

    expect(handlersInTests(Object.keys(sources), (file: string) => sources[file] ?? "")).toEqual(["src/views/Bad.test.ts"]);
  });
});
