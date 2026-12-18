"""Public Financial Data API routes."""

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status

from demo_app import banking, fx
from demo_app.deps import ConfigDep, FxClientDep, RateCacheDep, SessionDep
from demo_app.runtime_config import FX_CACHED_RATES_FLAG, FX_ROUNDING_V2_FLAG
from demo_app.schemas import (
    AccountBalanceOut,
    CompanyOut,
    FinancialRecordOut,
    FinancialsOut,
    JobIn,
    JobOut,
    TransactionOut,
    TransactionsOut,
    TransferIn,
    TransferOut,
)

router = APIRouter()


def _not_found(exc: banking.NotFoundError) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, str(exc))


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/api/companies")
def list_companies(
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[CompanyOut]:
    companies = banking.list_companies(session, limit, offset)
    return [CompanyOut.model_validate(company) for company in companies]


@router.get("/api/financials/{company_id}")
def company_financials(company_id: int, session: SessionDep) -> FinancialsOut:
    try:
        company, records = banking.company_financials(session, company_id)
    except banking.NotFoundError as exc:
        raise _not_found(exc) from exc
    return FinancialsOut(
        company=CompanyOut.model_validate(company),
        records=[FinancialRecordOut.model_validate(record) for record in records],
    )


@router.get("/api/accounts/{account_id}/transactions")
def account_transactions(
    account_id: int, session: SessionDep, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> TransactionsOut:
    try:
        transactions = banking.account_transactions(session, account_id, limit)
    except banking.NotFoundError as exc:
        raise _not_found(exc) from exc
    return TransactionsOut(
        account_id=account_id,
        transactions=[TransactionOut.model_validate(item) for item in transactions],
    )


@router.post("/api/transfers")
def create_transfer(body: TransferIn, session: SessionDep) -> TransferOut:
    try:
        source, target = banking.transfer(
            session, body.from_account_id, body.to_account_id, body.amount
        )
    except banking.NotFoundError as exc:
        raise _not_found(exc) from exc
    except banking.CurrencyMismatchError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except banking.InsufficientFundsError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return TransferOut(
        source=AccountBalanceOut.model_validate(source),
        target=AccountBalanceOut.model_validate(target),
    )


@router.get("/api/fx/quote")
def fx_quote(
    from_currency: Annotated[str, Query(alias="from", pattern="^(USD|EUR|GBP|CHF|JPY)$")],
    to_currency: Annotated[str, Query(alias="to", pattern="^(USD|EUR|GBP|CHF|JPY)$")],
    client: FxClientDep,
    cache: RateCacheDep,
    config: ConfigDep,
    amount: Annotated[Decimal, Query(gt=0, le=1_000_000, decimal_places=2)] = Decimal("100.00"),
) -> fx.Quote:
    try:
        return fx.quote(
            client,
            cache,
            from_currency,
            to_currency,
            amount,
            use_cached_rates=config.flag(FX_CACHED_RATES_FLAG),
            rounding_v2=config.flag(FX_ROUNDING_V2_FLAG),
        )
    except fx.FxProviderTimeoutError as exc:
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, "rate provider timed out") from exc
    except fx.FxProviderError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "rate provider error") from exc
    except fx.NoCachedRatesError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc


@router.post("/api/processing-jobs", status_code=status.HTTP_201_CREATED)
def create_job(body: JobIn, session: SessionDep) -> JobOut:
    try:
        job = banking.create_job(session, body.job_type, body.company_id)
    except banking.NotFoundError as exc:
        raise _not_found(exc) from exc
    return JobOut.model_validate(job)


@router.get("/api/processing-jobs/{job_id}")
def get_job(job_id: int, session: SessionDep) -> JobOut:
    try:
        job = banking.get_job(session, job_id)
    except banking.NotFoundError as exc:
        raise _not_found(exc) from exc
    return JobOut.model_validate(job)
