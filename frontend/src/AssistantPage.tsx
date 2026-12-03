import { FormEvent, useEffect, useRef, useState } from "react";
import { ArrowUpRight, BookOpen, LoaderCircle, MessageCircle, Plus, Send, Sparkles } from "lucide-react";
import type { Report } from "./api";
import type { OpenSource, RequestApi } from "./AnalysisDetails";
import { externalSourceUrl } from "./sourceLinks";

type Citation = {
  number: number; report_id: string; filename: string; page: number | null;
  period_end: string | null; source: string;
};
type ChatMessage = { id: string; role: string; content: string; citations: Citation[] };
type ChatSession = { id: string; title: string | null; report_id: string | null; created_at: string };
type Answer = { session_id: string; message_id: string; answer: string; citations: Citation[] };
export type QuestionContext = { companyId: string; metricId?: string; forecastId?: string };

const suggestions = [
  "Doanh thu thay đổi như thế nào qua các năm?",
  "Khoản mục nào đang kéo giảm lợi nhuận?",
  "Tóm tắt những điểm cần chú ý trong báo cáo mới nhất.",
];

export function AssistantPage({ companyId, reports, request, openSource, context, onClearContext, formatDate }: {
  companyId: string; reports: Report[]; request: RequestApi; openSource: OpenSource;
  context?: QuestionContext | null; onClearContext: () => void; formatDate: (value?: string | null) => string;
}) {
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [sessionId, setSessionId] = useState("");
  const [reportId, setReportId] = useState("");
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [historyError, setHistoryError] = useState("");
  const questionField = useRef<HTMLTextAreaElement>(null);
  const threadEnd = useRef<HTMLDivElement>(null);
  const activeRequest = useRef<AbortController | null>(null);
  const path = "/analytics/" + companyId;

  useEffect(() => {
    const controller = new AbortController();
    request<ChatSession[]>(path + "/chats", { signal: controller.signal })
      .then(rows => { if (!controller.signal.aborted) setSessions(rows); })
      .catch(err => { if (!controller.signal.aborted) setHistoryError(err.message); });
    return () => { controller.abort(); activeRequest.current?.abort(); };
  }, [path, request]);

  useEffect(() => {
    if (messages.length) threadEnd.current?.scrollIntoView({ block: "nearest" });
  }, [messages]);

  function resetConversation() {
    activeRequest.current?.abort();
    setBusy(false);
    setSessionId("");
    setReportId("");
    setMessages([]);
    setDraft("");
    setError("");
    onClearContext();
  }

  async function openConversation(id: string) {
    if (!id) { resetConversation(); return; }
    activeRequest.current?.abort();
    const controller = new AbortController();
    activeRequest.current = controller;
    setBusy(true);
    setSessionId(id);
    setReportId(sessions.find(session => session.id === id)?.report_id || "");
    setMessages([]);
    setDraft("");
    setError("");
    onClearContext();
    try {
      const rows = await request<ChatMessage[]>(path + "/chats/" + id, { signal: controller.signal });
      if (!controller.signal.aborted) setMessages(rows);
    } catch (err) {
      if (!controller.signal.aborted) {
        setSessionId("");
        setReportId("");
        setError(err instanceof Error ? err.message : "Không mở được cuộc trò chuyện.");
      }
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  async function ask(event: FormEvent) {
    event.preventDefault();
    const text = draft.trim();
    if (!text || busy) return;
    const controller = new AbortController();
    activeRequest.current = controller;
    setBusy(true);
    setError("");
    const starting = !sessionId;
    try {
      const answer = await request<Answer>(path + "/questions", {
        method: "POST",
        signal: controller.signal,
        body: JSON.stringify({
          text, session_id: sessionId || undefined, report_id: reportId || undefined,
          metric_result_id: context?.metricId, forecast_run_id: context?.forecastId,
        }),
      });
      if (controller.signal.aborted) return;
      setSessionId(answer.session_id);
      if (starting) setSessions(current => [
        { id: answer.session_id, report_id: reportId || null, title: text.slice(0, 255), created_at: new Date().toISOString() },
        ...current.filter(row => row.id !== answer.session_id),
      ]);
      setMessages(current => [...current,
        { id: answer.message_id + "-question", role: "USER", content: text, citations: [] },
        { id: answer.message_id, role: "ASSISTANT", content: answer.answer, citations: answer.citations },
      ]);
      setDraft("");
    } catch (err) {
      if (!controller.signal.aborted) setError(err instanceof Error ? err.message : "Trợ lý chưa thể trả lời.");
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return <div className="assistant-layout">
    <aside className="assistant-context">
      <label>Cuộc trò chuyện<select value={sessionId} onChange={e => void openConversation(e.target.value)}>
        <option value="">Cuộc trò chuyện mới</option>
        {sessions.map(session => <option key={session.id} value={session.id}>{session.title || formatDate(session.created_at)}</option>)}
      </select></label>
      {historyError && <p role="alert">{historyError}</p>}
      <label>Phạm vi báo cáo<select value={reportId} disabled={Boolean(sessionId) || busy} onChange={e => setReportId(e.target.value)}>
        <option value="">Tất cả báo cáo của doanh nghiệp</option>
        {reports.map(report => <option key={report.id} value={report.id}>{report.original_filename || formatDate(report.period_end)}</option>)}
        {reportId && !reports.some(report => report.id === reportId) && <option value={reportId}>Báo cáo đã chọn</option>}
      </select></label>
      <div className="assistant-suggestions">
        <h3 className="suggestion-label">Gợi ý câu hỏi</h3>
        {suggestions.map(question => <button className="suggestion" type="button" key={question} disabled={busy} onClick={() => {
          setDraft(question);
          setError("");
          questionField.current?.focus();
        }}><span>{question}</span><ArrowUpRight size={17} aria-hidden="true"/></button>)}
      </div>
    </aside>
    <section className="panel chat-panel" aria-label="Trò chuyện với trợ lý FinSight">
      <div className="chat-head"><span className="assistant-avatar"><Sparkles size={16}/></span><b>Trợ lý FinSight</b>
        <button className="button secondary chat-new" type="button" onClick={resetConversation}><Plus size={18}/> Cuộc trò chuyện mới</button>
      </div>
      <div className="chat-body" aria-live="polite">
        {messages.length ? messages.map(message => message.role === "USER"
          ? <p className="chat-question" key={message.id}>{message.content}</p>
          : <div className="answer-message" key={message.id}><span className="assistant-avatar"><Sparkles size={15}/></span>
              <div><p>{message.content}</p>{message.citations.length > 0 && <div className="citations"><b>Nguồn tham khảo</b>
                {message.citations.map(citation => {
                  const external = externalSourceUrl(citation.source);
                  const label = "[" + citation.number + "] " + citation.filename + (citation.page ? " · trang " + citation.page : "") + " · " + formatDate(citation.period_end);
                  if (external) return <a className="text-link" key={citation.number} href={external} target="_blank" rel="noopener noreferrer"><BookOpen size={14}/> {label}</a>;
                  return <button className="text-link" key={citation.number} type="button" onClick={() => openSource(citation.report_id, citation.page)}><BookOpen size={14}/> {label}</button>;
                })}
              </div>}</div>
            </div>)
          : <div className="chat-empty"><MessageCircle size={23}/><h3>Bắt đầu bằng một câu hỏi.</h3><p>Câu trả lời dùng số liệu và tài liệu có thể kiểm chứng.</p></div>}
        {busy && <p className="chat-status" role="status"><LoaderCircle className="spin" size={17} aria-hidden="true"/> Đang xử lý…</p>}
        <div ref={threadEnd}/>
      </div>
      <form className="chat-composer" onSubmit={ask}>
        {error && <p className="detail-error" role="alert">{error}</p>}
        {context && <div className="review-evidence-notice">Đã đính kèm {context.metricId && context.forecastId ? "chỉ số và dự báo" : context.forecastId ? "dự báo" : "chỉ số"}.
          <button type="button" className="text-link" onClick={onClearContext}>Bỏ đính kèm</button></div>}
        <textarea ref={questionField} aria-label="Câu hỏi về báo cáo" value={draft} onChange={e => setDraft(e.target.value)} maxLength={2000}
          placeholder="Nhập câu hỏi về báo cáo hoặc kết quả phân tích" rows={2} disabled={busy}/>
        <div className="composer-bottom"><button className="send-button" type="submit" disabled={!draft.trim() || busy}>
          {busy ? <LoaderCircle className="spin" size={17}/> : <Send size={17}/>}
          {busy ? "Đang gửi" : error ? "Gửi lại câu hỏi" : "Gửi câu hỏi"}
        </button></div>
      </form>
    </section>
  </div>;
}
