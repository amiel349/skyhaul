// Two checks, no dependencies, plain Node. Run from web/ as `pnpm check:tests`.
// 1. A .vue file under src/ has no sibling test file (Foo.vue needs Foo.test.ts).
// 2. A template calls `formatTimestamp(`: a time on screen is `RelTime` (skill ui-design), or the Logs
//    page's exact-time mode.
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

/** Every .vue file under `dir`, as paths relative to `root`. */
export function listVueFiles(root, dir = "src") {
  const found = [];
  for (const entry of readdirSync(join(root, dir), { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) found.push(...listVueFiles(root, path));
    else if (entry.name.endsWith(".vue")) found.push(path);
  }
  return found.sort();
}

/** The sibling test path a .vue file must have. */
export function testFileFor(vueFile) {
  return vueFile.replace(/\.vue$/, ".test.ts");
}

/** The .vue files whose sibling test file does not exist (`exists` is injected for tests). */
export function missingTests(vueFiles, exists) {
  return vueFiles.filter((file) => !exists(testFileFor(file)));
}

/**
 * Templates that may still call `formatTimestamp(`, each with the PR that moves it to `RelTime`. An entry
 * goes when its PR lands; a new entry is not added: use `<RelTime :iso="...">`.
 */
export const TIMESTAMP_ALLOWED = {
  "src/components/AlertList.vue": "UI-3 (alert tray)",
  "src/components/CommandList.vue": "UI-3 (compact command log)",
  "src/components/DronePanel.vue": "UI-3 (inspector details)",
  "src/components/MissionDetail.vue": "UI-5 (relative timeline)",
  "src/components/MissionList.vue": "UI-5 (mission rows)",
  "src/views/AlertsView.vue": "UI-7 (alerts table)",
  "src/views/DronesView.vue": "UI-6 (fleet table)",
  // The Logs page keeps an "Exact time" switch, so it stays allowed after UI-8 (which moves the rest to RelTime).
  "src/views/LogsView.vue": "UI-8 (relative time, exact-time switch stays)",
};

/** The top-level `<template>` block of a single-file component, or "" when it has none. */
export function templateOf(source) {
  const start = source.search(/^<template>/m);
  const end = source.lastIndexOf("</template>");
  return start === -1 || end < start ? "" : source.slice(start, end);
}

/** The .vue files whose template calls `formatTimestamp(` and are not allowed to (`read` is injected for tests). */
export function timestampInTemplate(vueFiles, read, allowed = TIMESTAMP_ALLOWED) {
  return vueFiles.filter((file) => !(file in allowed) && templateOf(read(file)).includes("formatTimestamp("));
}

function main() {
  const root = fileURLToPath(new URL("..", import.meta.url));
  const files = listVueFiles(root);
  const missing = missingTests(files, (file) => existsSync(join(root, file)));
  const timestamps = timestampInTemplate(files, (file) => readFileSync(join(root, file), "utf8"));
  if (missing.length > 0) {
    console.error("Component test missing for:");
    for (const file of missing) console.error(`  ${file}  (expected ${testFileFor(file)})`);
  }
  if (timestamps.length > 0) {
    console.error("formatTimestamp( in a template, use <RelTime :iso=\"...\" /> instead:");
    for (const file of timestamps) console.error(`  ${file}`);
  }
  return missing.length + timestamps.length === 0 ? 0 : 1;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) process.exitCode = main();
