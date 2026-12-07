"""退改签子系统序列化：票证、报价、改程单（含票证链/资金链/待办/关单闸门）。"""
from __future__ import annotations

import sqlite3
from typing import Any

from .money import cents_to_yuan
from .serializers import jloads, user_brief, user_by_id, payment_dict


def yuan(v: int | None) -> str:
    return cents_to_yuan(int(v or 0))


def segment_dict(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["price_yuan"] = yuan(row["price_cents"])
    return d


def ticket_dict(conn: sqlite3.Connection, row: sqlite3.Row, *, with_segments: bool = True) -> dict[str, Any]:
    d = dict(row)
    d["face_total_yuan"] = yuan(row["face_total_cents"])
    d["paid_yuan"] = yuan(row["paid_cents"])
    emp = user_by_id(conn, row["employee_id"])
    d["employee"] = user_brief(emp)
    if with_segments:
        d["segments"] = [segment_dict(s) for s in
                         conn.execute("SELECT * FROM ticket_segments WHERE ticket_id=? ORDER BY seq,id",
                                      (row["id"],)).fetchall()]
    latest = conn.execute(
        "SELECT id, code, status, protocol FROM ticket_changes WHERE old_ticket_id=? "
        "ORDER BY id DESC LIMIT 1", (row["id"],)).fetchone()
    d["latest_change"] = dict(latest) if latest else None
    active = conn.execute(
        "SELECT id, code, status FROM ticket_changes WHERE old_ticket_id=? "
        "AND status NOT IN ('completed','cancelled','manager_rejected') ORDER BY id DESC LIMIT 1",
        (row["id"],)).fetchone()
    d["active_change"] = dict(active) if active else None
    return d


def quote_dict(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    for k in ("old_base_cents", "refund_fee_cents", "refund_net_cents", "business_standard_cents",
              "business_promo_cents", "private_cents", "atomic_change_fee_cents",
              "atomic_topup_cents", "buy_advance_cents", "buy_net_add_cents"):
        d[k.replace("_cents", "_yuan")] = yuan(row[k])
    d["target_segments"] = jloads(row["target_json"], [])
    d["operated_segment_ids"] = jloads(row["operated_segment_ids_json"], [])
    d["valid_now"] = row["status"] == "active"
    return d


def todo_dict(row: sqlite3.Row) -> dict[str, Any]:
    return dict(row)


def refund_dict(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    for k in ("gross_cents", "fee_cents", "net_cents", "confirmed_cents"):
        d[k.replace("_cents", "_yuan")] = yuan(row[k])
    d["segment_ids"] = jloads(row["segment_ids_json"], [])
    op = conn.execute("SELECT * FROM ticket_ops WHERE id=?", (row["op_id"],)).fetchone() if row["op_id"] else None
    d["op"] = op_dict(op) if op else None
    return d


def op_dict(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["amount_yuan"] = yuan(row["amount_cents"])
    d["fee_yuan"] = yuan(row["fee_cents"])
    d["request"] = jloads(row["request_json"], {})
    d["result"] = jloads(row["result_json"], {})
    return d


def change_closure(conn: sqlite3.Connection, ch: sqlite3.Row) -> dict[str, Any]:
    """改程关单闸门：票务操作/退款/双票待办/差额付款全部清结。"""
    blockers: list[dict[str, Any]] = []
    status = ch["status"]
    terminal_states = {"funds_settled", "completed"}
    if status not in terminal_states and status != "completed":
        blockers.append({"code": "change_not_settled",
                         "message": f"改程单当前状态为「{CHANGE_STATUS_LABEL.get(status, status)}」，资金/票证链尚未清结"})
    unknown_ops = conn.execute(
        "SELECT COUNT(*) c FROM ticket_ops WHERE change_id=? AND status='unknown'", (ch["id"],)).fetchone()["c"]
    if unknown_ops:
        blockers.append({"code": "op_unknown", "message": f"有 {unknown_ops} 个票务操作结果未知，须按原操作号查询确认"})
    open_refunds = conn.execute(
        "SELECT refund_no, status FROM ticket_refunds WHERE change_id=? AND status IN ('pending','unknown')",
        (ch["id"],)).fetchall()
    for r in open_refunds:
        blockers.append({"code": "refund_open",
                         "message": f"原票退款 {r['refund_no']} 状态 {r['status']}：应退未确认回款，继续追退款号"})
    # 失败/被拒的退款尝试作为事实保留；只有“最近一次”退款仍失败时才阻断
    # （后续重试成功后，旧失败尝试是历史，不再挡关单）
    latest_refund = conn.execute(
        "SELECT refund_no, status, fail_reason FROM ticket_refunds WHERE change_id=? "
        "ORDER BY attempt DESC, id DESC LIMIT 1", (ch["id"],)).fetchone()
    if latest_refund and latest_refund["status"] in ("rejected", "failed"):
        blockers.append({"code": "refund_failed",
                         "message": f"最近一次原票退款 {latest_refund['refund_no']} 未成功"
                                    f"（{latest_refund['fail_reason'] or latest_refund['status']}）：两张票现状须处置"})
    open_todos = conn.execute(
        "SELECT id, title, kind FROM ticket_todos WHERE change_id=? AND status='open' ORDER BY id",
        (ch["id"],)).fetchall()
    for t in open_todos:
        blockers.append({"code": "todo_open", "message": f"责任待办未关闭：{t['title']}", "todo_id": t["id"], "kind": t["kind"]})
    pay_id = ch["topup_payment_id"]
    if pay_id:
        p = conn.execute("SELECT status, amount_cents FROM payment_orders WHERE id=?", (pay_id,)).fetchone()
        if p and p["status"] != "succeeded":
            blockers.append({"code": "topup_unpaid",
                             "message": f"出纳差额付款 {yuan(p['amount_cents'])} 元尚未到账（状态 {p['status']}）"})
    return {"can_close": len(blockers) == 0, "blockers": blockers}


CHANGE_STATUS_LABEL = {
    "submitted": "员工已提交",
    "manager_rejected": "经理已驳回",
    "manager_approved": "经理已批准追加额度",
    "finance_verified": "财务已核原票",
    "executing": "票务执行中（结果未知）",
    "op_rejected": "票务端明确拒绝（旧票仍有效）",
    "atomic_done": "原子换票成功（待出纳差额）",
    "new_issued": "新票已出（待退旧票）",
    "refund_tracking": "退票在途/未知（追踪退款号）",
    "dual_tickets": "双票并存待处置",
    "dual_kept": "已确认保留双票（后续待办）",
    "funds_pending": "差额付款待出纳执行",
    "funds_settled": "资金差额已结清",
    "completed": "改程已关单",
    "cancelled": "已取消",
}


def change_dict(conn: sqlite3.Connection, ch: sqlite3.Row) -> dict[str, Any]:
    d = dict(ch)
    d["status_label"] = CHANGE_STATUS_LABEL.get(ch["status"], ch["status"])
    for k in ("max_additional_cents", "old_base_cents", "expected_refund_cents", "confirmed_refund_cents",
              "net_additional_cents", "private_bear_cents", "employee_advance_cents"):
        d[k.replace("_cents", "_yuan")] = yuan(ch[k]) if ch[k] is not None else None
    d["manager_scope"] = jloads(ch["manager_scope_json"], {})
    d["finance_check"] = jloads(ch["finance_check_json"], {})
    d["target"] = jloads(ch["target_json"], {})
    d["quote_snapshot"] = jloads(ch["quote_snapshot_json"], {})
    d["operated_segment_ids"] = jloads(ch["operated_segment_ids_json"], [])
    emp = user_by_id(conn, ch["employee_id"])
    d["employee"] = user_brief(emp)
    for col, name in (("approved_by", "approver"), ("rejected_by", "rejecter"), ("verified_by", "verifier")):
        u = user_by_id(conn, ch[col])
        d[f"{name}_name"] = u["name"] if u else None

    old_ticket = conn.execute("SELECT * FROM ticket_tickets WHERE id=?", (ch["old_ticket_id"],)).fetchone()
    d["old_ticket"] = ticket_dict(conn, old_ticket) if old_ticket else None
    new_ticket = conn.execute("SELECT * FROM ticket_tickets WHERE id=?", (ch["new_ticket_id"],)).fetchone()
    d["new_ticket"] = ticket_dict(conn, new_ticket) if new_ticket else None

    q = conn.execute("SELECT * FROM ticket_quotes WHERE id=?", (ch["quote_id"],)).fetchone() if ch["quote_id"] else None
    d["quote"] = quote_dict(q) if q else None

    ops = conn.execute("SELECT * FROM ticket_ops WHERE change_id=? ORDER BY id", (ch["id"],)).fetchall()
    d["ops"] = [op_dict(o) for o in ops]
    refunds = conn.execute("SELECT * FROM ticket_refunds WHERE change_id=? ORDER BY attempt,id", (ch["id"],)).fetchall()
    d["refunds"] = [refund_dict(conn, r) for r in refunds]
    todos = conn.execute("SELECT * FROM ticket_todos WHERE change_id=? ORDER BY id", (ch["id"],)).fetchall()
    tlist = []
    for t in todos:
        td = todo_dict(t)
        assignee = user_by_id(conn, t["assignee_id"])
        resolver = user_by_id(conn, t["resolved_by"])
        td["assignee_name"] = assignee["name"] if assignee else t["assignee_role"]
        td["resolved_by_name"] = resolver["name"] if resolver else None
        tlist.append(td)
    d["todos"] = tlist

    # 关联报销单（跨报销单关联）
    for col, key in (("original_report_id", "original_report"), ("change_report_id", "change_report")):
        rid = ch[col]
        if rid:
            r = conn.execute("SELECT id, code, status, title FROM reports WHERE id=?", (rid,)).fetchone()
            d[key] = dict(r) if r else None
        else:
            d[key] = None
    if ch["original_line_id"]:
        ln = conn.execute(
            """SELECT l.id, l.seq, l.status, l.recognized_cents, l.paid_cents, l.description,
                      r.code AS report_code
               FROM expense_lines l JOIN reports r ON r.id=l.report_id WHERE l.id=?""",
            (ch["original_line_id"],)).fetchone()
        d["original_line"] = dict(ln) if ln else None
    else:
        d["original_line"] = None

    pay = conn.execute("SELECT * FROM payment_orders WHERE id=?", (ch["topup_payment_id"],)).fetchone() if ch["topup_payment_id"] else None
    d["topup_payment"] = payment_dict(conn, pay) if pay else None
    d["closure"] = change_closure(conn, ch)
    return d


def queue_bundle(conn: sqlite3.Connection, user: sqlite3.Row) -> dict[str, Any]:
    """各角色工作台计数与队列（页面一次性拉取）。"""
    role = user["role"]
    out: dict[str, Any] = {}
    all_changes = conn.execute("SELECT * FROM ticket_changes ORDER BY id DESC").fetchall()
    visible_ids = None
    from .scope import visible_owner_ids
    visible_ids = visible_owner_ids(conn, user)
    rows = [c for c in all_changes if visible_ids is None or c["employee_id"] in visible_ids]
    out["changes"] = [change_dict(conn, c) for c in rows]
    out["my_changes"] = [change_dict(conn, c) for c in all_changes if c["employee_id"] == user["id"]]
    # 经理审批队列按直属团队可见范围过滤；财务/出纳/管理员可见全部
    out["manager_queue"] = [change_dict(conn, c) for c in rows if c["status"] == "submitted"]
    out["finance_queue"] = [change_dict(conn, c) for c in all_changes
                            if c["status"] in ("manager_approved", "finance_verified", "executing",
                                               "op_rejected", "refund_tracking", "dual_tickets",
                                               "dual_kept", "funds_pending")]
    out["cashier_topups"] = [payment_dict(conn, p) for p in conn.execute(
        "SELECT * FROM payment_orders WHERE kind='ticket_topup' ORDER BY id DESC").fetchall()]
    out["open_todos"] = [dict(t) for t in conn.execute(
        "SELECT t.*, c.code AS change_code FROM ticket_todos t JOIN ticket_changes c ON c.id=t.change_id "
        "WHERE t.status='open' ORDER BY t.id DESC").fetchall()]
    scope_rows = rows if user["role"] == "manager" else all_changes
    out["counts"] = {
        "total": len(scope_rows),
        "submitted": sum(1 for c in scope_rows if c["status"] == "submitted"),
        "manager_approved": sum(1 for c in scope_rows if c["status"] == "manager_approved"),
        "attention": sum(1 for c in scope_rows if c["status"] in
                         ("executing", "op_rejected", "refund_tracking", "dual_tickets", "dual_kept")),
        "funds_pending": sum(1 for c in scope_rows if c["status"] == "funds_pending"),
        "completed": sum(1 for c in scope_rows if c["status"] == "completed"),
        "open_todos": conn.execute("SELECT COUNT(*) c FROM ticket_todos WHERE status='open'").fetchone()["c"],
    }
    return out
