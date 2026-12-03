import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.api.v1.admin import router as admin_router
from app.api.v1.chat import router as chat_router
from app.api.v1.analytics import router as analytics_router
from app.api.v1.reports import router as reports_router
from app.api.v1.companies import router as companies_router
from app.api.v1.auth import router as auth_router
from app.api.v1.private_companies import router as private_companies_router
app = FastAPI(
    title="FinSight API",
    description="API phân tích báo cáo tài chính",
    version="0.1.0",
)
cors_origins = [
    origin.strip()
    for origin in os.getenv(
        "FINSIGHT_CORS_ORIGINS",
        "http://127.0.0.1:5173,http://localhost:5173",
    ).split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(companies_router, prefix="/api/v1")
app.include_router(reports_router, prefix="/api/v1")
app.include_router(auth_router, prefix="/api/v1")
app.include_router(private_companies_router, prefix="/api/v1")
app.include_router(analytics_router, prefix="/api/v1")

app.include_router(chat_router, prefix="/api/v1")

app.include_router(admin_router, prefix="/api/v1")

@app.get("/health")
def health_check():
    return {"status": "ok"}
