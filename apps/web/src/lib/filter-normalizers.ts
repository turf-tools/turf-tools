// Each dataset type's normalizers for text-multi filter values, so a value
// typed in any reasonable form is stored in the form the importer writes.

// NYC precincts canonicalize as `AA-EEE` (zero-padded AD, dash, zero-padded ED).
// Accept compact 5-digit input as a shortcut.
const nyPrecinct = (v: string) => (/^\d{5}$/.test(v) ? `${v.slice(0, 2)}-${v.slice(2)}` : v);

// Florida precincts are stored county-prefixed (`DAD-135`, `BRO-Q043`).
// Accept any case and separator, and drop a `.N` split suffix copied from a
// polling-place list.
const flPrecinct = (v: string) => {
  const m = /^([a-z]{3})[\s-]*([a-z0-9]+?)(?:\.\d+)?$/i.exec(v);
  return m ? `${m[1]!.toUpperCase()}-${m[2]!.toUpperCase()}` : v;
};

// Georgia precincts, county commission districts, city council districts, and
// municipal school board districts are stored code first, then the county or
// city spelled without spaces (`02F1-FULTON`, `3-BENHILL`, `05-ATLANTA`,
// `1-ATLANTA`). Accept any case, a place written with spaces, and a space or
// hyphen between code and place.
const gaPlaceLocal = (v: string) => {
  const m = /^([a-z0-9]+)\s*[\s-]\s*([a-z][a-z ]*)$/i.exec(v);
  return m ? `${m[1]!.toUpperCase()}-${m[2]!.replace(/ /g, "").toUpperCase()}` : v;
};

// Georgia districts are three digits with leading zeros (`058`).
const gaDistrict = (v: string) => (/^\d{1,2}$/.test(v) ? v.padStart(3, "0") : v);

// Michigan precincts are stored after their jurisdiction's code
// (`22000-00101`, `58500-00003S`). Accept unpadded numbers and a space.
const miPrecinct = (v: string) => {
  const m = /^(\d{1,5})[\s-]+(\d{1,5})([a-z]?)$/i.exec(v);
  return m ? `${m[1]!.padStart(5, "0")}-${m[2]!.padStart(5, "0")}${m[3]!.toUpperCase()}` : v;
};

// Michigan districts and jurisdiction codes are zero-padded: jurisdictions to
// five digits, house districts to three, the rest to two.
const miPadded = (width: number) => (v: string) => (/^\d+$/.test(v) ? v.padStart(width, "0") : v);

// Illinois precincts and wards are stored after their jurisdiction's code,
// zero-padded (`105-32-003`, `105-32`). Accept unpadded numbers and spaces.
const ilPrecinct = (v: string) => {
  const m = /^(\d{1,3})[\s-]+(\d{1,2})[\s-]+(\d{1,3})$/.exec(v);
  return m ? `${m[1]!.padStart(3, "0")}-${m[2]!.padStart(2, "0")}-${m[3]!.padStart(3, "0")}` : v;
};
const ilWard = (v: string) => {
  const m = /^(\d{1,3})[\s-]+(\d{1,2})$/.exec(v);
  return m ? `${m[1]!.padStart(3, "0")}-${m[2]!.padStart(2, "0")}` : v;
};

// Illinois county board districts are stored after their county, spelled in
// capitals without spaces or periods (`COOK-2`, `STCLAIR-3`). Accept any case,
// a county written as usual, and a space or hyphen before the number.
const ilCountyLocal = (v: string) => {
  const m = /^([a-z][a-z. ]*?)[\s-]*(\d+)$/i.exec(v);
  return m ? `${m[1]!.replace(/[^a-z]/gi, "").toUpperCase()}-${m[2]}` : v;
};

// Per-(dataset type, field) normalizer for text-multi values. Run on each
// token at commit time so the canonical form is what gets stored and
// queried. Anything the normalizer doesn't recognize passes through
// unchanged so the user can see the bad value and correct it.
const NORMALIZERS: Record<string, Record<string, (v: string) => string>> = {
  ny_voter_file: { precinct: nyPrecinct },
  fl_voter_file: { precinct: flPrecinct },
  ga_voter_file: {
    precinct: gaPlaceLocal,
    county_commission_district: gaPlaceLocal,
    city_council_district: gaPlaceLocal,
    municipal_school_board_district: gaPlaceLocal,
    congressional_district: gaDistrict,
    senate_district: gaDistrict,
    house_district: gaDistrict,
  },
  mi_voter_file: {
    precinct: miPrecinct,
    jurisdiction: miPadded(5),
    congressional_district: miPadded(2),
    senate_district: miPadded(2),
    house_district: miPadded(3),
  },
  il_voter_file: {
    precinct: ilPrecinct,
    ward: ilWard,
    county_commission_district: ilCountyLocal,
  },
};

// The normalizer for a dataset type's field; identity when it has none.
export function textMultiNormalizer(
  importer: string | undefined,
  key: string,
): (v: string) => string {
  return NORMALIZERS[importer ?? ""]?.[key] ?? ((v) => v);
}
