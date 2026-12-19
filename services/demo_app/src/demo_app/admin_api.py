"""Admin API: config read plus the remediation catalog actions. Every route needs `X-Admin-Key`."""

from fastapi import APIRouter, Depends, HTTPException, status

from demo_app import admin_ops
from demo_app.deps import ActorDep, ConfigDep, DatabaseDep, require_admin_key
from demo_app.schemas import (
    ChangedOut,
    ConcurrencyIn,
    ConcurrencyLimitIn,
    ConfigOut,
    FlagIn,
    PoolSizeIn,
)

router = APIRouter(prefix="/admin", dependencies=[Depends(require_admin_key)])


@router.get("/config")
def read_config(db: DatabaseDep, config: ConfigDep) -> ConfigOut:
    return admin_ops.read_config(db, config)


@router.put("/config/db-pool")
def set_db_pool_size(
    body: PoolSizeIn, db: DatabaseDep, config: ConfigDep, actor: ActorDep
) -> ConfigOut:
    admin_ops.set_db_pool_size(db, config, body.pool_size, actor)
    return admin_ops.read_config(db, config)


@router.put("/config/concurrency-limit")
def set_api_concurrency_limit(
    body: ConcurrencyLimitIn, db: DatabaseDep, config: ConfigDep, actor: ActorDep
) -> ConfigOut:
    admin_ops.set_api_concurrency_limit(db, config, body.limit, actor)
    return admin_ops.read_config(db, config)


@router.put("/flags/{name}")
def set_feature_flag(
    name: str, body: FlagIn, db: DatabaseDep, config: ConfigDep, actor: ActorDep
) -> ConfigOut:
    try:
        admin_ops.set_feature_flag(db, config, name, body.enabled, actor)
    except admin_ops.UnknownTargetError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    return admin_ops.read_config(db, config)


@router.post("/worker-config/restore")
def restore_worker_config(db: DatabaseDep, actor: ActorDep) -> ChangedOut:
    try:
        return ChangedOut(changed=admin_ops.restore_worker_config(db, actor))
    except admin_ops.ActionRefusedError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


@router.put("/worker/concurrency")
def set_worker_concurrency(
    body: ConcurrencyIn, db: DatabaseDep, config: ConfigDep, actor: ActorDep
) -> ConfigOut:
    admin_ops.set_worker_concurrency(db, config, body.concurrency, actor)
    return admin_ops.read_config(db, config)


@router.post("/indexes/{name}/recreate")
def recreate_index(name: str, db: DatabaseDep, actor: ActorDep) -> ChangedOut:
    try:
        return ChangedOut(changed=admin_ops.recreate_index(db, name, actor))
    except admin_ops.UnknownTargetError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc


@router.post("/sessions/{pid}/terminate")
def terminate_blocking_session(pid: int, db: DatabaseDep, actor: ActorDep) -> ChangedOut:
    try:
        admin_ops.terminate_blocking_session(db, pid, actor)
    except admin_ops.ActionRefusedError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return ChangedOut(changed=True)
