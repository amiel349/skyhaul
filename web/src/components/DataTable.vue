<script setup lang="ts" generic="Row">
// The shared table of the full pages: client-side sort, row selection with a bulk-action bar, page size
// and Previous/Next over the rows it was given, and loading, empty and error states. It never reads
// the network: the page owns the rows. Cell text is always interpolated, never HTML.
import { computed, ref, useId, watch } from "vue";
import AppButton from "./AppButton.vue";
import AppSelect from "./AppSelect.vue";
import AppTooltip from "./AppTooltip.vue";
import type { Column } from "./dataTable";

const props = withDefaults(
  defineProps<{
    columns: Column<Row>[];
    rows: Row[];
    rowKey: (row: Row) => string;
    /** Names the table for screen readers (a caption that is visible to them only). */
    caption: string;
    selectable?: boolean;
    /** Accessible name of a row's checkbox, for example "Select LOW_BATTERY on d1". */
    rowLabel?: (row: Row) => string;
    /**
     * Why a row cannot be selected, or null when it can. A locked row has a disabled checkbox that names
     * the reason, and is never part of the selection (the header checkbox skips it).
     */
    rowLockedReason?: (row: Row) => string | null;
    loading?: boolean;
    /** Set when the rows could not be loaded. The rows we do have stay visible. */
    error?: string;
    /** Show a Retry button with the error. */
    retryable?: boolean;
    emptyMessage?: string;
    pageSizes?: number[];
    /** While rows are selected the bulk bar takes the place of the filter row (the filters come back when none is). */
    bulkReplacesFilters?: boolean;
    /**
     * Changes when the page filters or searches the rows (any string that names that state). The table
     * then goes back to the first page. A row that only arrives or leaves does not.
     */
    resetOn?: string;
    /**
     * A click on a row, or Enter on the focused row, emits `open` with it. The row is in the tab order.
     * A click on a control inside the row (a link, a button, a checkbox) is that control's own and does not open it.
     */
    openable?: boolean;
    /** Read after the row by screen readers (aria-describedby), so a focused openable row says what Enter does. */
    openHint?: string;
    /**
     * A row's group, lower first. Rows keep the page's order or the chosen sort within a group, but
     * a higher group never comes before a lower one (acknowledged alerts sit below the open ones, whatever the sort).
     */
    rowGroup?: (row: Row) => number;
    /** Draws the row dimmed (the row stays fully usable). */
    rowDimmed?: (row: Row) => boolean;
  }>(),
  {
    selectable: false,
    rowLabel: () => "Select row",
    rowLockedReason: () => null,
    loading: false,
    error: "",
    retryable: false,
    emptyMessage: "Nothing to show",
    pageSizes: () => [10, 25, 50],
    resetOn: "",
    bulkReplacesFilters: false,
    openable: false,
    openHint: "Press Enter to open",
    rowGroup: undefined,
    rowDimmed: undefined,
  },
);
const emit = defineEmits<{ retry: []; "update:selected": [keys: string[]]; open: [row: Row] }>();
defineSlots<{
  /** Controls above the table. */
  filters?(): unknown;
  /** Replaces the empty message (an icon and an action, for instance). */
  empty?(): unknown;
  /** The bar that appears while rows are selected. */
  bulk?(props: { count: number; keys: string[]; clear: (keys?: string[]) => void }): unknown;
  [slot: `cell-${string}`]: ((props: { row: Row }) => unknown) | undefined;
}>();

const id = useId();
const sort = ref<{ key: string; direction: "ascending" | "descending" } | null>(null);
const pageSize = ref(props.pageSizes.includes(25) ? 25 : (props.pageSizes[0] ?? 25));
const pageIndex = ref(0);
const selected = ref(new Set<string>());

const textOf = (row: Row, column: Column<Row>): string =>
  column.cell ? column.cell(row) : String((row as Record<string, unknown>)[column.key] ?? "");

function compare(a: string | number, b: string | number): number {
  if (typeof a === "number" && typeof b === "number") return a - b;
  return String(a).localeCompare(String(b), undefined, { sensitivity: "base", numeric: true });
}

/** A stable split by group: the order inside a group is untouched. */
const grouped = (rows: Row[]): Row[] => {
  const group = props.rowGroup;
  if (!group) return rows;
  return rows.map((row, index) => ({ row, index, g: group(row) })).sort((a, b) => a.g - b.g || a.index - b.index).map((x) => x.row);
};

const sorted = computed(() => {
  const active = sort.value;
  const column = active ? props.columns.find((c) => c.key === active.key) : undefined;
  if (!active || !column) return grouped(props.rows);
  const value = (row: Row): string | number => (column.sortValue ? column.sortValue(row) : textOf(row, column));
  const sign = active.direction === "ascending" ? 1 : -1;
  // Array.prototype.sort is stable: equal rows keep the order the page gave them.
  return grouped([...props.rows].sort((a, b) => sign * compare(value(a), value(b))));
});

const pageCount = computed(() => Math.max(1, Math.ceil(sorted.value.length / pageSize.value)));
/** Rows that fit the smallest page size are one page whatever size is chosen: no pager (it would only hide itself when a big size is picked). */
const showPager = computed(() => sorted.value.length > Math.min(...props.pageSizes));
// Rows can shrink under us (a removal, a filter): stay on a page that exists.
const page = computed(() => Math.min(pageIndex.value, pageCount.value - 1));
const visible = computed(() => sorted.value.slice(page.value * pageSize.value, (page.value + 1) * pageSize.value));
const from = computed(() => (sorted.value.length === 0 ? 0 : page.value * pageSize.value + 1));
const to = computed(() => page.value * pageSize.value + visible.value.length);

function setSelected(next: string[]): void {
  selected.value = new Set(next);
  emit("update:selected", next);
}

const visibleKeys = computed(() => visible.value.map(props.rowKey));
const selectableKeys = computed(() => visible.value.filter((row) => !props.rowLockedReason(row)).map(props.rowKey));
// The selection is what is on screen: a row that left the table or the page (removed, filtered, another
// page, another sort or page size) is no longer selected, so a bulk action never reaches a row the user cannot see.
watch([visibleKeys, selectableKeys], ([now]) => {
  // A row that became locked while selected (a mission that went live) leaves the selection too.
  const shown = new Set(selectableKeys.value.filter((key) => now.includes(key)));
  const kept = [...selected.value].filter((key) => shown.has(key));
  if (kept.length !== selected.value.size) setSelected(kept);
});
// A new filter or search starts at the top.
watch(
  () => props.resetOn,
  () => (pageIndex.value = 0),
);
const selectedVisible = computed(() => selectableKeys.value.filter((key) => selected.value.has(key)).length);
const allVisible = computed(() => selectableKeys.value.length > 0 && selectedVisible.value === selectableKeys.value.length);
const someVisible = computed(() => selectedVisible.value > 0 && !allVisible.value);

function toggleVisible(checked: boolean): void {
  const next = new Set(selected.value);
  for (const key of selectableKeys.value) {
    if (checked) next.add(key);
    else next.delete(key);
  }
  setSelected([...next]);
}

function toggleRow(key: string, checked: boolean): void {
  const next = new Set(selected.value);
  if (checked) next.add(key);
  else next.delete(key);
  setSelected([...next]);
}

const selectedKeys = computed(() => [...selected.value]);
/** Deselect the given rows, or every row. A page keeps the rows an action did not finish selected. */
const clear = (these?: string[]): void => {
  const drop = new Set(these ?? selectedKeys.value);
  setSelected(selectedKeys.value.filter((key) => !drop.has(key)));
};

function ariaSort(column: Column<Row>): "ascending" | "descending" | "none" | undefined {
  if (!column.sortable) return undefined;
  return sort.value?.key === column.key ? sort.value.direction : "none";
}

/** Ascending, then descending, then back to the order the page gave. */
function toggleSort(column: Column<Row>): void {
  const active = sort.value;
  if (active?.key !== column.key) sort.value = { key: column.key, direction: "ascending" };
  else if (active.direction === "ascending") sort.value = { key: column.key, direction: "descending" };
  else sort.value = null;
  pageIndex.value = 0;
}

const sizeOptions = computed(() => props.pageSizes.map((size) => ({ value: String(size), label: String(size) })));
function setPageSize(value: string): void {
  pageSize.value = Number(value);
  pageIndex.value = 0;
  setSelected([]);
}

// `time[tabindex]` is RelTime: a tap on it opens its tooltip (the only way to read the exact time on touch), not the row.
const INNER_CONTROL = "a, button, input, select, textarea, label, summary, time[tabindex], [role='button'], [role='menuitem']";
function openFromClick(event: MouseEvent, row: Row): void {
  if (!props.openable) return;
  const target = event.target as Element | null;
  // A control inside the row keeps its own click; so does a text selection the user is making.
  if (target?.closest(INNER_CONTROL) || window.getSelection()?.toString()) return;
  emit("open", row);
}
function openFromKey(event: KeyboardEvent, row: Row): void {
  // Only the row itself: Enter on a control inside it is that control's.
  if (props.openable && event.target === event.currentTarget) emit("open", row);
}

const showTable = computed(() => !props.loading && props.rows.length > 0);
</script>

<template>
  <section
    class="table-wrap"
    data-testid="data-table"
  >
    <div
      v-if="$slots.filters && !(bulkReplacesFilters && selectable && selected.size > 0)"
      class="filters"
      data-testid="data-table-filters"
    >
      <slot name="filters" />
    </div>
    <div
      v-if="selectable && selected.size > 0"
      class="bulk"
      role="region"
      aria-label="Bulk actions"
      data-testid="data-table-bulk"
    >
      <span
        class="count"
        role="status"
        data-testid="data-table-selected-count"
      >{{ selected.size }} selected</span>
      <slot
        name="bulk"
        :count="selected.size"
        :keys="selectedKeys"
        :clear="clear"
      />
      <AppButton
        variant="ghost"
        size="sm"
        data-testid="data-table-clear"
        @click="clear()"
      >
        Clear selection
      </AppButton>
    </div>
    <div
      v-if="error"
      class="state err"
      role="alert"
      data-testid="data-table-error"
    >
      <span>{{ error }}</span>
      <AppButton
        v-if="retryable"
        size="sm"
        data-testid="data-table-retry"
        @click="emit('retry')"
      >
        Retry
      </AppButton>
    </div>
    <p
      v-if="loading"
      class="state"
      role="status"
      data-testid="data-table-loading"
    >
      Loading…
    </p>
    <div
      v-else-if="rows.length === 0 && !error && $slots.empty"
      role="status"
      data-testid="data-table-empty"
    >
      <slot name="empty" />
    </div>
    <p
      v-else-if="rows.length === 0 && !error"
      class="state"
      role="status"
      data-testid="data-table-empty"
    >
      {{ emptyMessage }}
    </p>
    <!-- Always present, so a change of the count is announced after a search, filter or sort. -->
    <p
      class="sr"
      role="status"
      aria-live="polite"
      data-testid="data-table-live"
    >
      {{ showTable ? `Showing ${from}–${to} of ${sorted.length}` : "" }}
    </p>
    <span
      v-if="openable"
      :id="`${id}-open-hint`"
      class="sr"
    >{{ openHint }}</span>
    <div
      v-if="showTable"
      class="scroll"
    >
      <table :aria-describedby="showPager ? `${id}-range` : undefined">
        <caption class="sr">
          {{ caption }}
        </caption>
        <thead>
          <tr>
            <th
              v-if="selectable"
              scope="col"
              class="check"
            >
              <input
                type="checkbox"
                aria-label="Select all rows on this page"
                :checked="allVisible"
                :indeterminate="someVisible"
                :disabled="selectableKeys.length === 0"
                :aria-describedby="selectableKeys.length === 0 ? `${id}-select-all-reason` : undefined"
                data-testid="data-table-select-all"
                @change="toggleVisible(($event.target as HTMLInputElement).checked)"
              >
              <span
                v-if="selectableKeys.length === 0"
                :id="`${id}-select-all-reason`"
                class="sr"
              >No row on this page can be selected</span>
            </th>
            <th
              v-for="column in columns"
              :key="column.key"
              scope="col"
              :aria-sort="ariaSort(column)"
              :data-testid="`data-table-header-${column.key}`"
            >
              <button
                v-if="column.sortable"
                type="button"
                class="sort"
                :data-testid="`data-table-sort-${column.key}`"
                @click="toggleSort(column)"
              >
                {{ column.header }}
                <span
                  class="arrow"
                  aria-hidden="true"
                >{{ sort?.key === column.key ? (sort.direction === "ascending" ? "▲" : "▼") : "" }}</span>
              </button>
              <template v-else>
                {{ column.header }}
              </template>
            </th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="row in visible"
            :key="rowKey(row)"
            :class="{ openable, dimmed: rowDimmed?.(row) }"
            :tabindex="openable ? 0 : undefined"
            :aria-describedby="openable ? `${id}-open-hint` : undefined"
            :data-testid="`data-table-row-${rowKey(row)}`"
            @click="openFromClick($event, row)"
            @keydown.enter="openFromKey($event, row)"
          >
            <td
              v-if="selectable"
              class="check"
            >
              <!-- A locked row keeps the keyboard focus (aria-disabled, no native disabled): its reason is a tooltip on focus too. -->
              <AppTooltip :text="rowLockedReason(row) ?? ''">
                <template #default="{ id: reasonId }">
                  <input
                    type="checkbox"
                    :aria-label="rowLabel(row)"
                    :aria-describedby="reasonId"
                    :aria-disabled="rowLockedReason(row) !== null ? 'true' : undefined"
                    :checked="selected.has(rowKey(row))"
                    :data-testid="`data-table-select-${rowKey(row)}`"
                    @click="rowLockedReason(row) !== null && $event.preventDefault()"
                    @change="toggleRow(rowKey(row), ($event.target as HTMLInputElement).checked)"
                  >
                </template>
              </AppTooltip>
            </td>
            <td
              v-for="column in columns"
              :key="column.key"
              :data-testid="`data-table-cell-${column.key}-${rowKey(row)}`"
            >
              <slot
                :name="`cell-${column.key}`"
                :row="row"
              >
                {{ textOf(row, column) }}
              </slot>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div
      v-if="showTable && showPager"
      class="pager"
    >
      <AppSelect
        :id="`${id}-size`"
        label="Rows per page"
        :model-value="String(pageSize)"
        :options="sizeOptions"
        data-testid="data-table-page-size"
        @update:model-value="setPageSize"
      />
      <span
        :id="`${id}-range`"
        class="range"
        data-testid="data-table-range"
      >{{ from }}–{{ to }} of {{ sorted.length }}</span>
      <AppButton
        size="sm"
        :disabled="page === 0"
        data-testid="data-table-previous"
        @click="pageIndex = page - 1"
      >
        Previous
      </AppButton>
      <AppButton
        size="sm"
        :disabled="page >= pageCount - 1"
        data-testid="data-table-next"
        @click="pageIndex = page + 1"
      >
        Next
      </AppButton>
    </div>
  </section>
</template>

<style scoped>
.table-wrap {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}
.filters,
.pager,
.bulk {
  display: flex;
  align-items: flex-end;
  flex-wrap: wrap;
  gap: 10px;
}
.bulk {
  align-items: center;
  padding: 8px 12px;
  background: var(--panel-2);
  border: 1px solid var(--accent);
  border-radius: var(--radius-md);
}
.count {
  font-weight: 600;
}
.state {
  margin: 0;
  color: var(--muted);
  display: flex;
  align-items: center;
  gap: 10px;
}
.state.err {
  color: var(--crit);
}
.scroll {
  overflow-x: auto;
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
}
table {
  width: 100%;
  border-collapse: collapse;
  background: var(--panel);
}
th,
td {
  padding: 8px 12px;
  text-align: left;
  vertical-align: top;
  border-bottom: 1px solid var(--line);
  overflow-wrap: anywhere;
}
th {
  font-size: var(--text-xs);
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--muted);
  white-space: nowrap;
}
.check {
  width: 1%;
}
/* The reason of a locked row opens above its box, aligned to the left edge: the table's scroll box would clip it elsewhere. */
.check :deep(.tip) {
  top: auto;
  bottom: calc(100% + var(--space-1));
  left: 0;
  transform: none;
}
tbody tr.dimmed td {
  color: var(--muted);
}
tbody tr.openable {
  cursor: pointer;
}
tbody tr.openable:hover {
  background: var(--hover);
}
tbody tr.openable:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: -2px;
}
tbody tr[aria-selected="true"] {
  background: var(--panel-2);
}
tbody tr:last-child td {
  border-bottom: 0;
}
.sort {
  font: inherit;
  letter-spacing: inherit;
  text-transform: inherit;
  color: inherit;
  background: none;
  border: 0;
  padding: 2px 4px;
  margin: -2px -4px;
  cursor: pointer;
  border-radius: var(--radius-sm);
}
.sort:hover {
  color: var(--ink);
}
.sort:focus-visible,
input[type="checkbox"]:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: 2px;
}
.arrow {
  display: inline-block;
  min-width: 1em;
}
.range {
  color: var(--muted);
  margin-left: auto;
}
.sr {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}
</style>
