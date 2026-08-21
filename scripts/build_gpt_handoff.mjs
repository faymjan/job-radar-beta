import fs from "node:fs/promises";
import path from "node:path";
import { SpreadsheetFile, Workbook } from "@oai/artifact-tool";

const [inputPath, outputDir, timestamp] = process.argv.slice(2);
if (!inputPath || !outputDir || !timestamp) {
  throw new Error("usage: build_gpt_handoff.mjs INPUT_JSON OUTPUT_DIR TIMESTAMP");
}

const payload = JSON.parse(await fs.readFile(inputPath, "utf8"));
await fs.mkdir(outputDir, { recursive: true });

const specs = [
  {
    key: "industry",
    prefix: "company-industry-review",
    sheet: "Industry review",
    headers: [
      "canonical_employer_id", "company_name", "aliases", "recruitment_organizations",
      "current_industry", "industry_status", "company_description", "existing_evidence",
      "source_urls_or_clues", "official_site_clue", "conflict_reason", "requested_decision",
      "allowed_industry_taxonomy",
    ],
  },
  {
    key: "enterprise_nature",
    prefix: "enterprise-nature-review",
    sheet: "Enterprise nature",
    headers: [
      "canonical_employer_id", "company_name", "group_entity", "legal_entity_clues",
      "current_enterprise_nature", "enterprise_nature_status", "existing_ownership_evidence",
      "existing_source_evidence", "source_urls_or_clues", "conflict_reason", "requested_decision",
      "allowed_enterprise_nature_values",
    ],
  },
  {
    key: "job_location",
    prefix: "job-location-review",
    sheet: "Job location",
    headers: [
      "stable_job_backfill_key", "job_title", "company_name", "raw_location",
      "recruitment_page_location", "body_location_clues", "current_province", "current_city",
      "location_status", "company_hq_location_if_known", "company_registered_location_if_known",
      "source_evidence", "source_urls_or_clues", "conflict_reason", "requested_decision",
    ],
  },
];

function columnName(number) {
  let value = number;
  let result = "";
  while (value > 0) {
    const remainder = (value - 1) % 26;
    result = String.fromCharCode(65 + remainder) + result;
    value = Math.floor((value - 1) / 26);
  }
  return result;
}

for (const spec of specs) {
  const rows = payload[spec.key] || [];
  if (!rows.length) {
    console.log(`${spec.prefix}=NOT_REQUIRED`);
    continue;
  }
  const workbook = Workbook.create();
  const sheet = workbook.worksheets.add(spec.sheet);
  sheet.showGridLines = false;
  const matrix = [spec.headers, ...rows.map((row) => spec.headers.map((header) => {
    const value = row[header];
    return value == null ? "" : String(value);
  }))];
  const lastColumn = columnName(spec.headers.length);
  const lastRow = matrix.length;
  const range = sheet.getRange(`A1:${lastColumn}${lastRow}`);
  range.values = matrix;
  range.format.font = { name: "Aptos", size: 10, color: "#1F2937" };
  range.format.wrapText = true;
  range.format.verticalAlignment = "top";
  const header = sheet.getRange(`A1:${lastColumn}1`);
  header.format.fill = "#0F4C5C";
  header.format.font = { name: "Aptos Display", size: 10, bold: true, color: "#FFFFFF" };
  header.format.horizontalAlignment = "center";
  header.format.verticalAlignment = "center";
  header.format.rowHeight = 32;
  range.format.borders = { preset: "insideHorizontal", style: "thin", color: "#D8E1E8" };
  range.format.borders = { preset: "outside", style: "thin", color: "#8FA6B2" };
  sheet.freezePanes.freezeRows(1);
  const widths = spec.headers.map((header) => {
    if (header.includes("evidence") || header.includes("clues") || header.includes("decision")) return 32;
    if (header.includes("description") || header.includes("requirements")) return 36;
    if (header.includes("url") || header.includes("taxonomy") || header.includes("values")) return 28;
    if (header.includes("id") || header.includes("key")) return 28;
    return 20;
  });
  widths.forEach((width, index) => {
    const column = columnName(index + 1);
    sheet.getRange(`${column}1:${column}${lastRow}`).format.columnWidth = width;
  });
  const table = sheet.tables.add(`A1:${lastColumn}${lastRow}`, true, `${spec.key.replace(/[^A-Za-z0-9]/g, "")}ReviewTable`);
  table.style = "TableStyleMedium2";
  table.showFilterButton = true;
  const inspect = await workbook.inspect({
    kind: "table",
    sheetId: spec.sheet,
    range: `A1:${lastColumn}${Math.min(lastRow, 6)}`,
    include: "values,formulas",
    tableMaxRows: 6,
    tableMaxCols: spec.headers.length,
    maxChars: 6000,
  });
  if (!inspect || !inspect.ndjson) throw new Error(`${spec.key}: inspect failed`);
  const errors = await workbook.inspect({
    kind: "match",
    searchTerm: "#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A",
    options: { useRegex: true, maxResults: 20 },
    summary: `${spec.key} formula error scan`,
  });
  if (errors?.ndjson && /#REF!|#DIV\/0!|#VALUE!|#NAME\?|#N\/A/.test(errors.ndjson)) {
    throw new Error(`${spec.key}: formula error scan failed`);
  }
  const preview = await workbook.render({ sheetName: spec.sheet, range: `A1:${lastColumn}${Math.min(lastRow, 12)}`, scale: 1, format: "png" });
  await fs.writeFile(path.join("/tmp", `${spec.prefix}-${timestamp}.png`), new Uint8Array(await preview.arrayBuffer()));
  const output = await SpreadsheetFile.exportXlsx(workbook);
  const outputPath = path.join(outputDir, `${spec.prefix}-${timestamp}.xlsx`);
  await output.save(outputPath);
  console.log(`${spec.prefix}=${outputPath}`);
  console.log(`${spec.prefix}_ROWS=${rows.length}`);
}
