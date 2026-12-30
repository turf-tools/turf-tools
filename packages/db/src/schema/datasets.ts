import { integer, jsonb, text, timestamp, uniqueIndex, uuid } from "drizzle-orm/pg-core";
import { app } from "./app";
import { users } from "./auth/users";

// A dataset is a deployment-level source of canvassable persons (a state voter
// file, a union roster, …). NOT org-scoped — orgs *reference* it via
// `datasetOrganizations`, so one dataset can be shared across orgs on a
// deployment (upload once, update once → all referencing orgs move together).
// Data lives once per version, each version in its own DuckLake schema
// (`ducklake.<slug>_v<versionNumber>`).
export const datasets = app.table(
  "datasets",
  {
    datasetId: uuid().defaultRandom().primaryKey(),
    // snake_case, unique per deployment. The per-version DuckLake schema name
    // derives as `${slug}_v${versionNumber}` (e.g. `ny_voter_file_v1`), so
    // slug is effectively immutable — a rename means renaming those schemas.
    slug: text().notNull(),
    name: text().notNull(),
    // Which curated importer decodes this dataset's sources (e.g.
    // "ny_voter_file"). Fixed at creation — every version is the same kind of
    // data — and resolved to a class through the data-side importer registry.
    importer: text().notNull(),
    // Optional row filter every version's import applies (`column IN values`
    // over the importer's decoded source columns). Fixed at creation like
    // `importer`, so a dataset is always the same slice of its source.
    importFilter: jsonb().$type<ImportFilter>(),
    // Pure identity: name + importer + slug + filter, shared across all its versions.
    // Which version is *live* is the org's concern (`organizations.activeDatasetVersionId`),
    // not the dataset's — a version can be active for one org and not another.
    createdAt: timestamp({ withTimezone: true }).defaultNow().notNull(),
  },
  (t) => [uniqueIndex("datasets_slug").on(t.slug)],
);

export type ImportFilter = { column: string; values: string[] };

export type DatasetVersionStatus = "importing" | "ready" | "failed";

// One entry of a version's election registry: an election, or one party's
// ballot in a primary. `value` is the entry's key and `election` the election
// it belongs to (the key without its party), so a primary's party ballots share
// an `election`. `date` is set when the election is identified by date. `bit` is
// the entry's position in the persons table's mask columns, which the data
// server's filter compiler maps selections through.
export type ElectionEntry = {
  value: string;
  election: string;
  bit: number;
  year: number;
  type: string;
  date: string | null;
  party: string | null;
};

// Properties derived once from a version's data at import time and cached here,
// so reads never recompute them over the (immutable) version's rows. Written by
// the data server's `finalize_version` alongside `manifest`. `rowCount` is the
// person count; `elections` backs the voting-history filters' pickers.
export type GeocodingReason = "unparseable_house" | "wrong_zip" | "no_match";

export type GeocodingMetadata = {
  totalPersons: number;
  matched: number;
  unmatched: number;
  matchPct: number;
  byReason: { reason: GeocodingReason; count: number }[];
};
export type DerivedMetadata = {
  rowCount?: number;
  elections?: ElectionEntry[];
  // `[west, south, east, north]` of the geocoded persons — the frame maps
  // open on. Absent on versions imported before it was derived.
  bounds?: [number, number, number, number];
  // Match-rate + categorized failures from import. Absent on versions
  // imported before geocode diagnostics were retained.
  geocoding?: GeocodingMetadata;
};

// An immutable, retained version of a dataset. Never deleted, so any pinned
// reference (a published turf, a canvass event) always resolves. Its data lives
// in the DuckLake schema `${dataset.slug}_v${versionNumber}`. `manifest` is the
// field catalog (what's filterable/zonable — the serialized importer Manifest).
export const datasetVersions = app.table(
  "dataset_versions",
  {
    datasetVersionId: uuid().defaultRandom().primaryKey(),
    datasetId: uuid()
      .notNull()
      .references(() => datasets.datasetId),
    versionNumber: integer().notNull(),
    manifest: jsonb(),
    // Derived-once-at-import cache (see `DerivedMetadata`); read like `manifest`.
    // Holds `rowCount`, `elections`, `bounds`, and `geocoding`.
    derivedMetadata: jsonb().$type<DerivedMetadata>(),
    // Path or URL per file the importer reads, keyed by its source keys.
    sources: jsonb().$type<Record<string, string>>(),
    // The version this one built on: its sources that keep or add on update
    // came from there. Null for a version built from its own sources alone.
    baseVersionNumber: integer(),
    // Coarse import progress (step / total), shown as a % while `importing`.
    importStep: integer(),
    importTotalSteps: integer(),
    status: text().$type<DatasetVersionStatus>().notNull().default("importing"),
    // Why the import failed — null unless status is "failed". Written by the
    // import job alongside the status flip.
    error: text(),
    createdAt: timestamp({ withTimezone: true }).defaultNow().notNull(),
    // When the import became `ready` or `failed`; null while importing.
    finishedAt: timestamp({ withTimezone: true }),
    createdBy: uuid()
      .notNull()
      .references(() => users.id),
    // Soft-hide from the Data list; versions are never deleted (published turfs
    // reference them).
    archivedAt: timestamp({ withTimezone: true }),
  },
  (t) => [uniqueIndex("dataset_versions_number").on(t.datasetId, t.versionNumber)],
);
