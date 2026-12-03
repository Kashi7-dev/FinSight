from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class CompanyProfileCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    ticker_symbol: str | None = Field(default=None, max_length=20)
    country_code: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    industry: str | None = Field(default=None, max_length=100, pattern=r"\S")


class CompanySummary(BaseModel):
    id: UUID
    name: str
    ticker_symbol: str | None
    country_code: str | None = None
    industry: str | None = None

    model_config = ConfigDict(from_attributes=True)


class PrivateCompanyCreate(CompanyProfileCreate):
    pass


class PrivateCompanyUpdate(CompanyProfileCreate):
    name: str | None = Field(default=None, min_length=1, max_length=255)

    model_config = ConfigDict(extra="forbid")
