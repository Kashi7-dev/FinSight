import assert from "node:assert/strict";
import test from "node:test";
import { forecastAxisScale, forecastValueRange, formatForecastValue, formatFinancialValue, inDateRange, nextPeriod, numericValue, withPeriodGaps } from "../src/analysisData.ts";
import { externalSourceUrl, pdfSourceAddress } from "../src/sourceLinks.ts";

test("a missing annual period stays empty and a reported zero stays zero", () => {
  const rows = withPeriodGaps([
    { periodEnd: "2025-12-31", value: 25 },
    { periodEnd: "2023-12-31", value: 0 },
  ], "ANNUAL", periodEnd => ({ periodEnd, value: null }));
  assert.deepEqual(rows.map(row => row.value), [0, null, 25]);
  assert.equal(rows[1].periodEnd, "2024-12-31");
  assert.deepEqual(rows.filter(row => inDateRange(row.periodEnd, "2024-01-01", "2025-01-01")), [rows[1]]);
});

test("quarter and year steps preserve fiscal month ends, including leap years", () => {
  assert.equal(nextPeriod("2023-11-30", "QUARTERLY"), "2024-02-29");
  assert.equal(nextPeriod("2024-02-29", "QUARTERLY"), "2024-05-31");
  assert.equal(nextPeriod("2024-02-29", "ANNUAL"), "2025-02-28");
  assert.equal(nextPeriod("2024-09-15", "QUARTERLY"), "2024-12-15");
});

test("exact source values preserve sign and precision", () => {
  assert.equal(formatFinancialValue("-9007199254740999.012300"), "-9.007.199.254.740.999,0123");
  assert.equal(formatFinancialValue("0.00"), "0");
  assert.equal(formatFinancialValue(null), "—");
  assert.equal(numericValue("0"), 0);
  assert.equal(numericValue(""), null);
  assert.equal(numericValue("Infinity"), null);
});

test("citation links accept HTTP(S) sources and open PDFs at valid page numbers", () => {
  assert.equal(externalSourceUrl("https://example.com/report.pdf"), "https://example.com/report.pdf");
  for (const url of ["javascript:alert(1)", "file:///sensitive", "/api/v1/report/file", "https://user:pass@example.com/"]) {
    assert.equal(externalSourceUrl(url), null);
  }
  assert.equal(pdfSourceAddress("blob:local", 12), "blob:local#page=12");
  for (const page of [null, 0, -1, 1.2]) assert.equal(pdfSourceAddress("blob:local", page), "blob:local");
});


test("forecast ranges preserve zero and reject missing or inverted bounds", () => {
  assert.deepEqual(forecastValueRange("0", 12), [0, 12]);
  assert.deepEqual(forecastValueRange(-12, -1), [-12, -1]);
  assert.equal(forecastValueRange(null, 12), null);
  assert.equal(forecastValueRange(12, "9"), null);
  assert.equal(forecastValueRange("Infinity", 12), null);
});

test("forecast scaling labels Vietnamese dong without changing non-VND units", () => {
  assert.deepEqual(forecastAxisScale([null, -10e12], "VND"), { scale: 1e12, label: "nghìn tỷ VND" });
  assert.deepEqual(forecastAxisScale([230e6], "VND"), { scale: 1e6, label: "triệu VND" });
  assert.deepEqual(forecastAxisScale([2400], "%"), { scale: 1, label: "%" });
  assert.equal(formatForecastValue(174.72e12, 1e12), "174,72");
  assert.equal(formatForecastValue(0, 1e12), "0");
});
