"""Read and write operations behind the public API. Route functions stay thin and call these."""

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from demo_app.models import Account, Company, FinancialRecord, ProcessingJob, Transaction

JOB_TYPES = ("settlement", "reconciliation")


class NotFoundError(Exception):
    pass


class CurrencyMismatchError(Exception):
    pass


class InsufficientFundsError(Exception):
    pass


def list_companies(session: Session, limit: int, offset: int) -> list[Company]:
    query = select(Company).order_by(Company.id).limit(limit).offset(offset)
    return list(session.scalars(query))


def company_financials(session: Session, company_id: int) -> tuple[Company, list[FinancialRecord]]:
    company = session.get(Company, company_id)
    if company is None:
        raise NotFoundError(f"company {company_id} not found")
    query = (
        select(FinancialRecord)
        .where(FinancialRecord.company_id == company_id)
        .order_by(FinancialRecord.period_end.desc())
    )
    return company, list(session.scalars(query))


def account_transactions(session: Session, account_id: int, limit: int) -> list[Transaction]:
    if session.get(Account, account_id) is None:
        raise NotFoundError(f"account {account_id} not found")
    query = (
        select(Transaction)
        .where(Transaction.account_id == account_id)
        .order_by(Transaction.created_at.desc())
        .limit(limit)
    )
    return list(session.scalars(query))


def transfer(
    session: Session, from_account_id: int, to_account_id: int, amount: Decimal
) -> tuple[Account, Account]:
    """Move money between two accounts of the same currency in one database transaction."""
    # Lock both rows in id order so concurrent transfers cannot deadlock.
    query = (
        select(Account)
        .where(Account.id.in_([from_account_id, to_account_id]))
        .order_by(Account.id)
        .with_for_update()
    )
    accounts = {account.id: account for account in session.scalars(query)}
    source, target = accounts.get(from_account_id), accounts.get(to_account_id)
    if source is None or target is None:
        missing = from_account_id if source is None else to_account_id
        raise NotFoundError(f"account {missing} not found")
    if source.currency != target.currency:
        raise CurrencyMismatchError("accounts use different currencies")
    if source.balance < amount:
        raise InsufficientFundsError("insufficient funds")
    source.balance -= amount
    target.balance += amount
    session.add_all(
        [
            Transaction(account_id=source.id, amount=amount, kind="transfer_out"),
            Transaction(account_id=target.id, amount=amount, kind="transfer_in"),
        ]
    )
    session.commit()
    return source, target


def create_job(session: Session, job_type: str, company_id: int | None) -> ProcessingJob:
    if company_id is not None and session.get(Company, company_id) is None:
        raise NotFoundError(f"company {company_id} not found")
    job = ProcessingJob(job_type=job_type, company_id=company_id, status="queued", attempts=0)
    session.add(job)
    session.commit()
    return job


def get_job(session: Session, job_id: int) -> ProcessingJob:
    job = session.get(ProcessingJob, job_id)
    if job is None:
        raise NotFoundError(f"job {job_id} not found")
    return job
