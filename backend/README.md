# FinSight backend

Run from the `backend` directory with Python 3.13 and a PostgreSQL database.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

Set `DB_NAME`, `DB_USER`, `DB_PASSWORD` and `JWT_SECRET_KEY` in `.env`. Set `DB_HOST` and `DB_PORT` if PostgreSQL runs outside localhost:5432. Configure `GEMINI_API_KEY` and `GEMINI_MODEL` for PDF extraction and Q&A. For scanned PDFs, install Tesseract and the Vietnamese language data. Keep a persistent volume for `storage/` when deploying. Configure admin roles through the database for trusted accounts.

Start the background worker from a second terminal in the backend directory.

~~~powershell
.\.venv\Scripts\python.exe -m app.workers.job_worker
~~~

Swagger UI runs at `http://127.0.0.1:8000/docs`.

- Upload PDF, UTF-8 CSV or XLSX via `POST /api/v1/my/companies/{company_id}/reports`. Tables use the first sheet with headers `statement_type,period_end,raw_label,unit,value`. Optional columns are `raw_value_text` and `value_status`. Use ISO dates, a decimal point, and no grouping separators.
- Review statement items before calculating metrics. Users may add manual items to their own reports. Retry failed PDF extractions at the report's `/retry` endpoint.
- Use `/api/v1/analytics/{company_id}/metrics` for metric history, with `.csv` and `.xlsx` variants for export. The `/statements/{code}` endpoint returns approved values and gaps. Forecasts use a drift baseline with a separate final-period holdout. The reported range is descriptive.
- Use `GET /api/v1/analytics/{company_id}/forecasts` to list saved forecasts, optionally filtered by `frequency` and `code`. Open `/forecasts/{run_id}` under the same company to compare the prediction with approved actual values once available.
- Use `/api/v1/analytics/{company_id}/questions` for source-cited Q&A scoped to the company or a report. The backend sends matching excerpts to the configured Gemini service.
- Use `/api/v1/admin` for shared companies, HNX source configuration and synchronization, extraction monitoring and shared report review.

- The analytics metric inputs route returns the formula, input rows and their report pages. The UI uses saved forecast details to compare against approved actuals.
- Chat sessions save a company and optional report scope. The chat history route returns report citations with each answer.
- Use `GET /api/v1/admin/data-quality-issues` to find shared-data exceptions. The corresponding PATCH route records a resolution note and the reviewing administrator.

Install `pytest` and `httpx` for tests, then run `python -m pytest -q` from `backend`.

Removing a private report also clears its metric results and the company's forecast and conversation history, since those can contain data from that report.

The worker processes queued tasks separately from FastAPI. Use a database backup before deploying migrations and back up the file volume with the database. Test the configured PostgreSQL, HNX, Gemini and Tesseract integrations in the deployment environment.

## Nguồn dữ liệu bảng Vnstock / FHSC

Cài gói tùy chọn:

    python -m pip install -r requirements-vnstock.txt

Cấu hình FHSC_API_KEY trong môi trường của worker theo
[tài liệu Vnstock](https://vnstocks.com/docs/vnstock/v6/tham-khao/lay-khoa-open-api).
Chạy migration bằng lệnh bên dưới và khởi động lại API cùng worker.

    python -m alembic upgrade head

Trong **Vận hành & đồng bộ**, chọn **Vnstock / FHSC**, bật nguồn rồi chọn
doanh nghiệp chia sẻ có mã cổ phiếu và một năm tài chính. Xác nhận phạm vi
hợp nhất và kỳ tài chính theo năm dương lịch sau khi đối chiếu nguồn.
Worker nhập các kỳ năm/quý có trong phản hồi và đưa các dòng tiền tệ VND vào
**Rà soát dữ liệu**. Sau khi duyệt, tính chỉ số như báo cáo chia sẻ khác.
Số kỳ và chỉ tiêu phụ thuộc vào dữ liệu nguồn cung cấp cho tài khoản đã cấu hình.
