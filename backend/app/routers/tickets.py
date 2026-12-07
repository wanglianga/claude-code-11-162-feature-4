"""差旅票证退改签 API：票务端票证/报价、员工改程、经理追加批准、财务核对执行、
退款追踪/双票处置、出纳差额付款复用 /api/cashier/payments 通用通道。"""
from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends

from ..db import get_db
from ..deps import current_user
from ..errors import NotFoundError
from .. import ticket_services as ts
from ..ticket_serializers import (
    change_dict, quote_dict, ticket_dict, queue_bundle, op_dict, refund_dict,
)
from ..schemas import (
    QuoteIn, ChangeCreateIn, ChangeManagerApproveIn, ChangeRejectIn, FinanceVerifyIn,
    ExecuteAtomicIn, ExecuteBuyRefundIn, OpQueryIn, DualDecisionIn, ChangeCancelIn,
)

router = APIRouter(prefix="/api/tickets", tags=["tickets"])

change_router = APIRouter(prefix="/api/ticket-changes", tags=["ticket-changes"])

refund_router = APIRouter(prefix="/api/ticket-refunds", tags=["tickets"])


# ---------------------------------------------------------------- 票务端票证与报价

@router.get("/queue")
def queue(user: sqlite3.Row = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    return queue_bundle(conn, user)


@router.get("/tickets")
def list_tickets(mine: int = 0, user: sqlite3.Row = Depends(current_user),
                 conn: sqlite3.Connection = Depends(get_db)):
    from ..scope import visible_owner_ids
    ids = visible_owner_ids(conn, user)
    if ids is None:
        rows = conn.execute("SELECT * FROM ticket_tickets ORDER BY id DESC").fetchall()
    else:
        q = ",".join("?" * len(ids))
        rows = conn.execute(
            f"SELECT * FROM ticket_tickets WHERE employee_id IN ({q}) ORDER BY id DESC", tuple(ids)
        ).fetchall()
    return {"tickets": [ticket_dict(conn, r) for r in rows]}


@router.get("/tickets/{ticket_id}")
def get_ticket(ticket_id: int, user: sqlite3.Row = Depends(current_user),
               conn: sqlite3.Connection = Depends(get_db)):
    row = conn.execute("SELECT * FROM ticket_tickets WHERE id=?", (ticket_id,)).fetchone()
    if not row:
        raise NotFoundError("票证")
    from ..scope import visible_owner_ids
    ids = visible_owner_ids(conn, user)
    if ids is not None and (row["employee_id"] is None or row["employee_id"] not in ids):
        raise NotFoundError("票证")
    return {"ticket": ticket_dict(conn, row)}


@router.post("/quotes")
def create_quote(body: QuoteIn, user: sqlite3.Row = Depends(current_user),
                 conn: sqlite3.Connection = Depends(get_db)):
    q = ts.create_quote(conn, user, body.model_dump())
    return {"quote": q}


@router.post("/quotes/{quote_id}/expire")
def expire_quote(quote_id: int, user: sqlite3.Row = Depends(current_user),
                 conn: sqlite3.Connection = Depends(get_db)):
    q = ts.expire_quote(conn, user, quote_id)
    return {"quote": quote_dict(q)}


@router.get("/ops/{op_no}")
def get_op(op_no: str, user: sqlite3.Row = Depends(current_user),
           conn: sqlite3.Connection = Depends(get_db)):
    return ts.get_op_by_no(conn, op_no)


# ---------------------------------------------------------------- 改程单

@change_router.get("")
def list_changes(user: sqlite3.Row = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    from ..scope import visible_owner_ids
    ids = visible_owner_ids(conn, user)
    if ids is None:
        rows = conn.execute("SELECT * FROM ticket_changes ORDER BY id DESC").fetchall()
    else:
        q = ",".join("?" * len(ids))
        rows = conn.execute(
            f"SELECT * FROM ticket_changes WHERE employee_id IN ({q}) ORDER BY id DESC", tuple(ids)
        ).fetchall()
    return {"changes": [change_dict(conn, r) for r in rows]}


@change_router.post("")
def create_change(body: ChangeCreateIn, user: sqlite3.Row = Depends(current_user),
                  conn: sqlite3.Connection = Depends(get_db)):
    ch = ts.create_change(conn, user, body.model_dump())
    return {"change": change_dict(conn, ch)}


@change_router.get("/{change_id}")
def get_change(change_id: int, user: sqlite3.Row = Depends(current_user),
               conn: sqlite3.Connection = Depends(get_db)):
    ch = ts._get_change(conn, change_id)
    ts.ensure_change_visible(conn, user, ch)
    return {"change": change_dict(conn, ch)}


@change_router.post("/{change_id}/manager-approve")
def manager_approve(change_id: int, body: ChangeManagerApproveIn,
                    user: sqlite3.Row = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    ch = ts.manager_approve_change(conn, user, change_id, body.model_dump())
    return {"change": change_dict(conn, ch)}


@change_router.post("/{change_id}/manager-reject")
def manager_reject(change_id: int, body: ChangeRejectIn,
                   user: sqlite3.Row = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    ch = ts.manager_reject_change(conn, user, change_id, body.reason)
    return {"change": change_dict(conn, ch)}


@change_router.post("/{change_id}/finance-verify")
def finance_verify(change_id: int, body: FinanceVerifyIn,
                   user: sqlite3.Row = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    ch = ts.finance_verify_change(conn, user, change_id, body.model_dump())
    return {"change": change_dict(conn, ch)}


@change_router.post("/{change_id}/execute-atomic")
def execute_atomic(change_id: int, body: ExecuteAtomicIn | None = None,
                   user: sqlite3.Row = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    script = (body.sim_script if body else "normal") or "normal"
    res = ts.execute_atomic(conn, user, change_id, script)
    return {"change": change_dict(conn, res["change"]), "op": op_dict(res["op"])}


@change_router.post("/{change_id}/execute-buy-refund")
def execute_buy_refund(change_id: int, body: ExecuteBuyRefundIn | None = None,
                       user: sqlite3.Row = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    b = body or ExecuteBuyRefundIn()
    res = ts.execute_buy_refund(conn, user, change_id, b.issue_script, b.refund_script)
    return {
        "change": change_dict(conn, res["change"]),
        "refund": refund_dict(conn, res["refund"]),
        "op": op_dict(res["op"]),
    }


@change_router.post("/{change_id}/query")
def query_change(change_id: int, body: OpQueryIn | None = None,
                 user: sqlite3.Row = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    op_id = body.op_id if body else None
    res = ts.query_op_and_reconcile(conn, user, change_id, op_id)
    return {"change": change_dict(conn, res["change"]),
            "op": op_dict(res["op"]) if res.get("op") else None}


@change_router.post("/{change_id}/dual-decision")
def dual_decision(change_id: int, body: DualDecisionIn,
                  user: sqlite3.Row = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    ch = ts.dual_decision(conn, user, change_id, body.decision, body.note, body.sim_script)
    return {"change": change_dict(conn, ch)}


@change_router.post("/{change_id}/requote")
def requote(change_id: int, user: sqlite3.Row = Depends(current_user),
            conn: sqlite3.Connection = Depends(get_db)):
    ch = ts.requote_change(conn, user, change_id)
    return {"change": change_dict(conn, ch)}


@change_router.post("/{change_id}/cancel")
def cancel(change_id: int, body: ChangeCancelIn | None = None,
           user: sqlite3.Row = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    ch = ts.cancel_change(conn, user, change_id, (body.reason if body else "") or "员工取消")
    return {"change": change_dict(conn, ch)}


@change_router.post("/{change_id}/close")
def close_change(change_id: int, user: sqlite3.Row = Depends(current_user),
                 conn: sqlite3.Connection = Depends(get_db)):
    cert = ts.close_change(conn, user, change_id)
    ch = ts._get_change(conn, change_id)
    return {"certificate": cert, "change": change_dict(conn, ch)}


# ---------------------------------------------------------------- 退款追踪

@refund_router.post("/{refund_id}/query")
def query_refund(refund_id: int, user: sqlite3.Row = Depends(current_user),
                 conn: sqlite3.Connection = Depends(get_db)):
    res = ts.query_refund_and_reconcile(conn, user, refund_id)
    return {"refund": refund_dict(conn, res["refund"]),
            "change": change_dict(conn, res["change"])}
