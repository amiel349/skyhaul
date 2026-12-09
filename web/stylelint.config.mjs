// The machine half of ADR 0017 and the ui-design skill: colours, radius and font size come from the
// tokens in src/styles/global.css. Everything else in CSS is left to the author and the reviewer.
const RADIUS = ["/^var\\(--radius-(sm|md|lg)\\)$/", "0", "50%", "inherit"];
const FONT_SIZE = ["/^var\\(--text-(xs|sm|md|lg|xl)\\)$/", "inherit"];

export default {
  rules: {
    "color-no-hex": [true, { message: "Use a colour token from global.css (var(--ink), var(--accent), ...), not a hex literal." }],
    "color-named": "never",
    "function-disallowed-list": [
      ["rgb", "rgba", "hsl", "hsla", "hwb", "lab", "lch", "oklab", "oklch"],
      { message: "Use a colour token from global.css. A new colour is a new token with its contrast checked in both themes." },
    ],
    "declaration-property-value-allowed-list": {
      "/^border(-[a-z]+)*-radius$/": RADIUS,
      "font-size": FONT_SIZE,
    },
  },
  overrides: [
    // `<style>` blocks of single-file components.
    { files: ["**/*.vue"], customSyntax: "postcss-html" },
    // The tokens themselves, and the Leaflet parts that live outside Vue's scoped styles.
    { files: ["src/styles/global.css"], rules: { "color-no-hex": null, "function-disallowed-list": null, "declaration-property-value-allowed-list": null } },
  ],
};
