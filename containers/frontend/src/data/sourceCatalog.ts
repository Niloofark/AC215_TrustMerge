import type { SourceCount } from "../api/client";

/**
 * Reference metadata from data/raw/madi/use cases/companies/base/input/data
 * and data/normalized/schema_mapping.csv. Examples are the first two distinct
 * nonempty values in each reference column, not rows from the selected run.
 */
export type SourceReference = {
  name: string;
  attribute: string | null;
  examples: string[];
};

const sourceCatalog: Record<string, SourceReference[]> = {
  forbes: [
    { name: "forbes_url", attribute: "id", examples: ["http://www.forbes.com/companies/icbc/", "http://www.forbes.com/companies/china-construction-bank/"] },
    { name: "company", attribute: "name", examples: ["ICBC", "China Construction Bank"] },
    { name: "url", attribute: null, examples: ["http://www.forbes.com/companies/icbc/", "http://www.forbes.com/companies/china-construction-bank/"] },
    { name: "region", attribute: "country", examples: ["China", "United States of America"] },
    { name: "business_segment", attribute: "industry", examples: ["Major Banks", "Regional Banks"] },
    { name: "asset_value", attribute: "assets", examples: ["3124900000000", "2449500000000"] },
    { name: "sales_figure", attribute: "revenue", examples: ["148700000000", "121300000000"] },
  ],
  dbpedia: [
    { name: "entity_uri", attribute: "id", examples: ["http://dbpedia.org/resource/%C3%80_la_Table_de_Spanghero", "http://dbpedia.org/resource/%C3%81guas_de_Portugal"] },
    // The second name is malformed in upstream dbpedia.csv, row 3; preserve the source example verbatim.
    { name: "org_name", attribute: "name", examples: ["À la Table de Spanghero", "�?guas de Portugal"] },
    { name: "established", attribute: "founded", examples: ["1970-01-01", "1993-01-01"] },
    { name: "nation", attribute: "country", examples: ["France", "Portugal"] },
    { name: "headquarters", attribute: "city", examples: ["Castelnaudary", "Lisbon"] },
    { name: "sector", attribute: "industry", examples: ["Meat", "Animation"] },
    { name: "keypeople_name", attribute: "keypeople", examples: ["Çalık Holding", "Ahmet Çalık"] },
    { name: "total_assets_val", attribute: "assets", examples: ["8", "240560000000"] },
    { name: "annual_income", attribute: "revenue", examples: ["2.8", "65170000000"] },
  ],
  fullcontact: [
    { name: "Attribute_1", attribute: "id", examples: ["fullcontact_1", "fullcontact_2"] },
    { name: "Attribute_2", attribute: "name", examples: ["BBMG", "CIT Group Inc (DEL)"] },
    { name: "Attribute_3", attribute: "country", examples: ["United States", "Canada"] },
    { name: "Attribute_4", attribute: "city", examples: ["Brooklyn", "Toronto"] },
    { name: "Attribute_5", attribute: "keypeople", examples: ["Raphael Bemporad", "John Pitcairn"] },
    { name: "Attribute_6", attribute: "founded", examples: ["1908-01-01", "1957-01-01"] },
  ],
};

export function referenceForSource(name: string): SourceReference[] | undefined {
  const key = name.toLowerCase().replace(/\.csv$/, "");
  return Object.hasOwn(sourceCatalog, key) ? sourceCatalog[key] : undefined;
}

/** The columns to show for a run's source: the ones a source added through the upload pipeline came with (and the
 * attribute each was mapped to, without examples), else the bundled MaDI reference, else none. */
export function columnsForSource(source: SourceCount): SourceReference[] | undefined {
  if (source.columns?.length) return source.columns.map((column) => ({ name: column.name, attribute: column.attribute, examples: [] }));
  return referenceForSource(source.name);
}
