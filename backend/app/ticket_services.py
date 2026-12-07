"""差旅票证退改签领域编排：申请 → 经理追加批准（范围+上限）→ 财务核原票资金
→ 选定协议真实出票/换票/退票 → 出纳差额 → 关单。

两种执行协议（票务端均提供，本系统在同一已批准改程单内按财务选定协议执行，
员工侧没有绕过经理额度的第二入口）：
  atomic_swap 原子换票：标准新价一次失效旧票被换区段并出新票，只扣净差额+变更费；
  buy_refund 先买后退：促销价先出新票并垫全额，再申请原票原路退回；退款未知/失败
              全程保留追踪与双票现状，不伪作失效、不自动关账。

资金与基础报销调整：旧票实际付款/已报销只作原有基础（关联原报销单与费用行），
改程增量通过“改程追加报销单 + ticket_topup 付款单 + 复式分录”调整到最终真实净成本；
退款在确认回款前不计入，只挂 TICKET_REFUND_RECV 追踪并与新票应付轧差。
"""
from __future__ import annotations

import json
import secrets
import sqlite3
from typing import Any

from . import ledger as L
from . import ticketing as T
from . import services as svc
from .audit import audit
from .errors import ApiError, ConflictError, NotFoundError, PermissionError_, ValidationError_
from .serializers import jloads, user_by_id
from .timeutil import iso

COMPANY_TICKET_PROVIDER = "宏程差旅票务（虚构 HJ-TICKET）"


# ---------------------------------------------------------------- 小工具

def _now() -> str:
    return iso()


def _get_change(conn: sqlite3.Connection, change_id: int) -> sqlite3.Row:
    ch = conn.execute("SELECT * FROM ticket_changes WHERE id=?", (change_id,)).fetchone()
    if not ch:
        raise NotFoundError("改程单")
    return ch


def _get_quote_row(conn: sqlite3.Connection, quote_id: int) -> sqlite3.Row:
    q = conn.execute("SELECT * FROM ticket_quotes WHERE id=?", (quote_id,)).fetchone()
    if not q:
        raise NotFoundError("报价单")
    return q


def ensure_change_visible(conn: sqlite3.Connection, user: sqlite3.Row, ch: sqlite3.Row) -> None:
    if user["role"] in ("finance", "cashier", "admin"):
        return
    if user["role"] == "manager":
        team = {r["id"] for r in conn.execute("SELECT id FROM users WHERE manager_id=?", (user["id"],)).fetchall()}
        if ch["employee_id"] == user["id"] or ch["employee_id"] in team:
            return
        raise NotFoundError("改程单")
    if ch["employee_id"] != user["id"]:
        raise NotFoundError("改程单")


def _add_todo(conn, change_id: int, kind: str, title: str, detail: str,
              assignee_role: str, *, assignee_id: int | None = None, anchor: str = "",
              at: str | None = None) -> sqlite3.Row:
    ts = at or _now()
    cur = conn.execute(
        """INSERT INTO ticket_todos (change_id, kind, title, detail, assignee_role, assignee_id,
              status, anchor_ref, created_at)
           VALUES (?,?,?,?,?,?,'open',?,?)""",
        (change_id, kind, title, detail, assignee_role, assignee_id, anchor, ts))
    return conn.execute("SELECT * FROM ticket_todos WHERE id=?", (cur.lastrowid,)).fetchone()


def _has_open_todo(conn, change_id: int, kind: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM ticket_todos WHERE change_id=? AND kind=? AND status='open' LIMIT 1",
        (change_id, kind)).fetchone())


def _resolve_todos(conn, change_id: int, kind: str, actor: sqlite3.Row | None, note: str) -> None:
    ts = _now()
    conn.execute(
        "UPDATE ticket_todos SET status='done', resolved_at=?, resolved_by=?, resolve_note=? "
        "WHERE change_id=? AND kind=? AND status='open'",
        (ts, actor["id"] if actor else None, note, change_id, kind))


def _emp(conn, ch: sqlite3.Row) -> sqlite3.Row:
    return svc.get_user(conn, ch["employee_id"])


# ---------------------------------------------------------------- 报价

def create_quote(conn: sqlite3.Connection, user: sqlite3.Row, data: dict[str, Any]) -> dict[str, Any]:
    if user["role"] not in ("employee", "admin"):
        raise PermissionError_("只有员工可以为本人票证发起改程报价")
    ticket = T.get_ticket(conn, int(data["ticket_id"]))
    if not ticket:
        raise NotFoundError("票务端票证")
    if user["role"] == "employee" and ticket["employee_id"] != user["id"]:
        raise PermissionError_("只能对本人名下票证办理退改签；非本人票不能按整张票操作",
                               code="ticket_not_owner")
    segments = T.list_segments(conn, ticket["id"])
    seg_by_id = {s["id"]: s for s in segments}
    operated_ids = [int(x) for x in data.get("operated_segment_ids", [])]
    if not operated_ids:
        raise ValidationError_("请至少选择一个要改/退的可用区段")
    if len(set(operated_ids)) != len(operated_ids):
        raise ValidationError_("区段不能重复选择")
    for sid in operated_ids:
        seg = seg_by_id.get(sid)
        if not seg:
            raise ValidationError_(f"区段 #{sid} 不属于票证 {ticket['ticket_no']}")
        if seg["status"] != "available":
            raise ConflictError(
                f"区段 {seg['service_date']} {seg['from_station']}→{seg['to_station']} 状态为"
                f"「{seg['status']}」，已使用/已退/已换区段不能再次按未使用操作",
                code="segment_not_available", details={"segment_id": sid, "status": seg["status"]})
    target = data.get("target_segments") or []
    if not target:
        raise ValidationError_("请填写新行程的日期与路线")
    biz = [t for t in target if t.get("scope", "business") != "private"]
    if not biz:
        raise ValidationError_("新行程至少包含一个公务区段（经理批准的是明确公务行程目标）")
    for t in target:
        if not t.get("service_date") or not t.get("from_station") or not t.get("to_station"):
            raise ValidationError_("每个新区段必须包含服务日期、出发站与到达站")
        try:
            parts = t["service_date"].split("-")
            if len(parts) != 3 or not all(p.isdigit() for p in parts):
                raise ValueError
        except (AttributeError, TypeError, ValueError):
            raise ValidationError_("服务日期格式应为 YYYY-MM-DD")

    # 含已使用区段时，不允许把整张票当作未使用票操作（必须显式限定可用区段）
    used_any = any(s["status"] == "used" for s in segments)
    if used_any and set(operated_ids) == set(seg_by_id.keys()):
        raise ConflictError(
            "该票含已使用区段（如已乘去程），不能按整张未使用票办理；请只选择需要改期的未使用区段，"
            "已使用事实保留不删除", code="partial_used_must_scope")

    bundle = T.build_quote(ticket, segments, operated_ids, target)
    qrow = T.create_quote_row(conn, bundle, script=data.get("sim_script", "normal"),
                               created_by=user["id"])
    audit(conn, actor_id=user["id"], actor_name=user["name"], action="ticket.quote",
          entity_type="ticket_quote", entity_id=qrow["id"],
          detail={"quote_no": qrow["quote_no"], "ticket_no": ticket["ticket_no"],
                  "atomic_topup_cents": bundle["atomic_topup_cents"],
                  "buy_net_add_cents": bundle["buy_net_add_cents"]})
    from .ticket_serializers import quote_dict
    return quote_dict(qrow)


def expire_quote(conn: sqlite3.Connection, actor: sqlite3.Row, quote_id: int) -> sqlite3.Row:
    if actor["role"] not in ("finance", "admin"):
        raise PermissionError_("只有财务/管理员可以标记报价过期（演示时效场景）")
    q = _get_quote_row(conn, quote_id)
    conn.execute("UPDATE ticket_quotes SET status='expired' WHERE id=?", (quote_id,))
    audit(conn, actor_id=actor["id"], actor_name=actor["name"], action="ticket.quote_expire",
          entity_type="ticket_quote", entity_id=quote_id, detail={"quote_no": q["quote_no"]})
    return _get_quote_row(conn, quote_id)


# ---------------------------------------------------------------- 员工提交改程

def _find_original_link(conn: sqlite3.Connection, ticket: sqlite3.Row) -> dict[str, Any]:
    """按票号找原票对应的报销票据/费用行/报销单（原票已报销事实）。"""
    rcpt = conn.execute(
        "SELECT * FROM receipts WHERE receipt_no=? ORDER BY id DESC LIMIT 1",
        (ticket["ticket_no"],)).fetchone()
    if not rcpt:
        return {"report_id": None, "line_id": None, "receipt_id": None,
                "paid_cents": int(ticket["paid_cents"]), "reimbursed_cents": 0,
                "report_code": None, "line_status": None}
    line = conn.execute(
        """SELECT l.*, r.code AS report_code, r.id AS report_id
           FROM expense_lines l JOIN reports r ON r.id=l.report_id
           WHERE l.receipt_id=? AND l.status NOT IN ('rejected','cancelled')
           ORDER BY l.id DESC LIMIT 1""", (rcpt["id"],)).fetchone()
    reimbursed = 0
    if line and line["status"] == "approved" and line["recognized_cents"] is not None:
        reimbursed = int(line["recognized_cents"])
    return {"report_id": line["report_id"] if line else None,
            "line_id": line["id"] if line else None,
            "receipt_id": rcpt["id"],
            "paid_cents": int(ticket["paid_cents"]),
            "reimbursed_cents": reimbursed,
            "report_code": line["report_code"] if line else None,
            "line_status": line["status"] if line else None}


def create_change(conn: sqlite3.Connection, user: sqlite3.Row, data: dict[str, Any]) -> sqlite3.Row:
    if user["role"] != "employee":
        raise PermissionError_("只有员工可以提交改程申请")
    q = conn.execute("SELECT * FROM ticket_quotes WHERE quote_no=?", (data["quote_no"],)).fetchone()
    if not q:
        raise NotFoundError("报价单")
    if not T.quote_valid(q):
        raise ConflictError("报价已过期或已使用，请重新报价后再提交改程", code="quote_expired",
                            details={"quote_no": q["quote_no"], "expires_at": q["expires_at"]})
    ticket = T.get_ticket(conn, q["ticket_id"])
    if not ticket:
        raise NotFoundError("票务端票证")
    if ticket["employee_id"] != user["id"]:
        raise PermissionError_("只能对本人票证提交改程", code="ticket_not_owner")
    active = conn.execute(
        "SELECT id, code FROM ticket_changes WHERE old_ticket_id=? "
        "AND status NOT IN ('completed','cancelled','manager_rejected') ORDER BY id LIMIT 1",
        (ticket["id"],)).fetchone()
    if active:
        raise ConflictError(
            f"票证 {ticket['ticket_no']} 已有进行中的改程单 {active['code']}；"
            "同一票不能两人/重复同时改，须先完结或取消原单",
            code="ticket_change_in_progress", details={"change_id": active["id"], "code": active["code"]})
    link = _find_original_link(conn, ticket)
    code = svc.gen_code("CHG")
    ts = _now()
    bundle = T.quote_bundle(q)
    cur = conn.execute(
        """INSERT INTO ticket_changes (code, employee_id, old_ticket_id, original_report_id,
              original_line_id, quote_id, quote_snapshot_json, reason, target_json, passenger_name,
              operated_segment_ids_json, status, old_base_cents, expected_refund_cents,
              created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?, 'submitted', ?, 0, ?, ?)""",
        (code, user["id"], ticket["id"], link["report_id"], link["line_id"], q["id"],
         json.dumps(bundle, ensure_ascii=False), data["reason"].strip(),
         json.dumps(bundle["target_segments"], ensure_ascii=False), ticket["passenger_name"],
         json.dumps(bundle["operated_segment_ids"], ensure_ascii=False),
         bundle["old_base_cents"], ts, ts))
    ch_id = cur.lastrowid
    audit(conn, actor_id=user["id"], actor_name=user["name"], action="ticket.change.submit",
          entity_type="ticket_change", entity_id=ch_id,
          detail={"code": code, "ticket_no": ticket["ticket_no"], "quote_no": q["quote_no"],
                  "reason": data["reason"][:120],
                  "original_report": link["report_code"]})
    return _get_change(conn, ch_id)


# ---------------------------------------------------------------- 经理追加批准

def manager_approve_change(conn: sqlite3.Connection, actor: sqlite3.Row, change_id: int,
                           data: dict[str, Any]) -> sqlite3.Row:
    if actor["role"] not in ("manager", "admin"):
        raise PermissionError_("只有直属经理可以批准改程的公务范围与追加上限")
    ch = _get_change(conn, change_id)
    if ch["employee_id"] == actor["id"]:
        raise PermissionError_("经理不能批准本人的改程申请（职责分离）", code="self_approval_blocked")
    if ch["status"] != "submitted":
        raise ConflictError(f"改程单状态为 {ch['status']}，不能批准", code="bad_change_status")
    emp = svc.get_user(conn, ch["employee_id"])
    if actor["role"] == "manager" and emp["manager_id"] != actor["id"]:
        raise PermissionError_("该员工不在你的直属团队审批范围内")
    q = _get_quote_row(conn, ch["quote_id"]) if ch["quote_id"] else None
    bundle = T.quote_bundle(q) if q else jloads(ch["quote_snapshot_json"], {})
    default_cap = max(int(bundle.get("atomic_topup_cents", 0)), int(bundle.get("buy_net_add_cents", 0)))
    cap = int(data.get("max_additional_cents") or default_cap)
    if cap <= 0:
        raise ValidationError_("经理批准的最高追加成本必须为正（分）")
    scope = {
        "passenger_name": ch["passenger_name"],
        "passenger_employee_id": ch["employee_id"],
        "old_ticket_no": conn.execute("SELECT ticket_no FROM ticket_tickets WHERE id=?",
                                      (ch["old_ticket_id"],)).fetchone()["ticket_no"],
        "operated_segment_ids": jloads(ch["operated_segment_ids_json"], []),
        "target_segments": jloads(ch["target_json"], []),
        "max_additional_cents": cap,
        "scope_note": data.get("scope_note", ""),
        "note": data.get("note", ""),
        "confirmed": "批准的是明确旅客与明确行程目标（日期/路线/区段），不是任意一张便宜票",
    }
    ts = _now()
    conn.execute(
        """UPDATE ticket_changes SET status='manager_approved', manager_scope_json=?,
               max_additional_cents=?, manager_note=?, approved_by=?, approved_at=?, updated_at=?
           WHERE id=?""",
        (json.dumps(scope, ensure_ascii=False), cap, data.get("note") or data.get("scope_note", ""),
         actor["id"], ts, ts, change_id))
    audit(conn, actor_id=actor["id"], actor_name=actor["name"], action="ticket.change.manager_approve",
          entity_type="ticket_change", entity_id=change_id,
          detail={"max_additional_cents": cap, "passenger": ch["passenger_name"],
                  "targets": len(scope["target_segments"])}, at=ts)
    return _get_change(conn, change_id)


def manager_reject_change(conn: sqlite3.Connection, actor: sqlite3.Row, change_id: int,
                           reason: str) -> sqlite3.Row:
    if actor["role"] not in ("manager", "admin"):
        raise PermissionError_()
    ch = _get_change(conn, change_id)
    if ch["employee_id"] == actor["id"]:
        raise PermissionError_("经理不能驳回本人的改程申请")
    if ch["status"] != "submitted":
        raise ConflictError(f"改程单状态为 {ch['status']}，不能驳回")
    ts = _now()
    conn.execute(
        "UPDATE ticket_changes SET status='manager_rejected', rejected_by=?, rejected_at=?, "
        "reject_reason=?, updated_at=? WHERE id=?",
        (actor["id"], ts, reason, ts, change_id))
    audit(conn, actor_id=actor["id"], actor_name=actor["name"], action="ticket.change.manager_reject",
          entity_type="ticket_change", entity_id=change_id, detail={"reason": reason})
    return _get_change(conn, change_id)


# ---------------------------------------------------------------- 财务核原票

def finance_verify_change(conn: sqlite3.Connection, actor: sqlite3.Row, change_id: int,
                          data: dict[str, Any]) -> sqlite3.Row:
    if actor["role"] not in ("finance", "admin"):
        raise PermissionError_("只有财务可以核对原票资金并选定执行协议")
    ch = _get_change(conn, change_id)
    if ch["status"] != "manager_approved":
        raise ConflictError(f"改程单状态为 {ch['status']}；须先经经理批准公务范围与追加上限")
    protocol = data.get("protocol")
    if protocol not in ("atomic_swap", "buy_refund"):
        raise ValidationError_("必须选定执行协议：atomic_swap（原子换票）或 buy_refund（先买后退）")
    ticket = T.get_ticket(conn, ch["old_ticket_id"])
    link = _find_original_link(conn, ticket)
    q = _get_quote_row(conn, ch["quote_id"]) if ch["quote_id"] else None
    bundle = T.quote_bundle(q) if q else jloads(ch["quote_snapshot_json"], {})
    check = {
        "original_ticket_no": ticket["ticket_no"],
        "original_paid_cents": int(ticket["paid_cents"]),
        "original_report_id": link["report_id"],
        "original_report_code": link["report_code"],
        "original_line_id": link["line_id"],
        "reimbursed_cents": link["reimbursed_cents"],
        "old_base_cents": bundle["old_base_cents"],
        "refund_fee_cents": bundle["refund_fee_cents"],
        "refund_net_cents": bundle["refund_net_cents"],
        "atomic_topup_cents": bundle["atomic_topup_cents"],
        "buy_net_add_cents": bundle["buy_net_add_cents"],
        "max_additional_cents": ch["max_additional_cents"],
        "protocol": protocol,
        "note": data.get("note", ""),
        "verified_at": _now(),
    }
    ts = _now()
    conn.execute(
        """UPDATE ticket_changes SET status='finance_verified', protocol=?, finance_note=?,
               finance_check_json=?, verified_by=?, verified_at=?,
               original_report_id=COALESCE(original_report_id,?), original_line_id=COALESCE(original_line_id,?),
               updated_at=? WHERE id=?""",
        (protocol, data.get("note", ""), json.dumps(check, ensure_ascii=False), actor["id"], ts,
         link["report_id"], link["line_id"], ts, change_id))
    audit(conn, actor_id=actor["id"], actor_name=actor["name"], action="ticket.change.finance_verify",
          entity_type="ticket_change", entity_id=change_id, detail=check, at=ts)
    return _get_change(conn, change_id)


# ---------------------------------------------------------------- 改程追加报销单 / 差额付款

def _create_change_fund_docs(conn, actor: sqlite3.Row, ch: sqlite3.Row, bundle: dict[str, Any],
                             new_ticket: sqlite3.Row, recognized_cents: int,
                             line_desc: str, verify_note: str) -> dict[str, int]:
    """为改程增量创建真实的改程行程 + 改程追加报销单 + 已核定费用行 + 台账分录。

    旧票 1000 等基础已在原报销单报销，这里只登记本次净增量（不把新票全额再报一遍）。
    """
    ts = _now()
    emp = _emp(conn, ch)
    biz_segs = [t for t in bundle["target_segments"] if t.get("scope", "business") != "private"]
    dates = sorted(t["service_date"] for t in biz_segs)
    routes = []
    for t in bundle["target_segments"]:
        for station in (t["from_station"], t["to_station"]):
            if station not in routes:
                routes.append(station)
    trip_code = svc.gen_code("TRIP")
    cur = conn.execute(
        """INSERT INTO trips (code, employee_id, purpose, destinations, start_date, end_date,
              status, scope_note, approved_scope_json, submitted_manager_id, submitted_at,
              approved_by, approved_at, approve_note, created_at, updated_at)
           VALUES (?,?,?,?,?,?, 'approved', ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (trip_code, ch["employee_id"], f"改期新行程（{ch['code']}）：{ch['reason'][:80]}",
         json.dumps(routes, ensure_ascii=False), dates[0] if dates else ch["created_at"][:10],
         dates[-1] if dates else ch["created_at"][:10],
         (jloads(ch["manager_scope_json"], {}).get("scope_note") or ch["manager_note"]),
         ch["manager_scope_json"], ch["approved_by"], ch["approved_at"],
         ch["approved_by"], ch["approved_at"], ch["manager_note"], ts, ts))
    trip_id = cur.lastrowid

    rcpt_no = new_ticket["ticket_no"]
    existing = conn.execute("SELECT id FROM receipts WHERE receipt_no=? AND issuer=?",
                            (rcpt_no, COMPANY_TICKET_PROVIDER)).fetchone()
    if existing:
        receipt_id = existing["id"]
    else:
        # 复用播种助手的票据插入（列/绑定经过全套 E2E 验证）
        from .seed import _receipt
        receipt_id = _receipt(
            conn, rcpt_no, COMPANY_TICKET_PROVIDER,
            "train" if new_ticket["kind"] == "train" else new_ticket["kind"],
            new_ticket["title"], int(new_ticket["face_total_cents"]),
            ch["employee_id"], ts,
            ss=dates[0] if dates else None, se=dates[-1] if dates else None,
            period="虚构票务端结构化票证：稳定票号/自然人旅客/区段明细",
            file_name=f"ticket-{new_ticket['id']}.json",
            sha=f"ticket-sha-{new_ticket['ticket_no']}",
            sample={"ticket_no": rcpt_no, "provider": "HJ-TICKET",
                    "segments": [dict(s) for s in T.list_segments(conn, new_ticket["id"])]})

    report_code = svc.gen_code("RB")
    cur = conn.execute(
        """INSERT INTO reports (code, employee_id, trip_id, title, status, created_at, updated_at,
              submitted_at)
           VALUES (?,?,?,?, 'verified', ?, ?, ?)""",
        (report_code, ch["employee_id"], trip_id, f"改程追加报销（关联 {ch['code']}）", ts, ts, ts))
    report_id = cur.lastrowid

    seq = conn.execute("SELECT COALESCE(MAX(seq),0)+1 s FROM expense_lines WHERE report_id=?",
                        (report_id,)).fetchone()["s"]
    cur = conn.execute(
        """INSERT INTO expense_lines (report_id, seq, receipt_id, category, description,
              payer_type, payer_name, paid_cents, business_cents, private_cents,
              service_start, service_end, period_basis, status, recognized_cents, verify_note,
              verified_by, verified_at, created_at, updated_at)
           VALUES (?,?,?, '交通费（票证改程差额）', ?, 'self', ?, ?, ?, 0, ?, ?, ?,
                   'approved', ?, ?, ?, ?, ?, ?)""",
        (report_id, seq, receipt_id, line_desc, emp["name"], recognized_cents, recognized_cents,
         dates[0] if dates else None, dates[-1] if dates else None,
         "改程报价演算与票务端真实操作回执；旧票基础已在原报销单报销，本行仅认净增量",
         recognized_cents, verify_note, ch["verified_by"] or actor["id"], ts, ts, ts))
    line_id = cur.lastrowid
    L.post_entries(conn, [
        (L.ACCOUNT_EXPENSE, "debit", recognized_cents, "expense_line", line_id,
         f"改程净增量费用认定：{report_code}（{ch['code']}）{line_desc[:40]}"),
        (L.sub(L.ACCOUNT_PAYABLE, ch["employee_id"]), "credit", recognized_cents,
         "expense_line", line_id, f"应付员工改程差额报销 {report_code}"),
    ], occurred_at=ts, event_key=f"CHG-LINE-{ch['id']}-{secrets.token_hex(3)}")
    audit(conn, actor_id=actor["id"], actor_name=actor["name"], action="ticket.change.fund_docs",
          entity_type="report", entity_id=report_id,
          detail={"report_code": report_code, "trip_id": trip_id, "line_id": line_id,
                  "recognized_cents": recognized_cents, "receipt_no": rcpt_no})
    return {"trip_id": trip_id, "report_id": report_id, "line_id": line_id, "receipt_id": receipt_id,
            "report_code": report_code}


def _create_topup_payment(conn, actor: sqlite3.Row, ch: sqlite3.Row, amount_cents: int,
                          report_id: int) -> sqlite3.Row:
    emp = _emp(conn, ch)
    code = svc.gen_code("PAY")
    ts = _now()
    cur = conn.execute(
        """INSERT INTO payment_orders (code, direction, kind, employee_id, amount_cents, status,
              account_label, sim_script, loan_id, report_id, settlement_id, adjustment_id,
              ticket_change_id, created_by, created_at, updated_at)
           VALUES (?, 'out', 'ticket_topup', ?, ?, 'pending', ?, 'normal', NULL, ?, NULL, NULL,
                   ?, ?, ?, ?)""",
        (code, ch["employee_id"], amount_cents, svc.payout_label(emp), report_id,
         ch["id"], actor["id"], ts, ts))
    return conn.execute("SELECT * FROM payment_orders WHERE id=?", (cur.lastrowid,)).fetchone()


def on_topup_paid(conn: sqlite3.Connection, pay: sqlite3.Row) -> None:
    """ticket_topup 付款成功回调（由 services.mark_payment_succeeded 惰性调用）。"""
    if not pay["ticket_change_id"]:
        return
    ch = _get_change(conn, pay["ticket_change_id"])
    ts = _now()
    if ch["status"] == "funds_pending":
        conn.execute("UPDATE ticket_changes SET status='funds_settled', updated_at=? WHERE id=?",
                     (ts, ch["id"]))
    if ch["change_report_id"]:
        conn.execute("UPDATE reports SET status='settled', updated_at=? WHERE id=? AND status='verified'",
                     (ts, ch["change_report_id"]))
    audit(conn, actor_id=pay["executed_by"], actor_name="出纳/渠道模拟",
          action="ticket.topup.succeeded", entity_type="ticket_change", entity_id=ch["id"],
          detail={"payment_code": pay["code"], "amount_cents": pay["amount_cents"],
                  "gateway_ref": pay["gateway_ref"]}, at=ts)


# ---------------------------------------------------------------- 原子换票协议

def _guard_execute(conn, ch: sqlite3.Row, protocol: str) -> dict[str, Any]:
    if ch["status"] not in ("finance_verified", "op_rejected"):
        raise ConflictError(f"改程单状态为 {ch['status']}，不能执行票务操作", code="bad_change_status")
    q = _get_quote_row(conn, ch["quote_id"]) if ch["quote_id"] else None
    if not q or not T.quote_valid(q):
        raise ConflictError("报价已过期，请先重新报价（报价有效期内才能按该价格执行）",
                            code="quote_expired",
                            details={"quote_no": q["quote_no"] if q else None,
                                     "expires_at": q["expires_at"] if q else None})
    bundle = T.quote_bundle(q)
    cap = int(ch["max_additional_cents"] or 0)
    return {"quote": q, "bundle": bundle, "cap": cap}


def execute_atomic(conn: sqlite3.Connection, actor: sqlite3.Row, change_id: int,
                   script: str = "normal") -> dict[str, Any]:
    if actor["role"] not in ("finance", "admin"):
        raise PermissionError_("只有财务可以办理票务执行")
    ch = _get_change(conn, change_id)
    ctx = _guard_execute(conn, ch, "atomic_swap")
    bundle, q, cap = ctx["bundle"], ctx["quote"], ctx["cap"]
    topup = int(bundle["atomic_topup_cents"])
    if topup > cap:
        raise ConflictError(
            f"原子换票净追加 {topup//100}.{topup%100:02d} 元超过经理批准上限 "
            f"{cap//100}.{cap%100:02d} 元；不得绕过额度执行",
            code="cap_exceeded", details={"required_cents": topup, "cap_cents": cap})
    ts_now = _now()
    cur = conn.execute(
        "UPDATE ticket_changes SET status='executing', protocol='atomic_swap', exec_stage='atomic', "
        "updated_at=? WHERE id=? AND status IN ('finance_verified','op_rejected')",
        (ts_now, change_id))
    if cur.rowcount == 0:
        raise ConflictError("改程单状态已变化，可能有另一操作正在办理", code="change_state_busy")
    ch = _get_change(conn, change_id)
    old = T.get_ticket(conn, ch["old_ticket_id"])
    op = T.create_op(
        conn, op_type="atomic_change", change_id=change_id, ticket_id=old["id"],
        request={"quote_no": q["quote_no"], "protocol": "atomic_swap", "script": script,
                 "topup_cents": topup},
        amount_cents=topup, fee_cents=bundle["atomic_change_fee_cents"], script=script,
        receipt_ref=f"HC-ATOM-RCPT-{secrets.token_hex(3).upper()}")
    conn.execute("UPDATE ticket_changes SET atomic_op_id=? WHERE id=?", (op["id"], change_id))
    audit(conn, actor_id=actor["id"], actor_name=actor["name"], action="ticket.atomic.execute",
          entity_type="ticket_change", entity_id=change_id,
          detail={"op_no": op["op_no"], "script": script, "op_status": op["status"],
                  "topup_cents": topup})
    if op["status"] == "rejected" or op["status"] == "failed":
        conn.execute("UPDATE ticket_changes SET status='op_rejected', exec_stage='', updated_at=? WHERE id=?",
                     (_now(), change_id))
        if not _has_open_todo(conn, change_id, "atomic_rejected"):
            _add_todo(conn, change_id, "atomic_rejected",
                      "原子换票被票务端明确拒绝：旧票仍有效",
                      f"操作 {op['op_no']} 返回 {op['status']}（{op['fail_reason'] or '规则拒绝'}）；"
                      "旧票状态未变。财务可核对后改用新报价重试，或由经理/员工取消改程。",
                      "finance", assignee_id=actor["id"], anchor=op["op_no"])
        return {"change": _get_change(conn, change_id), "op": op}
    if op["status"] == "unknown":
        if not _has_open_todo(conn, change_id, "op_reconcile"):
            _add_todo(conn, change_id, "op_reconcile",
                      "原子换票结果未知：按原操作号查最终票号与状态",
                      f"操作 {op['op_no']} 渠道超时；不得重复发起。查询确认成功前旧票可能尚未失效，"
                      "须以同一操作号查询结果为准。",
                      "finance", assignee_id=actor["id"], anchor=op["op_no"])
        return {"change": _get_change(conn, change_id), "op": op}
    # normal：立即落地
    ch = _finalize_atomic(conn, actor, ch, q, bundle, op)
    return {"change": ch, "op": conn.execute("SELECT * FROM ticket_ops WHERE id=?", (op["id"],)).fetchone()}


def _finalize_atomic(conn, actor: sqlite3.Row, ch: sqlite3.Row, q: sqlite3.Row,
                     bundle: dict[str, Any], op: sqlite3.Row) -> sqlite3.Row:
    if ch["new_ticket_id"] and op["applied_at"]:
        return _get_change(conn, ch["id"])
    new_ticket = T.apply_atomic_success(conn, ch, q, op, bundle)
    topup = int(bundle["atomic_topup_cents"])
    desc = (f"原子换票：旧票 {ch['old_ticket_id']} 基础 {bundle['old_base_cents']//100} 元抵扣，"
            f"新标准价 {bundle['business_standard_cents']//100} 元，变更费 "
            f"{bundle['atomic_change_fee_cents']//100} 元，补净差额一笔 "
            f"{topup//100}.{topup%100:02d} 元；旧票已报销基础不重复报")
    note = (f"财务按原子换票协议核定净追加 {topup} 分（经理上限 {ch['max_additional_cents']} 分）；"
            f"私人区段 {bundle['private_cents']} 分由个人承担，不在本报销单。")
    docs = _create_change_fund_docs(conn, actor, ch, bundle, new_ticket, topup, desc, note)
    pay = _create_topup_payment(conn, actor, ch, topup, docs["report_id"])
    ts = _now()
    conn.execute(
        """UPDATE ticket_changes SET new_ticket_id=?, atomic_op_id=?, change_trip_id=?,
               change_report_id=?, topup_payment_id=?, old_base_cents=?, net_additional_cents=?,
               private_bear_cents=?, employee_advance_cents=?, status='funds_pending',
               exec_stage='', quote_id=?, updated_at=? WHERE id=?""",
        (new_ticket["id"], op["id"], docs["trip_id"], docs["report_id"], pay["id"],
         bundle["old_base_cents"], topup, bundle["private_cents"],
         topup + bundle["private_cents"], q["id"], ts, ch["id"]))
    conn.execute("UPDATE ticket_quotes SET status='used' WHERE id=?", (q["id"],))
    _resolve_todos(conn, ch["id"], "op_reconcile", actor,
                   f"票务操作 {op['op_no']} 经同一操作号查询确认成功并落地票证")
    old_paid = int(conn.execute("SELECT paid_cents FROM ticket_tickets WHERE id=?",
                                 (ch["old_ticket_id"],)).fetchone()["paid_cents"])
    audit(conn, actor_id=actor["id"], actor_name=actor["name"], action="ticket.atomic.succeeded",
          entity_type="ticket_change", entity_id=ch["id"],
          detail={"new_ticket_no": new_ticket["ticket_no"], "topup_payment": pay["code"],
                  "topup_cents": topup, "old_base_paid_cents": old_paid,
                  "final_trip_cost_cents": old_paid + topup},
          at=ts)
    return _get_change(conn, ch["id"])


# ---------------------------------------------------------------- 先买后退协议

def execute_buy_refund(conn: sqlite3.Connection, actor: sqlite3.Row, change_id: int,
                       issue_script: str = "normal", refund_script: str = "normal") -> dict[str, Any]:
    if actor["role"] not in ("finance", "admin"):
        raise PermissionError_("只有财务可以办理票务执行")
    ch = _get_change(conn, change_id)
    ctx = _guard_execute(conn, ch, "buy_refund")
    bundle, q, cap = ctx["bundle"], ctx["quote"], ctx["cap"]
    net_add = int(bundle["buy_net_add_cents"])
    if net_add > cap:
        raise ConflictError(
            f"先买后退净追加 {net_add//100}.{net_add%100:02d} 元超过经理批准上限 "
            f"{cap//100}.{cap%100:02d} 元；不得绕过额度执行",
            code="cap_exceeded", details={"required_cents": net_add, "cap_cents": cap})
    ts = _now()
    cur = conn.execute(
        "UPDATE ticket_changes SET status='executing', protocol='buy_refund', exec_stage='issue', "
        "updated_at=? WHERE id=? AND status IN ('finance_verified','op_rejected')",
        (ts, change_id))
    if cur.rowcount == 0:
        raise ConflictError("改程单状态已变化，可能有另一操作正在办理", code="change_state_busy")
    ch = _get_change(conn, change_id)
    old = T.get_ticket(conn, ch["old_ticket_id"])
    advance = int(bundle["buy_advance_cents"])
    op = T.create_op(
        conn, op_type="issue", change_id=change_id, ticket_id=old["id"],
        request={"quote_no": q["quote_no"], "protocol": "buy_refund",
                 "issue_script": issue_script, "refund_script": refund_script,
                 "advance_cents": advance},
        amount_cents=advance, script=issue_script,
        receipt_ref=f"HC-ISS-RCPT-{secrets.token_hex(3).upper()}")
    conn.execute("UPDATE ticket_changes SET issue_op_id=? WHERE id=?", (op["id"], change_id))
    audit(conn, actor_id=actor["id"], actor_name=actor["name"], action="ticket.buy.issue",
          entity_type="ticket_change", entity_id=change_id,
          detail={"op_no": op["op_no"], "issue_script": issue_script, "op_status": op["status"],
                  "advance_cents": advance})
    if op["status"] in ("rejected", "failed"):
        conn.execute("UPDATE ticket_changes SET status='op_rejected', exec_stage='', updated_at=? WHERE id=?",
                     (_now(), change_id))
        if not _has_open_todo(conn, change_id, "issue_rejected"):
            _add_todo(conn, change_id, "issue_rejected",
                      "新购出票被拒：旧票仍有效，旅客无断票风险",
                      f"出票操作 {op['op_no']} 返回 {op['status']}（{op['fail_reason'] or '规则拒绝'}）；"
                      "尚未退旧票。可重试报价/出票或改走原子换票。",
                      "finance", assignee_id=actor["id"], anchor=op["op_no"])
        return {"change": _get_change(conn, change_id), "op": op}
    if op["status"] == "unknown":
        # 新出票未知先查，绝不能先退旧造成旅客无票
        if not _has_open_todo(conn, change_id, "op_reconcile"):
            _add_todo(conn, change_id, "op_reconcile",
                      "新出票结果未知：先查同操作，确认出票后才能退旧",
                      f"出票操作 {op['op_no']} 超时未知；在查询确认新票号/状态前，"
                      "系统不会发起旧票退票，避免旅客无票。",
                      "finance", assignee_id=actor["id"], anchor=op["op_no"])
        return {"change": _get_change(conn, change_id), "op": op}
    ch = _finalize_issue(conn, actor, ch, q, bundle, op)
    result = _start_refund(conn, actor, ch, bundle, refund_script)
    return result


def _finalize_issue(conn, actor: sqlite3.Row, ch: sqlite3.Row, q: sqlite3.Row,
                    bundle: dict[str, Any], op: sqlite3.Row) -> sqlite3.Row:
    if ch["new_ticket_id"] and op["applied_at"]:
        return _get_change(conn, ch["id"])
    new_ticket = T.apply_issue_success(conn, ch, bundle, op)
    recognized = int(bundle["business_promo_cents"])
    desc = (f"先买后退：新票按新购促销价 {bundle['business_promo_cents']//100} 元出票"
            f"（员工临时垫资；含私人区段 {bundle['private_cents']//100} 元个人承担）；"
            "旧票随后按原操作申请原路退回")
    note = (f"新公务票促销价 {recognized} 分据实登记费用与应付（员工垫资）；"
            "旧票退款确认后与本应付轧差，只补净追加；私人部分不报销。")
    docs = _create_change_fund_docs(conn, actor, ch, bundle, new_ticket, recognized, desc, note)
    ts = _now()
    conn.execute(
        """UPDATE ticket_changes SET new_ticket_id=?, issue_op_id=?, change_trip_id=?,
               change_report_id=?, employee_advance_cents=?, private_bear_cents=?,
               old_base_cents=?, status='new_issued', exec_stage='issue', quote_id=?,
               updated_at=? WHERE id=?""",
        (new_ticket["id"], op["id"], docs["trip_id"], docs["report_id"],
         bundle["buy_advance_cents"], bundle["private_cents"], bundle["old_base_cents"],
         q["id"], ts, ch["id"]))
    conn.execute("UPDATE ticket_quotes SET status='used' WHERE id=?", (q["id"],))
    _resolve_todos(conn, ch["id"], "op_reconcile", actor,
                   f"出票操作 {op['op_no']} 经同一操作号查询确认成功")
    audit(conn, actor_id=actor["id"], actor_name=actor["name"], action="ticket.buy.issued",
          entity_type="ticket_change", entity_id=ch["id"],
          detail={"new_ticket_no": new_ticket["ticket_no"], "promo_cents": recognized,
                  "advance_cents": bundle["buy_advance_cents"]}, at=ts)
    return _get_change(conn, ch["id"])


def _start_refund(conn, actor: sqlite3.Row, ch: sqlite3.Row, bundle: dict[str, Any],
                  script: str, *, attempt: int = 1) -> dict[str, Any]:
    old = T.get_ticket(conn, ch["old_ticket_id"])
    emp = _emp(conn, ch)
    target = old["payer_card_label"] or svc.payout_label(emp)
    refund = T.create_refund(
        conn, change_id=ch["id"], ticket=old,
        segment_ids=bundle["operated_segment_ids"], gross_cents=bundle["old_base_cents"],
        fee_cents=bundle["refund_fee_cents"], net_cents=bundle["refund_net_cents"],
        target_account=target, script=script, attempt=attempt)
    op = T.create_op(
        conn, op_type="refund", change_id=ch["id"], ticket_id=old["id"], refund_id=refund["id"],
        request={"refund_no": refund["refund_no"], "script": script,
                 "net_cents": bundle["refund_net_cents"], "target_account": target},
        amount_cents=bundle["refund_net_cents"], fee_cents=bundle["refund_fee_cents"],
        script=script, receipt_ref=refund["refund_no"])
    conn.execute("UPDATE ticket_refunds SET op_id=? WHERE id=?", (op["id"], refund["id"]))
    conn.execute(
        "UPDATE ticket_changes SET refund_id=?, expected_refund_cents=?, updated_at=? WHERE id=?",
        (refund["id"], bundle["refund_net_cents"], _now(), ch["id"]))
    audit(conn, actor_id=actor["id"], actor_name=actor["name"], action="ticket.refund.apply",
          entity_type="ticket_refund", entity_id=refund["id"],
          detail={"refund_no": refund["refund_no"], "op_no": op["op_no"],
                  "net_cents": bundle["refund_net_cents"], "target": target,
                  "status": refund["status"], "attempt": attempt})
    ch = _get_change(conn, ch["id"])
    if refund["status"] == "succeeded":
        ch = _finalize_refund_success(conn, actor, ch, refund)
    elif refund["status"] == "unknown":
        conn.execute("UPDATE ticket_changes SET status='refund_tracking', exec_stage='refund', updated_at=? WHERE id=?",
                     (_now(), ch["id"]))
        if not _has_open_todo(conn, ch["id"], "refund_chase"):
            _add_todo(conn, ch["id"], "refund_chase",
                      "退票回复未知：应退金额不能认已回款，继续追原退款号",
                      f"退款单 {refund['refund_no']}（操作 {op['op_no']}）预计净退 "
                      f"{bundle['refund_net_cents']//100}.{bundle['refund_net_cents']%100:02d} 元至原刷卡卡「{target}」；"
                      "渠道结果未知，财务与员工须按原退款号查询，到账前不冲账、不结清。",
                      "finance", assignee_id=actor["id"], anchor=refund["refund_no"])
            _add_todo(conn, ch["id"], "refund_chase_employee",
                      "员工协同追退款：核对原刷卡入账",
                      f"请 {emp['name']} 留意原刷卡银行卡（{target}）的退款入账，并把票务端退款号 "
                      f"{refund['refund_no']} 反馈财务核对。",
                      "employee", assignee_id=emp["id"], anchor=refund["refund_no"])
    else:
        ch = _finalize_refund_failure(conn, actor, ch, refund)
    return {"change": _get_change(conn, ch["id"]), "refund":
            conn.execute("SELECT * FROM ticket_refunds WHERE id=?", (refund["id"],)).fetchone(),
            "op": conn.execute("SELECT * FROM ticket_ops WHERE id=?", (op["id"],)).fetchone()}


def _finalize_refund_success(conn, actor: sqlite3.Row | None, ch: sqlite3.Row,
                            refund: sqlite3.Row) -> sqlite3.Row:
    if refund["status"] == "succeeded" and ch["topup_payment_id"]:
        return _get_change(conn, ch["id"])
    T.apply_refund_success(conn, refund)
    q = _get_quote_row(conn, ch["quote_id"]) if ch["quote_id"] else None
    bundle = T.quote_bundle(q) if q else jloads(ch["quote_snapshot_json"], {})
    net = int(refund["net_cents"])
    biz_promo = int(bundle.get("business_promo_cents", 0))
    net_due = biz_promo - net
    if net_due < 0:
        net_due = 0
    ts = _now()
    emp_id = ch["employee_id"]
    # 退款退回原刷卡人（员工），而公司已按旧票基础报销：确认一笔票务退款应收并冲减旧票费用
    L.post_entries(conn, [
        (L.sub(L.ACCOUNT_TICKET_REFUND_RECV, emp_id), "debit", net, "ticket_refund", refund["id"],
         f"原票退款 {refund['refund_no']} 确认退回原刷卡人卡（应退净额 {net} 分）"),
        (L.ACCOUNT_EXPENSE, "credit", net, "ticket_refund", refund["id"],
         f"旧票退票手续费外的净额冲减差旅费用 {ch['code']}"),
    ], occurred_at=ts, event_key=f"CHG-REFUND-{ch['id']}-{secrets.token_hex(3)}")
    # 与新票促销应付轧差：只就净追加生成一笔出纳差额付款
    pay_id = ch["topup_payment_id"]
    if net > 0 and biz_promo > 0:
        off = min(net, biz_promo)
        L.post_entries(conn, [
            (L.sub(L.ACCOUNT_PAYABLE, emp_id), "debit", off, "ticket_change", ch["id"],
             f"退款应收与新票应付轧差 {ch['code']}（退款 {refund['refund_no']}）"),
            (L.sub(L.ACCOUNT_TICKET_REFUND_RECV, emp_id), "credit", off, "ticket_change", ch["id"],
             f"票务退款抵新票报销应付 {ch['code']}"),
        ], occurred_at=ts, event_key=f"CHG-NETOFF-{ch['id']}-{secrets.token_hex(3)}")
    if net_due > 0 and not pay_id:
        actor_row = actor or svc.get_user(conn, ch["verified_by"] or 1)
        pay = _create_topup_payment(conn, actor_row, ch, net_due, ch["change_report_id"])
        pay_id = pay["id"]
        status = "funds_pending"
    else:
        status = "funds_settled" if net_due == 0 else "funds_pending"
    conn.execute(
        """UPDATE ticket_changes SET confirmed_refund_cents=?, net_additional_cents=?,
               topup_payment_id=COALESCE(?, topup_payment_id), status=?, exec_stage='',
               updated_at=? WHERE id=?""",
        (net, net_due, pay_id, status, ts, ch["id"]))
    _resolve_todos(conn, ch["id"], "refund_chase", actor,
                   f"退款 {refund['refund_no']} 已确认到账（网关 {refund['gateway_ref']}）")
    _resolve_todos(conn, ch["id"], "refund_chase_employee", actor,
                   f"财务已确认退款 {refund['refund_no']} 回款")
    # 失败分支遗留的旧票跟踪待办，在（重试）退款成功后关闭
    _resolve_todos(conn, ch["id"], "old_ticket_followup", actor,
                   f"退款重试成功（{refund['refund_no']}），旧票已退回")
    _resolve_todos(conn, ch["id"], "dual_decision", actor,
                   f"退款最终成功（{refund['refund_no']}），双票状态消除")
    audit(conn, actor_id=actor["id"] if actor else None,
          actor_name=actor["name"] if actor else "票务渠道模拟",
          action="ticket.refund.succeeded", entity_type="ticket_refund", entity_id=refund["id"],
          detail={"refund_no": refund["refund_no"], "net_cents": net, "net_due_cents": net_due,
                  "topup_payment_id": pay_id}, at=ts)
    return _get_change(conn, ch["id"])


def _finalize_refund_failure(conn, actor: sqlite3.Row | None, ch: sqlite3.Row,
                             refund: sqlite3.Row) -> sqlite3.Row:
    reason = refund["fail_reason"] or "票务端退票失败/被拒"
    T.apply_refund_failure(conn, refund, reason=reason)
    ts = _now()
    conn.execute("UPDATE ticket_changes SET status='dual_tickets', exec_stage='', updated_at=? WHERE id=?",
                 (ts, ch["id"]))
    if not _has_open_todo(conn, ch["id"], "dual_decision"):
        _add_todo(conn, ch["id"], "dual_decision",
                  "旧票退不成：新旧两张票现状保留，须重新确认是否保留",
                  f"退款 {refund['refund_no']} 失败（{reason}）。旧票 "
                  f"{conn.execute('SELECT ticket_no FROM ticket_tickets WHERE id=?', (ch['old_ticket_id'],)).fetchone()['ticket_no']} "
                  "仍为有效状态，新票也有效——系统未伪作旧票失效。请财务与员工确认：保留双票（旧票后续改用/再退）"
                  "或重试退票；处置完成前改程单不得关账。",
                  "finance", assignee_id=actor["id"] if actor else ch["verified_by"],
                  anchor=refund["refund_no"])
    if not _has_open_todo(conn, ch["id"], "old_ticket_followup"):
        _add_todo(conn, ch["id"], "old_ticket_followup",
                  "责任待办：旧票后续去向追踪",
                  "对未退成的旧票登记后续处置（改乘其他行程/再次申请退票/承担损失），并在改程单中留痕。",
                  "finance", assignee_id=ch["verified_by"], anchor=refund["refund_no"])
    audit(conn, actor_id=actor["id"] if actor else None,
          actor_name=actor["name"] if actor else "票务渠道模拟",
          action="ticket.refund.failed", entity_type="ticket_refund", entity_id=refund["id"],
          detail={"refund_no": refund["refund_no"], "reason": reason, "dual_tickets": True}, at=ts)
    return _get_change(conn, ch["id"])


# ---------------------------------------------------------------- 查询与状态对账

def query_op_and_reconcile(conn: sqlite3.Connection, user: sqlite3.Row, change_id: int,
                           op_id: int | None = None) -> dict[str, Any]:
    ch = _get_change(conn, change_id)
    ensure_change_visible(conn, user, ch)
    if op_id:
        op = conn.execute("SELECT * FROM ticket_ops WHERE id=? AND change_id=?", (op_id, change_id)).fetchone()
        if not op:
            raise NotFoundError("票务操作")
    else:
        op = conn.execute(
            "SELECT * FROM ticket_ops WHERE change_id=? AND status='unknown' ORDER BY id DESC LIMIT 1",
            (change_id,)).fetchone()
        if not op:
            op = conn.execute("SELECT * FROM ticket_ops WHERE change_id=? ORDER BY id DESC LIMIT 1",
                              (change_id,)).fetchone()
    if op and op["status"] == "unknown":
        op = T.query_op(conn, op)
    ch = reconcile_change(conn, ch["id"], actor=user if user["role"] in ("finance", "admin", "cashier") else None)
    return {"change": ch, "op": conn.execute("SELECT * FROM ticket_ops WHERE id=?", (op["id"],)).fetchone() if op else None}


def query_refund_and_reconcile(conn: sqlite3.Connection, user: sqlite3.Row,
                                refund_id: int) -> dict[str, Any]:
    refund = conn.execute("SELECT * FROM ticket_refunds WHERE id=?", (refund_id,)).fetchone()
    if not refund:
        raise NotFoundError("退款单")
    ch = _get_change(conn, refund["change_id"])
    ensure_change_visible(conn, user, ch)
    refund = T.query_refund(conn, refund)
    ch = reconcile_change(conn, ch["id"],
                          actor=user if user["role"] in ("finance", "admin", "cashier") else None)
    refund = conn.execute("SELECT * FROM ticket_refunds WHERE id=?", (refund_id,)).fetchone()
    return {"refund": refund, "change": ch}


def reconcile_change(conn: sqlite3.Connection, change_id: int,
                     actor: sqlite3.Row | None = None) -> sqlite3.Row:
    """按原操作最终结果推进状态机（幂等）。"""
    ch = _get_change(conn, change_id)
    q = _get_quote_row(conn, ch["quote_id"]) if ch["quote_id"] else None
    bundle = T.quote_bundle(q) if q else jloads(ch["quote_snapshot_json"], {})
    if ch["status"] == "executing":
        stage = ch["exec_stage"]
        if stage == "atomic":
            op = conn.execute("SELECT * FROM ticket_ops WHERE id=?", (ch["atomic_op_id"],)).fetchone() \
                if ch["atomic_op_id"] else conn.execute(
                    "SELECT * FROM ticket_ops WHERE change_id=? AND op_type='atomic_change' ORDER BY id DESC LIMIT 1",
                    (change_id,)).fetchone()
            if op:
                if op["status"] == "succeeded" and not op["applied_at"]:
                    actor = actor or svc.get_user(conn, ch["verified_by"] or 1)
                    ch = _finalize_atomic(conn, actor, ch, q, bundle, op)
                elif op["status"] in ("rejected", "failed"):
                    conn.execute("UPDATE ticket_changes SET status='op_rejected', exec_stage='' WHERE id=?",
                                 (change_id,))
                    if not _has_open_todo(conn, change_id, "atomic_rejected"):
                        _add_todo(conn, change_id, "atomic_rejected", "原子换票被拒：旧票仍有效",
                                  f"操作 {op['op_no']} 最终状态 {op['status']}。", "finance",
                                  assignee_id=ch["verified_by"], anchor=op["op_no"])
                    ch = _get_change(conn, change_id)
        elif stage == "issue":
            op = conn.execute("SELECT * FROM ticket_ops WHERE id=?", (ch["issue_op_id"],)).fetchone() \
                if ch["issue_op_id"] else conn.execute(
                    "SELECT * FROM ticket_ops WHERE change_id=? AND op_type='issue' ORDER BY id DESC LIMIT 1",
                    (change_id,)).fetchone()
            if op:
                if op["status"] == "succeeded" and not ch["new_ticket_id"]:
                    actor = actor or svc.get_user(conn, ch["verified_by"] or 1)
                    ch = _finalize_issue(conn, actor, ch, q, bundle, op)
                    req = jloads(op["request_json"], {})
                    _start_refund(conn, actor, ch, bundle, req.get("refund_script", "normal"))
                    ch = _get_change(conn, change_id)
                elif op["status"] in ("rejected", "failed"):
                    conn.execute("UPDATE ticket_changes SET status='op_rejected', exec_stage='' WHERE id=?",
                                 (change_id,))
                    ch = _get_change(conn, change_id)
    elif ch["status"] == "refund_tracking":
        refund = conn.execute("SELECT * FROM ticket_refunds WHERE id=?", (ch["refund_id"],)).fetchone() if ch["refund_id"] else None
        if refund:
            if refund["status"] == "succeeded":
                actor = actor or svc.get_user(conn, ch["verified_by"] or 1)
                ch = _finalize_refund_success(conn, actor, ch, refund)
            elif refund["status"] in ("rejected", "failed"):
                actor = actor or svc.get_user(conn, ch["verified_by"] or 1)
                ch = _finalize_refund_failure(conn, actor, ch, refund)
    return _get_change(conn, change_id)


# ---------------------------------------------------------------- 双票处置 / 重新报价 / 取消 / 关单

def dual_decision(conn: sqlite3.Connection, actor: sqlite3.Row, change_id: int,
                  decision: str, note: str, script: str = "normal") -> sqlite3.Row:
    if actor["role"] not in ("finance", "admin"):
        raise PermissionError_("只有财务可以做双票处置决定")
    ch = _get_change(conn, change_id)
    if ch["status"] != "dual_tickets":
        raise ConflictError(f"改程单状态为 {ch['status']}，只有双票并存待处置状态可做决定")
    refund = conn.execute("SELECT * FROM ticket_refunds WHERE id=?", (ch["refund_id"],)).fetchone()
    ts = _now()
    if decision == "keep_both":
        conn.execute("UPDATE ticket_changes SET status='dual_kept', closure_note=?, updated_at=? WHERE id=?",
                     (f"财务确认保留新旧两张票：{note}", ts, change_id))
        _resolve_todos(conn, change_id, "dual_decision", actor, f"决定保留双票：{note}")
        if not _has_open_todo(conn, change_id, "old_ticket_followup"):
            _add_todo(conn, change_id, "old_ticket_followup",
                      "旧票后续去向追踪（保留双票决定）",
                      f"已确认不强制退旧票；旧票 {ch['old_ticket_id']} 保持有效，由财务/员工跟进后续使用或退票。{note}",
                      "finance", assignee_id=actor["id"], anchor=refund["refund_no"] if refund else "")
        audit(conn, actor_id=actor["id"], actor_name=actor["name"], action="ticket.dual.keep_both",
              entity_type="ticket_change", entity_id=change_id, detail={"note": note}, at=ts)
    elif decision == "retry_refund":
        _resolve_todos(conn, change_id, "dual_decision", actor, f"决定重试退票：{note}")
        q = _get_quote_row(conn, ch["quote_id"]) if ch["quote_id"] else None
        bundle = T.quote_bundle(q) if q else jloads(ch["quote_snapshot_json"], {})
        attempt = conn.execute("SELECT COUNT(*) c FROM ticket_refunds WHERE change_id=?", (change_id,)).fetchone()["c"] + 1
        result = _start_refund(conn, actor, ch, bundle, script, attempt=attempt)
        ch = result["change"]
        audit(conn, actor_id=actor["id"], actor_name=actor["name"], action="ticket.dual.retry_refund",
              entity_type="ticket_change", entity_id=change_id,
              detail={"attempt": attempt, "script": script, "note": note}, at=ts)
    else:
        raise ValidationError_("decision 必须是 keep_both 或 retry_refund")
    return _get_change(conn, change_id)


def requote_change(conn: sqlite3.Connection, user: sqlite3.Row, change_id: int) -> sqlite3.Row:
    ch = _get_change(conn, change_id)
    ensure_change_visible(conn, user, ch)
    if user["role"] == "employee" and ch["employee_id"] != user["id"]:
        raise PermissionError_()
    if ch["status"] not in ("submitted", "manager_approved", "finance_verified", "op_rejected"):
        raise ConflictError(f"改程单状态 {ch['status']} 不允许重新报价")
    old_q = _get_quote_row(conn, ch["quote_id"]) if ch["quote_id"] else None
    if old_q:
        conn.execute("UPDATE ticket_quotes SET status='expired' WHERE id=?", (old_q["id"],))
    ticket = T.get_ticket(conn, ch["old_ticket_id"])
    segments = T.list_segments(conn, ticket["id"])
    operated_ids = jloads(ch["operated_segment_ids_json"], [])
    raw_target = jloads(ch["target_json"], [])
    # 快照里是带 standard_cents/promo_cents 的演算结果；重报价时还原为计价入参，
    # 私人延行段的价格必须保留（否则会被算成 0）。
    target = []
    for t in raw_target:
        tt = dict(t)
        tt["price_cents"] = t.get("price_cents") or t.get("standard_cents") or 0
        target.append(tt)
    bundle = T.build_quote(ticket, segments, operated_ids, target)
    qrow = T.create_quote_row(conn, bundle, created_by=user["id"] if user["role"] == "employee" else ch["verified_by"])
    snap = json.dumps(bundle, ensure_ascii=False)
    conn.execute(
        "UPDATE ticket_changes SET quote_id=?, quote_snapshot_json=?, target_json=?, updated_at=? WHERE id=?",
        (qrow["id"], snap, json.dumps(bundle["target_segments"], ensure_ascii=False), _now(), change_id))
    audit(conn, actor_id=user["id"], actor_name=user["name"], action="ticket.change.requote",
          entity_type="ticket_change", entity_id=change_id,
          detail={"old_quote": old_q["quote_no"] if old_q else None, "new_quote": qrow["quote_no"]})
    return _get_change(conn, change_id)


def cancel_change(conn: sqlite3.Connection, user: sqlite3.Row, change_id: int, reason: str) -> sqlite3.Row:
    ch = _get_change(conn, change_id)
    if user["role"] == "employee":
        if ch["employee_id"] != user["id"]:
            raise PermissionError_()
    elif user["role"] not in ("finance", "admin"):
        raise PermissionError_()
    if ch["status"] not in ("submitted", "manager_approved", "op_rejected"):
        raise ConflictError("票证已进入真实出票/换票/退款流程，不能直接取消；请走退款/双票处置链",
                            code="change_cancel_blocked")
    ts = _now()
    conn.execute("UPDATE ticket_changes SET status='cancelled', reject_reason=?, updated_at=? WHERE id=?",
                 (f"取消：{reason}", ts, change_id))
    audit(conn, actor_id=user["id"], actor_name=user["name"], action="ticket.change.cancel",
          entity_type="ticket_change", entity_id=change_id, detail={"reason": reason})
    return _get_change(conn, change_id)


def close_change(conn: sqlite3.Connection, actor: sqlite3.Row, change_id: int) -> dict[str, Any]:
    if actor["role"] not in ("finance", "admin"):
        raise PermissionError_("只有财务可以关单改程")
    from .ticket_serializers import change_closure
    ch = _get_change(conn, change_id)
    closure = change_closure(conn, ch)
    if not closure["can_close"]:
        raise ConflictError("改程关单条件未满足：" + "；".join(b["message"] for b in closure["blockers"]),
                            code="change_close_blocked", details=closure)
    ts = _now()
    conn.execute("UPDATE ticket_changes SET status='completed', closed_at=?, updated_at=? WHERE id=?",
                 (ts, ts, change_id))
    audit(conn, actor_id=actor["id"], actor_name=actor["name"], action="ticket.change.close",
          entity_type="ticket_change", entity_id=change_id, detail={"closed_at": ts}, at=ts)
    tb = L.trial_balance(conn)
    return {"change_id": change_id, "closed_at": ts, "closure": closure, "trial_balance": tb}


def get_op_by_no(conn: sqlite3.Connection, op_no: str) -> dict[str, Any]:
    op = conn.execute("SELECT * FROM ticket_ops WHERE op_no=?", (op_no,)).fetchone()
    if not op:
        raise NotFoundError("票务操作号")
    from .ticket_serializers import op_dict, ticket_dict
    out = {"op": op_dict(op)}
    if op["ticket_id"]:
        t = T.get_ticket(conn, op["ticket_id"])
        out["old_ticket"] = ticket_dict(conn, t) if t else None
    if op["new_ticket_id"]:
        t = T.get_ticket(conn, op["new_ticket_id"])
        out["new_ticket"] = ticket_dict(conn, t) if t else None
    return out
