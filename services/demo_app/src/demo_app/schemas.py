"""Request and response models of the public and admin APIs."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class OrmModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class CompanyOut(OrmModel):
    id: int
    name: str
    sector: str
    country: str


class FinancialRecordOut(OrmModel):
    period_end: date
    revenue: Decimal
    net_income: Decimal
    total_assets: Decimal
    total_liabilities: Decimal
    cash: Decimal


class FinancialsOut(BaseModel):
    company: CompanyOut
    records: list[FinancialRecordOut]


class TransactionOut(OrmModel):
    id: int
    amount: Decimal
    kind: str
    created_at: datetime


class TransactionsOut(BaseModel):
    account_id: int
    transactions: list[TransactionOut]


class TransferIn(BaseModel):
    from_account_id: int = Field(gt=0)
    to_account_id: int = Field(gt=0)
    amount: Decimal = Field(gt=0, le=1_000_000, decimal_places=2)

    @model_validator(mode="after")
    def _different_accounts(self) -> Self:
        if self.from_account_id == self.to_account_id:
            raise ValueError("from_account_id and to_account_id must differ")
        return self


class AccountBalanceOut(OrmModel):
    id: int
    currency: str
    balance: Decimal


class TransferOut(BaseModel):
    source: AccountBalanceOut
    target: AccountBalanceOut


class JobIn(BaseModel):
    job_type: Literal["settlement", "reconciliation"]
    company_id: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _settlement_needs_company(self) -> Self:
        if self.job_type == "settlement" and self.company_id is None:
            raise ValueError("settlement jobs need a company_id")
        return self


class JobOut(OrmModel):
    id: int
    job_type: str
    company_id: int | None
    status: str
    attempts: int
    error: str | None
    result: dict[str, Any] | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class PoolSizeIn(BaseModel):
    pool_size: int = Field(ge=1, le=50)


class ConcurrencyLimitIn(BaseModel):
    limit: int = Field(ge=1, le=128)


class FlagIn(BaseModel):
    enabled: bool


class ConcurrencyIn(BaseModel):
    concurrency: int = Field(ge=0, le=8)


class ChangedOut(BaseModel):
    changed: bool


ConfigOut = dict[str, Any]
