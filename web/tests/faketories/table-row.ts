/** A row of the DataTable's own test host: the table is generic, so its tests use a neutral row. */
export interface TableRow {
  id: string;
  name: string;
  size: number;
}

let next = 0;

export const tableRowFaketory = {
  build(over: Partial<TableRow> = {}): TableRow {
    next += 1;
    return { id: `row-${next}`, name: `Row ${next}`, size: next, ...over };
  },
  /** A series of rows named and sized by their position: Row 1 (id row-1) and so on. */
  many(count: number): TableRow[] {
    return Array.from({ length: count }, (_, i) => ({ id: `row-${i + 1}`, name: `Row ${i + 1}`, size: i + 1 }));
  },
};
