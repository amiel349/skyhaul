import { defineConfigWithVueTs, vueTsConfigs } from "@vue/eslint-config-typescript";
import pluginVue from "eslint-plugin-vue";

export default defineConfigWithVueTs(
  { ignores: ["dist/**", "coverage/**", "tests/public/**"] },
  pluginVue.configs["flat/recommended"],
  vueTsConfigs.recommended,
  // Drone names, alert text and emails are untrusted: never render them as HTML.
  { rules: { "vue/no-v-html": "error" } },
  // Disclosure is the standard name of the pattern (ARIA), as one word.
  { rules: { "vue/multi-word-component-names": ["error", { ignores: ["Disclosure"] }] } },
);
