import { expect, test } from "vite-plus/test";
import { customColumnsFromHeaders, rawColumnName } from "../src/lib/custom-fields";

test("rawColumnName mirrors the data-side normalizer", () => {
  expect(rawColumnName("Support Score")).toBe("support_score");
  expect(rawColumnName("  ZIP5 ")).toBe("zip5");
  expect(rawColumnName("external_id")).toBe("external_id");
});

test("customColumnsFromHeaders keeps unmatched columns and prior edits", () => {
  const person = ["external_id", "first_name", "last_name"];
  const cols = customColumnsFromHeaders(
    ["external_id", "first_name", "Support Score", "Tags"],
    person,
    [
      {
        sourceColumn: "support_score",
        sourceHeader: "Support Score",
        label: "Score",
        fieldType: "number",
      },
    ],
  );
  expect(cols).toEqual([
    {
      sourceColumn: "support_score",
      sourceHeader: "Support Score",
      label: "Score",
      fieldType: "number",
    },
    {
      sourceColumn: "tags",
      sourceHeader: "Tags",
      label: "Tags",
      fieldType: "enum",
    },
  ]);
});
