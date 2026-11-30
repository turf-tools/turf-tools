import type { CustomFieldType } from "@turf-tools/db/schema";

export const FIELD_TYPE_META: Record<CustomFieldType, string> = {
  enum: "Category",
  enum_multi: "Multi Category",
  number: "Number",
  date: "Date",
  text: "Text",
  text_multi: "Code",
};

export const FIELD_TYPE_HELP: Record<CustomFieldType, string> = {
  enum: "Text from a small set of options (up to 100) that can be filtered by picking. Examples: Member; Lapsed; Prospect.",
  enum_multi:
    "Similar to Category but a person can have multiple values, comma-separated. Examples: Housing; Housing, Transit.",
  number: "Continuous-valued numbers that can be filtered by range. Examples: 12; 83; 79.",
  date: "Dates in YYYY-MM-DD format that can be filtered by range. Examples: 2026-03-14; 2026-01-10.",
  text: "Free text that can be filtered by searching for any part of it. Examples: 'Prefers evening visits'; 'Needs recontact'.",
  text_multi:
    "Identifiers that can be filtered by matching to one or more typed values. Examples: 74-013; 12-016.",
};

export const FIELD_TYPE_OPTIONS = (Object.keys(FIELD_TYPE_META) as CustomFieldType[]).map((t) => ({
  value: t,
  label: FIELD_TYPE_META[t],
}));

// One unmatched import column → custom field, as create/update send it.
export type CustomColumnMapping = {
  sourceColumn: string;
  // Original header, for the mapping row's "Source name" chip.
  sourceHeader: string;
  label: string;
  fieldType: CustomFieldType;
};

// Mirror of apps/data `raw_column_name` — headers match Person fields this way.
export function rawColumnName(field: string): string {
  return field
    .trim()
    .replace(/^\ufeff/, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_|_$/g, "");
}

// Pick-time inspection reads only what it must: parquet schemas from the
// footer (client-side), CSVs as a head slice so DuckDB stays the dialect sniffer.
const CSV_INSPECT_BYTES = 64 * 1024;

export async function inspectTabularColumns(orgSlug: string, file: File): Promise<string[]> {
  const magic = await file.slice(0, 4).arrayBuffer();
  if (new TextDecoder().decode(magic) === "PAR1") {
    const { parquetMetadataAsync, parquetSchema } = await import("hyparquet");
    const metadata = await parquetMetadataAsync({
      byteLength: file.size,
      slice: (start: number, end?: number) => file.slice(start, end).arrayBuffer(),
    });
    return parquetSchema(metadata).children.map((c) => c.element.name);
  }
  let body: Blob = file;
  if (file.size > CSV_INSPECT_BYTES) {
    const head = await file.slice(0, CSV_INSPECT_BYTES).text();
    const cut = head.lastIndexOf("\n");
    body = new Blob([cut > 0 ? head.slice(0, cut) : head]);
  }
  const res = await fetch(`/api/web/${orgSlug}/tabular-inspect`, { method: "POST", body });
  if (!res.ok) throw new Error(await res.text());
  const { columns } = (await res.json()) as { columns: string[] };
  return columns;
}

// Headers that aren't Person columns become custom-field mappings. Prior
// label/type choices are kept when the same source column is still present.
export function customColumnsFromHeaders(
  headers: string[],
  personColumns: ReadonlyArray<string>,
  previous: ReadonlyArray<CustomColumnMapping> = [],
): CustomColumnMapping[] {
  const person = new Set(personColumns);
  const prior = new Map(previous.map((m) => [m.sourceColumn, m]));
  const seen = new Set<string>();
  const out: CustomColumnMapping[] = [];
  for (const header of headers) {
    const sourceColumn = rawColumnName(header);
    if (!sourceColumn || person.has(sourceColumn) || seen.has(sourceColumn)) continue;
    seen.add(sourceColumn);
    const prev = prior.get(sourceColumn);
    out.push({
      sourceColumn,
      sourceHeader: header.trim() || sourceColumn,
      label: prev?.label ?? header.trim() ?? sourceColumn,
      fieldType: prev?.fieldType ?? "enum",
    });
  }
  return out;
}

// Payload shape create/update RPCs accept (no display-only sourceHeader).
export function customColumnsPayload(mappings: ReadonlyArray<CustomColumnMapping>) {
  return mappings.map(({ sourceColumn, label, fieldType }) => ({
    sourceColumn,
    label: label.trim() || sourceColumn,
    fieldType,
  }));
}
