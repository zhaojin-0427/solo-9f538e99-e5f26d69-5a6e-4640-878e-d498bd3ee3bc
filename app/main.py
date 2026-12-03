"""FastAPI 入口：单条直焊缝复扫交接服务。

启动：uvicorn app.main:app --host 0.0.0.0 --port 8000
文档：http://localhost:8000/docs
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, status

from . import database as db
from . import service
from .schemas import (
    OrderCreate,
    RepairCreate,
    ReportCreate,
    WeldCreate,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    yield


app = FastAPI(
    title="直焊缝复扫交接服务",
    version="1.0.0",
    description=(
        "补焊只动一段、其余区段沿用原扫查结果的复扫交接。"
        "位置为整数毫米，区间一律 [start, end)（含起点不含终点）。"
    ),
    lifespan=lifespan,
)


def get_conn():
    with db.connect() as conn:
        yield conn


def _ranges_out(ranges: list[tuple[int, int]]) -> list[dict[str, Any]]:
    return [{"start_mm": s, "end_mm": e} for s, e in ranges]


def _weld_out(weld: dict[str, Any]) -> dict[str, Any]:
    return {
        **weld,
        "repair_ranges": _ranges_out(weld["repair_ranges"]),
        "open_repair_ranges": _ranges_out(weld["open_repair_ranges"]),
        "verified_ranges": _ranges_out(weld["verified_ranges"]),
        "pending_ranges": _ranges_out(weld["pending_ranges"]),
    }


def _report_out(rep: dict[str, Any]) -> dict[str, Any]:
    return {
        **rep,
        "reported_range": {"start_mm": rep["reported_range"][0], "end_mm": rep["reported_range"][1]},
        "accepted_ranges": _ranges_out(rep["accepted_ranges"]),
        "invalid_ranges": _ranges_out(rep["invalid_ranges"]),
        "refill_ranges": _ranges_out(rep["refill_ranges"]),
    }


def _order_out(order: dict[str, Any]) -> dict[str, Any]:
    out = {
        **{k: v for k, v in order.items() if k != "reports"},
        "pickup_repairs": _ranges_out(order["pickup_repairs"]),
    }
    if "reports" in order:
        out["reports"] = [_report_out(r) for r in order["reports"]]
    return out


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


# --------------------------------------------------------------------------- #
# 焊缝
# --------------------------------------------------------------------------- #

@app.post("/welds", status_code=status.HTTP_201_CREATED, tags=["welds"])
def create_weld(body: WeldCreate, conn=Depends(get_conn)) -> dict[str, Any]:
    weld = service.create_weld(conn, body.length_mm)
    return _weld_out(service.get_weld_detail(conn, weld["id"]))


@app.get("/welds/{weld_id}", tags=["welds"])
def weld_detail(weld_id: int, conn=Depends(get_conn)) -> dict[str, Any]:
    try:
        return _weld_out(service.get_weld_detail(conn, weld_id))
    except service.DomainError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/welds/{weld_id}/pending", tags=["welds"])
def weld_pending(weld_id: int, conn=Depends(get_conn)) -> dict[str, Any]:
    """班长查询：当前待扫区段。"""
    try:
        detail = service.get_weld_detail(conn, weld_id)
    except service.DomainError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "weld_id": weld_id,
        "length_mm": detail["length_mm"],
        "pending_ranges": _ranges_out(detail["pending_ranges"]),
    }


@app.get("/welds/{weld_id}/repairs", tags=["welds"])
def weld_repairs(weld_id: int, conn=Depends(get_conn)) -> list[dict[str, Any]]:
    try:
        repairs = service.list_repairs(conn, weld_id)
    except service.DomainError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return [
        {
            "id": r["id"],
            "seq": r["seq"],
            "start_mm": r["start_mm"],
            "end_mm": r["end_mm"],
            "reverified": r["reverified"],
            "created_at": r["created_at"],
        }
        for r in repairs
    ]


@app.get("/welds/{weld_id}/orders", tags=["welds"])
def weld_orders(weld_id: int, conn=Depends(get_conn)) -> list[dict[str, Any]]:
    try:
        orders = service.list_orders(conn, weld_id)
    except service.DomainError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return [_order_out(o) for o in orders]


# --------------------------------------------------------------------------- #
# 补焊
# --------------------------------------------------------------------------- #

@app.post("/welds/{weld_id}/repairs", status_code=status.HTTP_201_CREATED, tags=["repairs"])
def add_repair(weld_id: int, body: RepairCreate, conn=Depends(get_conn)) -> dict[str, Any]:
    """补焊入账：只从已验范围扣掉补焊覆盖的部分（返回实际扣除范围）。"""
    try:
        repair = service.add_repair(conn, weld_id, body.start_mm, body.end_mm)
    except service.DomainError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "id": repair["id"],
        "seq": repair["seq"],
        "weld_id": repair["weld_id"],
        "range": {"start_mm": repair["start_mm"], "end_mm": repair["end_mm"]},
        "removed_verified_ranges": _ranges_out(repair["removed_verified_ranges"]),
        "created_at": repair["created_at"],
    }


# --------------------------------------------------------------------------- #
# 领单 / 回报
# --------------------------------------------------------------------------- #

@app.post("/orders", status_code=status.HTTP_201_CREATED, tags=["orders"])
def create_order(body: OrderCreate, conn=Depends(get_conn)) -> dict[str, Any]:
    """探伤员按区段领单，返回单号及领单时刻的补焊快照。"""
    try:
        order = service.create_order(
            conn,
            body.weld_id,
            body.start_mm,
            body.end_mm,
            body.inspector,
            body.order_type,
        )
    except service.DomainError as exc:
        msg = str(exc)
        code = 404 if "不存在" in msg else 400
        raise HTTPException(status_code=code, detail=msg) from exc
    return _order_out(order)


@app.get("/orders/{order_id}", tags=["orders"])
def order_detail(order_id: int, conn=Depends(get_conn)) -> dict[str, Any]:
    try:
        return _order_out(service.get_order_detail(conn, order_id))
    except service.DomainError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/reports", status_code=status.HTTP_201_CREATED, tags=["reports"])
def submit_report(body: ReportCreate, conn=Depends(get_conn)) -> dict[str, Any]:
    """凭单号回报合格范围。

    - 与领单后新增补焊相交的部分列入 invalid_ranges（失效范围）；
    - accept_partial=true：当场收下其余合格结果；
    - accept_partial=false：整单退回，refill_ranges 为可凭原单拆开补报的范围。
    """
    try:
        report = service.submit_report(
            conn, body.order_id, body.start_mm, body.end_mm, body.accept_partial
        )
    except service.DomainError as exc:
        msg = str(exc)
        code = 404 if "不存在" in msg else 400
        raise HTTPException(status_code=code, detail=msg) from exc
    return _report_out(report)
