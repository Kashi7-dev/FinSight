import { FormEvent, useCallback, useEffect, useState } from "react";
import { Activity, ChevronRight } from "lucide-react";
import type { Company, Report } from "./api";
import type { RequestApi } from "./AnalysisDetails";

type Source = { id: string; name: string; source_code: string; is_active: boolean; base_url?: string | null };
type Job = { id: string; ticker_symbol?: string | null; company_profile_id?: string | null; fiscal_year?: number | null; task_type: string; status: string; attempt_count: number; max_attempts: number; last_error: string | null };
type Sync = { id: string; status: string; started_at: string; records_accepted: number; records_rejected: number; duplicate_records?: number; source_code?: string | null; error_message: string | null };
type Issue = {
  id: string; status: string; severity: string; description: string; issue_code: string;
  report_id: string | null; sync_run_id: string | null; resolution_note: string | null;
  reviewed_by_user_id: string | null; created_at: string; resolved_at: string | null;
};
type Snapshot = { raw_label?: string; value?: string | number | null; unit?: string; review_status?: string };
type Audit = { id: string; user_id: string; created_at: string; action: string; before: Snapshot; after: Snapshot };
const statusName: Record<string, string> = {
  OPEN: "Chờ xử lý", APPROVED: "Đã chấp nhận", REJECTED: "Đã từ chối", RESOLVED: "Đã xử lý",
  COMPLETED: "Hoàn tất", FAILED: "Thất bại", RUNNING: "Đang chạy",
  QUEUED: "Đang chờ", PROCESSING: "Đang xử lý", PARTIAL: "Hoàn tất một phần",
};
const severityName: Record<string, string> = { LOW: "Thấp", MEDIUM: "Trung bình", HIGH: "Cao" };
const issueName: Record<string, string> = {
  DUPLICATE_EXTERNAL_REPORT: "Báo cáo trùng", PDF_QUALITY_GATE_FAILED: "PDF chưa đạt kiểm tra",
  INVALID_EXTERNAL_REPORT: "Báo cáo chưa hợp lệ", SYNC_RUN_FAILED: "Lỗi đồng bộ",
};

function timestamp(value?: string | null) {
  return value ? new Date(value).toLocaleString("vi-VN") : "—";
}

export function OperationsPage({ request, companies, reloadCompanies, notify }: {
  request: RequestApi; companies: Company[]; reloadCompanies: () => Promise<void>;
  notify: (message: string, kind?: "success" | "error") => void;
}) {
  const [sources, setSources] = useState<Source[]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [syncs, setSyncs] = useState<Sync[]>([]);
  const [issues, setIssues] = useState<Issue[]>([]);
  const [status, setStatus] = useState("OPEN");
  const [selectedIssue, setSelectedIssue] = useState<Issue | null>(null);
  const [companyId, setCompanyId] = useState("");
  const [editingCompanyId, setEditingCompanyId] = useState("");
  const [reports, setReports] = useState<Report[]>([]);
  const [auditReportId, setAuditReportId] = useState("");
  const [audit, setAudit] = useState<{ reportId: string; rows?: Audit[]; error?: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [refresh, setRefresh] = useState(0);
  const [loadError, setLoadError] = useState("");
  const [reportError, setReportError] = useState("");
  const [syncSource, setSyncSource] = useState<"HNX" | "VNSTOCK">("HNX");
  const [selectedCompanyIds, setSelectedCompanyIds] = useState<string[]>([]);
  const companiesById = new Map(companies.map(row => [row.id, row]));
  const eligibleCompanies = companies.filter(row => row.ticker_symbol);
  const selectedCompanies = eligibleCompanies.filter(row => selectedCompanyIds.includes(row.id));
  const source = sources.find(item => item.source_code === syncSource);
  const company = companies.find(item => item.id === editingCompanyId);

  useEffect(() => {
    const controller = new AbortController();
    const get = <T,>(path: string) => request<T>(path, { signal: controller.signal });
    setLoading(true);
    setIssues([]);
    setLoadError("");
    void Promise.allSettled([
      get<Source[]>("/admin/sources"),
      get<Job[]>("/admin/background-tasks?limit=50&shared_only=true"),
      get<Sync[]>("/admin/sync-runs?limit=50"),
      get<Issue[]>("/admin/data-quality-issues" + (status ? "?status=" + status : "")),
    ]).then(([sourceResult, jobResult, syncResult, issueResult]) => {
      if (controller.signal.aborted) return;
      if (sourceResult.status === "fulfilled") setSources(sourceResult.value);
      if (jobResult.status === "fulfilled") setJobs(jobResult.value);
      if (syncResult.status === "fulfilled") setSyncs(syncResult.value);
      if (issueResult.status === "fulfilled") setIssues(issueResult.value);
      const errors = [sourceResult, jobResult, syncResult, issueResult].flatMap(
        result => result.status === "rejected" ? [String(result.reason.message ?? result.reason)] : [],
      );
      setLoadError([...new Set(errors)].join(" · "));
      setLoading(false);
    });
    return () => controller.abort();
  }, [request, status, refresh]);

  useEffect(() => {
    setReports([]);
    setReportError("");
    if (!companyId) return;
    const controller = new AbortController();
    request<Report[]>("/companies/" + companyId + "/reports", { signal: controller.signal })
      .then(rows => { if (!controller.signal.aborted) setReports(rows); })
      .catch(error => { if (!controller.signal.aborted) setReportError(error.message); });
    return () => controller.abort();
  }, [request, companyId]);

  useEffect(() => {
    if (!auditReportId) return;
    const controller = new AbortController();
    setAudit({ reportId: auditReportId });
    request<Audit[]>("/admin/reports/" + auditReportId + "/statement-audits", { signal: controller.signal })
      .then(rows => { if (!controller.signal.aborted) setAudit({ reportId: auditReportId, rows }); })
      .catch(error => { if (!controller.signal.aborted) setAudit({ reportId: auditReportId, error: error.message }); });
    return () => controller.abort();
  }, [request, auditReportId, refresh]);

  const mutate = useCallback(async (path: string, method: string, payload: Record<string, unknown>, success: string) => {
    setBusy(true);
    try {
      await request(path, { method, body: JSON.stringify(payload) });
      setRefresh(value => value + 1);
      notify(success);
      return true;
    } catch (error) {
      notify(error instanceof Error ? error.message : "Không thực hiện được thao tác.", "error");
      return false;
    } finally { setBusy(false); }
  }, [request, notify]);

  async function updateSource(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    await mutate("/admin/sources/" + syncSource.toLowerCase(), "PUT", {
      name: data.get("name"), is_active: data.has("active"),
    }, "Đã lưu cấu hình " + syncSource + ".");
  }

  async function queueSync(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const fiscalYear = Number(data.get("year"));
    if (syncSource === "HNX") {
      await mutate("/admin/companies/" + data.get("company") + "/sync", "POST", {
        fiscal_year: fiscalYear, market_code: data.get("market"),
      }, "Đã đưa tác vụ đồng bộ HNX vào hàng đợi.");
      return;
    }

    setBusy(true);
    try {
      const result = await request<{ queued: number; already_queued: number }>("/admin/companies/sync-vnstock", {
        method: "POST",
        body: JSON.stringify({
          fiscal_year: fiscalYear,
          company_ids: selectedCompanies.map(row => row.id),
          confirmed_consolidated_calendar_year: data.has("confirm_scope"),
        }),
      });
      notify(result.queued + " doanh nghiệp được xếp hàng. " + result.already_queued + " doanh nghiệp đã có tác vụ.");
      setRefresh(value => value + 1);
    } catch (error) {
      notify(error instanceof Error ? error.message : "Không xếp hàng được tác vụ Vnstock.", "error");
    } finally {
      setBusy(false);
    }
  }

  async function importByTicker(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    await mutate("/admin/companies/import-vnstock", "POST", {
      ticker_symbol: String(data.get("ticker")).trim().toUpperCase(),
      fiscal_year: Number(data.get("year")),
      confirmed_consolidated_calendar_year: data.has("confirm_scope"),
    }, "Đã gửi yêu cầu nhập theo mã. Theo dõi trạng thái trong danh sách tác vụ.");
  }

  async function saveCompany(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = Object.fromEntries([...new FormData(form)].map(([key, value]) => [key, String(value).trim() || null]));
    data.ticker_symbol = data.ticker_symbol?.toUpperCase() || null;
    data.country_code = data.country_code?.toUpperCase() || null;
    if (await mutate("/admin/companies" + (company ? "/" + company.id : ""), company ? "PATCH" : "POST", data,
      company ? "Đã cập nhật doanh nghiệp chia sẻ." : "Đã tạo doanh nghiệp chia sẻ.")) {
      if (!company) form.reset();
      await reloadCompanies();
    }
  }

  async function resolveIssue(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedIssue) return;
    const data = Object.fromEntries(new FormData(event.currentTarget));
    if (await mutate("/admin/data-quality-issues/" + selectedIssue.id, "PATCH", data, "Đã ghi nhận kết quả xử lý.")) {
      setSelectedIssue(null);
    }
  }

  return <div className="operations-content">
    <div className="detail-heading operations-heading">
      <span>{jobs.filter(job => job.status === "QUEUED").length} tác vụ chờ · {jobs.filter(job => job.status === "PROCESSING").length} đang xử lý</span>
      <button className="button button-outline" type="button" onClick={() => { setRefresh(value => value + 1); void reloadCompanies(); }} disabled={loading}><Activity size={16}/> Làm mới dữ liệu</button>
    </div>
    {loading && <p role="status">Đang tải dữ liệu vận hành…</p>}
    {loadError && <p className="detail-error" role="alert">{loadError}</p>}
    <section className="panel detail-panel">
      <div className="detail-heading"><h3>Ngoại lệ chất lượng dữ liệu</h3>
        <label>Trạng thái<select value={status} onChange={e => { setStatus(e.target.value); setSelectedIssue(null); }}>
          <option value="OPEN">Chờ xử lý</option><option value="">Tất cả</option>
          {["APPROVED", "REJECTED", "RESOLVED"].map(value => <option key={value} value={value}>{statusName[value]}</option>)}
        </select></label>
      </div>
      {!loading && !issues.length && <p>Không có ngoại lệ trong bộ lọc này.</p>}
      <ul className="source-list">{issues.map(issue => <li key={issue.id} className="operations-row">
        <div><b>{issueName[issue.issue_code] || issue.issue_code}</b><small>{severityName[issue.severity] || issue.severity} · {statusName[issue.status] || issue.status} · {timestamp(issue.created_at)}</small>
          <p>{issue.description}</p>
          {issue.resolution_note && <p>{issue.resolution_note}<small>{timestamp(issue.resolved_at)} · Người xử lý {issue.reviewed_by_user_id}</small></p>}
          {issue.sync_run_id && <small>Lần đồng bộ {issue.sync_run_id.slice(0, 8)}</small>}
        </div><div className="detail-actions">
          {issue.report_id && <button className="text-link" type="button" onClick={() => setAuditReportId(issue.report_id!)}>Xem lịch sử báo cáo <ChevronRight size={15}/></button>}
          {issue.status === "OPEN" && <button className="button button-outline" type="button" onClick={() => setSelectedIssue(issue)}>Xử lý</button>}
        </div>
      </li>)}</ul>
      {selectedIssue && <form className="operations-form detail-form" key={selectedIssue.id} onSubmit={resolveIssue}>
        <h4>{issueName[selectedIssue.issue_code] || selectedIssue.issue_code}</h4>
        <label>Kết quả xử lý<select name="status" defaultValue="RESOLVED">
          <option value="RESOLVED">Đánh dấu đã xử lý</option><option value="APPROVED">Chấp nhận ngoại lệ</option><option value="REJECTED">Từ chối ngoại lệ</option>
        </select></label>
        <label>Ghi chú xử lý<textarea name="resolution_note" required maxLength={2000} rows={3}/></label>
        <div className="detail-actions"><button className="button button-outline" type="button" onClick={() => setSelectedIssue(null)}>Hủy</button>
          <button className="button button-forest" disabled={busy}>Lưu xử lý</button></div>
      </form>}
    </section>
    <section className="panel detail-panel">
      <h3>Lịch sử chỉnh sửa khoản mục</h3>
      <div className="detail-controls">
        <label>Doanh nghiệp<select value={companyId} onChange={e => { setCompanyId(e.target.value); setAuditReportId(""); setAudit(null); }}>
          <option value="">Chọn doanh nghiệp</option>{companies.map(row => <option value={row.id} key={row.id}>{row.name}</option>)}
        </select></label>
        <label>Báo cáo<select value={auditReportId} onChange={e => setAuditReportId(e.target.value)}>
          <option value="">Chọn báo cáo</option>{reports.map(report => <option key={report.id} value={report.id}>{report.original_filename || report.fiscal_year}</option>)}
          {auditReportId && !reports.some(report => report.id === auditReportId) && <option value={auditReportId}>Báo cáo từ ngoại lệ</option>}
        </select></label>
      </div>
      {reportError && <p role="alert">{reportError}</p>}
      {auditReportId && (audit?.reportId !== auditReportId || (!audit.rows && !audit.error)) && <p role="status">Đang tải lịch sử…</p>}
      {auditReportId && audit?.reportId === auditReportId && (audit.error ? <p role="alert">{audit.error}</p> : audit.rows?.length ?
        <ul className="source-list">{audit.rows.map(row => <li key={row.id}><div>
          <b>{row.after.raw_label || row.before.raw_label || "Khoản mục"}</b><small>{row.action === "REVIEW" ? "Rà soát" : row.action} · {timestamp(row.created_at)} · Người thực hiện {row.user_id}</small>
          <p>{row.before.value ?? "—"} {row.before.unit} · {statusName[row.before.review_status || ""] || row.before.review_status}
            {" → "}{row.after.value ?? "—"} {row.after.unit} · {statusName[row.after.review_status || ""] || row.after.review_status}</p>
        </div></li>)}</ul> : audit.rows && <p>Báo cáo này chưa có thay đổi được ghi nhận.</p>)}
    </section>
    <section className="panel detail-panel">
      <h3>Tác vụ và lịch sử đồng bộ</h3>
      <ul className="source-list">{jobs.map(job => <li key={job.id}><div>
        <b>{({ HNX_SYNC: "Đồng bộ HNX", VNSTOCK_SYNC: "Đồng bộ Vnstock" } as Record<string, string>)[job.task_type] || "Trích xuất báo cáo chung"} · {statusName[job.status] || job.status}</b>
        <small>{(job.ticker_symbol || (job.company_profile_id && companiesById.get(job.company_profile_id)?.ticker_symbol)) && <>{job.ticker_symbol || (job.company_profile_id && companiesById.get(job.company_profile_id)?.ticker_symbol)} · </>}{job.fiscal_year && <>{job.fiscal_year} · </>}{job.id.slice(0, 8)} · {job.attempt_count}/{job.max_attempts} lần thử</small>
        {job.last_error && <p className="detail-error">{job.last_error}</p>}
      </div></li>)}{syncs.map(run => {
        const duplicates = run.duplicate_records ?? 0;
        const rejected = Math.max(0, run.records_rejected - duplicates);
        const existing = duplicates > 0 && !rejected && !run.error_message && !run.records_accepted;
        return <li key={run.id}><div>
          <b>Đồng bộ {run.source_code && run.source_code + " "}{run.id.slice(0, 8)} · {existing ? "Báo cáo đã có" : statusName[run.status] || run.status}</b>
          <small>{timestamp(run.started_at)} · {run.records_accepted} nhận{duplicates > 0 && " · " + duplicates + " đã có"}{rejected > 0 && " · " + rejected + " bị từ chối"}</small>
          {run.error_message && <p className="detail-error">{run.error_message}</p>}
        </div></li>;
      })}</ul>
      {!loading && !jobs.length && !syncs.length && <p>Chưa có tác vụ hoặc lần đồng bộ nào.</p>}
    </section>
    <section className="panel detail-panel">
      <h3>Nguồn dữ liệu</h3>
      <label>Nguồn<select value={syncSource} onChange={e => setSyncSource(e.target.value === "VNSTOCK" ? "VNSTOCK" : "HNX")}>
        <option value="HNX">HNX · PDF công bố</option>
        <option value="VNSTOCK">Vnstock / FHSC · Bảng số liệu</option>
      </select></label>
      <p>{source?.is_active ? "Đã bật" : source ? "Đã tắt" : "Chưa cấu hình"}{source?.base_url ? " · " + source.base_url : ""}</p>
      <form className="operations-form" key={syncSource + (source?.id || "") + refresh} onSubmit={updateSource}>
        <label>Tên nguồn<input name="name" defaultValue={source?.name || (syncSource === "HNX" ? "Sở Giao dịch Chứng khoán Hà Nội" : "Vnstock / FHSC")} required maxLength={255}/></label>
        <label className="detail-checkbox"><input type="checkbox" name="active" defaultChecked={source?.is_active ?? true}/> Bật nguồn</label>
        <button className="button button-outline" disabled={busy}>Lưu nguồn</button>
      </form>
      {syncSource === "VNSTOCK" && <form className="operations-form detail-form" onSubmit={importByTicker}>
        <h4>Nhập doanh nghiệp theo mã cổ phiếu</h4>
        <p>FinSight lấy tên từ Vnstock và tạo hồ sơ chia sẻ khi có số liệu cho kỳ đã chọn.</p>
        <label>Mã cổ phiếu<input name="ticker" placeholder="FPT" required pattern="[A-Za-z0-9]{2,6}" maxLength={6}/></label>
        <label>Năm tài chính<input name="year" type="number" min={1900} max={2100} defaultValue={new Date().getFullYear() - 1} required/></label>
        <label className="detail-checkbox"><input type="checkbox" name="confirm_scope" required/> Xác nhận dữ liệu hợp nhất và năm tài chính theo năm dương lịch</label>
        <button className="button button-forest" disabled={busy || !source?.is_active}>Nhập theo mã</button>
      </form>}
      <form className="operations-form detail-form" onSubmit={queueSync}>
        <h4>Xếp hàng đồng bộ</h4>
        {syncSource === "HNX" ? <label>Doanh nghiệp<select name="company" required defaultValue="">
          <option value="">Chọn doanh nghiệp</option>{eligibleCompanies.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
        </select></label> : <fieldset className="sync-company-picker">
          <legend>Doanh nghiệp chia sẻ</legend>
          <p>Chọn tối đa 50 doanh nghiệp mỗi lượt. Đã chọn {selectedCompanies.length}/50.</p>
          {eligibleCompanies.length ? <>
            <div className="sync-company-controls">
              <button type="button" className="button button-outline" disabled={busy || eligibleCompanies.length > 50}
                onClick={() => setSelectedCompanyIds(eligibleCompanies.map(row => row.id))}>Chọn tất cả</button>
              <button type="button" className="button button-quiet" disabled={busy || !selectedCompanies.length}
                onClick={() => setSelectedCompanyIds([])}>Bỏ chọn</button>
            </div>
            <div className="sync-company-list">{eligibleCompanies.map(row => {
              const checked = selectedCompanies.some(company => company.id === row.id);
              return <label className="detail-checkbox" key={row.id}>
                <input type="checkbox" checked={checked} disabled={busy || (!checked && selectedCompanies.length >= 50)}
                  onChange={event => {
                    const selected = event.currentTarget.checked;
                    setSelectedCompanyIds(ids => selected ? [...ids, row.id] : ids.filter(id => id !== row.id));
                  }}/>
                <span><strong>{row.ticker_symbol}</strong> · {row.name}</span>
              </label>;
            })}</div>
          </> : <p>Tạo hồ sơ có mã cổ phiếu ở mục Hồ sơ doanh nghiệp chia sẻ bên dưới.</p>}
        </fieldset>}
        <label>Năm tài chính<input name="year" type="number" min={1900} max={2100} defaultValue={new Date().getFullYear()} required/></label>
        {syncSource === "HNX" ? <label>Thị trường<select name="market"><option value="UC">UPCoM</option><option value="NY">HNX niêm yết</option></select></label>
          : <label className="detail-checkbox"><input type="checkbox" name="confirm_scope" required/> Đã xác nhận dữ liệu nguồn là hợp nhất và kỳ tài chính theo năm dương lịch</label>}
        <button className="button button-forest" disabled={busy || !source?.is_active || (syncSource === "VNSTOCK" && !selectedCompanies.length)}>Đồng bộ</button>
      </form>
    </section>
    <section className="panel detail-panel">
      <h3>Hồ sơ doanh nghiệp chia sẻ</h3>
      <label>Hồ sơ<select value={editingCompanyId} onChange={e => setEditingCompanyId(e.target.value)}>
        <option value="">Tạo doanh nghiệp mới</option>{companies.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
      </select></label>
      <form className="operations-form" key={company?.id || "new"} onSubmit={saveCompany}>
        <label>Tên doanh nghiệp<input name="name" defaultValue={company?.name} maxLength={255} required/></label>
        <label>Mã cổ phiếu<input name="ticker_symbol" defaultValue={company?.ticker_symbol || ""} maxLength={20}/></label>
        <label>Mã quốc gia<input name="country_code" defaultValue={company?.country_code || "VN"} maxLength={2}/></label>
        <label>Ngành<input name="industry" defaultValue={company?.industry || ""} maxLength={100}/></label>
        <button className="button button-forest" disabled={busy}>{company ? "Cập nhật hồ sơ" : "Tạo hồ sơ"}</button>
      </form>
    </section>
  </div>;
}
