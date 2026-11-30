// ESLint flat config: JavaScript and TypeScript recommended rules plus the React hooks rules, for the app's sources.
// Run with `npm run lint` (scripts/check.sh frontend runs it before the tests); warnings fail it too.
import js from "@eslint/js";
import reactHooks from "eslint-plugin-react-hooks";
import globals from "globals";
import tseslint from "typescript-eslint";

export default tseslint.config(
  { ignores: ["dist/", "node_modules/", "src/api/schema.d.ts", "playwright-report/", "test-results/"] },
  {
    files: ["src/**/*.{ts,tsx}", "e2e/**/*.ts", "*.config.ts"],
    extends: [js.configs.recommended, ...tseslint.configs.recommended],
    languageOptions: { globals: globals.browser },
    // The two classic hooks rules. The plugin's v7 preset also adds the React Compiler rules, which this app,
    // built without the compiler, does not follow.
    plugins: { "react-hooks": reactHooks },
    rules: {
      "react-hooks/rules-of-hooks": "error",
      "react-hooks/exhaustive-deps": "warn",
    },
  },
  // The Playwright tests and the tool configs run in Node.
  { files: ["e2e/**/*.ts", "*.config.ts"], languageOptions: { globals: globals.node } },
);
