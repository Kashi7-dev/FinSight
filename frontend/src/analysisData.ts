export type Frequency = "ANNUAL" | "QUARTERLY";

export type HistoricalPoint = {
  period_end: string;
  value: string | number | null;
  unit: string | null;
  source_report_id?: string | null;
  source_report_year?: number | null;
  source_page?: number | null;
  source_code?: string | null;
  is_comparative?: boolean;
};

export function nextPeriod(period: string, frequency: Frequency): string {
  const [year, month, day] = period.split("-").map(Number);
  const target = new Date(Date.UTC(year, month - 1 + (frequency === "ANNUAL" ? 12 : 3), 1));
  const lastDay = new Date(Date.UTC(target.getUTCFullYear(), target.getUTCMonth() + 1, 0)).getUTCDate();
  const previousLastDay = new Date(Date.UTC(year, month, 0)).getUTCDate();
  target.setUTCDate(day === previousLastDay ? lastDay : Math.min(day, lastDay));
  return target.toISOString().slice(0, 10);
}

export function withPeriodGaps<T extends { periodEnd: string }>(
  rows: T[], frequency: Frequency, gap: (periodEnd: string) => T,
): T[] {
  const ordered = [...rows].sort((left, right) => left.periodEnd.localeCompare(right.periodEnd));
  const result: T[] = [];
  for (const row of ordered) {
    const previous = result.at(-1);
    if (previous) {
      for (let period = nextPeriod(previous.periodEnd, frequency); period < row.periodEnd; period = nextPeriod(period, frequency)) {
        result.push(gap(period));
      }
    }
    result.push(row);
  }
  return result;
}

export function numericValue(value: string | number | null | undefined): number | null {
  return value == null || value === "" || !Number.isFinite(Number(value)) ? null : Number(value);
}

export function inDateRange(period: string, start: string, end: string) {
  return (!start || period >= start) && (!end || period <= end);
}

export function formatFinancialValue(value?: string | number | null): string {
  if (value == null || value === "") return "—";
  const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(String(value));
  if (!match) return typeof value === "number" && Number.isFinite(value) ? value.toLocaleString("vi-VN") : "—";
  const whole = match[2].replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  const fraction = (match[3] || "").replace(/0+$/, "");
  return match[1] + whole + (fraction ? "," + fraction : "");
}

export function forecastValueRange(lower: string | number | null | undefined, upper: string | number | null | undefined): [number, number] | null {
  const low = numericValue(lower);
  const high = numericValue(upper);
  return low !== null && high !== null && low <= high ? [low, high] : null;
}

export function forecastAxisScale(values: (number | null)[], unit: string) {
  const maximum = values.reduce<number>((highest, value) => Math.max(highest, Math.abs(value ?? 0)), 0);
  for (const [scale, label] of [[1e12, "nghìn tỷ"], [1e9, "tỷ"], [1e6, "triệu"], [1e3, "nghìn"]] as const) {
    if (unit === "VND" && maximum >= scale) return { scale, label: label + " VND" };
  }
  return { scale: 1, label: unit };
}

export function formatForecastValue(value: number, scale: number, fractionDigits = 2) {
  return new Intl.NumberFormat("vi-VN", { maximumFractionDigits: fractionDigits }).format(value / scale);
}
