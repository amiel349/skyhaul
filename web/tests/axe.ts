// Accessibility scan for component tests: contrast, accessible names and roles, with axe-core in the real
// browser. `expect(await axeViolations()).toEqual([])` fails with a readable list.
import axe from "axe-core";

/** The rule violations in the rendered page, one line each. */
export async function axeViolations(root: Element = document.body): Promise<string[]> {
  const result = await axe.run(root, {
    // A component alone on a page has no landmarks or page title: those rules are for whole pages.
    rules: { region: { enabled: false } },
    runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "best-practice"] },
  });
  return result.violations.map(
    (violation) => `${violation.id}: ${violation.help} (${violation.nodes.map((node) => node.target.join(" ")).join(", ")})`,
  );
}

/** Both themes, for the contrast rule: the tokens differ between them. */
export const THEMES = ["dark", "light"] as const;

export function useTheme(theme: (typeof THEMES)[number]): void {
  document.documentElement.setAttribute("data-theme", theme);
}
