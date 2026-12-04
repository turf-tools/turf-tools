import { expect, test } from "vite-plus/test";
import { textMultiNormalizer } from "../src/lib/filter-normalizers";

test("unknown dataset types and fields pass values through", () => {
  expect(textMultiNormalizer(undefined, "precinct")("12345")).toBe("12345");
  expect(textMultiNormalizer("ny_voter_file", "zip5")("10001")).toBe("10001");
});

test("each state's precincts read in their stored form", () => {
  expect(textMultiNormalizer("ny_voter_file", "precinct")("65039")).toBe("65-039");
  expect(textMultiNormalizer("fl_voter_file", "precinct")("dad 135.2")).toBe("DAD-135");
  expect(textMultiNormalizer("ga_voter_file", "precinct")("02f1 fulton")).toBe("02F1-FULTON");
  expect(textMultiNormalizer("mi_voter_file", "precinct")("22000 101")).toBe("22000-00101");
  expect(textMultiNormalizer("mi_voter_file", "precinct")("58500-3s")).toBe("58500-00003S");
});

test("Michigan districts are zero-padded to their width", () => {
  expect(textMultiNormalizer("mi_voter_file", "jurisdiction")("3000")).toBe("03000");
  expect(textMultiNormalizer("mi_voter_file", "house_district")("7")).toBe("007");
  expect(textMultiNormalizer("mi_voter_file", "senate_district")("3")).toBe("03");
  expect(textMultiNormalizer("mi_voter_file", "congressional_district")("13")).toBe("13");
});
