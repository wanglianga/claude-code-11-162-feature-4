"""本地虚构票务端 HJ-TICKET（差旅票证退改签模拟，不连接真实航空/铁路系统）。

票务端提供稳定票号、自然人旅客、服务日期路线、可用区段与当前有效状态，
并模拟五类能力：报价（两种执行协议演算）、出票、原子换票、退票、按原操作号查结果。

模拟脚本（sim_script）与收付款渠道一致：
  normal            立即成功并落地票证事实；
  reject            明确拒绝（原子换票被拒时旧票仍有效）；
  fail              操作失败（如退票失败，旧票不退不失效）；
  unknown_then_ok   结果未知，保留原操作，第 2 次查询确认成功；
  unknown_always    始终未知，只能继续查同一操作。

本模块只负责票务端事实与操作流水；申请审批、额度、资金与报销调整在 ticket_services。
"""
from __future__ import annotations

import json
import secrets
import sqlite3
from datetime import timedelta
from typing import Any

from .timeutil import iso, now_cst

# 运价/手续费规则（虚构，整数分运算；样例：旧票 1000 → 标准 1200、促销 1100、
# 变更费/退票费各 10%=100，净退 900）
STANDARD_MARKUP_BP = 12000      # 标准新价 = 旧区段基础 × 1.20
PROMO_RATIO_NUM = 11
PROMO_RATIO_DEN = 12            # 新购促销 = 标准价 × 11/12（1200→1100）
FEE_RATE_BP = 1000              # 变更费 / 退票手续费 = 被操作基础 × 10%
QUOTE_TTL_MINUTES = 10

SCRIPT_STATUSES = {
    "normal": "succeeded",
    "reject": "rejected",
    "fail": "failed",
    "unknown_then_ok": "unknown",
    "unknown_always": "unknown",
}


def gen_ticket_no(prefix: str = "HC") -> str:
    return f"{prefix}-{now_cst().strftime('%Y%m%d')}-{secrets.token_hex(3).upper()}"


def gen_op_no() -> str:
    return f"TKO-{now_cst().strftime('%Y%m%d')}-{secrets.token_hex(3).upper()}"


def gen_refund_no() -> str:
    return f"TFR-{now_cst().strftime('%Y%m%d')}-{secrets.token_hex(3).upper()}"


def gen_quote_no() -> str:
    return f"QT-{now_cst().strftime('%Y%m%d')}-{secrets.token_hex(2).upper()}"


def jdumps(v: Any) -> str:
    return json.dumps(v or {}, ensure_ascii=False)


# ---------------------------------------------------------------- 报价演算

def _markup_standard(old_price_cents: int) -> int:
    return int(old_price_cents) * STANDARD_MARKUP_BP // 10000


def _promo(standard_cents: int) -> int:
    return standard_cents * PROMO_RATIO_NUM // PROMO_RATIO_DEN


def _fee(base_cents: int) -> int:
    return int(base_cents) * FEE_RATE_BP // 10000


def build_quote(
    ticket: sqlite3.Row,
    segments: list[sqlite3.Row],
    operated_ids: list[int],
    target_segments: list[dict[str, Any]],
    *,
    ttl_minutes: int = QUOTE_TTL_MINUTES,
    at: str | None = None,
) -> dict[str, Any]:
    """对同一批改程同时演算两种协议。返回可落库的报价包（含逐区段价格）。"""
    operated = [s for s in segments if s["id"] in set(operated_ids)]
    operated.sort(key=lambda s: (s["seq"], s["id"]))
    old_base = sum(int(s["price_cents"]) for s in operated)
    refund_fee = _fee(old_base)
    refund_net = old_base - refund_fee

    biz_targets = [t for t in target_segments if t.get("scope", "business") != "private"]
    priv_targets = [t for t in target_segments if t.get("scope") == "private"]

    priced_biz: list[dict[str, Any]] = []
    biz_standard_total = 0
    biz_promo_total = 0
    for i, t in enumerate(biz_targets):
        old_seg = operated[i] if i < len(operated) else (operated[-1] if operated else None)
        explicit = t.get("price_cents")
        if explicit is not None and int(explicit) > 0:
            std = int(explicit)
            price_source = "client_quote"
        elif old_seg is not None:
            std = _markup_standard(int(old_seg["price_cents"]))
            price_source = "fare_rule"
        else:
            std = 0
            price_source = "unpriced"
        promo = _promo(std) if std else 0
        biz_standard_total += std
        biz_promo_total += promo
        priced_biz.append({
            "seq": int(t.get("seq", i + 1)),
            "replace_segment_id": t.get("replace_segment_id") or (old_seg["id"] if old_seg else None),
            "service_date": t["service_date"],
            "from_station": t["from_station"],
            "to_station": t["to_station"],
            "carrier_no": t.get("carrier_no", ""),
            "scope": "business",
            "standard_cents": std,
            "promo_cents": promo,
            "price_source": price_source,
        })

    priced_priv: list[dict[str, Any]] = []
    private_total = 0
    for i, t in enumerate(priv_targets):
        price = int(t.get("price_cents") or 0)
        private_total += price
        priced_priv.append({
            "seq": int(t.get("seq", 100 + i + 1)),
            "replace_segment_id": None,
            "service_date": t["service_date"],
            "from_station": t["from_station"],
            "to_station": t["to_station"],
            "carrier_no": t.get("carrier_no", ""),
            "scope": "private",
            "standard_cents": price,
            "promo_cents": price,
            "price_source": "employee_declared",
        })

    atomic_fee = _fee(old_base)
    # 原子换票：标准新价 + 变更费 − 旧票被换基础（旧票价值全额抵扣，不收退票费）
    atomic_topup = biz_standard_total + atomic_fee - old_base
    # 先买后退：促销新票（公务部分）先垫；旧票净退后的净追加
    buy_advance_business = biz_promo_total
    buy_net_add = biz_promo_total - refund_net
    buy_advance_total = biz_promo_total + private_total

    expires = (now_cst() + timedelta(minutes=ttl_minutes)) if at is None else None
    return {
        "ticket_id": ticket["id"],
        "ticket_no": ticket["ticket_no"],
        "passenger_name": ticket["passenger_name"],
        "operated_segment_ids": [s["id"] for s in operated],
        "operated_segments": [dict(s) for s in operated],
        "target_segments": priced_biz + priced_priv,
        "business_target_segments": priced_biz,
        "private_target_segments": priced_priv,
        "old_base_cents": old_base,
        "refund_fee_rate_bp": FEE_RATE_BP,
        "refund_fee_cents": refund_fee,
        "refund_net_cents": refund_net,
        "business_standard_cents": biz_standard_total,
        "business_promo_cents": biz_promo_total,
        "private_cents": private_total,
        "atomic_change_fee_cents": atomic_fee,
        "atomic_topup_cents": atomic_topup,
        "buy_advance_cents": buy_advance_total,
        "buy_advance_business_cents": buy_advance_business,
        "buy_net_add_cents": buy_net_add,
        "expires_at": iso(expires) if expires else at,
        "amounts_yuan": {
            k: f"{v / 100:.2f}" for k, v in (
                ("old_base", old_base), ("refund_fee", refund_fee), ("refund_net", refund_net),
                ("business_standard", biz_standard_total), ("business_promo", biz_promo_total),
                ("private", private_total), ("atomic_fee", atomic_fee), ("atomic_topup", atomic_topup),
                ("buy_advance", buy_advance_total), ("buy_net_add", buy_net_add))
        },
    }


def create_quote_row(
    conn: sqlite3.Connection, bundle: dict[str, Any], *,
    quote_no: str | None = None, script: str = "normal", created_by: int | None = None,
    status: str = "active", created_at: str | None = None,
) -> sqlite3.Row:
    ts = created_at or iso()
    no = quote_no or gen_quote_no()
    cur = conn.execute(
        """INSERT INTO ticket_quotes (quote_no, ticket_id, target_json, operated_segment_ids_json,
              old_base_cents, refund_fee_rate_bp, refund_fee_cents, refund_net_cents,
              business_standard_cents, business_promo_cents, private_cents,
              atomic_change_fee_cents, atomic_topup_cents, buy_advance_cents, buy_net_add_cents,
              expires_at, status, sim_script, created_by, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (no, bundle["ticket_id"], jdumps(bundle["target_segments"]),
         jdumps(bundle["operated_segment_ids"]), bundle["old_base_cents"],
         bundle["refund_fee_rate_bp"], bundle["refund_fee_cents"], bundle["refund_net_cents"],
         bundle["business_standard_cents"], bundle["business_promo_cents"], bundle["private_cents"],
         bundle["atomic_change_fee_cents"], bundle["atomic_topup_cents"],
         bundle["buy_advance_cents"], bundle["buy_net_add_cents"],
         bundle["expires_at"], status, script, created_by, ts),
    )
    return conn.execute("SELECT * FROM ticket_quotes WHERE id=?", (cur.lastrowid,)).fetchone()


def quote_bundle(row: sqlite3.Row) -> dict[str, Any]:
    """从报价行还原完整演算包（含逐区段）。"""
    from .serializers import jloads
    return {
        "quote_id": row["id"], "quote_no": row["quote_no"], "ticket_id": row["ticket_id"],
        "target_segments": jloads(row["target_json"], []),
        "operated_segment_ids": jloads(row["operated_segment_ids_json"], []),
        "old_base_cents": row["old_base_cents"],
        "refund_fee_rate_bp": row["refund_fee_rate_bp"],
        "refund_fee_cents": row["refund_fee_cents"],
        "refund_net_cents": row["refund_net_cents"],
        "business_standard_cents": row["business_standard_cents"],
        "business_promo_cents": row["business_promo_cents"],
        "private_cents": row["private_cents"],
        "atomic_change_fee_cents": row["atomic_change_fee_cents"],
        "atomic_topup_cents": row["atomic_topup_cents"],
        "buy_advance_cents": row["buy_advance_cents"],
        "buy_net_add_cents": row["buy_net_add_cents"],
        "expires_at": row["expires_at"], "status": row["status"],
    }


def quote_valid(row: sqlite3.Row, *, now_iso: str | None = None) -> bool:
    if row["status"] != "active":
        return False
    return (now_iso or iso()) < row["expires_at"]


# ---------------------------------------------------------------- 票证

def create_ticket(
    conn: sqlite3.Connection, *, ticket_no: str | None = None, kind: str = "train",
    title: str = "", passenger_name: str, passenger_id_no: str = "", employee_id: int | None = None,
    status: str = "valid", segments: list[dict[str, Any]], paid_cents: int | None = None,
    payer_card_label: str = "", purchase_ref: str = "", purchased_at: str | None = None,
    created_at: str | None = None, remark: str = "",
) -> sqlite3.Row:
    ts = created_at or iso()
    no = ticket_no or gen_ticket_no()
    face_total = sum(int(s["price_cents"]) for s in segments)
    cur = conn.execute(
        """INSERT INTO ticket_tickets (ticket_no, provider, kind, title, passenger_name,
              passenger_id_no, employee_id, status, currency, face_total_cents, paid_cents,
              payer_card_label, purchase_ref, purchased_at, remark, created_at, updated_at)
           VALUES (?, 'HJ-TICKET', ?, ?, ?, ?, ?, ?, 'CNY', ?, ?, ?, ?, ?, ?, ?, ?)""",
        (no, kind, title or f"{passenger_name}差旅票证", passenger_name, passenger_id_no,
         employee_id, status, face_total, face_total if paid_cents is None else paid_cents,
         payer_card_label, purchase_ref, purchased_at or ts, remark, ts, ts),
    )
    tid = cur.lastrowid
    for i, s in enumerate(segments, start=1):
        conn.execute(
            """INSERT INTO ticket_segments (ticket_id, seq, service_date, from_station, to_station,
                  carrier_no, price_cents, scope_hint, status, used_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (tid, int(s.get("seq", i)), s["service_date"], s["from_station"], s["to_station"],
             s.get("carrier_no", ""), int(s["price_cents"]), s.get("scope_hint", "business"),
             s.get("status", "available"), s.get("used_at")),
        )
    return conn.execute("SELECT * FROM ticket_tickets WHERE id=?", (tid,)).fetchone()


def get_ticket(conn: sqlite3.Connection, ticket_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM ticket_tickets WHERE id=?", (ticket_id,)).fetchone()


def list_segments(conn: sqlite3.Connection, ticket_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM ticket_segments WHERE ticket_id=? ORDER BY seq, id", (ticket_id,)).fetchall()


# ---------------------------------------------------------------- 操作流水

def create_op(
    conn: sqlite3.Connection, *, op_type: str, change_id: int | None = None,
    ticket_id: int | None = None, new_ticket_id: int | None = None, refund_id: int | None = None,
    request: dict[str, Any] | None = None, amount_cents: int = 0, fee_cents: int = 0,
    script: str = "normal", receipt_ref: str = "", at: str | None = None,
    op_no: str | None = None,
) -> sqlite3.Row:
    ts = at or iso()
    status = SCRIPT_STATUSES.get(script, "succeeded")
    cur = conn.execute(
        """INSERT INTO ticket_ops (op_no, op_type, change_id, ticket_id, new_ticket_id, refund_id,
              request_json, result_json, status, sim_script, sim_step, query_count,
              amount_cents, fee_cents, receipt_ref, gateway_ref, fail_reason, applied_at,
              created_at, updated_at)
           VALUES (?,?,?,?,?,?,?, '{}', ?, ?, 0, 0, ?, ?, ?, '', ?, NULL, ?, ?)""",
        (op_no or gen_op_no(), op_type, change_id, ticket_id, new_ticket_id, refund_id,
         jdumps(request or {}), status, script, amount_cents, fee_cents, receipt_ref,
         "模拟票务端明确拒绝：该批改程目标舱位/票价规则不满足换票条件" if script == "reject"
         else ("模拟票务端操作失败：退票通道返回错误" if script == "fail" else ""),
         ts, ts),
    )
    return conn.execute("SELECT * FROM ticket_ops WHERE id=?", (cur.lastrowid,)).fetchone()


def query_op(conn: sqlite3.Connection, op: sqlite3.Row) -> sqlite3.Row:
    """按原操作号查询最终结果；未知脚本第二次查询确认成功（与收付款模拟同构）。"""
    ts = iso()
    qc = int(op["query_count"]) + 1
    conn.execute("UPDATE ticket_ops SET query_count=?, updated_at=? WHERE id=?", (qc, ts, op["id"]))
    op = conn.execute("SELECT * FROM ticket_ops WHERE id=?", (op["id"],)).fetchone()
    if op["status"] in ("succeeded", "rejected", "failed"):
        return op
    step = int(op["sim_step"]) + 1
    conn.execute("UPDATE ticket_ops SET sim_step=? WHERE id=?", (step, op["id"]))
    op = conn.execute("SELECT * FROM ticket_ops WHERE id=?", (op["id"],)).fetchone()
    if op["sim_script"] == "unknown_always":
        return op
    if step >= 2:
        ref = f"HC-GW-{op['op_no'][-8:]}"
        conn.execute(
            "UPDATE ticket_ops SET status='succeeded', gateway_ref=?, updated_at=? WHERE id=?",
            (ref, ts, op["id"]))
        op = conn.execute("SELECT * FROM ticket_ops WHERE id=?", (op["id"],)).fetchone()
    return op


def mark_op_applied(conn: sqlite3.Connection, op_id: int, result: dict[str, Any], *, at: str | None = None) -> None:
    conn.execute(
        "UPDATE ticket_ops SET applied_at=?, result_json=?, updated_at=? WHERE id=?",
        (at or iso(), jdumps(result), at or iso(), op_id))


# ---------------------------------------------------------------- 退票单

def create_refund(
    conn: sqlite3.Connection, *, change_id: int, ticket: sqlite3.Row, segment_ids: list[int],
    gross_cents: int, fee_cents: int, net_cents: int, target_account: str,
    script: str = "normal", attempt: int = 1, op_id: int | None = None,
    at: str | None = None, refund_no: str | None = None,
) -> sqlite3.Row:
    ts = at or iso()
    status = SCRIPT_STATUSES.get(script, "succeeded")
    rno = refund_no or gen_refund_no()
    fail_reason = ("模拟票务端退票被拒：原票区段状态不满足退票条件（旧票保持有效）"
                   if script in ("reject", "fail") else "")
    cur = conn.execute(
        """INSERT INTO ticket_refunds (refund_no, change_id, ticket_id, segment_ids_json,
              gross_cents, fee_cents, net_cents, confirmed_cents, target_account, status,
              sim_script, sim_step, query_count, op_id, receipt_ref, gateway_ref, fail_reason,
              attempt, created_at, updated_at, confirmed_at)
           VALUES (?,?,?,?,?,?,?,0,?,?,?,0,0,?,?, '', ?, ?, ?, ?, ?)""",
        (rno, change_id, ticket["id"], jdumps(segment_ids),
         gross_cents, fee_cents, net_cents, target_account, status, script, op_id,
         rno, fail_reason, attempt, ts, ts, ts if status == "succeeded" else None),
    )
    return conn.execute("SELECT * FROM ticket_refunds WHERE id=?", (cur.lastrowid,)).fetchone()


def query_refund(conn: sqlite3.Connection, refund: sqlite3.Row) -> sqlite3.Row:
    """查询退款原单号；未知时按脚本推进，成功才确认回款。"""
    ts = iso()
    qc = int(refund["query_count"]) + 1
    conn.execute("UPDATE ticket_refunds SET query_count=?, updated_at=? WHERE id=?",
                 (qc, ts, refund["id"]))
    if refund["op_id"]:
        op = conn.execute("SELECT * FROM ticket_ops WHERE id=?", (refund["op_id"],)).fetchone()
        if op:
            query_op(conn, op)
    refund = conn.execute("SELECT * FROM ticket_refunds WHERE id=?", (refund["id"],)).fetchone()
    if refund["status"] in ("succeeded", "rejected", "failed"):
        return refund
    step = int(refund["sim_step"]) + 1
    conn.execute("UPDATE ticket_refunds SET sim_step=? WHERE id=?", (step, refund["id"]))
    refund = conn.execute("SELECT * FROM ticket_refunds WHERE id=?", (refund["id"],)).fetchone()
    if refund["sim_script"] == "unknown_always":
        return refund
    if step >= 2:
        ref = f"HC-RFD-GW-{refund['refund_no'][-8:]}"
        conn.execute(
            """UPDATE ticket_refunds SET status='succeeded', confirmed_cents=net_cents,
                   gateway_ref=?, confirmed_at=?, updated_at=? WHERE id=?""",
            (ref, ts, ts, refund["id"]))
        if refund["op_id"]:
            conn.execute("UPDATE ticket_ops SET status='succeeded', gateway_ref=?, updated_at=? WHERE id=?",
                         (ref, ts, refund["op_id"]))
        refund = conn.execute("SELECT * FROM ticket_refunds WHERE id=?", (refund["id"],)).fetchone()
    return refund


# ---------------------------------------------------------------- 票证状态落地

def _set_segments_status(conn: sqlite3.Connection, ticket_id: int, seg_ids: list[int], status: str) -> None:
    if not seg_ids:
        return
    q = ",".join("?" * len(seg_ids))
    conn.execute(
        f"UPDATE ticket_segments SET status=? WHERE ticket_id=? AND id IN ({q})",
        (status, ticket_id, *seg_ids))


def apply_atomic_success(
    conn: sqlite3.Connection, change_row: sqlite3.Row, quote: sqlite3.Row | dict,
    op: sqlite3.Row, bundle: dict[str, Any], *, at: str | None = None,
) -> sqlite3.Row:
    """原子换票成功落地：一次失效旧票被换区段并出新标准价票（不产生退票）。"""
    ts = at or iso()
    target = bundle["target_segments"]
    new_segs = [{
        "service_date": t["service_date"], "from_station": t["from_station"],
        "to_station": t["to_station"], "carrier_no": t.get("carrier_no", ""),
        "price_cents": int(t["standard_cents"]), "scope_hint": t.get("scope", "business"),
    } for t in target]
    old = get_ticket(conn, change_row["old_ticket_id"])
    new_ticket = create_ticket(
        conn, kind=old["kind"], title=f"{old['title']}（改程新票·原子换票）",
        passenger_name=old["passenger_name"], passenger_id_no=old["passenger_id_no"],
        employee_id=old["employee_id"], status="valid", segments=new_segs,
        paid_cents=sum(int(s["price_cents"]) for s in new_segs),
        payer_card_label=old["payer_card_label"], purchase_ref=op["op_no"],
        purchased_at=ts, created_at=ts,
        remark=f"原子换票 {op['op_no']} 出新票；旧票 {old['ticket_no']} 被换区段同时失效")
    operated = bundle["operated_segment_ids"]
    all_seg_ids = [r["id"] for r in list_segments(conn, old["id"])]
    _set_segments_status(conn, old["id"], operated, "changed")
    old_status = "changed_superseded" if set(operated) >= set(all_seg_ids) else "partial_used"
    conn.execute("UPDATE ticket_tickets SET status=?, updated_at=? WHERE id=?",
                 (old_status, ts, old["id"]))
    conn.execute("UPDATE ticket_ops SET new_ticket_id=?, applied_at=?, result_json=?, updated_at=? WHERE id=?",
                 (new_ticket["id"], ts, jdumps({"new_ticket_no": new_ticket["ticket_no"],
                                                "old_status": old_status}), ts, op["id"]))
    return new_ticket


def apply_issue_success(
    conn: sqlite3.Connection, change_row: sqlite3.Row, bundle: dict[str, Any],
    op: sqlite3.Row, *, at: str | None = None, script: str = "normal",
) -> sqlite3.Row:
    """先买后退协议的“新购促销出票”落地。"""
    ts = at or iso()
    target = bundle["target_segments"]
    new_segs = [{
        "service_date": t["service_date"], "from_station": t["from_station"],
        "to_station": t["to_station"], "carrier_no": t.get("carrier_no", ""),
        "price_cents": int(t["promo_cents"] if t.get("scope", "business") != "private" else t["standard_cents"]),
        "scope_hint": t.get("scope", "business"),
    } for t in target]
    old = get_ticket(conn, change_row["old_ticket_id"])
    paid = sum(int(s["price_cents"]) for s in new_segs)
    new_ticket = create_ticket(
        conn, kind=old["kind"], title=f"{old['title']}（改程新票·新购促销）",
        passenger_name=old["passenger_name"], passenger_id_no=old["passenger_id_no"],
        employee_id=old["employee_id"], status="valid", segments=new_segs,
        paid_cents=paid, payer_card_label=f"员工临时垫资卡（{old['payer_card_label']}）",
        purchase_ref=op["op_no"], purchased_at=ts, created_at=ts,
        remark=f"先买后退：促销新票 {op['op_no']}；旧票 {old['ticket_no']} 暂仍有效，待退票")
    conn.execute("UPDATE ticket_ops SET new_ticket_id=?, applied_at=?, result_json=?, updated_at=? WHERE id=?",
                 (new_ticket["id"], ts, jdumps({"new_ticket_no": new_ticket["ticket_no"],
                                                "price_basis": "promo"}), ts, op["id"]))
    return new_ticket


def apply_refund_success(conn: sqlite3.Connection, refund: sqlite3.Row, *, at: str | None = None) -> None:
    """退票成功落地：被退区段置 refunded；原路退回目标为原刷卡人卡；旧票按剩余区段定状态。"""
    ts = at or iso()
    seg_ids = json.loads(refund["segment_ids_json"] or "[]")
    _set_segments_status(conn, refund["ticket_id"], seg_ids, "refunded")
    segs = list_segments(conn, refund["ticket_id"])
    statuses = {s["status"] for s in segs}
    if statuses <= {"refunded"}:
        new_status = "refunded"
    elif "available" not in statuses:
        # 其余区段为已使用/已变更：票证历史保留，整体不可再用
        new_status = "partially_refunded" if "refunded" in statuses else "used"
    else:
        new_status = "partially_refunded"
    conn.execute("UPDATE ticket_tickets SET status=?, updated_at=? WHERE id=?",
                 (new_status, ts, refund["ticket_id"]))
    conn.execute(
        """UPDATE ticket_refunds SET status='succeeded', confirmed_cents=net_cents,
               confirmed_at=?, updated_at=? WHERE id=?""", (ts, ts, refund["id"]))
    if refund["op_id"]:
        conn.execute("UPDATE ticket_ops SET status='succeeded', applied_at=?, updated_at=? WHERE id=?",
                     (ts, ts, refund["op_id"]))


def apply_refund_failure(conn: sqlite3.Connection, refund: sqlite3.Row, *, reason: str = "") -> None:
    """退票失败/被拒：旧票与区段状态原样保留（绝不伪作失效）。"""
    conn.execute(
        "UPDATE ticket_refunds SET status='failed', fail_reason=?, updated_at=? WHERE id=?",
        (reason or "模拟票务端退票失败", iso(), refund["id"]))
    if refund["op_id"]:
        conn.execute("UPDATE ticket_ops SET status='failed', fail_reason=?, updated_at=? WHERE id=?",
                     (reason or "模拟票务端退票失败", iso(), refund["op_id"]))
