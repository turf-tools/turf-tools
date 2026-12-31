import { expect, test } from "vite-plus/test";
import {
  builtOnLabel,
  displaySource,
  fileFormatError,
  type ImporterSpec,
  isReadableSource,
  parseUploadSource,
  sourceHelp,
  sourcesComplete,
  updateBase,
  updateHint,
  uploadSource,
} from "../src/lib/importers";

test("http(s) links and local paths are readable", () => {
  expect(isReadableSource("https://example.com/voters.parquet")).toBe(true);
  expect(isReadableSource("http://example.com/voters.parquet")).toBe(true);
  expect(isReadableSource("/data/voters.parquet")).toBe(true);
  expect(isReadableSource("~/fixtures/voters.parquet")).toBe(true);
  expect(isReadableSource("")).toBe(true);
});

const UPLOAD_ID = "0b6e5c8e-3f1a-4c2d-9e8f-1a2b3c4d5e6f";

test("uploaded files are readable sources shown by their name", () => {
  const source = uploadSource(UPLOAD_ID, "NY voters.zip");
  expect(source).toBe(`upload:${UPLOAD_ID}/NY voters.zip`);
  expect(parseUploadSource(source)).toEqual({ uploadId: UPLOAD_ID, filename: "NY voters.zip" });
  expect(isReadableSource(source)).toBe(true);
  expect(displaySource(source)).toBe("NY voters.zip");
});

test("an upload source needs an upload id and a filename that isn't a path", () => {
  expect(parseUploadSource("upload:not-an-id/voters.zip")).toBeNull();
  expect(parseUploadSource(`upload:${UPLOAD_ID}/`)).toBeNull();
  expect(parseUploadSource(`upload:${UPLOAD_ID}/../other/voters.zip`)).toBeNull();
  expect(parseUploadSource(`upload:${UPLOAD_ID}/..`)).toBeNull();
  expect(isReadableSource("upload:not-an-id/voters.zip")).toBe(false);
});

test("other URL schemes are not", () => {
  expect(isReadableSource("s3://bucket/voters.parquet")).toBe(false);
  expect(isReadableSource("gs://bucket/voters.parquet")).toBe(false);
});

const georgia: ImporterSpec = {
  name: "ga_voter_file",
  label: "Georgia Voter File",
  filters: [],
  sources: [
    {
      key: "file",
      label: "Voter file",
      formats: [".csv", ".parquet"],
      required: true,
      onUpdate: "keep",
      example: null,
    },
    {
      key: "history",
      label: "Voter history",
      formats: [".csv", ".zip"],
      required: false,
      onUpdate: "add",
      example: null,
    },
  ],
};
const florida: ImporterSpec = {
  ...georgia,
  name: "fl_voter_file",
  sources: georgia.sources.map((s) => ({ ...s, onUpdate: "replace" as const })),
};

test("an update builds on the latest ready, unarchived version", () => {
  const versions = [
    { versionNumber: 4, status: "failed", isArchived: false },
    { versionNumber: 3, status: "ready", isArchived: true },
    { versionNumber: 2, status: "ready", isArchived: false },
    { versionNumber: 1, status: "ready", isArchived: false },
  ];
  expect(updateBase(georgia, versions)).toBe(2);
  expect(updateBase(florida, versions)).toBe(null);
  expect(updateBase(georgia, [])).toBe(null);
});

test("a kept source may stay blank only on an update, and something must be supplied", () => {
  expect(sourcesComplete(georgia, { history: "h.csv" }, null)).toBe(false);
  expect(sourcesComplete(georgia, { history: "h.csv" }, 2)).toBe(true);
  expect(sourcesComplete(georgia, { file: " ", history: "" }, 2)).toBe(false);
  expect(sourcesComplete(florida, { history: "h.zip" }, 2)).toBe(false);
});

test("a version built on another says what it took from it", () => {
  expect(builtOnLabel(georgia, { history: "h.csv" }, 3)).toBe(
    "Voter file from v3 unchanged and voter history from v3 with additions.",
  );
  expect(builtOnLabel(georgia, { file: "f.csv", history: "h.csv" }, 3)).toBe(
    "Voter file updated and voter history from v3 with additions.",
  );
  expect(builtOnLabel(georgia, { file: "f.csv" }, 3)).toBe(
    "Voter file updated and voter history from v3 unchanged.",
  );
  expect(builtOnLabel(georgia, { file: "f.csv" }, null)).toBe(null);
  expect(builtOnLabel(florida, { detail: "d.zip" }, 3)).toBe(null);
});

test("update hints name the base version", () => {
  expect(updateHint(georgia.sources[0]!, 3)).toBe("if blank uses v3 voter file");
  expect(updateHint(georgia.sources[1]!, 3)).toBe("adds to voter history from v3");
  expect(updateHint(georgia.sources[1]!, null)).toBe(null);
  expect(updateHint(florida.sources[1]!, 3)).toBe(null);
});

test("a source's help names the formats it reads", () => {
  expect(sourceHelp(georgia.sources[0]!)).toBe(
    "Enter the URL of a .csv or .parquet file or upload it",
  );
  expect(sourceHelp({ ...georgia.sources[0]!, formats: [".zip"] })).toBe(
    "Enter the URL of a .zip file or upload it",
  );
  expect(sourceHelp({ ...georgia.sources[0]!, formats: [".txt", ".csv", ".parquet"] })).toBe(
    "Enter the URL of a .txt, .csv, or .parquet file or upload it",
  );
});

test("a picked file must be one of the source's formats", () => {
  const history = georgia.sources[1]!;
  expect(fileFormatError(history, "history.ZIP")).toBeNull();
  expect(fileFormatError(history, "history.csv")).toBeNull();
  expect(fileFormatError(history, "photo.png")).toBe("The file “photo.png” isn't a .csv or .zip.");
  expect(fileFormatError(history, "history")).toBe("The file “history” isn't a .csv or .zip.");
});
