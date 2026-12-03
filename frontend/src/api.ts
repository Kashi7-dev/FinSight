export type Company = {
  id: string;
  name: string;
  ticker_symbol: string | null;
  country_code?: string | null;
  industry?: string | null;
  scope?: "PRIVATE" | "SHARED";
};

export type Report = {
  id: string;
  report_type: string;
  statement_scope: string;
  fiscal_year: number;
  fiscal_quarter: number | null;
  period_end: string | null;
  currency: string;
  status: string;
  created_at: string;
  original_filename?: string | null;
  has_pdf?: boolean;
};

export type Metric = {
  id: string;
  metric_run_id: string;
  metric_code: string;
  period_end: string;
  value: string | number | null;
  unit: string;
  result_status: string;
  formula_version?: string;
  explanation?: string | null;
};

export type StatementItem = {
  id: string;
  statement_type: string;
  period_end: string;
  item_code: string | null;
  normalized_code: string | null;
  raw_label: string;
  raw_value_text: string | null;
  value: string | number | null;
  unit: string;
  value_status: string;
  source_page: number | null;
  extraction_confidence: string | number | null;
  review_status: string;
};

export type ForecastPoint = {
  id: string;
  step_number: number;
  forecast_period_end: string;
  predicted_value: string | number;
  lower_bound: string | number | null;
  upper_bound: string | number | null;
};

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

const configuredBase = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim();
const base = (configuredBase || "/api/v1").replace(/\/+$/, "");

export async function api<T>(
  path: string,
  token?: string | null,
  options: RequestInit = {},
): Promise<T> {
  const headers = new Headers(options.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(`${base}${path}`, { ...options, headers });
  if (!response.ok) {
    let detail = `Có lỗi xảy ra (${response.status})`;
    try {
      const body = await response.json();
      if (typeof body.detail === "string") detail = body.detail;
      else if (Array.isArray(body.detail)) {
        detail = body.detail
          .map((issue: { msg?: unknown }) => typeof issue?.msg === "string" ? issue.msg : "")
          .filter(Boolean)
          .join(" · ") || detail;
      }
    } catch { /* Response has no JSON body. */ }
    throw new ApiError(response.status, detail);
  }
  if (response.status === 204) return undefined as T;
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("application/json")) return response.json() as Promise<T>;
  return response.blob() as T;
}

export const jsonBody = (value: unknown) => ({ method: "POST", body: JSON.stringify(value) });
