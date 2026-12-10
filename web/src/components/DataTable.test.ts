import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
import { defineComponent, h, ref, type Component, type PropType } from "vue";
import { renderComponent } from "../../tests/render";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import { tableRowFaketory, type TableRow } from "../../tests/faketories";
import type { Column } from "./dataTable";
import DataTable from "./DataTable.vue";

const COLUMNS: Column<TableRow>[] = [
  { key: "name", header: "Name", sortable: true, cell: (r) => r.name },
  { key: "size", header: "Size", sortable: true, cell: (r) => String(r.size), sortValue: (r) => r.size },
  { key: "note", header: "Note", cell: () => "plain" },
];

// A small host, so the slots (filters, bulk bar, a cell) and the events can be driven from outside.
const Host = defineComponent({
  props: {
    rows: { type: Array as PropType<TableRow[]>, default: () => [] },
    selectable: Boolean,
    loading: Boolean,
    error: { type: String, default: "" },
    retryable: Boolean,
    pageSizes: { type: Array as PropType<number[]>, default: undefined },
    resetOn: { type: String, default: "" },
    lockedIds: { type: Array as PropType<string[]>, default: () => [] },
    bulkReplacesFilters: Boolean,
    openable: Boolean,
    // Bravo is in the last group and dimmed.
    demoteBravo: Boolean,
    emptySlot: Boolean,
  },
  setup(props) {
    const retried = ref(0);
    const done = ref("");
    const opened = ref("");
    return () =>
      h("div", [
        h(
          // The table is generic over its row; the host does not need the type to be inferred.
          DataTable as unknown as Component,
          {
            columns: COLUMNS,
            rows: props.rows,
            rowKey: (r: TableRow) => r.id,
            caption: "Things",
            rowLabel: (r: TableRow) => `Select ${r.name}`,
            selectable: props.selectable,
            loading: props.loading,
            error: props.error,
            retryable: props.retryable,
            emptyMessage: "No things",
            pageSizes: props.pageSizes,
            resetOn: props.resetOn,
            bulkReplacesFilters: props.bulkReplacesFilters,
            rowLockedReason: (r: TableRow) => (props.lockedIds.includes(r.id) ? `${r.name} is locked` : null),
            openable: props.openable,
            rowGroup: props.demoteBravo ? (r: TableRow) => (r.name === "Bravo" ? 1 : 0) : undefined,
            rowDimmed: props.demoteBravo ? (r: TableRow) => r.name === "Bravo" : undefined,
            onOpen: (r: TableRow) => (opened.value = `opened ${r.name}`),
            onRetry: () => (retried.value += 1),
          },
          {
            ...(props.emptySlot ? { empty: () => h("button", { type: "button" }, "Fix it") } : {}),
            filters: () => h("span", "Filter area"),
            bulk: ({ count, keys, clear }: { count: number; keys: string[]; clear: (keys?: string[]) => void }) => [
              h(
                "button",
                {
                  type: "button",
                  onClick: () => {
                    done.value = `did ${count}`;
                    clear();
                  },
                },
                "Do it",
              ),
              h("button", { type: "button", onClick: () => clear(keys.slice(0, 1)) }, "Finish first"),
            ],
            "cell-note": ({ row }: { row: TableRow }) => [
              h("i", `note of ${row.name}`),
              h("time", { tabindex: 0 }, `time of ${row.name}`),
            ],
          },
        ),
        h("p", `retried ${retried.value}`),
        h("p", done.value),
        h("p", opened.value),
      ]);
  },
});

type HostProps = Partial<InstanceType<typeof Host>["$props"]>;

const render = (props: HostProps) => renderComponent(Host, { props: props as Record<string, unknown> });
// The first cell of each body row, in the order the table shows them.
const order = (pattern: RegExp) => page.getByRole("cell", { name: pattern }).elements().map((cell) => cell.textContent?.trim());
const NAMES = /^(Alpha|Bravo|Charlie)$/;
const header = (name: string) => page.getByRole("columnheader", { name });

describe("DataTable", () => {
  it("is a real table with a caption, scoped column headers and the rows' cells", async () => {
    await render({ rows: [tableRowFaketory.build({ name: "Alpha", size: 7 })] });

    await expect.element(page.getByRole("table", { name: "Things" })).toBeInTheDocument();
    await expect.element(header("Name")).toHaveAttribute("scope", "col");
    await expect.element(page.getByRole("cell", { name: "Alpha" })).toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: "7" })).toBeInTheDocument();
  });

  it("renders a cell slot in place of the cell text, and the filter slot above the table", async () => {
    await render({ rows: [tableRowFaketory.build({ name: "Alpha" })] });

    await expect.element(page.getByText("note of Alpha")).toBeInTheDocument();
    await expect.element(page.getByText("Filter area")).toBeInTheDocument();
  });

  it("shows cell text as plain text, never as HTML", async () => {
    await render({ rows: [tableRowFaketory.build({ name: "<b>bold</b>" })] });

    await expect.element(page.getByRole("cell", { name: "<b>bold</b>" })).toBeInTheDocument();
  });

  it("sorts by a column ascending, then descending, then back to the given order, with aria-sort", async () => {
    await render({
      rows: [
        tableRowFaketory.build({ id: "r1", name: "Bravo", size: 2 }),
        tableRowFaketory.build({ id: "r2", name: "Alpha", size: 3 }),
        tableRowFaketory.build({ id: "r3", name: "Charlie", size: 1 }),
      ],
    });
    await userEvent.click(page.getByRole("button", { name: "Name" }));
    await expect.element(header("Name")).toHaveAttribute("aria-sort", "ascending");
    expect(order(NAMES)).toEqual(["Alpha", "Bravo", "Charlie"]);

    await userEvent.click(page.getByRole("button", { name: "Name" }));
    await expect.element(header("Name")).toHaveAttribute("aria-sort", "descending");
    expect(order(NAMES)).toEqual(["Charlie", "Bravo", "Alpha"]);

    await userEvent.click(page.getByRole("button", { name: "Name" }));
    await expect.element(header("Name")).toHaveAttribute("aria-sort", "none");
    expect(order(NAMES)).toEqual(["Bravo", "Alpha", "Charlie"]);
  });

  it("keeps a row group below the lower ones whatever the sort, and dims the rows asked to", async () => {
    await render({
      demoteBravo: true,
      rows: [
        tableRowFaketory.build({ id: "r1", name: "Bravo", size: 2 }),
        tableRowFaketory.build({ id: "r2", name: "Alpha", size: 3 }),
        tableRowFaketory.build({ id: "r3", name: "Charlie", size: 1 }),
      ],
    });
    expect(order(NAMES)).toEqual(["Alpha", "Charlie", "Bravo"]);
    expect(page.getByRole("row", { name: /Bravo/ }).element().classList.contains("dimmed")).toBe(true);
    expect(page.getByRole("row", { name: /Alpha/ }).element().classList.contains("dimmed")).toBe(false);

    await userEvent.click(page.getByRole("button", { name: "Size" }));
    expect(order(NAMES)).toEqual(["Charlie", "Alpha", "Bravo"]);
    await userEvent.click(page.getByRole("button", { name: "Size" }));
    expect(order(NAMES)).toEqual(["Alpha", "Charlie", "Bravo"]);
  });

  it("sorts numbers by value, not as text", async () => {
    await render({
      rows: [
        tableRowFaketory.build({ id: "r1", name: "Ten", size: 10 }),
        tableRowFaketory.build({ id: "r2", name: "Nine", size: 9 }),
      ],
    });

    await userEvent.click(page.getByRole("button", { name: "Size" }));

    expect(order(/^(Ten|Nine)$/)).toEqual(["Nine", "Ten"]);
  });

  it("has no sort button on a column that is not sortable", async () => {
    await render({ rows: [tableRowFaketory.build()] });

    await expect.element(page.getByRole("button", { name: "Note" })).not.toBeInTheDocument();
  });

  it("selects one row with its checkbox and shows the bulk bar with the count", async () => {
    await render({ rows: tableRowFaketory.many(3), selectable: true });

    await userEvent.click(page.getByRole("checkbox", { name: "Select Row 2" }));

    await expect.element(page.getByRole("status").getByText("1 selected")).toBeInTheDocument();
    await expect.element(page.getByRole("button", { name: "Do it" })).toBeInTheDocument();
  });

  it("shows no bulk bar while nothing is selected", async () => {
    await render({ rows: tableRowFaketory.many(3), selectable: true });

    await expect.element(page.getByRole("region", { name: "Bulk actions" })).not.toBeInTheDocument();
  });

  it("selects every visible row with the header checkbox, and clears them with a second click", async () => {
    await render({ rows: tableRowFaketory.many(3), selectable: true });
    const all = page.getByRole("checkbox", { name: "Select all rows on this page" });

    await userEvent.click(all);
    await expect.element(page.getByText("3 selected")).toBeInTheDocument();
    await userEvent.click(all);

    await expect.element(page.getByRole("region", { name: "Bulk actions" })).not.toBeInTheDocument();
  });

  it("selects only the rows of the current page with the header checkbox", async () => {
    await render({ rows: tableRowFaketory.many(5), selectable: true, pageSizes: [2, 5] });

    await userEvent.click(page.getByRole("checkbox", { name: "Select all rows on this page" }));

    await expect.element(page.getByText("2 selected")).toBeInTheDocument();
  });

  it("clears the selection from the bulk bar after the action ran", async () => {
    await render({ rows: tableRowFaketory.many(2), selectable: true });
    await userEvent.click(page.getByRole("checkbox", { name: "Select all rows on this page" }));

    await userEvent.click(page.getByRole("button", { name: "Do it" }));

    await expect.element(page.getByText("did 2")).toBeInTheDocument();
    await expect.element(page.getByRole("region", { name: "Bulk actions" })).not.toBeInTheDocument();
  });

  it("drops a selected row from the selection when it leaves the table", async () => {
    const rows = tableRowFaketory.many(2);
    const view = await render({ rows, selectable: true });
    await userEvent.click(page.getByRole("checkbox", { name: "Select Row 1" }));

    await view.rerender({ rows: rows.slice(1), selectable: true });

    await expect.element(page.getByRole("region", { name: "Bulk actions" })).not.toBeInTheDocument();
  });

  it("locks the checkbox of a locked row, names the reason and ignores a click", async () => {
    await render({ rows: tableRowFaketory.many(2), selectable: true, lockedIds: ["row-1"] });

    const box = page.getByRole("checkbox", { name: "Select Row 1" });
    await expect.element(box).toHaveAttribute("aria-disabled", "true");
    await expect.element(box).toHaveAccessibleDescription("Row 1 is locked");
    await userEvent.click(box, { force: true });
    await expect.element(box).not.toBeChecked();
    await expect.element(page.getByRole("region", { name: "Bulk actions" })).not.toBeInTheDocument();
  });

  it("shows the reason of a locked row in a tooltip when its checkbox takes the keyboard focus", async () => {
    await render({ rows: tableRowFaketory.many(2), selectable: true, lockedIds: ["row-1"] });

    const box = page.getByRole("checkbox", { name: "Select Row 1" });
    // Not natively disabled, so it stays in the tab order and can take the focus.
    expect(box.element().tabIndex).toBe(0);
    box.element().focus();

    await expect.element(box).toHaveFocus();
    await expect.element(page.getByRole("tooltip")).toHaveTextContent("Row 1 is locked");
  });

  it("keeps the filters beside the bulk bar by default", async () => {
    await render({ rows: tableRowFaketory.many(2), selectable: true });

    await userEvent.click(page.getByRole("checkbox", { name: "Select Row 1" }));

    await expect.element(page.getByText("Filter area")).toBeInTheDocument();
    await expect.element(page.getByRole("region", { name: "Bulk actions" })).toBeInTheDocument();
  });

  it("replaces the filter row with the bulk bar while rows are selected when asked to", async () => {
    await render({ rows: tableRowFaketory.many(2), selectable: true, bulkReplacesFilters: true });
    await expect.element(page.getByText("Filter area")).toBeInTheDocument();

    await userEvent.click(page.getByRole("checkbox", { name: "Select Row 1" }));

    await expect.element(page.getByText("Filter area")).not.toBeInTheDocument();
    await userEvent.click(page.getByRole("button", { name: "Clear selection" }));
    await expect.element(page.getByText("Filter area")).toBeInTheDocument();
  });

  it("disables the header checkbox and names the reason when no row on the page can be selected", async () => {
    await render({ rows: tableRowFaketory.many(2), selectable: true, lockedIds: ["row-1", "row-2"] });

    const box = page.getByRole("checkbox", { name: "Select all rows on this page" });
    await expect.element(box).toBeDisabled();
    await expect.element(box).toHaveAccessibleDescription("No row on this page can be selected");
  });

  it("leaves a locked row out of the selection made with the header checkbox", async () => {
    await render({ rows: tableRowFaketory.many(3), selectable: true, lockedIds: ["row-1"] });

    await userEvent.click(page.getByRole("checkbox", { name: "Select all rows on this page" }));

    await expect.element(page.getByText("2 selected")).toBeInTheDocument();
    await expect.element(page.getByRole("checkbox", { name: "Select Row 1" })).not.toBeChecked();
  });

  it("drops a selected row from the selection when it becomes locked", async () => {
    const rows = tableRowFaketory.many(2);
    const view = await render({ rows, selectable: true });
    await userEvent.click(page.getByRole("checkbox", { name: "Select Row 1" }));

    await view.rerender({ rows, selectable: true, lockedIds: ["row-1"] });

    await expect.element(page.getByRole("region", { name: "Bulk actions" })).not.toBeInTheDocument();
  });

  it("shows no checkboxes when the table is not selectable", async () => {
    await render({ rows: tableRowFaketory.many(2) });

    await expect.element(page.getByRole("checkbox").first()).not.toBeInTheDocument();
  });

  it("pages over the loaded rows with Previous and Next", async () => {
    await render({ rows: tableRowFaketory.many(5), pageSizes: [2, 5] });
    await expect.element(page.getByText("1–2 of 5", { exact: true })).toBeInTheDocument();
    await expect.element(page.getByRole("button", { name: "Previous" })).toBeDisabled();

    await userEvent.click(page.getByRole("button", { name: "Next" }));

    await expect.element(page.getByText("3–4 of 5", { exact: true })).toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: "Row 3" })).toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: "Row 1" })).not.toBeInTheDocument();
  });

  it("disables Next on the last page", async () => {
    await render({ rows: tableRowFaketory.many(3), pageSizes: [2, 5] });

    await userEvent.click(page.getByRole("button", { name: "Next" }));

    await expect.element(page.getByRole("button", { name: "Next" })).toBeDisabled();
  });

  it("changes the page size and goes back to the first page", async () => {
    await render({ rows: tableRowFaketory.many(5), pageSizes: [2, 5] });
    await userEvent.click(page.getByRole("button", { name: "Next" }));

    await userEvent.selectOptions(page.getByLabelText("Rows per page"), "5");

    await expect.element(page.getByText("1–5 of 5", { exact: true })).toBeInTheDocument();
  });

  it("says so when there are no rows", async () => {
    await render({ rows: [] });

    await expect.element(page.getByText("No things")).toBeInTheDocument();
    await expect.element(page.getByRole("table")).not.toBeInTheDocument();
  });

  it("shows the error and a Retry button that asks the page to try again", async () => {
    await render({ rows: [], error: "Could not load things", retryable: true });
    await expect.element(page.getByRole("alert")).toMatchTextContent("Could not load things");

    await userEvent.click(page.getByRole("button", { name: "Retry" }));

    await expect.element(page.getByText("retried 1")).toBeInTheDocument();
  });

  it("offers no Retry unless the page asks for it", async () => {
    await render({ rows: [], error: "Could not load things" });

    await expect.element(page.getByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });

  it("shows a loading message instead of the table while loading", async () => {
    await render({ rows: tableRowFaketory.many(2), loading: true });

    await expect.element(page.getByText("Loading…")).toBeInTheDocument();
    await expect.element(page.getByRole("table")).not.toBeInTheDocument();
  });

  it("sorts from the keyboard and shows a focus ring on the header button", async () => {
    await render({ rows: tableRowFaketory.many(2) });
    const button = page.getByRole("button", { name: "Name" });
    button.element().focus();

    await userEvent.keyboard("{Enter}");

    await expect.element(header("Name")).toHaveAttribute("aria-sort", "ascending");
    expect(getComputedStyle(button.element()).outlineStyle).not.toBe("none");
  });

  it("deselects only the given rows when the host finishes some of them, keeping the rest selected", async () => {
    await render({ rows: tableRowFaketory.many(3), selectable: true });
    await userEvent.click(page.getByRole("checkbox", { name: "Select all rows on this page" }));

    await userEvent.click(page.getByRole("button", { name: "Finish first" }));

    await expect.element(page.getByText("2 selected")).toBeInTheDocument();
  });

  it("drops the selection when the page changes, so the count is rows on screen", async () => {
    await render({ rows: tableRowFaketory.many(5), selectable: true, pageSizes: [2, 5] });
    await userEvent.click(page.getByRole("checkbox", { name: "Select all rows on this page" }));

    await userEvent.click(page.getByRole("button", { name: "Next" }));

    await expect.element(page.getByRole("region", { name: "Bulk actions" })).not.toBeInTheDocument();
  });

  it("drops the selection when the page size changes", async () => {
    await render({ rows: tableRowFaketory.many(5), selectable: true, pageSizes: [2, 5] });
    await userEvent.click(page.getByRole("checkbox", { name: "Select Row 2" }));

    await userEvent.selectOptions(page.getByLabelText("Rows per page"), "5");

    await expect.element(page.getByRole("region", { name: "Bulk actions" })).not.toBeInTheDocument();
  });

  it("goes back to the first page when the page says its filter or search changed", async () => {
    const rows = tableRowFaketory.many(5);
    const view = await render({ rows, pageSizes: [2, 5], resetOn: "a" });
    await userEvent.click(page.getByRole("button", { name: "Next" }));
    await expect.element(page.getByText("3–4 of 5", { exact: true })).toBeInTheDocument();

    await view.rerender({ rows: rows.slice(0, 4), pageSizes: [2, 5], resetOn: "b" });

    await expect.element(page.getByText("1–2 of 4", { exact: true })).toBeInTheDocument();
  });

  it("keeps the page when a row only arrives or leaves", async () => {
    const rows = tableRowFaketory.many(5);
    const view = await render({ rows, pageSizes: [2, 5], resetOn: "a" });
    await userEvent.click(page.getByRole("button", { name: "Next" }));

    await view.rerender({ rows: rows.slice(0, 4), pageSizes: [2, 5], resetOn: "a" });

    await expect.element(page.getByText("3–4 of 4", { exact: true })).toBeInTheDocument();
  });

  it("announces the shown range in a polite live region", async () => {
    await render({ rows: tableRowFaketory.many(5), pageSizes: [2, 5] });

    await expect.element(page.getByRole("status").getByText("Showing 1–2 of 5")).toBeInTheDocument();
    await expect.element(page.getByRole("status").getByText("Showing 1–2 of 5")).toHaveAttribute("aria-live", "polite");
  });

  it("does not mark rows with aria-selected, the row's checkbox carries the state", async () => {
    await render({ rows: tableRowFaketory.many(2), selectable: true });
    await userEvent.click(page.getByRole("checkbox", { name: "Select Row 1" }));

    await expect.element(page.getByRole("row", { name: /Row 1/ })).not.toHaveAttribute("aria-selected");
  });

  it("hides the pager when everything fits on one page", async () => {
    await render({ rows: tableRowFaketory.many(3), pageSizes: [5, 10] });

    await expect.element(page.getByText("Row 1")).toBeInTheDocument();
    await expect.element(page.getByRole("button", { name: "Next" })).not.toBeInTheDocument();
    await expect.element(page.getByLabelText("Rows per page")).not.toBeInTheDocument();
    // The count is still announced to a screen reader.
    await expect.element(page.getByRole("status").getByText("Showing 1–3 of 3")).toBeInTheDocument();
  });

  it("opens a row with a click when the table is openable", async () => {
    await render({ rows: [tableRowFaketory.build({ name: "Alpha" })], openable: true });

    await userEvent.click(page.getByRole("cell", { name: "Alpha" }));

    await expect.element(page.getByText("opened Alpha")).toBeInTheDocument();
  });

  it("puts the row in the tab order and opens it with Enter", async () => {
    await render({ rows: [tableRowFaketory.build({ name: "Alpha" })], openable: true });

    await userEvent.tab();
    await userEvent.tab();
    await userEvent.tab(); // the two sort buttons come first, then the row

    await expect.element(page.getByRole("row", { name: /Alpha/ })).toHaveFocus();
    await userEvent.keyboard("{Enter}");
    await expect.element(page.getByText("opened Alpha")).toBeInTheDocument();
  });

  it("does not open the row on Enter pressed on a control inside it", async () => {
    await render({ rows: [tableRowFaketory.build({ name: "Alpha" })], openable: true, selectable: true });
    page.getByRole("checkbox", { name: "Select Alpha" }).element().focus();

    await userEvent.keyboard("{Enter}");

    await expect.element(page.getByText("opened Alpha")).not.toBeInTheDocument();
  });

  it("leaves a click on a control inside an openable row to that control", async () => {
    await render({ rows: [tableRowFaketory.build({ name: "Alpha" })], openable: true, selectable: true });

    await userEvent.click(page.getByRole("checkbox", { name: "Select Alpha" }));

    await expect.element(page.getByRole("checkbox", { name: "Select Alpha" })).toBeChecked();
    await expect.element(page.getByText("opened Alpha")).not.toBeInTheDocument();
  });

  it("leaves a click on a focusable time (its tooltip) to the time, not the row", async () => {
    await render({ rows: [tableRowFaketory.build({ name: "Alpha" })], openable: true });

    await userEvent.click(page.getByText("time of Alpha"));

    await expect.element(page.getByText("opened Alpha")).not.toBeInTheDocument();
  });

  it("describes an openable row for screen readers without changing its name", async () => {
    await render({ rows: [tableRowFaketory.build({ name: "Alpha" })], openable: true });

    const row = page.getByRole("row", { name: /Alpha/ });

    await expect.element(row).toHaveAccessibleDescription("Press Enter to open");
    await expect.element(row).toHaveAccessibleName(expect.not.stringContaining("Press Enter"));
  });

  it("does not make rows focusable or clickable unless asked to", async () => {
    await render({ rows: [tableRowFaketory.build({ name: "Alpha" })] });

    await expect.element(page.getByRole("row", { name: /Alpha/ })).not.toHaveAttribute("tabindex");
    await userEvent.click(page.getByRole("cell", { name: "Alpha" }));
    await expect.element(page.getByText("opened Alpha")).not.toBeInTheDocument();
  });

  it("shows the empty slot in place of the empty message", async () => {
    await render({ rows: [], emptySlot: true });

    await expect.element(page.getByRole("button", { name: "Fix it" })).toBeInTheDocument();
    await expect.element(page.getByText("No things")).not.toBeInTheDocument();
  });

  it.each(THEMES)("has no accessibility violations with openable rows in the %s theme", async (theme) => {
    useTheme(theme);
    await render({ rows: tableRowFaketory.many(2), openable: true });
    await expect.element(page.getByText("Row 1")).toBeInTheDocument();

    expect(await axeViolations()).toEqual([]);
  });
});
