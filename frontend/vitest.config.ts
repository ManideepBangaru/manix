import { defineConfig } from "vitest/config";
import path from "node:path";

/**
 * First vitest config in the project.
 *
 * Until now vitest ran on pure defaults, and the single existing test passed
 * only because it used a relative import — vitest does not read `tsconfig`
 * paths without a plugin, so the `@/` alias would have failed. Both are fixed
 * here so tests can import the way the app does.
 *
 * `environment: "jsdom"` is set per-file rather than globally: the pure-logic
 * suites (message projection, the activity reducer) are the bulk of the tests
 * and are faster without a DOM. Component tests opt in with
 * `// @vitest-environment jsdom` at the top of the file.
 */
export default defineConfig({
  // The app relies on Next's automatic JSX runtime; vitest's esbuild defaults
  // to the classic one, which needs React in scope in every .tsx test file.
  esbuild: { jsx: "automatic" },
  test: {
    environment: "node",
    globals: false,
    include: ["**/__tests__/**/*.test.{ts,tsx}"],
    exclude: ["node_modules/**", ".next/**"],
  },
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "."),
    },
  },
});
