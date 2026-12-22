// Three checks, no dependencies, plain Node. Run from web/ as `pnpm check:tests`.
// 1. A .vue file under src/ has no sibling test file (Foo.vue needs Foo.test.ts).
// 2. A template calls `formatTimestamp(`: a time on screen is `RelTime` (skill ui-design). The Logs
//    exact-time switch formats in script, so the template stays free of it.
// 3. A component test reads the socket fake's handlers: a server push goes through `fakeSocket.push`
//    (skill web-component-tests). Store tests may still use them.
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
export const TIMESTAMP_ALLOWED = {};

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

/** The component tests that touch the socket fake's `handlers` (`read` is injected for tests). */
export function handlersInTests(testFiles, read) {
  return testFiles.filter((file) => /\bfake\.handlers\b/.test(read(file)));
}

function main() {
  const root = fileURLToPath(new URL("..", import.meta.url));
  const files = listVueFiles(root);
  const missing = missingTests(files, (file) => existsSync(join(root, file)));
  const read = (file) => readFileSync(join(root, file), "utf8");
  const timestamps = timestampInTemplate(files, read);
  const handlers = handlersInTests(files.map(testFileFor).filter((file) => !missing.includes(file.replace(/\.test\.ts$/, ".vue"))), read);
  if (missing.length > 0) {
    console.error("Component test missing for:");
    for (const file of missing) console.error(`  ${file}  (expected ${testFileFor(file)})`);
  }
  if (timestamps.length > 0) {
    console.error("formatTimestamp( in a template, use <RelTime :iso=\"...\" /> instead:");
    for (const file of timestamps) console.error(`  ${file}`);
  }
  if (handlers.length > 0) {
    console.error("fake.handlers in a component test, use fakeSocket.push(event, data) instead:");
    for (const file of handlers) console.error(`  ${file}`);
  }
  return missing.length + timestamps.length + handlers.length === 0 ? 0 : 1;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) process.exitCode = main();
