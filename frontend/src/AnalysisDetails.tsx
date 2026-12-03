import { useEffect, useState } from "react";
import { BookOpen, X } from "lucide-react";
import type { ForecastPoint, Metric, StatementItem } from "./api";
import type { HistoricalPoint } from "./analysisData";

export type RequestApi = <T>(path: string, options?: RequestInit) => Promise<T>;
export type OpenSource = (reportId: string, page?: number | null) => void;

type MetricInput = { role: string; item: StatementItem; report_id: string; report_filename?: string | null; source_code?: string | null };
type MetricDetailsData = { result: Metric; formula: string | null; inputs: MetricInput[] };

export type ForecastRun = {
  id: string;
  target_metric_code: string;
  frequency: "ANNUAL" | "QUARTERLY";
  horizon_periods: number;
  training_period_end: string;
  algorithm_name: string;
  model_version: string;
  status: string;
  warning?: string | null;
  created_at: string;
};
export type ActualComparison = {
  period_end: string;
  actual_value: number | string | null;
  actual_unit: string | null;
  absolute_error: number | string | null;
  source_report_id?: string | null;
  source_page?: number | null;
  source_code?: string | null;
};
export type Forecast = {
  run: ForecastRun | null;
  history: HistoricalPoint[];
  points: ForecastPoint[];
  actuals?: ActualComparison[];
  holdout_absolute_error?: string | number | null;
  warning?: string | null;
};

type Format = (value?: string | number | null) => string;
type FormatDate = (value?: string | null) => string;

export function MetricDetails({ companyId, metric, title, request, openSource, onClose, format, formatDate }: {
  companyId: string; metric: Metric; title: string; request: RequestApi; openSource: OpenSource;
  onClose: () => void; format: Format; formatDate: FormatDate;
}) {
  const [state, setState] = useState<{ data?: MetricDetailsData; error?: string }>({});
  useEffect(() => {
    const controller = new AbortController();
    request<MetricDetailsData>("/analytics/" + companyId + "/metrics/" + metric.id + "/inputs", { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setState({ data }); })
      .catch(error => { if (!controller.signal.aborted) setState({ error: error.message }); });
    return () => controller.abort();
  }, [request, companyId, metric.id]);
  const result = state.data?.result ?? metric;
  return <section className="panel detail-panel" aria-label="Chi tiết chỉ số">
    <div className="detail-heading"><div><h3>{title}</h3><p>{formatDate(result.period_end)} · {result.value == null ? "Chưa tính được" : format(result.value) + " " + result.unit}</p></div>
      <button className="icon-button" type="button" aria-label="Đóng chi tiết chỉ số" onClick={onClose}><X size={18}/></button>
    </div>
    {result.explanation && <p className="detail-note">{result.explanation}</p>}
    {state.error ? <p role="alert">{state.error}</p> : !state.data ? <p role="status">Đang tải công thức và nguồn…</p> : <>
      <p><b>Công thức</b> {state.data.formula || "Chưa có định nghĩa cho phiên bản này."}
        {result.formula_version && <small className="detail-meta">Phiên bản {result.formula_version}</small>}</p>
      <h4>Khoản mục đầu vào</h4>
      {state.data.inputs.length ? <ul className="source-list">{state.data.inputs.map(input =>
        <li key={input.role + input.item.id}>
          <div><b>{input.item.raw_label}</b><small>{formatDate(input.item.period_end)} · {format(input.item.value)} {input.item.unit}</small></div>
          {input.source_code === "VNSTOCK" ? <span>Vnstock / FHSC</span> : <button className="text-link" type="button" onClick={() => openSource(input.report_id, input.item.source_page)}>
            <BookOpen size={15}/> {input.report_filename || "Mở báo cáo"}{input.item.source_page ? " · trang " + input.item.source_page : ""}
          </button>}
        </li>)}</ul> : <p className="detail-note">Chưa có khoản mục đầu vào được lưu cho kết quả này.</p>}
    </>}
  </section>;
}

export function StatementSources({ points, openSource, format, formatDate }: {
  points: HistoricalPoint[]; openSource: OpenSource; format: Format; formatDate: FormatDate;
}) {
  if (!points.length) return null;
  return <details className="detail-disclosure">
    <summary>Số liệu và nguồn theo kỳ</summary>
    <ul className="source-list">{points.map(point => <li key={point.period_end}>
      <div><b>{formatDate(point.period_end)}</b><small>{point.value == null ? "Thiếu số liệu đã duyệt" : format(point.value) + " " + (point.unit ?? "")}
        {point.is_comparative ? " · Cột so sánh trong báo cáo " + (point.source_report_year ?? "") : ""}</small></div>
      {point.source_code === "VNSTOCK" ? <span>Vnstock / FHSC</span> : point.source_report_id && <button type="button" className="text-link" onClick={() => openSource(point.source_report_id!, point.source_page)}>
        <BookOpen size={15}/> Mở báo cáo{point.source_page ? " · trang " + point.source_page : ""}
      </button>}
    </li>)}</ul>
  </details>;
}

export function ForecastEvaluation({ forecast, openSource, format, formatDate }: {
  forecast: Forecast; openSource: OpenSource; format: Format; formatDate: FormatDate;
}) {
  if (!forecast.run) return null;
  const unit = forecast.history.find(point => point.unit)?.unit ?? "";
  const actuals = new Map(forecast.actuals?.map(row => [row.period_end, row]));
  return <section className="forecast-evaluation" aria-label="Đánh giá dự báo">
    <h4>Phương pháp và dữ liệu sử dụng</h4>
    <dl className="forecast-metadata">
      <div><dt>Phương pháp</dt><dd>{forecast.run.algorithm_name === "Drift" ? "Xu hướng tuyến tính (Drift)" : forecast.run.algorithm_name || "Chưa ghi nhận"}</dd></div>
      <div><dt>{forecast.run.model_version ? "Giai đoạn dữ liệu · v" + forecast.run.model_version : "Giai đoạn dữ liệu"}</dt>
        <dd>{forecast.history.length ? formatDate(forecast.history[0].period_end) + " – " : ""}{formatDate(forecast.run.training_period_end)}</dd></div>
      <div><dt>Sai số tuyệt đối của kỳ kiểm tra</dt><dd>{forecast.holdout_absolute_error != null
        ? format(forecast.holdout_absolute_error) + " " + unit : "Chưa ghi nhận"}</dd></div>
    </dl>
    {forecast.points.length > 0 && <><h4>Đối chiếu với thực tế đã duyệt</h4>
      <div className="data-table-scroll"><table className="detail-table">
        <thead><tr><th>Kỳ</th><th>Dự báo</th><th>Thực tế</th><th>Chênh lệch tuyệt đối</th></tr></thead>
        <tbody>{forecast.points.map(point => {
          const actual = actuals.get(point.forecast_period_end);
          return <tr key={point.id}>
            <th scope="row">{formatDate(point.forecast_period_end)}</th>
            <td>{format(point.predicted_value)} {unit}</td>
            <td>{actual?.actual_value == null ? "Chưa có số liệu đã duyệt" : format(actual.actual_value) + " " + (actual.actual_unit ?? "")}
              {actual?.source_code === "VNSTOCK" ? <small>Vnstock / FHSC</small> : actual?.source_report_id && <button className="text-link detail-meta" type="button" onClick={() => openSource(actual.source_report_id!, actual.source_page)}>
                Báo cáo gốc{actual.source_page ? " · trang " + actual.source_page : ""}
              </button>}</td>
            <td>{actual?.actual_value == null ? "—" : actual.absolute_error == null ? "Khác đơn vị" : format(actual.absolute_error) + " " + unit}</td>
          </tr>;
        })}</tbody>
      </table></div></>}
  </section>;
}
