"""退改签演示种子：虚构票务端票证与全部必演场景基线。

数字严格对齐题目样例：旧票实际 1000 元、原路退票扣 100 净退 900；
新同一行程标准价 1200、新购促销 1100；原子换票变更费 100（不收退票费）；
经理准追加上限 400；员工可临时垫 1100。
  原子换票补 300 一笔 → 最终本次出行成本 1300；
  先买后退付 1100 再收 900 → 净追加 200、最终成本 1200（两笔资金动作 + 1100 占用）。

另播种：退款未知追踪（TK3）、原子未知/回执丢失目标（TK4）、原子明确拒绝目标（TK5）、
已用去程+改回程+私人延行+过期报价（TK6）、两人同改同票竞争票（TK7）、
非本人票（TK8，何静）、退票失败双票待处置（TK9）。
"""
from __future__ import annotations

import json
import sqlite3

from . import ledger as L
from . import ticketing as T
from .audit import audit
from .timeutil import at

PROVIDER = "宏程差旅票务（虚构 HJ-TICKET）"


def _card(uid: int, name: str, bank: str = "招商银行") -> str:
    return f"模拟银行·{bank}储蓄卡 ****{1000 + uid:04d}（{name}）"


def _audit(conn, actor_id, actor_name, action, etype, eid, detail, ts):
    audit(conn, actor_id=actor_id, actor_name=actor_name, action=action,
          entity_type=etype, entity_id=str(eid), detail=detail, at=ts)


def seed_ticket_cases(conn: sqlite3.Connection, uid) -> None:
    # seed.py 的 _uid(conn, username) 助手
    def U(name: str) -> int:
        return uid(conn, name)

    ids = {"admin": U("admin"), "zhou": U("zhou"), "li": U("li"), "chen": U("chen"),
           "wang": U("wang"), "lin": U("lin"), "sun": U("sun"), "he": U("he"),
           "zheng": U("zheng"), "wu": U("wu")}
    lin, he, zhou, chen, wang, admin = (ids[k] for k in
                                        ("lin", "he", "zhou", "chen", "wang", "admin"))
    # 复用 seed.py 中经过 129 项断言验证的播种助手，保证报销/借款/结算链 SQL 正确
    from .seed import _trip, _receipt, _report, _line, _loan, _payment, _settlement, _ledger

    def base_chain(*, key: str, ticket_no: str, title: str, route_date: str,
                   paid: int = 100000) -> dict:
        """旧票已报销基础链：批准行程 + 票务票据 + 借款到账 + 行核定 + 全额轧差结算。"""
        trip_id = _trip(
            conn, f"TRIP-2026-1208-{key}", lin, f"成都方向项目验收出差（{key} 旧票行程）",
            ["陕西省西安市", "四川省成都市"], route_date, route_date, "approved",
            at("2026-12-02", "08:30"), zhou, approved_by=zhou, approved_at=at("2026-12-02", "09:10"),
            scope_note=f"经理批准 {route_date} 西安—成都公务行程，票证 {ticket_no} 据实报销。",
            scope={"city": "成都", "ticket_no": ticket_no}, approve_note="公务行程与票证一致。")
        receipt_id = _receipt(
            conn, ticket_no, PROVIDER, "train", title, paid, lin, at("2026-12-05", "10:00"),
            ss=route_date, se=route_date, period="虚构票务端电子客票，票号/区段可核",
            file_name=f"ticket-{key}.json", sha=f"seed-sha-tk-{key}",
            sample={"ticket_no": ticket_no, "provider": "HJ-TICKET"})
        loan_id = _loan(
            conn, f"LN-2026-1205-{key}", lin, trip_id, paid, "settled",
            at("2026-12-02", "09:30"), approved=paid, approved_by=chen,
            approved_at=at("2026-12-02", "10:00"), approve_note="同意购票备用金。")
        pay_id = _payment(
            conn, f"PAY-LN-{key}", "out", "loan_disbursement", lin, paid, "succeeded",
            at("2026-12-02", "10:00"), at("2026-12-03", "09:00"),
            account=_card(lin, "林晓"), gw=f"GW202612030900{key}", loan=loan_id,
            created_by=chen, executed_by=wang, executed_at=at("2026-12-03", "09:00"),
            settled_at=at("2026-12-03", "09:00"))
        _ledger(conn, f"SEED-TK-{key}-LN", at("2026-12-03", "09:00"), [
            (L.sub(L.ACCOUNT_LOAN_RECV, lin), "debit", paid, "loan", loan_id,
             f"旧票借款 LN-2026-1205-{key} 到账 {paid//100}.00"),
            (L.ACCOUNT_CASH, "credit", paid, "payment", pay_id, f"放款 PAY-LN-{key}"),
        ])
        report_id = _report(
            conn, f"RB-2026-1205-{key}", lin, trip_id, f"{title}报销（旧票基础）", "settled",
            at("2026-12-05", "10:05"), submitted=at("2026-12-05", "10:20"))
        line_id = _line(
            conn, report_id, 1, receipt_id, "交通费", title, "self", "林晓",
            paid, paid, 0, "approved", at("2026-12-05", "10:10"), at("2026-12-05", "10:30"),
            recognized=paid, verified_by=chen, verified_at=at("2026-12-05", "10:30"),
            note="旧票实际付款与报销事实：全额公务认定（改程时只作基础，不重复报）。",
            ss=route_date, se=route_date, basis="票务端客票日期/路线与批准行程一致")
        _ledger(conn, f"SEED-TK-{key}-LINE", at("2026-12-05", "10:30"), [
            (L.ACCOUNT_EXPENSE, "debit", paid, "expense_line", line_id,
             f"旧票费用认定 RB-2026-1205-{key} {paid//100}.00"),
            (L.sub(L.ACCOUNT_PAYABLE, lin), "credit", paid, "expense_line", line_id,
             f"应付林晓旧票报销 RB-2026-1205-{key}"),
        ])
        stl_id = _settlement(
            conn, f"STL-2026-1205-{key}", report_id, trip_id, lin, loan_id,
            paid, paid, paid, 0, 0, "completed", at("2026-12-05", "11:00"), chen,
            completed=at("2026-12-05", "11:05"))
        _ledger(conn, f"SEED-TK-{key}-OFF", at("2026-12-05", "11:00"), [
            (L.sub(L.ACCOUNT_PAYABLE, lin), "debit", paid, "settlement", stl_id,
             f"旧票报销抵借款 STL-2026-1205-{key}（E=L={paid//100}）"),
            (L.sub(L.ACCOUNT_LOAN_RECV, lin), "credit", paid, "settlement", stl_id,
             f"旧票借款被报销抵偿 STL-2026-1205-{key}"),
        ])
        conn.execute("UPDATE loans SET status='settled', updated_at=? WHERE id=?",
                     (at("2026-12-05", "11:05"), loan_id))
        return {"trip_id": trip_id, "receipt_id": receipt_id, "loan_id": loan_id,
                "report_id": report_id, "line_id": line_id, "settlement_id": stl_id,
                "report_code": f"RB-2026-1205-{key}"}

    def canon_ticket(key: str, no: str, *, passenger_id=lin, passenger_name="林晓",
                     date="2026-12-08", price=100000, card_uid=lin, card_name="林晓"):
        return T.create_ticket(
            conn, ticket_no=no, kind="train",
            title=f"{passenger_name} 西安北→成都东 G2881（{date}）",
            passenger_name=passenger_name, passenger_id_no="610102199003071234",
            employee_id=passenger_id, status="valid",
            segments=[{"seq": 1, "service_date": date, "from_station": "西安北",
                       "to_station": "成都东", "carrier_no": "G2881", "price_cents": price,
                       "scope_hint": "business", "status": "available"}],
            paid_cents=price, payer_card_label=_card(card_uid, card_name),
            purchase_ref=f"HC-PUR-20261201-{key}", purchased_at=at("2026-12-01", "14:20"),
            created_at=at("2026-12-01", "14:20"))

    def canon_bundle(ticket_row, seg_rows, operated, *, new_date="2026-12-10", private=None):
        target = [{"seq": 1, "replace_segment_id": operated[0] if operated else None,
                   "service_date": new_date, "from_station": "西安北", "to_station": "成都东",
                   "carrier_no": "G2883", "scope": "business"}]
        if private:
            target.append(private)
        return T.build_quote(ticket_row, seg_rows, operated, target)

    def quote_row(no: str, ticket_id: int, bundle: dict, expires: str, created: str,
                  status: str = "active") -> int:
        cur = conn.execute(
            """INSERT INTO ticket_quotes (quote_no,ticket_id,target_json,operated_segment_ids_json,
                  old_base_cents,refund_fee_rate_bp,refund_fee_cents,refund_net_cents,
                  business_standard_cents,business_promo_cents,private_cents,
                  atomic_change_fee_cents,atomic_topup_cents,buy_advance_cents,buy_net_add_cents,
                  expires_at,status,sim_script,created_by,created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (no, ticket_id, json.dumps(bundle["target_segments"], ensure_ascii=False),
             json.dumps(bundle["operated_segment_ids"], ensure_ascii=False),
             bundle["old_base_cents"], bundle["refund_fee_rate_bp"], bundle["refund_fee_cents"],
             bundle["refund_net_cents"], bundle["business_standard_cents"],
             bundle["business_promo_cents"], bundle["private_cents"],
             bundle["atomic_change_fee_cents"], bundle["atomic_topup_cents"],
             bundle["buy_advance_cents"], bundle["buy_net_add_cents"],
             expires, status, "normal", None, created))
        return cur.lastrowid

    def change_row(*, code: str, old_ticket: int, quote_id: int, bundle: dict, status: str,
                  protocol, stage: str, reason: str, created: str, updated: str,
                  original: dict | None, new_ticket=None, issue_op=None, atomic_op=None,
                  refund_id=None, topup_pay=None, expected_refund=0, confirmed_refund=0,
                  net_add=0, advance=0, private_bear=0, cap=40000,
                  finance_check: dict | None = None) -> int:
        old_no = conn.execute("SELECT ticket_no FROM ticket_tickets WHERE id=?", (old_ticket,)).fetchone()["ticket_no"]
        scope = {
            "passenger_name": "林晓", "passenger_employee_id": lin, "old_ticket_no": old_no,
            "operated_segment_ids": bundle["operated_segment_ids"],
            "target_segments": bundle["target_segments"], "max_additional_cents": cap,
            "scope_note": "经理确认公务范围与最高追加成本 400 元；批准对象为明确旅客林晓与明确新行程。",
            "note": "同意改期，净追加不得超过 400 元；私人部分个人承担。",
            "confirmed": "批准的是明确旅客及行程目标，不是任意一张便宜票",
        }
        check = finance_check or {
            "original_paid_cents": bundle["old_base_cents"], "reimbursed_cents": bundle["old_base_cents"],
            "old_base_cents": bundle["old_base_cents"], "refund_fee_cents": bundle["refund_fee_cents"],
            "refund_net_cents": bundle["refund_net_cents"],
            "atomic_topup_cents": bundle["atomic_topup_cents"],
            "buy_net_add_cents": bundle["buy_net_add_cents"],
            "max_additional_cents": cap, "protocol": protocol}
        values = {
            "code": code, "employee_id": lin, "old_ticket_id": old_ticket,
            "original_report_id": original["report_id"] if original else None,
            "original_line_id": original["line_id"] if original else None,
            "quote_id": quote_id, "quote_snapshot_json": json.dumps(bundle, ensure_ascii=False),
            "reason": reason, "target_json": json.dumps(bundle["target_segments"], ensure_ascii=False),
            "passenger_name": "林晓",
            "operated_segment_ids_json": json.dumps(bundle["operated_segment_ids"], ensure_ascii=False),
            "status": status, "protocol": protocol, "exec_stage": stage,
            "manager_scope_json": json.dumps(scope, ensure_ascii=False),
            "max_additional_cents": cap, "manager_note": scope["note"],
            "approved_by": zhou, "approved_at": at("2026-12-06", "09:20"),
            "reject_reason": "",
            "finance_note": "财务已核对原票实际付款/已报销/可退/手续费，并选定执行协议。",
            "finance_check_json": json.dumps(check, ensure_ascii=False),
            "verified_by": chen, "verified_at": at("2026-12-06", "09:40"),
            "new_ticket_id": new_ticket, "atomic_op_id": atomic_op, "issue_op_id": issue_op,
            "refund_id": refund_id, "topup_payment_id": topup_pay,
            "old_base_cents": bundle["old_base_cents"],
            "expected_refund_cents": expected_refund, "confirmed_refund_cents": confirmed_refund,
            "net_additional_cents": net_add, "private_bear_cents": private_bear,
            "employee_advance_cents": advance,
            "cap_check_json": json.dumps({"cap": cap}, ensure_ascii=False),
            "created_at": created, "updated_at": updated,
        }
        cols = list(values.keys())
        placeholders = ",".join("?" for _ in cols)
        cur = conn.execute(
            f"INSERT INTO ticket_changes ({','.join(cols)}) VALUES ({placeholders})",
            [values[c] for c in cols])
        return cur.lastrowid

    def todo(change_id, kind, title, detail, role, assignee, anchor, created):
        conn.execute(
            """INSERT INTO ticket_todos (change_id,kind,title,detail,assignee_role,assignee_id,
                  status,anchor_ref,created_at) VALUES (?,?,?,?,?,?,'open',?,?)""",
            (change_id, kind, title, detail, role, assignee, anchor, created))

    def change_report_chain(*, code_trip: str, code_report: str, change_code: str,
                            new_ticket_row, recognized: int, desc: str, note: str,
                            created: str) -> tuple[int, int, int]:
        """改程追加行程 + 追加报销单 + 已核定新票费用行 + 台账（TK3/TK9 播种用）。"""
        trip_id = _trip(
            conn, code_trip, lin, f"改期新行程 {change_code}",
            ["陕西省西安市", "四川省成都市"], "2026-12-10", "2026-12-10", "approved",
            at("2026-12-06", "09:20"), zhou, approved_by=zhou, approved_at=at("2026-12-06", "09:20"),
            scope_note="经理批准改期至 12/10 同一公务路线，追加上限 400 元。",
            scope={"cap": 40000}, approve_note="同意。")
        receipt_id = _receipt(
            conn, new_ticket_row["ticket_no"], PROVIDER, "train", new_ticket_row["title"],
            int(new_ticket_row["face_total_cents"]), lin, created,
            ss="2026-12-10", se="2026-12-10", period="票务端结构化票证（促销新票）",
            file_name=f"ticket-{new_ticket_row['id']}.json", sha=f"seed-sha-tk-new-{new_ticket_row['id']}",
            sample={"ticket_no": new_ticket_row["ticket_no"], "price_basis": "promo"})
        report_id = _report(conn, code_report, lin, trip_id, f"改程追加报销 {change_code}",
                            "verified", created, submitted=created)
        line_id = _line(
            conn, report_id, 1, receipt_id, "交通费（票证改程差额）", desc, "self", "林晓",
            recognized, recognized, 0, "approved", created, at("2026-12-06", "10:00"),
            recognized=recognized, verified_by=chen, verified_at=at("2026-12-06", "10:00"),
            note=note, ss="2026-12-10", se="2026-12-10",
            basis="票务端出票回执与改程报价演算；旧票基础已在原报销单报销")
        _ledger(conn, f"SEED-{change_code}-NEW", at("2026-12-06", "10:00"), [
            (L.ACCOUNT_EXPENSE, "debit", recognized, "expense_line", line_id,
             f"{change_code} 改程新票费用认定 {recognized//100}.00"),
            (L.sub(L.ACCOUNT_PAYABLE, lin), "credit", recognized, "expense_line", line_id,
             f"应付林晓改程新票垫资报销 {change_code}"),
        ])
        return trip_id, report_id, line_id

    # ================================================================ TK1
    t1 = canon_ticket("1001", "HC-TKT-20261208-CD-1001")
    b1 = base_chain(key="TK1", ticket_no=t1["ticket_no"],
                    title="西安北→成都东 G2881 客票（12/08）", route_date="2026-12-08")
    _audit(conn, chen, "陈静", "seed.ticket.base", "ticket", t1["id"],
           {"ticket_no": t1["ticket_no"], "paid": 100000, "report": b1["report_code"]},
           at("2026-12-05", "11:05"))

    # ================================================================ TK2
    t2 = canon_ticket("1002", "HC-TKT-20261208-CD-1002")
    b2 = base_chain(key="TK2", ticket_no=t2["ticket_no"],
                    title="西安北→成都东 G2881 客票（12/08）", route_date="2026-12-08")

    # ================================================================ TK3 退款未知
    t3 = canon_ticket("1003", "HC-TKT-20261208-CD-1003")
    b3 = base_chain(key="TK3", ticket_no=t3["ticket_no"],
                     title="西安北→成都东 G2881 客票（12/08）", route_date="2026-12-08")
    s3 = T.list_segments(conn, t3["id"])
    bnd3 = canon_bundle(t3, s3, [s3[0]["id"]])
    q3 = quote_row("QT-SEED-1003", t3["id"], bnd3, at("2026-12-07", "23:59"),
                   at("2026-12-06", "09:05"))
    t3n = T.create_ticket(
        conn, ticket_no="HC-TKT-20261210-CD-1003N", kind="train",
        title="林晓 西安北→成都东 G2883（12/10 改程新票·新购促销）",
        passenger_name="林晓", passenger_id_no="610102199003071234", employee_id=lin,
        status="valid",
        segments=[{"seq": 1, "service_date": "2026-12-10", "from_station": "西安北",
                   "to_station": "成都东", "carrier_no": "G2883", "price_cents": 110000,
                   "scope_hint": "business", "status": "available"}],
        paid_cents=110000, payer_card_label=f"员工临时垫资卡（{_card(lin, '林晓')}）",
        purchase_ref="TKO-SEED-ISS-1003", purchased_at=at("2026-12-06", "09:50"),
        created_at=at("2026-12-06", "09:50"), remark="先买后退促销新票；旧票 1003 退款未知")
    op_iss3 = T.create_op(conn, op_type="issue", ticket_id=t3["id"], new_ticket_id=t3n["id"],
                          request={"seed": True}, amount_cents=110000, script="normal",
                          receipt_ref="HC-ISS-RCPT-1003", at=at("2026-12-06", "09:50"),
                          op_no="TKO-SEED-ISS-1003")
    trip3c, rep3c, _ = change_report_chain(
        code_trip="TRIP-CHG-RFD3", code_report="RB-CHG-RFD3", change_code="CHG-20261206-RFD3",
        new_ticket_row=t3n, recognized=110000,
        desc="先买后退促销新票 1100（员工垫资）；退款确认后轧差",
        note="新公务促销票据实认定；旧票净退 900 待确认，确认后只补净追加 200。",
        created=at("2026-12-06", "09:55"))
    rfd3 = T.create_refund(
        conn, change_id=None, ticket=t3, segment_ids=bnd3["operated_segment_ids"],
        gross_cents=100000, fee_cents=10000, net_cents=90000, target_account=_card(lin, "林晓"),
        script="unknown_then_ok", attempt=1, at=at("2026-12-06", "10:10"),
        refund_no="TFR-SEED-1003")
    conn.execute("UPDATE ticket_refunds SET sim_step=1, query_count=1 WHERE id=?", (rfd3["id"],))
    op_rfd3 = T.create_op(conn, op_type="refund", ticket_id=t3["id"], refund_id=rfd3["id"],
                          request={"seed": True}, amount_cents=90000, fee_cents=10000,
                          script="unknown_then_ok", receipt_ref="TFR-SEED-1003",
                          at=at("2026-12-06", "10:10"), op_no="TKO-SEED-RFD-1003")
    conn.execute("UPDATE ticket_ops SET sim_step=1, query_count=1 WHERE id=?", (op_rfd3["id"],))
    ch3 = change_row(code="CHG-20261206-RFD3", old_ticket=t3["id"], quote_id=q3, bundle=bnd3,
                     status="refund_tracking", protocol="buy_refund", stage="refund",
                     reason="成都验收行程改期至 12-10；先按促销出新票，原票退款渠道回复未知，继续追退款号。",
                     created=at("2026-12-06", "09:00"), updated=at("2026-12-06", "10:10"),
                     original=b3, new_ticket=t3n["id"], issue_op=op_iss3["id"],
                     refund_id=rfd3["id"], expected_refund=90000, advance=110000,
                     finance_check={"seed": "unknown_refund"})
    conn.execute("UPDATE ticket_refunds SET change_id=?, op_id=? WHERE id=?",
                 (ch3, op_rfd3["id"], rfd3["id"]))
    conn.execute("UPDATE ticket_ops SET change_id=? WHERE id=?", (ch3, op_iss3["id"]))
    conn.execute("UPDATE ticket_ops SET change_id=? WHERE id=?", (ch3, op_rfd3["id"]))
    conn.execute("UPDATE ticket_changes SET change_trip_id=?, change_report_id=? WHERE id=?",
                 (trip3c, rep3c, ch3))
    todo(ch3, "refund_chase", "退票回复未知：应退 900 不能认已回款，继续追原退款号",
         "退款 TFR-SEED-1003 / 操作 TKO-SEED-RFD-1003 渠道未知（已查 1 次）；财务按原退款号继续查询。",
         "finance", chen, "TFR-SEED-1003", at("2026-12-06", "10:12"))
    todo(ch3, "refund_chase_employee", "员工协同追退款：核对原刷卡入账",
         "请林晓留意招商银行储蓄卡 ****1006 的 900 元退款入账，并反馈退款号 TFR-SEED-1003。",
         "employee", lin, "TFR-SEED-1003", at("2026-12-06", "10:12"))
    _audit(conn, chen, "陈静", "seed.ticket.refund_unknown", "ticket_change", ch3,
           {"refund_no": "TFR-SEED-1003", "expected_net": 90000}, at("2026-12-06", "10:12"))

    # ================================================================ TK4 / TK5
    t4 = canon_ticket("1004", "HC-TKT-20261208-CD-1004")
    base_chain(key="TK4", ticket_no=t4["ticket_no"],
               title="西安北→成都东 G2881 客票（12/08）", route_date="2026-12-08")
    t5 = canon_ticket("1005", "HC-TKT-20261208-CD-1005")
    base_chain(key="TK5", ticket_no=t5["ticket_no"],
               title="西安北→成都东 G2881 客票（12/08）", route_date="2026-12-08")

    # ================================================================ TK6 往返+已用去程+私人延行+过期报价
    t6 = T.create_ticket(
        conn, ticket_no="HC-TKT-20261208-RT-1006", kind="train",
        title="林晓 西安北↔成都东 往返客票（去程已乘）",
        passenger_name="林晓", passenger_id_no="610102199003071234", employee_id=lin,
        status="partial_used",
        segments=[
            {"seq": 1, "service_date": "2026-12-08", "from_station": "西安北", "to_station": "成都东",
             "carrier_no": "G2881", "price_cents": 50000, "scope_hint": "business",
             "status": "used", "used_at": at("2026-12-08", "08:30")},
            {"seq": 2, "service_date": "2026-12-10", "from_station": "成都东", "to_station": "西安北",
             "carrier_no": "G2884", "price_cents": 50000, "scope_hint": "business", "status": "available"},
        ],
        paid_cents=100000, payer_card_label=_card(lin, "林晓"), purchase_ref="HC-PUR-20261201-1006",
        purchased_at=at("2026-12-01", "14:30"), created_at=at("2026-12-01", "14:30"))
    b6 = base_chain(key="TK6", ticket_no=t6["ticket_no"],
                    title="西安北↔成都东 往返 G2881/G2884（去程已用）", route_date="2026-12-08")
    s6 = T.list_segments(conn, t6["id"])
    ret_seg = next(s for s in s6 if s["seq"] == 2)
    private_ext = {"seq": 200, "service_date": "2026-12-11", "from_station": "成都东",
                   "to_station": "重庆北", "carrier_no": "C6012", "scope": "private",
                   "price_cents": 20000}
    bnd6 = canon_bundle(t6, s6, [ret_seg["id"]], new_date="2026-12-12", private=private_ext)
    q6 = quote_row("QT-SEED-EXPIRED-6", t6["id"], bnd6, at("2026-12-05", "18:00"),
                   at("2026-12-05", "16:00"))
    change_row(code="CHG-20261206-EXP6", old_ticket=t6["id"], quote_id=q6, bundle=bnd6,
               status="submitted", protocol=None, stage="",
               reason="去程 12/08 已乘不变；回程因验收延期改到 12/12，另 12/11 私人前往重庆（个人承担）。",
               created=at("2026-12-06", "08:30"), updated=at("2026-12-06", "08:30"), original=b6)
    _audit(conn, lin, "林晓", "seed.ticket.expired_quote", "ticket_change", "CHG-20261206-EXP6",
           {"quote_no": "QT-SEED-EXPIRED-6", "note": "报价已于 12-05 过期，执行前须重新报价"},
           at("2026-12-06", "08:30"))

    # ================================================================ TK7 竞争票
    t7 = canon_ticket("1007", "HC-TKT-20261208-RACE-1007", date="2026-12-08", price=90000)
    conn.execute("UPDATE ticket_tickets SET title='林晓 西安北→郑州东 G2001（12/08 竞争票）' WHERE id=?",
                 (t7["id"],))
    conn.execute("UPDATE ticket_segments SET from_station='西安北', to_station='郑州东', carrier_no='G2001' "
                 "WHERE ticket_id=?", (t7["id"],))

    # ================================================================ TK8 非本人（何静）
    T.create_ticket(
        conn, ticket_no="HC-TKT-20261212-LZ-1008", kind="train",
        title="何静 西安北→兰州西 G3181（12/12）",
        passenger_name="何静", passenger_id_no="610104199207152245", employee_id=he,
        status="valid",
        segments=[{"seq": 1, "service_date": "2026-12-12", "from_station": "西安北",
                   "to_station": "兰州西", "carrier_no": "G3181", "price_cents": 80000,
                   "scope_hint": "business", "status": "available"}],
        paid_cents=80000, payer_card_label=_card(he, "何静", "建设银行"),
        purchase_ref="HC-PUR-20261202-1008", purchased_at=at("2026-12-02", "11:00"),
        created_at=at("2026-12-02", "11:00"))

    # ================================================================ TK9 退款失败双票
    t9 = canon_ticket("1009", "HC-TKT-20261208-CD-1009")
    b9 = base_chain(key="TK9", ticket_no=t9["ticket_no"],
                    title="西安北→成都东 G2881 客票（12/08）", route_date="2026-12-08")
    s9 = T.list_segments(conn, t9["id"])
    bnd9 = canon_bundle(t9, s9, [s9[0]["id"]])
    q9 = quote_row("QT-SEED-1009", t9["id"], bnd9, at("2026-12-07", "23:59"),
                   at("2026-12-06", "09:05"))
    t9n = T.create_ticket(
        conn, ticket_no="HC-TKT-20261210-CD-1009N", kind="train",
        title="林晓 西安北→成都东 G2883（12/10 改程新票·促销）",
        passenger_name="林晓", passenger_id_no="610102199003071234", employee_id=lin,
        status="valid",
        segments=[{"seq": 1, "service_date": "2026-12-10", "from_station": "西安北",
                   "to_station": "成都东", "carrier_no": "G2883", "price_cents": 110000,
                   "scope_hint": "business", "status": "available"}],
        paid_cents=110000, payer_card_label=f"员工临时垫资卡（{_card(lin, '林晓')}）",
        purchase_ref="TKO-SEED-ISS-1009", purchased_at=at("2026-12-06", "09:50"),
        created_at=at("2026-12-06", "09:50"))
    op_iss9 = T.create_op(conn, op_type="issue", ticket_id=t9["id"], new_ticket_id=t9n["id"],
                          request={"seed": True}, amount_cents=110000, script="normal",
                          receipt_ref="HC-ISS-RCPT-1009", at=at("2026-12-06", "09:50"),
                          op_no="TKO-SEED-ISS-1009")
    trip9c, rep9c, _ = change_report_chain(
        code_trip="TRIP-CHG-DUAL9", code_report="RB-CHG-DUAL9", change_code="CHG-20261206-DUAL9",
        new_ticket_row=t9n, recognized=110000,
        desc="促销新票 1100；旧票退票失败，双票待处置",
        note="新票费用据实登记；旧票未退成前不确认退款、不轧差。",
        created=at("2026-12-06", "09:55"))
    rfd9 = T.create_refund(
        conn, change_id=None, ticket=t9, segment_ids=bnd9["operated_segment_ids"],
        gross_cents=100000, fee_cents=10000, net_cents=90000, target_account=_card(lin, "林晓"),
        script="fail", attempt=1, at=at("2026-12-06", "10:20"), refund_no="TFR-SEED-1009")
    op_rfd9 = T.create_op(conn, op_type="refund", ticket_id=t9["id"], refund_id=rfd9["id"],
                          request={"seed": True}, amount_cents=90000, fee_cents=10000,
                          script="fail", receipt_ref="TFR-SEED-1009",
                          at=at("2026-12-06", "10:20"), op_no="TKO-SEED-RFD-1009")
    ch9 = change_row(code="CHG-20261206-DUAL9", old_ticket=t9["id"], quote_id=q9, bundle=bnd9,
                     status="dual_tickets", protocol="buy_refund", stage="",
                     reason="先买后退：促销新票已出，原票退票被票务端拒绝；保留两张票与责任待办，待重新确认。",
                     created=at("2026-12-06", "09:00"), updated=at("2026-12-06", "10:20"),
                     original=b9, new_ticket=t9n["id"], issue_op=op_iss9["id"],
                     refund_id=rfd9["id"], expected_refund=90000, advance=110000,
                     finance_check={"seed": "refund_failed_dual"})
    conn.execute("UPDATE ticket_refunds SET change_id=?, op_id=? WHERE id=?",
                 (ch9, op_rfd9["id"], rfd9["id"]))
    conn.execute("UPDATE ticket_ops SET change_id=? WHERE id=?", (ch9, op_iss9["id"]))
    conn.execute("UPDATE ticket_ops SET change_id=? WHERE id=?", (ch9, op_rfd9["id"]))
    conn.execute("UPDATE ticket_changes SET change_trip_id=?, change_report_id=? WHERE id=?",
                 (trip9c, rep9c, ch9))
    todo(ch9, "dual_decision", "旧票退不成：新旧两张票均有效，须重新确认是否保留",
         "退款 TFR-SEED-1009 失败；旧票 HC-TKT-20261208-CD-1009 与新票 HC-TKT-20261210-CD-1009N "
         "均为有效。请财务决定保留双票（后续改用/再退）或重试退票；处置前不得关账。",
         "finance", chen, "TFR-SEED-1009", at("2026-12-06", "10:22"))
    todo(ch9, "old_ticket_followup", "责任待办：旧票后续去向追踪",
         "跟踪旧票 1009 的后续使用或再次退票，责任人为财务陈静与员工林晓。",
         "finance", chen, "HC-TKT-20261208-CD-1009", at("2026-12-06", "10:22"))
    _audit(conn, chen, "陈静", "seed.ticket.dual_stuck", "ticket_change", ch9,
           {"refund_no": "TFR-SEED-1009", "dual_tickets": True}, at("2026-12-06", "10:22"))

    _audit(conn, admin, "秦观澜", "seed.ticket.provider_init", "system", "HJ-TICKET",
           {"provider": PROVIDER, "tickets": 9,
            "case": "旧1000/标准1200/促销1100/变更费100/净退900/上限400"},
           at("2026-12-06", "08:00"))
    conn.commit()
