/** One column of the DataTable. */
export interface Column<R> {
  /** Stable id of the column: names its cell slot (`cell-<key>`) and its test ids. */
  key: string;
  header: string;
  sortable?: boolean;
  /** The text of the cell. A `cell-<key>` slot replaces it. */
  cell?: (row: R) => string;
  /** What the sort compares (text compares case-insensitively). Defaults to the cell text. */
  sortValue?: (row: R) => string | number;
}
