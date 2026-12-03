import { fileURLToPath } from "node:url";
import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vitest/config";

// The API has no CORS: the dev server proxies /api and /socket.io to it, so the browser
// sees one origin (design note section 8).
const target = process.env.SKYHAUL_API_URL ?? "http://127.0.0.1:8000";

const copilotTarget = process.env.SKYHAUL_COPILOT_URL ?? process.env.SKYHAUL_API_URL ?? "http://127.0.0.1:8001";

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      "@contracts": fileURLToPath(new URL("../contracts/ts", import.meta.url)),
    },
  },
  server: {
    proxy: {
      "/api/v1/copilot/": { target: copilotTarget, changeOrigin: true },
      "/api": { target, changeOrigin: true },
      // No changeOrigin here: the API only accepts a WebSocket whose Origin matches its Host, so
      // the proxy must forward the browser's Host (localhost:5173) together with its Origin.
      "/socket.io": { target, ws: true },
    },
  },
  test: {
    // Unit tests (stores, composables, pure functions, socket, scripts). Component tests run in the
    // browser project (vitest.browser.config.ts) and are excluded here by location.
    environment: "jsdom",
    include: ["src/**/*.test.ts", "scripts/**/*.test.ts"],
    exclude: ["src/{components,views}/[A-Z]*.test.ts", "src/App.test.ts", "node_modules/**"],
    setupFiles: ["./tests/setup-unit.ts"],
    // `pnpm test:coverage`. Logic only: components and views are measured by the browser project
    // (vitest.browser.config.ts). The thresholds sit a little below what is measured; raise them
    // with the coverage, and say why in the PR before lowering one.
    coverage: {
      provider: "v8",
      reporter: ["text-summary", "text"],
      include: ["src/**/*.ts"],
      exclude: ["src/**/*.test.ts", "src/main.ts", "src/env.d.ts", "src/{components,views}/**"],
      thresholds: { statements: 79, branches: 67, functions: 86, lines: 83 },
    },
  },
});
