import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity, ArrowRight, ArrowUpRight, BarChart3, Bell,
  Building2, Check, CheckCircle2, ChevronDown, ChevronLeft, ChevronRight,
  Download, FileBarChart2, FileCheck2, FileClock, FileSpreadsheet,
  FileText, Filter, Globe2, Layers3, LayoutDashboard, LoaderCircle, LockKeyhole,
  LogOut, Menu, MoreHorizontal, Plus, Search, Settings2, ShieldCheck,
  Sparkles, Upload, UserRound, UsersRound, WandSparkles, X, XCircle,
} from "lucide-react";
import {
  Area, AreaChart, CartesianGrid, ComposedChart, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { api, Company, jsonBody, Metric, Report, StatementItem } from "./api";
import { Forecast, ForecastRun, ForecastEvaluation, MetricDetails, StatementSources } from "./AnalysisDetails";
import { forecastAxisScale, forecastValueRange, formatFinancialValue, formatForecastValue, Frequency, HistoricalPoint, inDateRange, numericValue, withPeriodGaps } from "./analysisData";
import { AssistantPage, QuestionContext } from "./AssistantPage";
import { OperationsPage } from "./OperationsPage";
import { pdfSourceAddress } from "./sourceLinks";

type Page = "overview" | "companies" | "company" | "reports" | "review" | "analysis" | "compare" | "assistant" | "operations" | "settings";
type User = { id: string; email: string | null; created_at: string };
type Toast = { text: string; kind: "success" | "error" };
type ReportData = { companyId: string; reports: Report[]; error: string };
type MetricData = { key: string; metrics: Metric[]; error: string };

const NO_REPORTS: Report[] = [];
const NO_METRICS: Metric[] = [];
const NO_HISTORY: HistoricalPoint[] = [];

const companyRouteId = () => /^#\/companies\/([0-9a-f-]{36})$/i.exec(window.location.hash)?.[1].toLowerCase() || "";

const navMain: { id: Page; label: string; icon: typeof LayoutDashboard }[] = [
  { id: "overview", label: "Tổng quan", icon: LayoutDashboard },
  { id: "companies", label: "Doanh nghiệp", icon: Building2 },
  { id: "reports", label: "Báo cáo tài chính", icon: FileBarChart2 },
  { id: "review", label: "Kiểm duyệt dữ liệu", icon: FileCheck2 },
];
const navInsights: { id: Page; label: string; icon: typeof LayoutDashboard }[] = [
  { id: "analysis", label: "Phân tích & dự báo", icon: Activity },
  { id: "compare", label: "So sánh doanh nghiệp", icon: BarChart3 },
  { id: "assistant", label: "Trợ lý FinSight", icon: Sparkles },
];
const titles: Record<Page, string> = {
  overview: "Không chỉ là những con số.", companies: "Doanh nghiệp", company: "Hồ sơ doanh nghiệp", reports: "Báo cáo tài chính",
  review: "Rà soát dữ liệu", analysis: "Phân tích & dự báo", compare: "Đặt cạnh nhau để hiểu rõ hơn",
  assistant: "Hỏi sâu hơn về dữ liệu", operations: "Trung tâm vận hành", settings: "Không gian của bạn",
};
const money = (value: unknown, digits = 1) => {
  if (value === null || value === undefined || value === "") return "—";
  const n = Number(value);
  if (!Number.isFinite(n)) return "—";
  const abs = Math.abs(n);
  if (abs >= 1e12) return `${(n / 1e12).toLocaleString("vi-VN", { maximumFractionDigits: digits })} N`;
  if (abs >= 1e9) return `${(n / 1e9).toLocaleString("vi-VN", { maximumFractionDigits: digits })} tỷ`;
  if (abs >= 1e6) return `${(n / 1e6).toLocaleString("vi-VN", { maximumFractionDigits: digits })} tr`;
  return n.toLocaleString("vi-VN", { maximumFractionDigits: digits });
};
const dateText = (raw?: string | null) => raw ? new Date(raw).toLocaleDateString("vi-VN", { day: "2-digit", month: "short", year: "numeric" }) : "—";
const prettyStatus: Record<string, string> = {
  COMPLETED: "Hoàn tất", REVIEW_REQUIRED: "Chờ rà soát", PROCESSING: "Đang trích xuất", QUEUED: "Đang chờ",
  UPLOADED: "Chờ xử lý", FAILED: "Cần thử lại", PARTIAL: "Một phần hoàn tất", APPROVED: "Đã duyệt",
  PENDING_REVIEW: "Chờ duyệt", CALCULATED: "Đã tính", INSUFFICIENT_DATA: "Thiếu dữ liệu",
  NO_DATA: "Chưa có dữ liệu",
};

function AuthScreen({ onLogin, onBack, initialMode }: { onLogin: (email: string, password: string) => Promise<void>; onBack: () => void; initialMode: "login" | "register" }) {
  const [mode, setMode] = useState<"login" | "register">(initialMode);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError("");
    try {
      if (mode === "register") {
        await api("/auth/register", null, jsonBody({ email, password }));
      }
      await onLogin(email, password);
    } catch (e) { setError(e instanceof Error ? e.message : "Không thể kết nối. Vui lòng thử lại."); }
    finally { setBusy(false); }
  }
  return <main className="auth-shell">
    <section className="auth-story">
      <div className="auth-glow glow-one"/><div className="auth-glow glow-two"/>
      <a className="brand brand-light" href="#"><span className="brand-mark"><Activity size={18}/></span>fin<span>sight</span></a>
      <div className="story-copy">
        <div className="eyebrow eyebrow-light"><span/> FINANCIAL INTELLIGENCE, MADE HUMAN</div>
        <h1>Hiểu doanh nghiệp<br/><em>từ những điều nằm sau con số.</em></h1>
        <p>Một góc nhìn bình tĩnh, rõ ràng hơn về sức khỏe tài chính — từ báo cáo đến quyết định.</p>
        <div className="story-note"><span className="note-orbit"><Activity size={17}/></span><span>Dữ liệu có nguồn.<br/><b>Phân tích có căn cứ.</b></span><ArrowUpRight size={17}/></div>
      </div>
      <div className="story-foot"><span>01 / 03</span><span className="story-lines"><i/><i/><i/></span><span>MADE FOR CLARITY</span></div>
    </section>
    <section className="auth-panel">
      <div className="auth-panel-top"><button className="auth-back" onClick={onBack}><ChevronLeft size={15}/> Trở lại dữ liệu chung</button><span className="secure-pill"><LockKeyhole size={13}/> Kết nối bảo mật</span></div>
      <div className="auth-form-wrap">
        <div className="auth-kicker">{mode === "login" ? "KHÔNG GIAN CỦA BẠN" : "BẮT ĐẦU MỘT GÓC NHÌN MỚI"}</div>
        <h2>{mode === "login" ? "Rất vui được gặp lại." : "Tạo tài khoản của bạn."}</h2>
        <p className="muted">{mode === "login" ? "Đăng nhập để tiếp tục hành trình phân tích." : "Chỉ mất một chút để bắt đầu."}</p>
        <form onSubmit={submit} className="auth-form">
          <label>Địa chỉ email<span className="input-shell"><UserRound size={17}/><input value={email} onChange={e => setEmail(e.target.value)} type="email" placeholder="ban@congty.vn" autoComplete="email" required/></span></label>
          <label>Mật khẩu<span className="input-shell"><LockKeyhole size={17}/><input value={password} onChange={e => setPassword(e.target.value)} type="password" minLength={mode === "register" ? 8 : undefined} placeholder={mode === "register" ? "Ít nhất 8 ký tự" : "Nhập mật khẩu"} autoComplete={mode === "register" ? "new-password" : "current-password"} required/></span></label>
          {error && <div className="form-error"><XCircle size={16}/>{error}</div>}
          <button className="button button-forest auth-submit" disabled={busy}>{busy ? <LoaderCircle className="spin" size={17}/> : <>{mode === "login" ? "Đăng nhập" : "Tạo tài khoản"}<ArrowRight size={17}/></>}</button>
        </form>
        <div className="auth-switch">{mode === "login" ? "Bạn mới đến đây?" : "Đã có tài khoản?"}<button onClick={() => { setMode(mode === "login" ? "register" : "login"); setError(""); }}>{mode === "login" ? "Tạo tài khoản" : "Đăng nhập"}</button></div>
      </div>
      <div className="auth-bottom"><span>© 2026 FinSight</span><span>Minh bạch · Riêng tư · Có căn cứ</span></div>
    </section>
  </main>;
}

export default function App() {
  const [token, setToken] = useState<string | null>(() => localStorage.getItem("finsight_token"));
  const [authOpen, setAuthOpen] = useState(false);
  const [authInitialMode, setAuthInitialMode] = useState<"login" | "register">("login");
  const [user, setUser] = useState<User | null>(null);
  const [page, setPage] = useState<Page>(() => companyRouteId() ? "company" : "overview");
  const [mobileNav, setMobileNav] = useState(false);
  const [toast, setToast] = useState<Toast | null>(null);
  const [busy, setBusy] = useState(false);
  const [companies, setCompanies] = useState<Company[]>([]);
  const [sharedCompanies, setSharedCompanies] = useState<Company[]>([]);
  const [activeCompanyId, setActiveCompanyId] = useState(companyRouteId);
  const [companiesLoaded, setCompaniesLoaded] = useState(false);
  const [reportData, setReportData] = useState<ReportData | null>(null);
  const [reportRefresh, setReportRefresh] = useState(0);
  const [metricData, setMetricData] = useState<MetricData | null>(null);
  const [selectedMetricCode, setSelectedMetricCode] = useState("NET_REVENUE");
  const [analysisFrequency, setAnalysisFrequency] = useState<Frequency>("ANNUAL");
  const [forecastTarget, setForecastTarget] = useState("NET_REVENUE");
  const [analysisStart, setAnalysisStart] = useState("");
  const [analysisEnd, setAnalysisEnd] = useState("");
  const [historyResult, setHistoryResult] = useState<{ key: string; points: HistoricalPoint[]; error?: string } | null>(null);
  const [forecastRuns, setForecastRuns] = useState<ForecastRun[]>([]);
  const [selectedForecastRunId, setSelectedForecastRunId] = useState("");
  const [annualData, setAnnualData] = useState<{ companyId: string; points: HistoricalPoint[]; error: string } | null>(null);
  const [isAdmin, setIsAdmin] = useState(false);
  const [search, setSearch] = useState("");
  const [modal, setModal] = useState<"company" | "upload" | null>(null);
  const [reportTypeFilter, setReportTypeFilter] = useState("ALL");
  const [reviewItems, setReviewItems] = useState<StatementItem[]>([]);
  const [reviewReport, setReviewReport] = useState<Report | null>(null);
  const [reviewCompany, setReviewCompany] = useState<Company | null>(null);
  const [reviewBusy, setReviewBusy] = useState(false);
  const [reviewJobError, setReviewJobError] = useState("");
  const [editingValue, setEditingValue] = useState<{ item: StatementItem; value: string } | null>(null);
  const [addingItem, setAddingItem] = useState(false);
  const [extractionError, setExtractionError] = useState<{ year: number; message: string } | null>(null);
  const [uploadFileName, setUploadFileName] = useState("");
  const [storedForecast, setStoredForecast] = useState<{ key: string; result: Forecast } | null>(null);
  const forecastRequest = useRef(0);
  const [forecastHorizon, setForecastHorizon] = useState(3);
  const [questionContext, setQuestionContext] = useState<QuestionContext | null>(null);
  const [focusedMetric, setFocusedMetric] = useState<{ key: string; metric: Metric } | null>(null);
  const [selectedShared, setSelectedShared] = useState<string[]>([]);
  const [comparisonMetricCode, setComparisonMetricCode] = useState("NET_REVENUE");
  const [comparisonPeriodEnd, setComparisonPeriodEnd] = useState(() => `${new Date().getFullYear() - 1}-12-31`);
  const [comparison, setComparison] = useState<Record<string, unknown>[]>([]);

  const notify = useCallback((text: string, kind: Toast["kind"] = "success") => {
    setToast({ text, kind }); window.setTimeout(() => setToast(null), 3800);
  }, []);
  const request = useCallback(<T,>(path: string, options?: RequestInit) => api<T>(path, token, options), [token]);
  const hasUser = Boolean(token && user);
  const activeCompany = companies.find(c => c.id === activeCompanyId) || sharedCompanies.find(c => c.id === activeCompanyId) || null;
  const isPrivate = activeCompany?.scope !== "SHARED";
  const currentReports = reportData?.companyId === activeCompany?.id ? reportData : null;
  const currentAnnualData = annualData?.companyId === activeCompany?.id ? annualData : null;
  const metricKey = `${activeCompany?.id}:${analysisFrequency}`;
  const forecastKey = `${metricKey}:${forecastTarget}`;
  const historyKey = `${forecastKey}:${reportRefresh}`;
  const currentHistory = historyResult?.key === historyKey ? historyResult : null;
  const analysisHistory = currentHistory?.points ?? NO_HISTORY;
  const forecast = storedForecast?.key === forecastKey ? storedForecast.result : null;
  const setForecast = (result: Forecast | null) => setStoredForecast(result ? { key: forecastKey, result } : null);
  const analysisOpen = page === "analysis";
  const reports = currentReports?.reports ?? NO_REPORTS;
  const metrics = metricData?.key === metricKey ? metricData.metrics : NO_METRICS;
  const revenueHistory = currentAnnualData?.points ?? NO_HISTORY;
  const latestApprovedRevenue = (analysisFrequency === "ANNUAL" ? revenueHistory : forecastTarget === "NET_REVENUE" ? analysisHistory : [])
    .filter(point => point.value != null).at(-1);
  const requestAccount = (mode: "login" | "register" = "login") => { setAuthInitialMode(mode); setAuthOpen(true); };

  const signIn = async (email: string, password: string) => {
    const data = await api<{ access_token: string }>("/auth/login", null, jsonBody({ email, password }));
    localStorage.setItem("finsight_token", data.access_token); setToken(data.access_token);
    const me = await api<User>("/auth/me", data.access_token); setUser(me); setAuthOpen(false);
  };
  const signOut = () => {
    localStorage.removeItem("finsight_token");
    setToken(null); setUser(null); setIsAdmin(false); setCompanies([]);
    setReviewReport(null); setReviewCompany(null); setReviewItems([]);
    if (!companyRouteId()) setPage("overview");
  };

  useEffect(() => {
    const followRoute = () => {
      const id = companyRouteId();
      if (id) setActiveCompanyId(id);
      setPage(id ? "company" : "companies");
      setSearch(""); setMobileNav(false);
    };
    window.addEventListener("hashchange", followRoute);
    return () => window.removeEventListener("hashchange", followRoute);
  }, []);

  useEffect(() => {
    if (!token) return;
    let alive = true;
    api<User>("/auth/me", token).then(value => { if (alive) setUser(value); }).catch(() => { if (alive) signOut(); });
    return () => { alive = false; };
  }, [token]);

  const loadCompanies = useCallback(async (signal?: AbortSignal) => {
    try {
      const shared = await request<Company[]>("/companies/", { signal });
      let mine: Company[] = [];
      if (token) { try { mine = await request<Company[]>("/my/companies/", { signal }); } catch { mine = []; } }
      if (signal?.aborted) return;
      setCompanies(mine.map(c => ({ ...c, scope: "PRIVATE" })));
      setSharedCompanies(shared.map(c => ({ ...c, scope: "SHARED" })));
      const union = [...mine.map(c => ({ ...c, scope: "PRIVATE" as const })), ...shared.map(c => ({ ...c, scope: "SHARED" as const }))];
      setActiveCompanyId(current => companyRouteId() || (union.some(c => c.id === current) ? current : union[0]?.id || ""));
    } catch (e) {
      if (!signal?.aborted) notify(e instanceof Error ? e.message : "Không tải được doanh nghiệp", "error");
    } finally {
      if (!signal?.aborted) setCompaniesLoaded(true);
    }
  }, [request, token, notify]);

  useEffect(() => {
    const controller = new AbortController();
    setCompaniesLoaded(false);
    void loadCompanies(controller.signal);
    return () => controller.abort();
  }, [loadCompanies]);
  useEffect(() => {
    if (!activeCompany || (isPrivate && !token)) return;
    const companyId = activeCompany.id;
    const controller = new AbortController();
    const path = isPrivate ? `/my/companies/${companyId}/reports` : `/companies/${companyId}/reports`;
    let timer: number | undefined;
    let shouldPoll = false;

    const refreshReports = async () => {
      try {
        const rows = await request<Report[]>(path, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setReportData({ companyId, reports: rows, error: "" });
        shouldPoll = rows.some(row => ["UPLOADED", "QUEUED", "PROCESSING"].includes(row.status));
      } catch (e) {
        if (controller.signal.aborted) return;
        const error = e instanceof Error ? e.message : "Không tải được báo cáo";
        setReportData(previous => ({
          companyId, error,
          reports: previous?.companyId === companyId ? previous.reports : [],
        }));
      } finally {
        if (shouldPoll && !controller.signal.aborted) timer = window.setTimeout(refreshReports, 4000);
      }
    };
    void refreshReports();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [activeCompany?.id, isPrivate, token, request, reportRefresh]);

  useEffect(() => {
    if (!activeCompany || (isPrivate && !token)) return;
    const companyId = activeCompany.id;
    const controller = new AbortController();
    const root = `/analytics/${companyId}/metrics`;
    const options = { signal: controller.signal };
    request<Metric[]>(`${root}?frequency=${analysisFrequency}`, options)
      .then(rows => { if (!controller.signal.aborted) setMetricData({ key: metricKey, metrics: rows, error: "" }); })
      .catch(e => {
        if (!controller.signal.aborted) setMetricData({ key: metricKey, metrics: [], error: e.message });
      });
    request<HistoricalPoint[]>(`/analytics/${companyId}/statements/NET_REVENUE?frequency=ANNUAL`, options)
      .then(points => {
        if (!controller.signal.aborted) setAnnualData({
          companyId, error: "",
          points: points.filter(point => point.value !== null && Number.isFinite(Number(point.value)))
            .sort((left, right) => left.period_end.localeCompare(right.period_end)),
        });
      })
      .catch(e => {
        if (!controller.signal.aborted) setAnnualData({ companyId, points: [], error: e.message });
      });
    return () => controller.abort();
  }, [activeCompany?.id, isPrivate, token, request, analysisFrequency, metricKey, reportRefresh]);

  useEffect(() => {
    if (!activeCompany || (isPrivate && !token)) return;
    const controller = new AbortController();
    const root = `/analytics/${activeCompany.id}`;
    request<HistoricalPoint[]>(`${root}/statements/${forecastTarget}?frequency=${analysisFrequency}`, { signal: controller.signal })
      .then(points => {
        if (!controller.signal.aborted) setHistoryResult({ key: historyKey, points });
      })
      .catch(error => {
        if (!controller.signal.aborted) setHistoryResult({
          key: historyKey, points: [], error: error instanceof Error ? error.message : "Không tải được lịch sử",
        });
      });
    return () => controller.abort();
  }, [activeCompany?.id, isPrivate, token, request, forecastTarget, analysisFrequency, historyKey, analysisOpen]);

  useEffect(() => {
    setForecastRuns([]);
    setSelectedForecastRunId("");
    const version = ++forecastRequest.current;
    if (!activeCompany || (isPrivate && !token)) return;
    const controller = new AbortController();
    const root = "/analytics/" + activeCompany.id;
    const params = new URLSearchParams({ frequency: analysisFrequency, code: forecastTarget });
    request<ForecastRun[]>(root + "/forecasts?" + params, { signal: controller.signal })
      .then(rows => {
        if (controller.signal.aborted) return;
        const runs = rows.filter(run => run.status === "COMPLETED");
        setForecastRuns(current => [...new Map([...runs, ...current].map(run => [run.id, run])).values()]
          .sort((left, right) => right.created_at.localeCompare(left.created_at)));
        if (version === forecastRequest.current) setSelectedForecastRunId(runs[0]?.id || "");
      })
      .catch(error => {
        if (!controller.signal.aborted) notify(error instanceof Error ? error.message : "Không tải được dự báo đã lưu", "error");
      });
    return () => controller.abort();
  }, [activeCompany?.id, isPrivate, token, request, forecastTarget, analysisFrequency, notify]);

  useEffect(() => {
    if (!analysisOpen || !activeCompany || (isPrivate && !token) || !selectedForecastRunId
      || !forecastRuns.some(run => run.id === selectedForecastRunId
        && run.frequency === analysisFrequency && run.target_metric_code === forecastTarget)) return;
    const version = forecastRequest.current;
    const controller = new AbortController();
    request<Forecast>("/analytics/" + activeCompany.id + "/forecasts/" + selectedForecastRunId, { signal: controller.signal })
      .then(result => {
        if (!controller.signal.aborted && version === forecastRequest.current) setStoredForecast({ key: forecastKey, result });
      })
      .catch(error => {
        if (!controller.signal.aborted && version === forecastRequest.current) notify(error.message, "error");
      });
    return () => controller.abort();
  }, [analysisOpen, activeCompany?.id, isPrivate, token, selectedForecastRunId, forecastRuns, forecastKey, reportRefresh, request, notify, analysisFrequency, forecastTarget]);

  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();
    request("/admin/sources", { signal: controller.signal })
      .then(() => { if (!controller.signal.aborted) setIsAdmin(true); })
      .catch(() => { if (!controller.signal.aborted) setIsAdmin(false); });
    return () => controller.abort();
  }, [token, request]);

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), 3800);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const pendingReports = useMemo(() => reports.filter(r => r.status === "REVIEW_REQUIRED"), [reports]);
  const filteredReports = useMemo(() => reports.filter(r => (reportTypeFilter === "ALL" || r.report_type === reportTypeFilter) && (!search || `${r.fiscal_year} ${r.report_type} ${r.status}`.toLowerCase().includes(search.toLowerCase()))), [reports, reportTypeFilter, search]);
  const metricByCode = useMemo(() => new Map(metrics.map(m => [m.metric_code, m])), [metrics]);
  const metricsInRange = useMemo(() => new Map(metrics
    .filter(metric => inDateRange(metric.period_end, analysisStart, analysisEnd))
    .map(metric => [metric.metric_code, metric])), [metrics, analysisStart, analysisEnd]);
  const metricNames: Record<string, string> = { NET_REVENUE: "Doanh thu thuần", CONSOLIDATED_NET_INCOME: "Lợi nhuận sau thuế hợp nhất", GROSS_PROFIT: "Lợi nhuận gộp", GROSS_PROFIT_MARGIN: "Biên lợi nhuận gộp", NET_PROFIT_MARGIN: "Biên lợi nhuận ròng", CURRENT_RATIO: "Khả năng thanh toán hiện hành", QUICK_RATIO: "Khả năng thanh toán nhanh", LIABILITIES_TO_EQUITY: "Nợ phải trả trên vốn chủ sở hữu", LIABILITIES_TO_ASSETS: "Nợ phải trả trên tổng tài sản", REVENUE_GROWTH: "Tăng trưởng doanh thu", NET_INCOME_GROWTH: "Tăng trưởng lợi nhuận", OPERATING_MARGIN: "Biên lợi nhuận hoạt động", INTEREST_COVERAGE: "Khả năng trả lãi vay", ASSET_TURNOVER: "Vòng quay tài sản", OPERATING_CASH_FLOW: "Lưu chuyển tiền từ hoạt động", FREE_CASH_FLOW: "Dòng tiền tự do", ROA: "Lợi nhuận trên tài sản (ROA)", ROE: "Lợi nhuận trên vốn chủ sở hữu (ROE)" };
  const availableMetricCodes = useMemo(() => [...new Set(metrics.map(metric => metric.metric_code))].sort((a, b) => (metricNames[a] || a).localeCompare(metricNames[b] || b, "vi")), [metrics]);
  const displayedMetricCode = availableMetricCodes.includes(selectedMetricCode) ? selectedMetricCode : availableMetricCodes[0] || selectedMetricCode;
  const selectedMetric = metricByCode.get(displayedMetricCode);
  const metricHistoryData = useMemo(() => {
    const rows = metrics.filter(metric => metric.metric_code === displayedMetricCode)
      .map(metric => ({ periodEnd: metric.period_end, value: numericValue(metric.value), metric: metric as Metric | null }));
    return withPeriodGaps(rows, analysisFrequency, periodEnd => ({ periodEnd, value: null, metric: null }))
      .filter(row => inDateRange(row.periodEnd, analysisStart, analysisEnd))
      .map(row => ({ ...row, label: dateText(row.periodEnd) }));
  }, [metrics, displayedMetricCode, analysisFrequency, analysisStart, analysisEnd]);
  const chartMetric = focusedMetric?.key === metricKey ? focusedMetric.metric : null;
  const showMetricDetails = (metric: Metric) => {
    setFocusedMetric({ key: metricKey, metric });
    requestAnimationFrame(() => document.getElementById("metric-detail")?.scrollIntoView({ block: "nearest" }));
  };
  const totalReports = reports.length;
  const completedReports = reports.filter(r => r.status === "COMPLETED").length;
  const latestPeriod = reports.map(r => r.period_end).filter(Boolean).sort().at(-1);

  const navigate = (target: Page) => {
    if (!hasUser && ["review", "assistant", "operations", "settings"].includes(target)) { requestAccount(); return; }
    if (target !== "company" && companyRouteId()) history.replaceState(null, "", window.location.pathname + window.location.search);
    setPage(target); setMobileNav(false); setSearch("");
    window.scrollTo(0, 0);
  };
  const openCompany = (companyId: string) => {
    window.location.hash = `/companies/${companyId}`;
    setActiveCompanyId(companyId);
    navigate("company");
  };
  const loadReview = async (report: Report) => {
    if (!activeCompany) return;
    if (!hasUser) { requestAccount(); return; }
    if (report.status !== "REVIEW_REQUIRED") {
      notify(report.status === "UPLOADED" || report.status === "PROCESSING"
        ? "Báo cáo vẫn đang được trích xuất. Báo cáo sẽ xuất hiện ở đây khi dữ liệu sẵn sàng."
        : "Báo cáo này hiện chưa ở trạng thái cần rà soát.", "error");
      return;
    }
    try {
      const itemsPath = activeCompany.scope === "SHARED"
        ? "/admin/reports/" + report.id + "/statement-items"
        : "/my/companies/" + activeCompany.id + "/reports/" + report.id + "/statement-items";
      const items = await request<StatementItem[]>(itemsPath);
      setReviewJobError("");
      if (activeCompany.scope !== "SHARED") {
        try {
          const processing = await request<{ error_message: string | null }>(`/my/companies/${activeCompany.id}/reports/${report.id}`);
          setReviewJobError(processing.error_message || "");
        } catch { /* Item list remains usable if status details are unavailable. */ }
      }
      setReviewReport(report); setReviewCompany(activeCompany); setReviewItems(items); navigate("review");
    } catch (e) { notify(e instanceof Error ? e.message : "Không tải được dữ liệu rà soát", "error"); }
  };
  const saveReviewValue = async (event: FormEvent) => {
    event.preventDefault();
    if (!editingValue || !reviewReport || reviewCompany?.scope !== "PRIVATE" || reviewBusy) return;
    const value = editingValue.value.trim().replace(",", ".");
    if (!/^-?\d{1,18}(?:\.\d{1,6})?$/.test(value)) {
      notify("Nhập số không có dấu phân cách hàng nghìn, ví dụ 12000 hoặc -500.25.", "error");
      return;
    }
    setReviewBusy(true);
    try {
      const row = await request<StatementItem>(
        `/my/companies/${reviewCompany.id}/reports/${reviewReport.id}/statement-items/${editingValue.item.id}`,
        { method: "PATCH", body: JSON.stringify({ value, value_status: "PRESENT" }) },
      );
      setReviewItems(items => items.map(item => item.id === row.id ? row : item));
      setEditingValue(null);
      notify("Đã lưu số liệu sửa. Khoản mục vẫn chờ duyệt.");
    } catch (e) {
      notify(e instanceof Error ? e.message : "Không thể lưu số liệu", "error");
    } finally {
      setReviewBusy(false);
    }
  };
  const addReviewItem = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!reviewReport || reviewCompany?.scope !== "PRIVATE" || reviewBusy) return;
    const fields = Object.fromEntries(new FormData(event.currentTarget));
    const value = String(fields.value).trim().replace(",", ".");
    if (!/^-?\d{1,18}(?:\.\d{1,6})?$/.test(value)) {
      notify("Nhập số không có dấu phân cách hàng nghìn, ví dụ 12000 hoặc -500.25.", "error");
      return;
    }
    setReviewBusy(true);
    try {
      const row = await request<StatementItem>(
        `/my/companies/${reviewCompany.id}/reports/${reviewReport.id}/statement-items`,
        jsonBody({ ...fields, value, raw_value_text: String(fields.value).trim() }),
      );
      setReviewItems(items => [...items, row]);
      setAddingItem(false);
      notify("Đã thêm khoản mục vào danh sách chờ duyệt.");
    } catch (e) {
      notify(e instanceof Error ? e.message : "Không thể thêm khoản mục", "error");
    } finally {
      setReviewBusy(false);
    }
  };
  const decideItem = async (item: StatementItem, decision: "APPROVED" | "REJECTED") => {
    if (!reviewCompany || !reviewReport || reviewBusy) return;
    setReviewBusy(true);
    try {
      const reviewPath = reviewCompany.scope === "SHARED"
        ? "/admin/reports/" + reviewReport.id + "/statement-items/" + item.id + "/review"
        : "/my/companies/" + reviewCompany.id + "/reports/" + reviewReport.id + "/statement-items/" + item.id + "/review";
      const updated = await request<StatementItem>(reviewPath, jsonBody({ review_status: decision }));
      setReviewItems(list => list.map(i => i.id === item.id ? updated : i));
      setReportRefresh(version => version + 1);
      notify(decision === "APPROVED" ? "Đã xác nhận khoản mục" : "Đã loại khoản mục");
    } catch (e) { notify(e instanceof Error ? e.message : "Không thể cập nhật", "error"); }
    finally { setReviewBusy(false); }
  };
  const decideAllItems = async (decision: "APPROVED" | "REJECTED") => {
    if (!reviewCompany || !reviewReport || reviewBusy) return;
    const pending = reviewItems.filter(item => item.review_status === "PENDING_REVIEW");
    if (!pending.length) { notify("Không còn khoản mục chờ duyệt", "error"); return; }
    const action = decision === "APPROVED" ? "duyệt" : "không duyệt";
    if (!window.confirm(`Bạn muốn ${action} toàn bộ ${pending.length} khoản mục đang chờ?`)) return;

    setReviewBusy(true);
    let updatedCount = 0;
    try {
      for (const item of pending) {
        const reviewPath = reviewCompany.scope === "SHARED"
          ? "/admin/reports/" + reviewReport.id + "/statement-items/" + item.id + "/review"
          : "/my/companies/" + reviewCompany.id + "/reports/" + reviewReport.id + "/statement-items/" + item.id + "/review";
        const updated = await request<StatementItem>(reviewPath, jsonBody({ review_status: decision }));
        setReviewItems(list => list.map(current => current.id === item.id ? updated : current));
        updatedCount += 1;
      }
      setReportRefresh(version => version + 1);
      notify(decision === "APPROVED"
        ? `Đã duyệt ${updatedCount} khoản mục`
        : `Đã không duyệt ${updatedCount} khoản mục`);
    } catch (e) {
      setReportRefresh(version => version + 1);
      const reason = e instanceof Error ? e.message : "Lỗi không xác định";
      notify(`Đã xử lý ${updatedCount}/${pending.length}; phần còn lại chưa thay đổi. ${reason}`, "error");
    } finally { setReviewBusy(false); }
  };
  const openReportSource = async (reportId: string, sourcePage?: number | null, company = activeCompany) => {
    if (!company) return;
    const preview = window.open("about:blank", "_blank");
    if (!preview) { notify("Trình duyệt đang chặn cửa sổ xem báo cáo. Hãy cho phép mở cửa sổ mới.", "error"); return; }
    preview.opener = null;
    const path = `/analytics/${company.id}/reports/${reportId}/file`;
    try {
      const file = await request<Blob>(path);
      const objectUrl = URL.createObjectURL(file);
      preview.location.href = file.type === "application/pdf" ? pdfSourceAddress(objectUrl, sourcePage) : objectUrl;
      window.setTimeout(() => URL.revokeObjectURL(objectUrl), 60_000);
    } catch (e) {
      preview.close();
      notify(e instanceof Error ? e.message : "Không mở được tệp báo cáo", "error");
    }
  };
  const viewReportFile = (report: Report, company = activeCompany) => openReportSource(report.id, null, company);
  const calculateMetrics = async (report: Report) => {
    if (!activeCompany) return;
    if (!hasUser) { requestAccount(); return; }
    setBusy(true);
    try {
      const calculatePath = activeCompany.scope === "SHARED"
        ? "/admin/reports/" + report.id + "/metrics"
        : "/my/companies/" + activeCompany.id + "/reports/" + report.id + "/metrics";
      await request(calculatePath, { method: "POST" });
      setReportRefresh(version => version + 1);
      notify("Các chỉ số đã được tính toán");
      if (page !== "company") navigate("analysis");
    } catch (e) { notify(e instanceof Error ? e.message : "Chưa thể tính chỉ số", "error"); }
    finally { setBusy(false); }
  };
  const createForecast = async () => {
    if (!activeCompany) return;
    if (!hasUser) { requestAccount(); return; }
    setBusy(true); selectForecastRun("");
    const currentRequest = forecastRequest.current;
    try {
      const result = await request<Forecast>(`/analytics/${activeCompany.id}/forecasts?frequency=${analysisFrequency}&code=${forecastTarget}&horizon_periods=${forecastHorizon}`, { method: "POST" });
      if (currentRequest !== forecastRequest.current) return;
      setForecast(result);
      if (result.run) {
        setSelectedForecastRunId(result.run.id);
        setForecastRuns(runs => [result.run!, ...runs.filter(run => run.id !== result.run!.id)]);
      }
      if (result.run) notify("Dự báo đã sẵn sàng");
      else if (result.warning) notify(result.warning, "error");
    } catch (e) { notify(e instanceof Error ? e.message : "Không tạo được dự báo", "error"); }
    finally { setBusy(false); }
  };
  const selectForecastRun = (runId: string) => {
    forecastRequest.current += 1;
    setForecast(null);
    setSelectedForecastRunId(runId);
  };
  const suggestReportDates = (form: HTMLFormElement) => {
    const fields = new FormData(form);
    const year = Number(fields.get("fiscal_year"));
    const kind = fields.get("report_type");
    const quarter = Number(fields.get("fiscal_quarter"));
    if (!Number.isInteger(year) || year < 1900 || year > 2100) return;
    const start = form.elements.namedItem("period_start") as HTMLInputElement;
    const end = form.elements.namedItem("period_end") as HTMLInputElement;
    if (kind === "QUARTERLY" && !quarter) {
      if (!start.dataset.edited) start.value = "";
      if (!end.dataset.edited) end.value = "";
      return;
    }
    const endMonth = kind === "QUARTERLY" ? quarter * 3 : kind === "INTERIM" ? 6 : 12;
    const startMonth = kind === "QUARTERLY" ? endMonth - 2 : 1;
    const endDay = new Date(Date.UTC(year, endMonth, 0)).getUTCDate();
    if (!start.dataset.edited) start.value = `${year}-${String(startMonth).padStart(2, "0")}-01`;
    if (!end.dataset.edited) end.value = `${year}-${String(endMonth).padStart(2, "0")}-${endDay}`;
  };
  const uploadReport = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault(); if (!activeCompany) return;
    if (!hasUser) { requestAccount("register"); return; }
    const form = event.currentTarget; const fd = new FormData(form);
    const file = fd.get("file") as File;
    if (!file) return;
    fd.delete("file");
    const query = new URLSearchParams();
    fd.forEach((value, key) => {
      const text = String(value);
      if (text.trim()) query.set(key, text);
    });
    const body = new FormData(); body.append("file", file);
    query.forEach((value, key) => body.append(key, value));
    setBusy(true);
    try {
      const result = await request<{ message: string; job_status?: string }>(`/my/companies/${activeCompany.id}/reports`, { method: "POST", body });
      notify(result.job_status === "REVIEW_REQUIRED"
        ? "Báo cáo đã sẵn sàng để rà soát."
        : "Đã tải báo cáo. FinSight đang đưa tệp vào hàng đợi trích xuất.");
      setModal(null); setUploadFileName("");
      if (page !== "company") navigate("reports");
      setReportRefresh(version => version + 1);
    } catch (e) { notify(e instanceof Error ? e.message : "Không tải được báo cáo", "error"); }
    finally { setBusy(false); }
  };
  const showExtractionError = async (report: Report) => {
    if (!activeCompany || activeCompany.scope !== "PRIVATE" || !hasUser) return;
    try {
      const status = await request<{ error_message: string | null }>(
        `/my/companies/${activeCompany.id}/reports/${report.id}`,
      );
      setExtractionError({
        year: report.fiscal_year,
        message: status.error_message || "Worker chưa ghi nhận nguyên nhân. Bạn có thể thử trích xuất lại.",
      });
    } catch (e) {
      notify(e instanceof Error ? e.message : "Không tải được chi tiết lỗi", "error");
    }
  };
  const retryReport = async (report: Report) => {
    if (!activeCompany || activeCompany.scope === "SHARED") return;
    setBusy(true);
    try {
      await request(`/my/companies/${activeCompany.id}/reports/${report.id}/retry`, { method: "POST" });
      setReportRefresh(version => version + 1);
      if (reviewReport?.id === report.id) {
        setReviewReport(null); setReviewCompany(null); setReviewItems([]); setPage("reports");
      }
      notify("Đã xếp báo cáo vào hàng đợi trích xuất lại.");
    } catch (e) { notify(e instanceof Error ? e.message : "Không thể chạy lại trích xuất", "error"); }
    finally { setBusy(false); }
  };
  const clearAllReviewItems = async () => {
    if (!reviewCompany || reviewCompany.scope === "SHARED" || !reviewReport || reviewBusy) return;
    if (!reviewItems.length || reviewItems.some(item => item.review_status !== "PENDING_REVIEW")) {
      notify("Chỉ có thể xóa khi mọi khoản mục đều đang chờ duyệt.", "error");
      return;
    }
    if (!window.confirm(`Xóa ${reviewItems.length} khoản mục đã trích xuất? Tệp PDF vẫn được giữ và bạn có thể chạy lại trích xuất.`)) return;
    setReviewBusy(true);
    try {
      const result = await request<{ deleted_count: number }>(
        `/my/companies/${reviewCompany.id}/reports/${reviewReport.id}/statement-items`,
        { method: "DELETE" },
      );
      setReportRefresh(version => version + 1);
      setReviewReport(null); setReviewCompany(null); setReviewItems([]); setPage("reports");
      notify(`Đã xóa ${result.deleted_count} khoản mục. Tệp PDF vẫn còn; bạn có thể thử trích xuất lại.`);
    } catch (e) { notify(e instanceof Error ? e.message : "Không xóa được khoản mục", "error"); }
    finally { setReviewBusy(false); }
  };
  const createCompany = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault(); if (!hasUser) { requestAccount("register"); return; }
    const fd = new FormData(event.currentTarget);
    const payload = Object.fromEntries([...fd.entries()].filter(([, value]) => String(value).trim() !== ""));
    try {
      const company = await request<Company>("/my/companies/", jsonBody(payload));
      notify("Doanh nghiệp riêng đã được tạo"); setModal(null); await loadCompanies(); openCompany(company.id);
    } catch (e) { notify(e instanceof Error ? e.message : "Không tạo được doanh nghiệp", "error"); }
  };
  const downloadExport = async (extension: "csv" | "xlsx") => {
    if (!activeCompany) return;
    if (!hasUser) { requestAccount(); return; }
    try {
      const blob = await request<Blob>(`/analytics/${activeCompany.id}/metrics.${extension}`);
      const url = URL.createObjectURL(blob); const a = document.createElement("a"); a.href = url; a.download = `finsight-metrics.${extension}`; a.click(); URL.revokeObjectURL(url);
    } catch (e) { notify(e instanceof Error ? e.message : "Không thể tải tệp", "error"); }
  };
  const compareNow = async () => {
    if (selectedShared.length < 2) return;
    const params = new URLSearchParams({ metric_code: comparisonMetricCode, period_end: comparisonPeriodEnd });
    selectedShared.forEach(id => params.append("company_ids", id));
    try { setComparison(await request<Record<string, unknown>[]>(`/companies/compare?${params.toString()}`)); }
    catch (e) { notify(e instanceof Error ? e.message : "Không thể so sánh", "error"); }
  };

  if (authOpen) return <AuthScreen onLogin={signIn} onBack={() => setAuthOpen(false)} initialMode={authInitialMode}/>;

  const title = page === "company" && activeCompany ? activeCompany.name : titles[page];
  const revenueData = revenueHistory.map(point => ({ ...point, label: new Date(point.period_end).getFullYear(), value: Number(point.value) }));
  const chartData = revenueData;
  const statementHistory = forecast?.run && forecast.history.length ? forecast.history : analysisHistory;
  const forecastUnit = statementHistory.find(point => point.unit)?.unit || "";
  const historicalEnd = statementHistory.at(-1)?.period_end;
  const prior = new Map(statementHistory.map(point => [point.period_end, point]));
  const future = new Map(forecast?.points.map(point => [point.forecast_period_end, point]));
  const actuals = new Map(forecast?.actuals?.map(point => [point.period_end, point]));
  const analysisChartData = [...new Set([...prior.keys(), ...future.keys()])].sort()
    .filter(periodEnd => inDateRange(periodEnd, analysisStart, analysisEnd))
    .map(periodEnd => {
      const history = prior.get(periodEnd);
      const prediction = future.get(periodEnd);
      const actual = actuals.get(periodEnd);
      const plotInSameUnit = !history?.unit || history.unit === forecastUnit;
      const anchor = future.size > 0 && periodEnd === historicalEnd && plotInSameUnit ? numericValue(history?.value) : null;
      const [year, month] = periodEnd.split("-").map(Number);
      return {
        periodEnd,
        label: analysisFrequency === "QUARTERLY" ? "Q" + Math.ceil(month / 3) + " " + year : String(year),
        actualValue: history && plotInSameUnit ? numericValue(history.value)
          : actual?.actual_unit === forecastUnit ? numericValue(actual?.actual_value) : null,
        predictedValue: numericValue(prediction?.predicted_value) ?? anchor,
        range: forecastValueRange(prediction?.lower_bound, prediction?.upper_bound),
        isForecast: Boolean(prediction),
        source: history ?? actual,
      };
    });

  const forecastAxis = forecastAxisScale(analysisChartData.flatMap(row => [
    row.actualValue, row.predictedValue, ...(row.range ?? []),
  ]), forecastUnit);
  const hasForecast = analysisChartData.some(row => row.isForecast && row.predictedValue != null);
  const hasForecastRange = analysisChartData.some(row => row.range != null);
  const displayForecast = (value: number) => formatForecastValue(value, forecastAxis.scale);
  const showForecastValue = (value: string | number | null | undefined) => {
    const number = numericValue(value);
    return number === null ? "—" : displayForecast(number);
  };

  return <div className="app-shell">
    <aside className={`sidebar ${mobileNav ? "sidebar-open" : ""}`}>
      <div className="sidebar-brand-row"><a className="brand" onClick={() => navigate("overview")}><span className="brand-mark"><Activity size={17}/></span>fin<span>sight</span></a><button className="icon-button mobile-close" onClick={() => setMobileNav(false)}><X size={18}/></button></div>
      <div className="workspace-switch"><div className="workspace-avatar">FS</div><div className="workspace-text"><b>{hasUser ? "FinSight Studio" : "FinSight Khám phá"}</b><span>{hasUser ? "Không gian cá nhân" : "Dữ liệu doanh nghiệp chia sẻ"}</span></div><ChevronDown size={15}/></div>
      <div className="nav-label">KHÔNG GIAN</div>
      <nav>{(hasUser ? navMain : navMain.filter(item => item.id !== "review")).map(item => <NavItem key={item.id} item={item} active={page === item.id || (page === "company" && item.id === "companies")} onClick={() => navigate(item.id)} badge={item.id === "review" && pendingReports.length ? String(pendingReports.length) : undefined}/>)}</nav>
      <div className="nav-label nav-spaced">HIỂU SÂU HƠN</div>
      <nav>{(hasUser ? navInsights : navInsights.filter(item => item.id !== "assistant")).map(item => <NavItem key={item.id} item={item} active={page === item.id} onClick={() => navigate(item.id)}/>)}</nav>
      {isAdmin && <><div className="nav-label nav-spaced">QUẢN TRỊ</div><nav><NavItem item={{ id: "operations", label: "Vận hành & đồng bộ", icon: Settings2 }} active={page === "operations"} onClick={() => navigate("operations")}/></nav></>}
      <div className="sidebar-bottom"><div className="help-card"><div className="help-spark"><Sparkles size={15}/></div><b>Có một câu hỏi?</b><span>FinSight có thể cùng bạn tìm câu trả lời.</span><button onClick={() => navigate("assistant")}>Trò chuyện <ArrowRight size={14}/></button></div><button className={`sidebar-link ${page === "settings" ? "nav-active" : ""}`} onClick={() => navigate("settings")}><Settings2 size={17}/> Cài đặt</button><button className="profile-card" onClick={() => hasUser ? navigate("settings") : requestAccount("login")}><span className="avatar">{user?.email?.slice(0, 1).toUpperCase() || "G"}</span><span className="profile-meta"><b>{user?.email?.split("@")[0] || "Khách"}</b><small>{user?.email || "Khám phá dữ liệu chia sẻ"}</small></span>{hasUser ? <MoreHorizontal size={18}/> : <ArrowRight size={16}/>}</button></div>
    </aside>

    <main className="main-shell">
      <header className="topbar"><button className="icon-button mobile-menu" onClick={() => setMobileNav(true)}><Menu size={20}/></button><div className="breadcrumb"><span>FinSight</span><ChevronRight size={14}/><b>{title}</b></div><div className="topbar-actions"><label className="search-box"><Search size={16}/><input value={search} onChange={e => setSearch(e.target.value)} placeholder="Tìm báo cáo, kỳ..."/><kbd>⌘ K</kbd></label><button className="icon-button notification-button" title="Thông báo"><Bell size={18}/><i/></button><span className="top-divider"/>{hasUser ? <button className="top-user" onClick={() => navigate("settings")}><span className="avatar avatar-small">{user?.email?.slice(0, 1).toUpperCase()}</span><ChevronDown size={14}/></button> : <div className="guest-actions"><button className="button button-outline button-small" onClick={() => requestAccount("login")}>Đăng nhập</button><button className="button button-forest button-small" onClick={() => requestAccount("register")}>Tạo tài khoản</button></div>}</div></header>

      <div className="content-area">
        {page === "overview" && <>
          <div className="page-heading"><div><div className="eyebrow"><span/> {new Date().toLocaleDateString("vi-VN", { weekday: "long", day: "2-digit", month: "long", year: "numeric" }).toUpperCase()}</div><h1>Chào buổi sáng, {user?.email?.split("@")[0] || "bạn"}. <span className="heading-soft">Mọi thứ đang rõ dần.</span></h1><p className="muted">Đây là bức tranh tài chính của {activeCompany?.name || "doanh nghiệp bạn đang theo dõi"}.</p></div><div className="overview-actions"><CompanyPicker companies={[...companies, ...sharedCompanies]} value={activeCompanyId} onChange={setActiveCompanyId}/><button className="button button-forest" onClick={() => !hasUser ? requestAccount("register") : activeCompany?.scope === "PRIVATE" ? setModal("upload") : navigate("companies")} disabled={hasUser && !activeCompany}>{!hasUser ? <><Upload size={15}/> Tải báo cáo</> : activeCompany?.scope === "PRIVATE" ? <><Upload size={15}/> Tải báo cáo</> : <><Plus size={15}/> Tạo doanh nghiệp riêng</>}</button></div></div>
          <section className="hero-panel"><div className="hero-copy"><div className="hero-chip"><Sparkles size={13}/> NHỊP ĐIỆU TÀI CHÍNH</div><h2>Mỗi con số<br/>kể một câu chuyện.</h2><p>Theo dõi điều đang chuyển động — và điều đáng để bạn nhìn kỹ hơn.</p><button className="button button-white" onClick={() => navigate("analysis")}>Mở phân tích <ArrowRight size={16}/></button></div><div className="hero-visual"><div className="hero-orb orb-a"/><div className="hero-orb orb-b"/><div className="hero-grid"/><div className="hero-graph"><div className="graph-top"><span>DOANH THU THUẦN</span><span>{revenueData.length ? `${revenueData.at(-1)?.label}` : "—"}</span></div><div className="graph-number">{revenueData.length ? money(revenueData.at(-1)?.value) : "Chưa có dữ liệu"}<span>{revenueData.at(-1)?.unit || ""}</span></div><div className="mini-wave"><svg viewBox="0 0 420 110" preserveAspectRatio="none"><path d="M0,88 C32,80 42,52 70,64 S110,90 136,54 S182,69 205,45 S253,59 278,28 S320,53 346,21 S390,30 420,8"/><path className="wave-fill" d="M0,88 C32,80 42,52 70,64 S110,90 136,54 S182,69 205,45 S253,59 278,28 S320,53 346,21 S390,30 420,8 L420,110 L0,110Z"/></svg></div><div className="graph-axis"><span>LỊCH SỬ</span><span>GIAI ĐOẠN TIẾP THEO →</span></div></div><span className="hero-caption">Một góc nhìn rõ ràng hơn bắt đầu từ câu hỏi đúng.</span></div></section>
          <section className="stat-grid"><StatCard label="Báo cáo trong hệ thống" value={totalReports} meta={`${completedReports} báo cáo đã hoàn tất`} icon={FileBarChart2} tone="sage"/><StatCard label="Chờ bạn xem lại" value={pendingReports.length} meta="Khoản mục cần xác nhận" icon={FileClock} tone="peach" action={() => navigate("review")}/><StatCard label="Kỳ báo cáo mới nhất" value={latestPeriod ? new Date(latestPeriod).getFullYear() : "—"} meta={activeCompany?.ticker_symbol ? `${activeCompany.ticker_symbol} · ${activeCompany.scope === "SHARED" ? "Dữ liệu chung" : "Không gian riêng"}` : "Chọn doanh nghiệp để bắt đầu"} icon={Layers3} tone="lavender"/><StatCard label="Doanh nghiệp" value={companies.length + sharedCompanies.length} meta={`${companies.length} riêng · ${sharedCompanies.length} dữ liệu chung`} icon={Building2} tone="mint" action={() => navigate("companies")}/></section>
          <div className="dashboard-grid"><section className="panel revenue-panel"><div className="panel-head"><div><div className="section-kicker">NHỊP ĐIỆU TÀI CHÍNH</div><h3>Doanh thu qua các năm</h3><p className="muted">Số liệu đã duyệt từ báo cáo thường niên</p></div><button className="select-button" onClick={() => navigate("analysis")}>Hằng năm <ChevronDown size={14}/></button></div>{chartData.length ? <div className="chart-wrap"><ResponsiveContainer width="100%" height="100%"><AreaChart data={chartData} margin={{ top: 10, right: 6, left: -22, bottom: 0 }}><defs><linearGradient id="greenFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#548f74" stopOpacity={0.2}/><stop offset="100%" stopColor="#548f74" stopOpacity={0.015}/></linearGradient></defs><CartesianGrid stroke="#eef0eb" vertical={false}/><XAxis dataKey="label" axisLine={false} tickLine={false} tick={{ fill: "#969b94", fontSize: 11 }}/><YAxis axisLine={false} tickLine={false} tick={{ fill: "#969b94", fontSize: 11 }} tickFormatter={v => money(v, 0)}/><Tooltip formatter={(value: number, _name: string, { payload }) => [`${money(value)} ${payload?.unit || ""}`, "Doanh thu"]} labelFormatter={label => `Năm ${label}`} contentStyle={{ border: "1px solid #e8ebe4", borderRadius: 14, boxShadow: "0 12px 36px #182b1a12" }}/><Area type="monotone" dataKey="value" stroke="#4e8a6d" strokeWidth={2.5} fill="url(#greenFill)" activeDot={{ r: 5, fill: "#4e8a6d", stroke: "white", strokeWidth: 3 }}/></AreaChart></ResponsiveContainer></div> : <EmptyChart onClick={() => navigate("reports")}/>}<div className="chart-foot"><span><i className="legend-dot"/> Doanh thu thuần</span><span>Chỉ hiển thị kỳ đã duyệt</span></div></section>
            <section className="panel insights-panel"><div className="panel-head"><div><div className="section-kicker">ĐIỀU ĐÁNG CHÚ Ý</div><h3>Những gì đang mở ra</h3></div><Sparkles className="panel-spark" size={19}/></div><div className="insight-list"><Insight icon={Activity} tint="sage" title={metrics.length ? `${metrics.length} chỉ số đã sẵn sàng` : "Bắt đầu từ dữ liệu đã duyệt"} text={metrics.length ? "Các kết quả phân tích được lưu theo từng báo cáo." : "Khi báo cáo được rà soát, FinSight có thể giúp bạn nhìn thấy các tỷ số quan trọng."}/><Insight icon={ShieldCheck} tint="peach" title={pendingReports.length ? `${pendingReports.length} báo cáo cần bạn xem qua` : "Dữ liệu có quy trình xác nhận"} text={pendingReports.length ? "Một lượt rà soát nhanh giúp các phép tính có cơ sở đáng tin hơn." : "Các khoản mục đều đi qua bước xác nhận trước khi dùng để phân tích."}/><Insight icon={WandSparkles} tint="lavender" title="Dự báo luôn đi cùng bối cảnh" text="Mỗi ước tính được hiển thị kèm sai số kiểm tra và ghi chú giới hạn."/></div><button className="text-link" onClick={() => navigate("assistant")}>Hỏi FinSight về dữ liệu <ArrowRight size={15}/></button></section></div>
          <section className="panel recent-panel"><div className="panel-head"><div><div className="section-kicker">DÒNG THỜI GIAN</div><h3>Báo cáo gần đây</h3></div><button className="text-link" onClick={() => navigate("reports")}>Tất cả báo cáo <ArrowRight size={15}/></button></div><ReportTable reports={reports.slice(0, 5)} onReview={loadReview} onCalculate={calculateMetrics} onView={viewReportFile} onRetry={retryReport} onFailure={showExtractionError} busy={busy} canRetryReports={activeCompany?.scope !== "SHARED"} canManageReports={activeCompany?.scope !== "SHARED" || isAdmin}/></section>
        </>}

        {page === "companies" && <><PageIntro kicker="DANH MỤC CỦA BẠN" title="Doanh nghiệp, theo cách bạn nhìn." subtitle="Quản lý dữ liệu riêng và khám phá những hồ sơ doanh nghiệp đã được chia sẻ." action={<button className="button button-forest" onClick={() => hasUser ? setModal("company") : requestAccount("register")}><Plus size={16}/> Thêm doanh nghiệp</button>}/><div className="company-section-title"><div><h3>Không gian riêng</h3><p>Dữ liệu chỉ bạn mới xem được</p></div><span>{companies.length} doanh nghiệp</span></div>{companies.length ? <div className="company-grid">{companies.map((company, i) => <CompanyCard key={company.id} company={company} index={i} active={company.id === activeCompanyId} onSelect={() => openCompany(company.id)}/>)}</div> : <EmptyState icon={Building2} title="Không gian riêng của bạn đang trống" text="Tạo hồ sơ doanh nghiệp để bắt đầu tải báo cáo và theo dõi các chỉ số." action={<button className="button button-forest" onClick={() => setModal("company")}><Plus size={16}/> Tạo doanh nghiệp</button>}/>}<div className="company-section-title shared-title"><div><h3>Hồ sơ được chia sẻ</h3><p>Cùng khám phá dữ liệu từ cộng đồng FinSight</p></div><span>{sharedCompanies.length} doanh nghiệp</span></div>{sharedCompanies.length ? <div className="company-grid">{sharedCompanies.map((company, i) => <CompanyCard key={company.id} company={company} index={i + companies.length} active={company.id === activeCompanyId} onSelect={() => openCompany(company.id)}/>)}</div> : <EmptyState icon={Globe2} title="Chưa có hồ sơ dùng chung" text="Khi có dữ liệu công khai mới, hồ sơ sẽ xuất hiện tại đây."/>}</>}

        {page === "company" && <div className="company-detail">
          <button className="text-link company-back" onClick={() => navigate("companies")}><ChevronLeft size={17}/> Tất cả doanh nghiệp</button>
          {activeCompany ? <>
            <section className="panel company-profile">
              <div className="company-profile-identity">
                <span className="company-monogram" aria-hidden="true">{activeCompany.ticker_symbol || <Building2 size={25}/>}</span>
                <div>
                  <div className="company-profile-scope">{isPrivate ? "Doanh nghiệp riêng" : "Doanh nghiệp chia sẻ"}</div>
                  <h1>{activeCompany.name}</h1>
                  {(activeCompany.industry || activeCompany.country_code) && <p>{[activeCompany.industry, activeCompany.country_code === "VN" ? "Việt Nam" : activeCompany.country_code].filter(Boolean).join(" · ")}</p>}
                </div>
              </div>
              <div className="company-profile-actions">
                <button className="button button-outline" onClick={() => navigate("analysis")}><Activity size={16}/> Phân tích & dự báo</button>
                {isPrivate && hasUser && <button className="button button-forest" onClick={() => setModal("upload")}><Upload size={16}/> Tải báo cáo</button>}
              </div>
            </section>
            <section className="panel company-detail-panel" aria-labelledby="company-reports">
              <div className="panel-head"><div><h3 id="company-reports">Báo cáo tài chính</h3><p className="muted">{currentReports && !currentReports.error ? `${reports.length} báo cáo` : "Theo dõi báo cáo theo kỳ và trạng thái xử lý"}</p></div></div>
              {!currentReports ? <p className="company-data-message" role="status">Đang tải báo cáo…</p> : <>
                {currentReports.error && <div className="company-data-message" role="alert">{currentReports.error} <button className="text-link" onClick={() => setReportRefresh(version => version + 1)}>Tải lại</button></div>}
                {(!currentReports.error || reports.length > 0) && <ReportTable reports={reports} onReview={loadReview} onCalculate={calculateMetrics} onView={viewReportFile} onRetry={retryReport} onFailure={showExtractionError} busy={busy} canRetryReports={isPrivate} canManageReports={isPrivate || isAdmin} emptyText={isPrivate ? "Tải một báo cáo PDF để bắt đầu trích xuất và phân tích." : "Chưa có báo cáo được chia sẻ cho doanh nghiệp này."}/>}
              </>}
            </section>
            <section className="panel company-detail-panel" aria-labelledby="company-metrics">
              <div className="panel-head">
                <div><h3 id="company-metrics">Chỉ số tài chính</h3><p className="muted">Kết quả đã tính gần nhất của từng chỉ số</p></div>
                <label className="company-metric-frequency">Kỳ báo cáo <select className="select-button" value={analysisFrequency} onChange={event => setAnalysisFrequency(event.target.value as Frequency)}><option value="ANNUAL">Hằng năm</option><option value="QUARTERLY">Hằng quý</option></select></label>
              </div>
              {metricData?.key !== metricKey ? <p className="company-data-message" role="status">Đang tải chỉ số…</p> : metricData.error ? <p className="company-data-message" role="alert">{metricData.error}</p> :
                metrics.some(metric => metric.value !== null) ? <div className="company-metrics">
                  {[...new Map(metrics.filter(metric => metric.value !== null)
                    .sort((left, right) => left.period_end.localeCompare(right.period_end))
                    .map(metric => [metric.metric_code, metric])).values()].map(metric => (
                      <div key={metric.metric_code}><span>{metricNames[metric.metric_code] || metric.metric_code}</span><strong>{money(metric.value)} <small>{metric.unit}</small></strong><small>{dateText(metric.period_end)}</small></div>
                    ))}
                </div> : <p className="company-data-message">Chưa có chỉ số đã tính cho các báo cáo theo kỳ này.</p>}
            </section>
            <section className="panel company-detail-panel" aria-labelledby="company-revenue">
              <div className="panel-head"><div><h3 id="company-revenue">Doanh thu thuần qua các năm</h3><p className="muted">Số liệu từ các báo cáo thường niên đã được tính chỉ số</p></div></div>
              {!currentAnnualData ? <p className="company-data-message" role="status">Đang tải lịch sử doanh thu…</p> : currentAnnualData.error ? <p className="company-data-message" role="alert">{currentAnnualData.error}</p> : revenueData.length ? (
                <div className="company-revenue-chart">
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart data={revenueData} margin={{ top: 14, right: 18, bottom: 6, left: 12 }}>
                      <CartesianGrid stroke="#e8eee8" vertical={false}/>
                      <XAxis dataKey="label" tickLine={false} axisLine={false}/>
                      <YAxis width={76} tickFormatter={value => money(value)} tickLine={false} axisLine={false}/>
                      <Tooltip formatter={(value: number, _name: string, { payload }) => [`${money(value)} ${payload?.unit || ""}`, "Doanh thu thuần"]}/>
                      <Line type="linear" dataKey="value" stroke="#39765a" strokeWidth={3} dot={{ r: 4 }}/>
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              ) : <p className="company-data-message">Chưa có số liệu doanh thu thường niên để hiển thị.</p>}
            </section>
          </> : !companiesLoaded ? <p className="company-data-message" role="status">Đang tải hồ sơ doanh nghiệp…</p> :
            <EmptyState icon={Building2} title="Không tìm thấy hồ sơ doanh nghiệp" text={hasUser ? "Hãy kiểm tra đường dẫn hoặc chọn lại doanh nghiệp." : "Nếu đây là hồ sơ riêng, hãy đăng nhập bằng tài khoản đã tạo hồ sơ."}
              action={!hasUser ? <button className="button button-outline" onClick={() => requestAccount()}>Đăng nhập</button> : undefined}/>}
        </div>}

        {page === "reports" && <><PageIntro kicker="THƯ VIỆN TÀI CHÍNH" title="Báo cáo, được đặt đúng chỗ." subtitle="Tải lên, theo dõi xử lý, rồi quyết định khi nào dữ liệu đã sẵn sàng." action={<><CompanyPicker companies={[...companies, ...sharedCompanies]} value={activeCompanyId} onChange={setActiveCompanyId}/>{isPrivate && activeCompany && <button className="button button-forest" onClick={() => hasUser ? setModal("upload") : requestAccount("register")}><Upload size={16}/> Tải báo cáo</button>}</>}/><div className="filter-row"><div className="segmented">{[["ALL", "Tất cả"], ["ANNUAL", "Năm"], ["QUARTERLY", "Quý"], ["INTERIM", "Bán niên"]].map(([id, label]) => <button className={reportTypeFilter === id ? "seg-active" : ""} onClick={() => setReportTypeFilter(id)} key={id}>{label}</button>)}</div><span className="muted"><Filter size={14}/> {filteredReports.length} báo cáo</span></div><section className="panel reports-panel"><ReportTable reports={filteredReports} onReview={loadReview} onCalculate={calculateMetrics} onView={viewReportFile} onRetry={retryReport} onFailure={showExtractionError} busy={busy} canRetryReports={activeCompany?.scope !== "SHARED"} canManageReports={activeCompany?.scope !== "SHARED" || isAdmin}/></section></>}

        {page === "review" && <><PageIntro kicker="CON NGƯỜI TRONG VÒNG LẶP" title="Rà soát để con số có căn cứ." subtitle="Xác nhận nhãn, giá trị và đơn vị trước khi dùng trong phân tích." action={reviewReport ? <span className="review-company-name">{reviewCompany?.name}</span> : <CompanyPicker companies={companies} value={activeCompanyId} onChange={setActiveCompanyId}/>}/>{reviewReport ? <section className="panel review-panel"><div className="review-top"><button className="back-link" onClick={() => { setReviewReport(null); setReviewCompany(null); }}><ChevronLeft size={15}/> Danh sách báo cáo</button><span className="status-pill status-review">{prettyStatus[reviewReport.status] || reviewReport.status}</span></div><h3>{reviewReport.report_type === "ANNUAL" ? "Báo cáo thường niên" : reviewReport.report_type === "QUARTERLY" ? `Báo cáo quý ${reviewReport.fiscal_quarter || ""}` : "Báo cáo bán niên"} · {reviewReport.fiscal_year}</h3><p className="muted">{reviewItems.filter(i => i.review_status === "PENDING_REVIEW").length} khoản mục đang chờ xác nhận</p>
        {reviewJobError && reviewItems.length > 0 && <p className="review-evidence-notice" role="status">{reviewJobError}</p>}
        <div className="review-batch-actions">{reviewReport.has_pdf !== false && <button className="button button-outline" onClick={() => void viewReportFile(reviewReport, reviewCompany)}><FileText size={15}/> Xem PDF gốc</button>}{reviewCompany?.scope === "PRIVATE" && <button className="button button-outline"
          disabled={reviewBusy} onClick={() => setAddingItem(true)}><Plus size={15}/> Thêm khoản mục</button>}{reviewCompany?.scope !== "SHARED" && <button className="button button-outline" disabled={reviewBusy || !reviewItems.length || reviewItems.some(item => item.review_status !== "PENDING_REVIEW")} onClick={() => void clearAllReviewItems()}><X size={15}/> Xóa tất cả</button>}<button className="button button-forest" disabled={reviewBusy || !reviewItems.some(item => item.review_status === "PENDING_REVIEW")} onClick={() => void decideAllItems("APPROVED")}><Check size={15}/> Duyệt tất cả</button></div><div className="review-table">{reviewItems.map(item => <div className="review-row" key={item.id}><div className="review-source"><span className="source-page">{item.source_page ? `T.${item.source_page}` : "—"}</span><div><b>{item.raw_label}</b><small>{item.statement_type.replaceAll("_", " ")} · {dateText(item.period_end)}</small></div></div><div className="review-value">{item.value === null ? item.value_status : `${money(item.value)} ${item.unit}`}<small>{item.normalized_code || "Chưa gắn mã"}</small>{item.raw_value_text && <small>Số trên tệp: {item.raw_value_text}</small>}</div><span className={`status-pill ${item.review_status === "APPROVED" ? "status-done" : item.review_status === "REJECTED" ? "status-error" : "status-review"}`}>{prettyStatus[item.review_status] || item.review_status}</span><div className="review-actions">{item.review_status === "PENDING_REVIEW" && <>{reviewCompany?.scope === "PRIVATE" && <button className="button button-outline button-small" disabled={reviewBusy} onClick={() => setEditingValue({ item, value: item.value == null ? "" : String(item.value) })}>Sửa</button>}<button className="icon-decision decision-no" title="Loại" disabled={reviewBusy} onClick={() => void decideItem(item, "REJECTED")}><X size={15}/></button><button className="icon-decision decision-yes" title="Xác nhận" disabled={reviewBusy} onClick={() => void decideItem(item, "APPROVED")}><Check size={15}/></button></>}</div></div>)}</div>{reviewItems.length === 0 && <div className="review-empty"><p className="empty-inline">{reviewJobError || "Báo cáo chưa có khoản mục trích xuất để rà soát."}</p>{reviewCompany?.scope !== "SHARED" && <button className="button button-outline" disabled={busy} onClick={() => void retryReport(reviewReport)}><Activity size={15}/> Thử trích xuất lại</button>}</div>}</section> : <><div className="review-summary"><div className="summary-soft"><span className="summary-icon"><FileClock size={18}/></span><span><b>{pendingReports.length} báo cáo</b><small>đang chờ bạn rà soát hoặc xử lý</small></span></div><div className="summary-soft"><span className="summary-icon summary-green"><CheckCircle2 size={18}/></span><span><b>{completedReports} báo cáo</b><small>đã hoàn tất trong doanh nghiệp này</small></span></div></div>{pendingReports.length ? <div className="review-card-grid">{pendingReports.map(report => <button className="review-report-card" key={report.id} onClick={() => void loadReview(report)}><span className="report-file-icon"><FileText size={20}/></span><span className="review-card-main"><b>{report.report_type === "ANNUAL" ? "Báo cáo thường niên" : report.report_type === "QUARTERLY" ? `Báo cáo quý ${report.fiscal_quarter || ""}` : "Báo cáo bán niên"}</b><small>{report.fiscal_year} · {report.currency} · {dateText(report.period_end)}</small></span><span className={`status-pill ${report.status === "FAILED" ? "status-error" : "status-review"}`}>{prettyStatus[report.status] || report.status}</span><ArrowRight size={17}/></button>)}</div> : <EmptyState icon={FileCheck2} title="Bạn đã bắt kịp rồi" text="Khi báo cáo có dữ liệu mới chờ xác nhận, chúng sẽ xuất hiện tại đây."/>}</>}</>}

        {page === "analysis" && <div className="analysis-page"><PageIntro kicker="TỪ DỮ LIỆU ĐẾN GÓC NHÌN" title="Nhìn xu hướng, không chỉ một kỳ." subtitle="Các chỉ số dùng dữ liệu đã duyệt. Dự báo là đường tham khảo, luôn đi kèm bối cảnh." action={<><CompanyPicker companies={[...companies, ...sharedCompanies]} value={activeCompanyId} onChange={setActiveCompanyId}/>{hasUser ? <><button className="button button-outline" onClick={() => void downloadExport("csv")}><Download size={15}/> CSV</button><button className="button button-forest" onClick={() => void downloadExport("xlsx")}><Download size={15}/> Excel</button></> : null}</>}/><div className="metric-cards">{[["NET_REVENUE", "Doanh thu thuần", "sage"], ["GROSS_PROFIT_MARGIN", "Biên lợi nhuận gộp", "peach"], ["CURRENT_RATIO", "Khả năng thanh toán", "lavender"], ["ROE", "Lợi nhuận trên vốn", "mint"]].map(([code, label, tone]) => {
          const reading = code === "NET_REVENUE" ? latestApprovedRevenue : metricByCode.get(code);
          return <div className={`metric-card metric-${tone}`} key={code}><span>{label}</span><strong>{reading?.value == null ? "—" : money(reading?.value)}</strong><small>{reading?.value == null ? "Chưa có kết quả cho kỳ này" : `${reading?.unit} · ${dateText(reading?.period_end)}`}</small><span className="metric-mark"><Activity size={18}/></span></div>; })}</div><div className="dashboard-grid analysis-grid"><section className="panel revenue-panel"><div className="panel-head"><div><div className="section-kicker">XU HƯỚNG & DỰ BÁO</div><h3>{metricNames[forecastTarget] || forecastTarget} · lịch sử & dự báo</h3><p className="muted">{analysisFrequency === "ANNUAL" ? "Theo năm" : "Theo quý"}. Dự báo dùng khoản mục đã duyệt và khoảng sai số tham khảo.</p></div><div className="forecast-controls analysis-controls">
            <label>Kỳ<select aria-label="Kỳ phân tích" value={analysisFrequency} onChange={e => setAnalysisFrequency(e.target.value as Frequency)}><option value="ANNUAL">Hằng năm</option><option value="QUARTERLY">Hằng quý</option></select></label>
            <label>Chỉ số<select aria-label="Chỉ số dự báo" value={forecastTarget} onChange={e => setForecastTarget(e.target.value)}><option value="NET_REVENUE">Doanh thu thuần</option><option value="CONSOLIDATED_NET_INCOME">Lợi nhuận sau thuế</option><option value="OPERATING_CASH_FLOW">Lưu chuyển tiền hoạt động</option></select></label>
            <label>Số kỳ<select aria-label="Số kỳ dự báo" value={forecastHorizon} onChange={e => setForecastHorizon(Number(e.target.value))}>{[1, 2, 3, 4, 5, 6, 7, 8].map(n => <option value={n} key={n}>{n} kỳ</option>)}</select></label>
            {forecastRuns.length > 0 && <label>Dự báo đã lưu<select aria-label="Chọn dự báo đã lưu" value={selectedForecastRunId} onChange={e => selectForecastRun(e.target.value)}><option value="">Chưa chọn</option>{forecastRuns.map(run => <option value={run.id} key={run.id}>{dateText(run.created_at)} · {run.horizon_periods} kỳ</option>)}</select></label>}
            <button className="button button-forest button-small" onClick={() => void createForecast()} disabled={busy || !activeCompany}>{busy ? <LoaderCircle size={15} className="spin"/> : <WandSparkles size={15}/>} {hasUser ? "Tạo dự báo" : "Đăng nhập để dự báo"}</button>
            {hasUser && <small className="forecast-readiness" role="status">
              {!currentHistory ? "Đang tải các kỳ đã duyệt…" :
                currentHistory.error ? "Chưa tải được lịch sử. Bạn vẫn có thể bấm Tạo dự báo để kiểm tra dữ liệu mới nhất." :
                `Đã có ${analysisHistory.filter(point => point.value != null).length} kỳ có số liệu. Dự báo cần ít nhất 3 kỳ liên tiếp cùng đơn vị.`}
            </small>}
            {hasUser && analysisHistory.some(point => point.is_comparative) && <small className="forecast-readiness">
              {analysisHistory.filter(point => point.is_comparative).map(point =>
                `Kỳ ${dateText(point.period_end)} dùng cột so sánh trong báo cáo ${point.source_report_year}${point.source_page ? `, trang ${point.source_page}` : ""}.`
              ).join(" ")}
            </small>}
            </div>
            <div className="analysis-date-range">
              <label>Từ ngày<input aria-label="Từ ngày" type="date" value={analysisStart} onChange={e => setAnalysisStart(e.target.value)}/></label>
              <label>Đến ngày<input aria-label="Đến ngày" type="date" value={analysisEnd} onChange={e => setAnalysisEnd(e.target.value)}/></label>
            </div>
          </div>
          {analysisChartData.some(row => row.actualValue != null || row.predictedValue != null) ?
            <div className="forecast-chart-shell">
              {forecastAxis.label && <p className="forecast-chart-unit">Đơn vị · {forecastAxis.label}</p>}
              <div className="chart-wrap forecast-chart"><ResponsiveContainer width="100%" height="100%">
                <ComposedChart data={analysisChartData} margin={{ top: 10, right: 22, left: 0, bottom: 8 }}
                  onClick={state => {
                    const source = state?.activePayload?.[0]?.payload?.source as HistoricalPoint | undefined;
                    if (source?.source_report_id && source.source_code !== "VNSTOCK") void openReportSource(source.source_report_id, source.source_page);
                  }}>
                  <CartesianGrid stroke="#e8ede8" vertical={false}/>
                  <XAxis dataKey="label" axisLine={false} tickLine={false} tickMargin={12} minTickGap={18} tick={{ fontSize: 13, fill: "#42574b" }}/>
                  <YAxis axisLine={false} tickLine={false} width={57} tickMargin={8} tickCount={5}
                    tick={{ fontSize: 13, fill: "#42574b" }} tickFormatter={displayForecast}/>
                  <Tooltip cursor={{ stroke: "#91a79a", strokeDasharray: "4 4" }} content={({ active, payload }) => {
                    const row = payload?.[0]?.payload as (typeof analysisChartData)[number] | undefined;
                    if (!active || !row) return null;
                    return <div className="forecast-tooltip">
                      <strong>{dateText(row.periodEnd)}</strong>
                      {row.actualValue != null && <span>Thực tế <b>{displayForecast(row.actualValue)} {forecastAxis.label}</b></span>}
                      {row.isForecast && row.predictedValue != null && <span>Dự báo <b>{displayForecast(row.predictedValue)} {forecastAxis.label}</b></span>}
                      {row.range && <span>Khoảng tham khảo <b>{row.range.map(displayForecast).join(" – ")} {forecastAxis.label}</b></span>}
                    </div>;
                  }}/>
                  <Area type="linear" dataKey="range" fill="#e3b689" fillOpacity={0.42} stroke="none"
                    dot={false} connectNulls={false} isAnimationActive={false}/>
                  <Line type="linear" dataKey="actualValue" name="Thực tế" stroke="#287559" strokeWidth={3} isAnimationActive={false}
                    dot={{ r: 4, fill: "#fff", strokeWidth: 2 }} activeDot={{ r: 6 }} connectNulls={false}/>
                  <Line type="linear" dataKey="predictedValue" name="Dự báo" stroke="#a85527" strokeWidth={3} strokeDasharray="7 5"
                    dot={{ r: 4, fill: "#fff", strokeWidth: 2 }} activeDot={{ r: 6 }} connectNulls={false} isAnimationActive={false}/>
                </ComposedChart>
              </ResponsiveContainer></div>
            </div> :
            <EmptyChart onClick={hasUser && (activeCompany?.scope !== "SHARED" || isAdmin) ? () => navigate("review") : undefined}
              text="Chưa có số liệu đã duyệt trong khoảng thời gian này."/>}
          <div className="chart-foot forecast-legend">
            <div className="forecast-legend-items">
              {analysisChartData.some(row => row.actualValue != null) && <span><i className="forecast-key actual"/>Thực tế</span>}
              {hasForecast && <span><i className="forecast-key predicted"/>Dự báo</span>}
              {hasForecastRange && <span><i className="forecast-key range"/>Khoảng tham khảo</span>}
            </div>
            <span>{forecast?.warning || forecast?.run?.warning ? (forecast.run ? "Khoảng tham khảo dùng sai số của một kỳ kiểm tra." : forecast.warning) : ""}</span>
          </div>
          {forecast?.points.length ? <div className="forecast-result-grid">{forecast.points.map(point =>
            <div className="forecast-result" key={point.id}><small>{dateText(point.forecast_period_end)}</small>
              <b>{showForecastValue(point.predicted_value)} {forecastAxis.label}</b>
              {point.lower_bound != null && point.upper_bound != null && <span>Khoảng tham khảo {showForecastValue(point.lower_bound)} – {showForecastValue(point.upper_bound)} {forecastAxis.label}</span>}
            </div>)}</div> : null}
          <StatementSources points={statementHistory.filter(point => inDateRange(point.period_end, analysisStart, analysisEnd))}
            openSource={openReportSource} format={formatFinancialValue} formatDate={dateText}/>
          {forecast && <ForecastEvaluation forecast={forecast} openSource={openReportSource} format={formatFinancialValue} formatDate={dateText}/>}
        </section>
        <section className="panel formula-panel">
          <h3>Kết quả tính chỉ số</h3>
          {hasUser && activeCompany && (selectedMetric || forecast?.run) && <button className="text-link" type="button" onClick={() => {
            setQuestionContext({ companyId: activeCompany.id, metricId: chartMetric?.id ?? selectedMetric?.id, forecastId: forecast?.run?.id });
            navigate("assistant");
          }}>Hỏi về kết quả này <ArrowRight size={15}/></button>}
          {!metricsInRange.size && <p className="detail-note">Chưa có kết quả tính cho kỳ đã chọn.</p>}
          <div className="formula-list">{[...metricsInRange.values()].map(metric =>
            <button type="button" className="formula-row metric-detail-trigger" key={metric.id} onClick={() => showMetricDetails(metric)}>
              <span className="formula-dot"/><span><b>{metricNames[metric.metric_code] || metric.metric_code}</b>
                <small>{metric.value == null ? "Chưa tính được" : dateText(metric.period_end)}</small></span>
              <strong>{metric.value == null ? "—" : money(metric.value)} <small>{metric.unit}</small></strong>
            </button>)}</div>
        </section></div>
        {chartMetric && activeCompany && <div id="metric-detail"><MetricDetails key={chartMetric.id} companyId={activeCompany.id} metric={chartMetric}
          title={metricNames[chartMetric.metric_code] || chartMetric.metric_code} request={request} openSource={openReportSource}
          onClose={() => setFocusedMetric(null)} format={formatFinancialValue} formatDate={dateText}/></div>}
        <section className="panel metric-history-panel">
          <div className="panel-head"><div><h3>Lịch sử chỉ số</h3><p>Chọn một điểm trên biểu đồ hoặc một kỳ trong danh sách để xem công thức và nguồn.</p></div>
            <label className="metric-select-label">Chỉ số<select aria-label="Chọn chỉ số để xem biểu đồ" value={displayedMetricCode} onChange={e => setSelectedMetricCode(e.target.value)} disabled={!availableMetricCodes.length}>
              {availableMetricCodes.length ? availableMetricCodes.map(code => <option value={code} key={code}>{metricNames[code] || code}</option>)
                : <option value="NET_REVENUE">Doanh thu thuần</option>}
            </select></label>
          </div>
          {metricHistoryData.some(row => row.value !== null) ? <div className="metric-history-chart"><ResponsiveContainer width="100%" height="100%">
            <LineChart data={metricHistoryData} margin={{ top: 12, right: 18, left: 0, bottom: 0 }}
              onClick={state => {
                const metric = state?.activePayload?.[0]?.payload?.metric as Metric | undefined;
                if (metric) showMetricDetails(metric);
              }}>
              <CartesianGrid stroke="#eef0eb" vertical={false}/>
              <XAxis dataKey="label" axisLine={false} tickLine={false}/>
              <YAxis axisLine={false} tickLine={false} tickFormatter={value => money(value, 0)}/>
              <Tooltip formatter={value => [money(value) + " " + (selectedMetric?.unit ?? ""), metricNames[displayedMetricCode] || displayedMetricCode]}/>
              <Line type="linear" dataKey="value" stroke="#4e8a6d" strokeWidth={2.5} dot={{ r: 4 }} activeDot={{ r: 6 }} connectNulls={false}/>
            </LineChart>
          </ResponsiveContainer></div> : <p className="detail-note">Chưa có giá trị đã tính trong khoảng thời gian này.</p>}
          {metricHistoryData.length > 0 && <details className="detail-disclosure"><summary>Xem giá trị và tình trạng theo kỳ</summary>
            <ul className="source-list">{metricHistoryData.map(row => <li key={row.periodEnd}>
              <div><b>{row.label}</b><small>{row.value == null ? row.metric?.explanation || "Không có kết quả cho kỳ này" : money(row.value) + " " + (row.metric?.unit ?? "")}</small></div>
              {row.metric && <button type="button" className="text-link" onClick={() => showMetricDetails(row.metric!)}>Xem chi tiết <ChevronRight size={15}/></button>}
            </li>)}</ul>
          </details>}
        </section>
        </div>}

        {page === "compare" && <><PageIntro kicker="GÓC NHÌN ĐA CHIỀU" title="Đặt cạnh nhau để hiểu rõ hơn." subtitle="So sánh từ 2 đến 5 doanh nghiệp cùng ngành theo một chỉ số và ngày báo cáo cụ thể."/><section className="panel compare-panel"><div className="panel-head"><div><div className="section-kicker">DỮ LIỆU CHIA SẺ</div><h3>Chọn doanh nghiệp</h3></div><button className="button button-forest" onClick={() => void compareNow()} disabled={selectedShared.length < 2}><BarChart3 size={16}/> So sánh {selectedShared.length ? `(${selectedShared.length})` : ""}</button></div><div className="compare-filters"><label>Chỉ số<select aria-label="Chỉ số so sánh" value={comparisonMetricCode} onChange={e => setComparisonMetricCode(e.target.value)}>{[["NET_REVENUE", "Doanh thu thuần"], ["CONSOLIDATED_NET_INCOME", "Lợi nhuận sau thuế hợp nhất"], ["GROSS_PROFIT_MARGIN", "Biên lợi nhuận gộp"], ["CURRENT_RATIO", "Khả năng thanh toán hiện hành"], ["ROE", "ROE"]].map(([code, label]) => <option value={code} key={code}>{label}</option>)}</select></label><label>Ngày kết thúc kỳ<input aria-label="Ngày kết thúc kỳ so sánh" type="date" value={comparisonPeriodEnd} onChange={e => setComparisonPeriodEnd(e.target.value)}/></label></div>{sharedCompanies.length ? <div className="compare-picker">{sharedCompanies.map(company => <label className={`compare-choice ${selectedShared.includes(company.id) ? "choice-active" : ""}`} key={company.id}><input type="checkbox" checked={selectedShared.includes(company.id)} disabled={!selectedShared.includes(company.id) && selectedShared.length >= 5} onChange={e => setSelectedShared(list => {
            if (!e.target.checked) return list.filter(id => id !== company.id);
            const base = sharedCompanies.find(item => item.id === list[0]);
            if (base?.industry && company.industry !== base.industry) { notify("Hãy chọn doanh nghiệp cùng ngành để so sánh.", "error"); return list; }
            return list.length < 5 ? [...list, company.id] : list;
          })}/><span className="company-monogram">{company.ticker_symbol?.slice(0, 2) || company.name.slice(0, 2).toUpperCase()}</span><span><b>{company.name}</b><small>{company.ticker_symbol || "Chưa có mã"} · {company.industry || "Chưa phân ngành"}</small></span><span className="checkmark"><Check size={13}/></span></label>)}</div> : <EmptyState icon={UsersRound} title="Chưa có dữ liệu doanh nghiệp chia sẻ" text="Khi có hồ sơ được chia sẻ, bạn có thể so sánh tại đây."/>}{comparison.length > 0 && <div className="comparison-results"><h3>{metricNames[comparisonMetricCode] || comparisonMetricCode} · {dateText(comparisonPeriodEnd)}</h3>{comparison.map(row => <div className="comparison-row" key={String(row.company_id)}><span><b>{String(row.company_name)}</b><small>{String(row.ticker_symbol || "")}</small></span><strong>{row.value == null ? "Chưa có dữ liệu" : `${money(row.value)} ${row.unit || ""}`}</strong><span className="status-pill">{prettyStatus[String(row.result_status)] || String(row.result_status)}</span></div>)}</div>}</section></>}

        {page === "assistant" && <>
          <PageIntro kicker="TRỢ LÝ FINSIGHT" title="Hỏi về báo cáo tài chính" subtitle="Chọn doanh nghiệp hoặc báo cáo để hỏi và mở tài liệu được trích dẫn."
            action={<CompanyPicker companies={[...companies, ...sharedCompanies]} value={activeCompanyId} onChange={setActiveCompanyId}/>}/>
          {activeCompany && hasUser ? <AssistantPage key={user!.id + activeCompany.id} companyId={activeCompany.id}
            reports={reports} request={request} openSource={openReportSource} formatDate={dateText}
            context={questionContext?.companyId === activeCompany.id ? questionContext : null} onClearContext={() => setQuestionContext(null)}/>
            : <EmptyState icon={Sparkles} title="Chọn doanh nghiệp để đặt câu hỏi" text="Trợ lý tìm dữ liệu trong phạm vi doanh nghiệp đã chọn."/>}
        </>}

        {page === "operations" && <>
          <PageIntro kicker="QUẢN TRỊ DỮ LIỆU CHUNG" title="Vận hành & đồng bộ" subtitle="Theo dõi tác vụ, xử lý ngoại lệ và quản lý nguồn HNX."/>
          {isAdmin ? <OperationsPage request={request} companies={sharedCompanies} reloadCompanies={loadCompanies} notify={notify}/>
            : <EmptyState icon={ShieldCheck} title="Khu vực dành cho quản trị viên" text="Tài khoản hiện tại không có quyền quản lý nguồn dữ liệu dùng chung."/>}
        </>}

        {page === "settings" && <div className="settings-page">
          <PageIntro kicker="TÀI KHOẢN & QUYỀN RIÊNG TƯ" title="Tài khoản của bạn"
            subtitle="Xem thông tin tài khoản và truy cập doanh nghiệp, báo cáo của bạn."/>
          <div className="settings-grid">
            <section className="panel settings-profile" aria-labelledby="settings-profile-title">
              <div className="settings-avatar" aria-hidden="true">{user?.email?.slice(0, 1).toUpperCase()}</div>
              <div className="settings-profile-info">
                <h2 id="settings-profile-title">Tài khoản đang dùng</h2>
                <p className="settings-email">{user?.email}</p>
                {user?.created_at && <p className="settings-note">Tham gia FinSight từ {dateText(user.created_at)}</p>}
              </div>
              <span className="settings-status"><ShieldCheck size={16} aria-hidden="true"/> Đã đăng nhập</span>
            </section>

            <section className="panel settings-card" aria-label="Lối tắt trong FinSight">
              <div className="settings-line">
                <span className="settings-icon" aria-hidden="true"><Building2 size={20}/></span>
                <span className="settings-line-copy"><b>Doanh nghiệp riêng</b><small>{companies.length} hồ sơ · chỉ bạn có quyền truy cập</small></span>
                <button className="text-link" type="button" onClick={() => navigate("companies")}>
                  Quản lý <ArrowRight size={16} aria-hidden="true"/>
                </button>
              </div>
              <div className="settings-line">
                <span className="settings-icon settings-lavender" aria-hidden="true"><Globe2 size={20}/></span>
                <span className="settings-line-copy"><b>Hồ sơ được chia sẻ</b><small>{sharedCompanies.length} hồ sơ công khai</small></span>
                <button className="text-link" type="button" onClick={() => navigate("companies")}>
                  Khám phá <ArrowRight size={16} aria-hidden="true"/>
                </button>
              </div>
              <div className="settings-line">
                <span className="settings-icon settings-peach" aria-hidden="true"><FileCheck2 size={20}/></span>
                <span className="settings-line-copy"><b>Rà soát dữ liệu</b><small>Kiểm tra các khoản mục trước khi phân tích</small></span>
                <button className="text-link" type="button" onClick={() => navigate("review")}>
                  Mở rà soát <ArrowRight size={16} aria-hidden="true"/>
                </button>
              </div>
            </section>

            <button className="signout-card" type="button" onClick={signOut}>
              <span className="settings-icon" aria-hidden="true"><LogOut size={20}/></span>
              <span className="settings-line-copy"><b>Đăng xuất</b><small>Kết thúc phiên làm việc trên thiết bị này</small></span>
              <ArrowRight size={18} aria-hidden="true"/>
            </button>
          </div>
        </div>}
      </div>
    </main>

    {mobileNav && <button className="mobile-scrim" onClick={() => setMobileNav(false)} aria-label="Đóng menu"/>}
    {modal && <div className="modal-scrim" onMouseDown={e => { if (e.target === e.currentTarget) setModal(null); }}><section className="modal-card"><div className="modal-top"><span className="modal-icon">{modal === "company" ? <Building2 size={18}/> : <Upload size={18}/>}</span><button className="icon-button" onClick={() => setModal(null)}><X size={18}/></button></div>{modal === "company" ? <><div className="section-kicker">KHÔNG GIAN RIÊNG</div><h3>Tạo doanh nghiệp mới</h3><p className="muted">Thông tin và báo cáo thuộc không gian riêng tư của bạn.</p><form className="modal-form" onSubmit={createCompany}><label>Tên doanh nghiệp<input name="name" placeholder="Ví dụ: Công ty An Bình" required/></label><div className="form-pair"><label>Mã chứng khoán<input name="ticker_symbol" placeholder="Không bắt buộc"/></label><label>Quốc gia<input name="country_code" placeholder="VN" maxLength={2}/></label></div><label>Ngành nghề<input name="industry" placeholder="Ví dụ: Sản xuất"/></label><div className="modal-actions"><button type="button" className="button button-outline" onClick={() => setModal(null)}>Để sau</button><button className="button button-forest"><Plus size={15}/> Tạo doanh nghiệp</button></div></form></> : <><div className="section-kicker">THÊM TÀI LIỆU</div><h3>Tải báo cáo tài chính</h3><p className="muted">PDF, CSV hoặc Excel · Tệp sẽ được xử lý và đưa vào hàng đợi.</p><form className="modal-form" onSubmit={uploadReport} onChange={event => {
      if (event.target instanceof HTMLInputElement && ["period_start", "period_end"].includes(event.target.name)) {
        event.target.dataset.edited = "true";
      } else {
        suggestReportDates(event.currentTarget);
      }
    }}><label className="drop-zone"><input type="file" name="file" accept=".pdf,.csv,.xlsx,application/pdf,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" onChange={event => setUploadFileName(event.currentTarget.files?.[0]?.name || "")} required/><span className="drop-icon"><Upload size={20}/></span><b>{uploadFileName || "Chọn tệp từ thiết bị"}</b><small>PDF · CSV · XLSX · tối đa 20 MB</small></label><div className="form-pair"><label>Loại báo cáo<select name="report_type"><option value="ANNUAL">Thường niên</option><option value="QUARTERLY">Theo quý</option><option value="INTERIM">Bán niên</option></select></label><label>Phạm vi<select name="statement_scope"><option value="CONSOLIDATED">Hợp nhất</option><option value="SEPARATE">Riêng lẻ</option></select></label></div><div className="form-pair"><label>Năm tài chính<input name="fiscal_year" type="number" defaultValue={new Date().getFullYear() - 1} required/></label><label>Đơn vị tiền tệ<input name="currency" maxLength={3} defaultValue="VND" required/></label></div><div className="form-pair"><label>Ngày bắt đầu<input name="period_start" type="date" defaultValue={`${new Date().getFullYear() - 1}-01-01`}/></label><label>Ngày kết thúc<input name="period_end" type="date" defaultValue={`${new Date().getFullYear() - 1}-12-31`} required/></label></div><label>Quý<select name="fiscal_quarter"><option value="">Không áp dụng</option><option value="1">Quý 1</option><option value="2">Quý 2</option><option value="3">Quý 3</option><option value="4">Quý 4</option></select></label><div className="modal-actions"><button type="button" className="button button-outline" onClick={() => setModal(null)}>Hủy</button><button className="button button-forest" disabled={busy}>{busy ? <LoaderCircle size={15} className="spin"/> : <Upload size={15}/>} Tải lên & xử lý</button></div></form></>}</section></div>}
    {addingItem && <div className="modal-scrim">
      <section className="modal-card" role="dialog" aria-modal="true" aria-labelledby="add-review-item-title">
        <h3 id="add-review-item-title">Thêm khoản mục từ báo cáo</h3>
        <p className="muted">Nhập tên, kỳ và số tiền theo PDF gốc. Khoản mục sẽ vào danh sách chờ duyệt.</p>
        <form className="modal-form" onSubmit={addReviewItem}>
          <label>Tên khoản mục<input name="raw_label" maxLength={500} required autoFocus/></label>
          <label>Bảng tài chính<select name="statement_type"><option value="BALANCE_SHEET">Bảng cân đối kế toán</option>
            <option value="INCOME_STATEMENT">Kết quả kinh doanh</option><option value="CASH_FLOW">Lưu chuyển tiền tệ</option></select></label>
          <div className="form-pair">
            <label>Ngày cuối kỳ<input name="period_end" type="date" defaultValue={reviewReport?.period_end || ""} required/></label>
            <label>Đơn vị<input name="unit" maxLength={30} defaultValue={reviewItems[0]?.unit || reviewReport?.currency || "VND"} required/></label>
          </div>
          <label>Giá trị<input name="value" inputMode="decimal" required/></label>
          <div className="modal-actions">
            <button type="button" className="button button-outline" disabled={reviewBusy} onClick={() => setAddingItem(false)}>Hủy</button>
            <button className="button button-forest" disabled={reviewBusy}>Thêm vào danh sách</button>
          </div>
        </form>
      </section>
    </div>}
    {editingValue && <div className="modal-scrim" onMouseDown={event => { if (!reviewBusy && event.target === event.currentTarget) setEditingValue(null); }}>
      <section className="modal-card" role="dialog" aria-modal="true" aria-labelledby="edit-review-value-title">
        <h3 id="edit-review-value-title">Sửa số liệu khoản mục</h3>
        <p className="muted">{editingValue.item.raw_label} · {editingValue.item.unit}{editingValue.item.source_page ? ` · Trang ${editingValue.item.source_page}` : ""}</p>
        <form className="modal-form" onSubmit={saveReviewValue}>
          <label>Giá trị đã đối chiếu<input inputMode="decimal" autoFocus value={editingValue.value}
            onChange={event => setEditingValue({ ...editingValue, value: event.target.value })} required/></label>
          <div className="modal-actions">
            <button type="button" className="button button-outline" disabled={reviewBusy} onClick={() => setEditingValue(null)}>Hủy</button>
            <button className="button button-forest" disabled={reviewBusy}>Lưu số liệu</button>
          </div>
        </form>
      </section>
    </div>}
    {extractionError && <div className="modal-scrim" onMouseDown={event => { if (event.target === event.currentTarget) setExtractionError(null); }}>
      <section className="modal-card" role="dialog" aria-modal="true" aria-labelledby="extraction-error-title"
        onKeyDown={event => { if (event.key === "Escape") setExtractionError(null); }}>
        <div className="modal-top"><span className="modal-icon"><XCircle size={18}/></span><button className="icon-button" aria-label="Đóng chi tiết lỗi" autoFocus onClick={() => setExtractionError(null)}><X size={18}/></button></div>
        <h3 id="extraction-error-title">Trích xuất báo cáo {extractionError.year} thất bại</h3>
        <p>{extractionError.message}</p>
      </section>
    </div>}
    {toast && <div className={`toast ${toast.kind === "error" ? "toast-error" : ""}`}><span>{toast.kind === "success" ? <CheckCircle2 size={17}/> : <XCircle size={17}/>}</span>{toast.text}<button onClick={() => setToast(null)}><X size={14}/></button></div>}
  </div>;
}

function NavItem({ item, active, onClick, badge }: { item: { id: Page; label: string; icon: typeof LayoutDashboard }; active: boolean; onClick: () => void; badge?: string }) {
  const Icon = item.icon;
  return <button className={`nav-item ${active ? "nav-active" : ""}`} onClick={onClick}><Icon size={17}/><span>{item.label}</span>{badge && <i>{badge}</i>}</button>;
}
function CompanyPicker({ companies, value, onChange }: { companies: Company[]; value: string; onChange: (id: string) => void }) {
  return <label className="company-picker"><span className="company-picker-mark">{companies.find(c => c.id === value)?.ticker_symbol?.slice(0, 2) || "FS"}</span><select value={value} onChange={e => onChange(e.target.value)}><option value="">Chọn doanh nghiệp</option>{companies.map(c => <option value={c.id} key={c.id}>{c.ticker_symbol ? `${c.ticker_symbol} · ` : ""}{c.name}</option>)}</select><ChevronDown size={14}/></label>;
}
function PageIntro({ kicker, title, subtitle, action }: { kicker: string; title: string; subtitle: string; action?: React.ReactNode }) {
  return <div className="page-intro"><div><div className="section-kicker">{kicker}</div><h1>{title}</h1><p className="muted">{subtitle}</p></div>{action && <div className="intro-actions">{action}</div>}</div>;
}
function StatCard({ label, value, meta, icon: Icon, tone, action }: { label: string; value: string | number; meta: string; icon: typeof LayoutDashboard; tone: string; action?: () => void }) {
  return <button className={`stat-card stat-${tone}`} onClick={action} disabled={!action}><span className="stat-icon"><Icon size={18}/></span><span className="stat-label">{label}</span><b className="stat-value">{value}</b><span className="stat-meta">{meta}</span><span className="stat-corner"><ArrowUpRight size={15}/></span></button>;
}
function Insight({ icon: Icon, tint, title, text }: { icon: typeof LayoutDashboard; tint: string; title: string; text: string }) {
  return <div className="insight-row"><span className={`insight-icon insight-${tint}`}><Icon size={17}/></span><span><b>{title}</b><small>{text}</small></span><ChevronRight size={15}/></div>;
}
function EmptyChart({ onClick, text }: { onClick?: () => void; text?: string }) {
  return <div className="empty-chart"><span className="empty-chart-art"><BarChart3 size={23}/></span><b>Chưa đủ dữ liệu để nối thành xu hướng.</b><small>{text || "Hãy thêm báo cáo và xác nhận các khoản mục trước."}</small>{onClick && <button className="text-link" onClick={onClick}>Xem bước tiếp theo <ArrowRight size={14}/></button>}</div>;
}
function EmptyState({ icon: Icon, title, text, action }: { icon: typeof LayoutDashboard; title: string; text: string; action?: React.ReactNode }) {
  return <div className="empty-state"><span><Icon size={22}/></span><h3>{title}</h3><p>{text}</p>{action}</div>;
}
function CompanyCard({ company, index, active, onSelect }: { company: Company; index: number; active: boolean; onSelect: () => void }) {
  const shades = ["company-sage", "company-peach", "company-blue", "company-lilac"];
  return <button className={`company-card ${active ? "company-selected" : ""}`} onClick={onSelect}><div className={`company-card-art ${shades[index % shades.length]}`}><span>{company.ticker_symbol?.slice(0, 2) || company.name.slice(0, 2).toUpperCase()}</span><span className="company-card-orbit"/><span className="company-card-label">{company.scope === "SHARED" ? "HỒ SƠ CHIA SẺ" : "KHÔNG GIAN RIÊNG"}</span></div><div className="company-card-body"><div><h3>{company.name}</h3><p>{company.ticker_symbol || "Chưa có mã chứng khoán"}</p></div><ArrowUpRight size={17}/><div className="company-card-meta"><span><Globe2 size={13}/>{company.country_code || "Việt Nam"}</span><span><Layers3 size={13}/>{company.industry || "Chưa phân ngành"}</span></div></div></button>;
}
function ReportTable({ reports, onReview, onCalculate, onView, onRetry, onFailure, busy, canManageReports, canRetryReports, emptyText }: { reports: Report[]; onReview: (report: Report) => void; onCalculate: (report: Report) => void; onView: (report: Report) => void; onRetry: (report: Report) => void; onFailure: (report: Report) => void; busy: boolean; canManageReports: boolean; canRetryReports: boolean; emptyText?: string }) {
  return reports.length ? <div className="table-scroll"><table className="data-table"><thead><tr><th>BÁO CÁO</th><th>PHẠM VI</th><th>KỲ BÁO CÁO</th><th>TRẠNG THÁI</th><th>NGÀY TẠO</th><th/></tr></thead><tbody>{reports.map(report => <tr key={report.id}><td><span className="table-file-icon"><FileText size={16}/></span><span className="table-title"><b>{report.report_type === "ANNUAL" ? "Báo cáo thường niên" : report.report_type === "QUARTERLY" ? `Báo cáo quý ${report.fiscal_quarter || ""}` : "Báo cáo bán niên"}</b><small>{report.currency} · {report.statement_scope === "CONSOLIDATED" ? "Hợp nhất" : "Riêng lẻ"}{report.has_pdf === false && report.original_filename ? " · " + report.original_filename : ""}</small></span></td><td><span className="scope-label">{report.statement_scope === "CONSOLIDATED" ? "Hợp nhất" : "Riêng lẻ"}</span></td><td><b>{report.fiscal_year}</b><small className="table-period">{report.period_end ? dateText(report.period_end) : ""}</small></td><td><span className={`status-pill ${report.status === "FAILED" ? "status-error" : report.status === "COMPLETED" ? "status-done" : "status-review"}`}><i/>{prettyStatus[report.status] || report.status}</span></td><td>{dateText(report.created_at)}</td><td><div className="table-actions">{report.has_pdf !== false && <button className="button button-outline button-small" onClick={() => onView(report)}><FileText size={14}/> Xem PDF</button>}{report.status === "REVIEW_REQUIRED" && canManageReports && <button className="button button-outline button-small" onClick={() => onReview(report)}>Rà soát</button>}{report.status === "COMPLETED" && canManageReports && <button className="button button-quiet button-small" disabled={busy} onClick={() => onCalculate(report)}>Tính chỉ số</button>}{report.status === "FAILED" && canRetryReports && <button className="button button-outline button-small" disabled={busy} onClick={() => onRetry(report)}><Activity size={14}/> Thử lại</button>}{(report.status === "UPLOADED" || report.status === "PROCESSING") && <span className="report-progress-hint">{report.status === "UPLOADED" ? "Đang chờ xử lý" : "Đang trích xuất"}</span>}{report.status === "FAILED" && canRetryReports && <button className="button button-small button-quiet" onClick={() => onFailure(report)}>Chi tiết lỗi</button>}</div></td></tr>)}</tbody></table></div> : <EmptyState icon={FileSpreadsheet} title="Chưa có báo cáo trong thư viện" text={emptyText ?? "Tải lên một báo cáo PDF để bắt đầu trích xuất, rà soát và phân tích."}/>;
}

