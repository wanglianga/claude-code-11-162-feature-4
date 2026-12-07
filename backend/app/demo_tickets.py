"""退改签七大一键剧本：每个动作都在种子基线上真实调用领域服务与虚构票务端，
被规则拒绝/未知/失败的分支也原样演示，不返回伪造结果。"""
from __future__ import annotations

import sqlite3
import threading
from typing import Any

from . import services as svc
from . import ticket_services as ts
from .db import connect as db_connect
from .errors import ApiError
from .ticket_serializers import change_dict
from .timeutil import iso


def _u(conn: sqlite3.Connection, username: str) -> sqlite3.Row:
    return conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()


def _step(title: str, detail: str, tone: str = "info") -> dict[str, str]:
    return {"title": title, "detail": detail, "tone": tone}


def _ticket_by_no(conn: sqlite3.Connection, no: str) -> sqlite3.Row:
    return conn.execute("SELECT * FROM ticket_tickets WHERE ticket_no=?", (no,)).fetchone()


def _latest_change_for_ticket(conn: sqlite3.Connection, ticket_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM ticket_changes WHERE old_ticket_id=? ORDER BY id DESC LIMIT 1",
        (ticket_id,)).fetchone()


def _canon_quote_payload(ticket: sqlite3.Row, seg_id: int, *, new_date="2026-12-10",
                         private=None) -> dict[str, Any]:
    target = [{"service_date": new_date, "from_station": "西安北", "to_station": "成都东",
               "carrier_no": "G2883", "scope": "business"}]
    if private:
        target.append(private)
    return {"ticket_id": ticket["id"], "operated_segment_ids": [seg_id], "target_segments": target}


# ---------------------------------------------------------------- 1. 原子换票全链

def act_ticket_atomic(conn, actor) -> dict[str, Any]:
    lin, zhou, chen, wang = _u(conn, "lin"), _u(conn, "zhou"), _u(conn, "chen"), _u(conn, "wang")
    t = _ticket_by_no(conn, "HC-TKT-20261208-CD-1001")
    existing = _latest_change_for_ticket(conn, t["id"])
    if existing and existing["status"] == "completed":
        return _already_done("ticket-atomic", "原子换票：1000 旧票 → 标准 1200 + 变更费 100，补 300 一笔，最终成本 1300",
                             existing["code"], "重置演示数据后可重放完整链路。")
    seg = conn.execute("SELECT * FROM ticket_segments WHERE ticket_id=? AND status='available' ORDER BY seq LIMIT 1",
                       (t["id"],)).fetchone()
    steps = [
        _step("样例事实（题目数字）",
              "旧票 HC-TKT-20261208-CD-1001 实际付款 1000.00 元且已在 RB-2026-1205-TK1 报销（只作基础）；"
              "票务端报价：同一行程新标准价 1200.00、新购促销 1100.00；原子换票变更费 100.00 且不收退票费；"
              "经理批准最高追加 400.00。"),
    ]
    q = ts.create_quote(conn, lin, _canon_quote_payload(t, seg["id"]))
    ch = ts.create_change(conn, lin, {"quote_no": q["quote_no"],
                                      "reason": "成都项目验收改期 12/08→12/10，同一旅客同一公务路线"})
    steps.append(_step("员工提交改程", f"改程单 {ch['code']} 已提交，报价 {q['quote_no']} 演算："
                                      f"原子补差额+变更费 {q['atomic_topup_yuan']} 元；先买后退净追加 {q['buy_net_add_yuan']} 元（对比展示）。",
                       "info"))
    ch = ts.manager_approve_change(conn, zhou, ch["id"],
                                   {"max_additional_cents": 40000,
                                    "note": "批准林晓本人、西安北→成都东 12/10 公务目标，净追加上限 400 元"})
    steps.append(_step("经理追加批准", f"周建国确认公务范围与上限 400.00 元；批准对象写明旅客林晓与明确行程区段，"
                                      "不是任意便宜票。", "success"))
    ch = ts.finance_verify_change(conn, chen, ch["id"],
                                  {"protocol": "atomic_swap", "note": "原票实付1000/已报销1000/可退口径已核；选原子换票"})
    res = ts.execute_atomic(conn, chen, ch["id"], "normal")
    ch = change_dict(conn, res["change"])
    pay = conn.execute("SELECT * FROM payment_orders WHERE id=?", (ch["topup_payment_id"],)).fetchone()
    steps.append(_step("票务端原子换票真实成功",
                       f"操作 {res['op']['op_no']} 一次失效旧票被换区段（旧票状态 {ch['old_ticket']['status']}）"
                       f"并出新票 {ch['new_ticket']['ticket_no']}（标准价 1200.00）；"
                       f"只扣净差额 200 + 变更费 100 = 300.00，生成出纳差额付款 {pay['code']}。", "success"))
    pay = svc.execute_payment(conn, wang, pay["id"], "normal")
    ch = ts._get_change(conn, ch["id"])
    steps.append(_step("出纳差额处理", f"王秀兰执行 {pay['code']} 300.00 元 → {pay['status']}；"
                                      "台账借应付员工/贷公司资金，改程单转为 funds_settled；"
                                      "旧票已报销 1000 未再报一次。", "success"))
    cert = ts.close_change(conn, chen, ch["id"])
    steps.append(_step("关单与最终净成本",
                       f"改程单 {ch['code']} 关单 completed；本次出行最终成本 = 旧票基础 1000 + 原子补 300 = 1300.00 元；"
                       f"试算平衡（借/贷各 {cert['trial_balance']['debit_total_cents']//100}.00 分口径见台账）。", "success"))
    conn.commit()
    return {"key": "ticket-atomic", "title": "原子换票：补 300 一笔，最终成本 1300", "ok": True,
            "steps": steps, "summary": "原子协议无两张有效票、无退票费；净追加 300 在经理 400 上限内，一笔出纳差额结清。"}


# ---------------------------------------------------------------- 2. 先买后退全链（正常退款）

def act_ticket_buy_refund(conn, actor) -> dict[str, Any]:
    lin, zhou, chen, wang = _u(conn, "lin"), _u(conn, "zhou"), _u(conn, "chen"), _u(conn, "wang")
    t = _ticket_by_no(conn, "HC-TKT-20261208-CD-1002")
    existing = _latest_change_for_ticket(conn, t["id"])
    if existing and existing["status"] == "completed":
        return _already_done("ticket-buy-refund", "先买后退：垫 1100 出新促销票、原票净退 900，净追加 200，最终成本 1200",
                             existing["code"], "重置演示数据后可重放。")
    seg = conn.execute("SELECT * FROM ticket_segments WHERE ticket_id=? AND status='available' ORDER BY seq LIMIT 1",
                       (t["id"],)).fetchone()
    steps = [_step("样例事实", "旧票 1000；退票手续费 100、原路净退 900 至林晓招商银行 ****1006；"
                              "新票新购促销 1100；经理上限 400；员工可临时垫 1100。")]
    q = ts.create_quote(conn, lin, _canon_quote_payload(t, seg["id"]))
    ch = ts.create_change(conn, lin, {"quote_no": q["quote_no"],
                                     "reason": "成都验收改期，选择新购促销先买后退（财务在审批链内选定协议）"})
    ts.manager_approve_change(conn, zhou, ch["id"], {"max_additional_cents": 40000})
    ts.finance_verify_change(conn, chen, ch["id"], {"protocol": "buy_refund"})
    res = ts.execute_buy_refund(conn, chen, ch["id"], "normal", "normal")
    ch = change_dict(conn, res["change"])
    rfd = res["refund"]
    pay = conn.execute("SELECT * FROM payment_orders WHERE id=?", (ch["topup_payment_id"],)).fetchone()
    steps.append(_step("先买：促销新票真实出票",
                       f"出票操作 {res['op']['op_no']} 成功，新票 {ch['new_ticket']['ticket_no']} 按促销 1100.00 生效；"
                       "员工临时垫资 1100.00，系统登记为对员工应付。", "success"))
    steps.append(_step("后退：原票原路退回",
                       f"退款单 {rfd['refund_no']} 成功：票面 1000 − 手续费 100 = 净退 900.00，"
                       f"原路退回原刷卡卡「{rfd['target_account']}」；旧票状态 {ch['old_ticket']['status']}，区段置 refunded。",
                       "success"))
    steps.append(_step("轧差与出纳差额",
                       f"退款应收 900 与新票应付 1100 轧差后，只生成一笔净追加付款 {pay['code']} = 200.00；"
                       "台账：借 TICKET_REFUND_RECV 900/贷费用 900，再借应付 900/贷退款应收 900。", "info"))
    pay = svc.execute_payment(conn, wang, pay["id"], "normal")
    cert = ts.close_change(conn, chen, ch["id"])
    steps.append(_step("关单：两笔资金动作后的真实净成本",
                       f"出纳支付 200.00 到账后关单 {ch['code']} completed；员工资金动作 = 垫 1100 − 收退 900 + 公司补 200 = 0 净占用；"
                       "本次出行最终成本 = 旧基础 1000 + 净追加 200 = 1200.00（比原子方案省 100，但经历双票期与 1100 临时占用）。",
                       "success"))
    conn.commit()
    return {"key": "ticket-buy-refund", "title": "先买后退：净追加 200，最终成本 1200", "ok": True,
            "steps": steps, "summary": "促销更省 100 元，但有 1100 垫资、双票窗口与退款追踪；退款到账才轧差，出纳只付净额 200。"}


# ---------------------------------------------------------------- 3. 种子未知退款 → 查询到账

def act_ticket_refund_chase(conn, actor) -> dict[str, Any]:
    wang, chen = _u(conn, "wang"), _u(conn, "chen")
    ch = conn.execute("SELECT * FROM ticket_changes WHERE code='CHG-20261206-RFD3'").fetchone()
    rfd = conn.execute("SELECT * FROM ticket_refunds WHERE refund_no='TFR-SEED-1003'").fetchone()
    steps = [_step("基线状态：退款回复未知",
                   f"改程 {ch['code']} 已先出促销新票 HC-TKT-20261210-CD-1003N（1100）；"
                   f"退款 {rfd['refund_no']} 应退净 900（手续费 100），渠道状态 unknown（已查 {rfd['query_count']} 次），"
                   "系统只登记 expected_refund=900，confirmed=0，未认回款；员工与财务各有追号待办。", "warn")]
    if ch["status"] == "completed":
        return _already_done("ticket-refund-chase", "退款未知→原号查询到账 900，轧差补 200 并关单", ch["code"],
                             "重置后可重放。")
    res = ts.query_refund_and_reconcile(conn, wang, rfd["id"])
    rfd2 = res["refund"]; ch2 = res["change"]
    steps.append(_step("按原退款号查询（不换号、不重退）",
                       f"出纳王秀兰对原退款单 {rfd2['refund_no']} 发起查询，模拟渠道补录流水 {rfd2['gateway_ref']}，"
                       f"状态 → {rfd2['status']}，确认回款 {rfd2['confirmed_cents']//100}.00；"
                       "对账状态机自动完成退款冲减与轧差。", "success"))
    pay = conn.execute("SELECT * FROM payment_orders WHERE id=?", (ch2["topup_payment_id"],)).fetchone()
    if pay and pay["status"] != "succeeded":
        pay = svc.execute_payment(conn, wang, pay["id"], "normal")
    ch2 = ts._get_change(conn, ch2["id"])
    steps.append(_step("净差额处理与关单",
                       f"轧差后出纳差额付款 {pay['code']} {pay['amount_cents']//100}.00 元 → {pay['status']}；"
                       "追款待办自动关闭；财务关单成功，改程单 completed。", "success"))
    conn.commit()
    return {"key": "ticket-refund-chase", "title": "退款未知：追原退款号，到账才认回款", "ok": True,
            "steps": steps, "summary": "未知只查原操作；应退 900 在确认前不冲账；到账后与 1100 新票应付轧差，只补 200。"}


# ---------------------------------------------------------------- 4. 报价过期 → 重报价 → 区段限定 + 私人分解

def act_ticket_quote_expired(conn, actor) -> dict[str, Any]:
    zhou, chen = _u(conn, "zhou"), _u(conn, "chen")
    ch = conn.execute("SELECT * FROM ticket_changes WHERE code='CHG-20261206-EXP6'").fetchone()
    t = _ticket_by_no(conn, "HC-TKT-20261208-RT-1006")
    out_seg = conn.execute("SELECT * FROM ticket_segments WHERE ticket_id=? AND seq=1", (t["id"],)).fetchone()
    ret_seg = conn.execute("SELECT * FROM ticket_segments WHERE ticket_id=? AND seq=2", (t["id"],)).fetchone()
    steps = [_step("基线：往返票去程已用、回程待改 + 过期报价",
                   f"票 {t['ticket_no']}：去程 {out_seg['service_date']} {out_seg['from_station']}→{out_seg['to_station']} "
                   f"状态 {out_seg['status']}（使用事实保留）；回程 {ret_seg['service_date']} 价格 500 可用；"
                   "报价 QT-SEED-EXPIRED-6 已于 2026-12-05 过期；另含 12/11 成都东→重庆北私人延行 200。", "warn")]
    if ch["status"] in ("completed", "funds_settled"):
        return _already_done("ticket-quote-expired", "报价过期被拦→重报价→限回程区段原子换票（补150，私人200自担）",
                             ch["code"], "重置后可重放。")
    if ch["status"] == "submitted":
        ch = ts.manager_approve_change(conn, zhou, ch["id"], {"max_additional_cents": 40000,
                                                                "note": "批准改回程 12/12；私人重庆段不报销"})
    if ch["status"] == "manager_approved":
        ch = ts.finance_verify_change(conn, chen, ch["id"], {"protocol": "atomic_swap"})
    blocked = None
    try:
        ts.execute_atomic(conn, chen, ch["id"], "normal")
    except ApiError as e:
        blocked = e
        steps.append(_step("过期报价执行被拒", f"执行原子换票 → {e.status_code}/{e.code}：{e.message}", "blocked"))
    if blocked is None:
        steps.append(_step("报价仍有效（可能已重放）", "本次执行直接通过。", "info"))
    # 重新报价（沿用同一目标，按区段规则重算）
    ch = ts.requote_change(conn, chen, ch["id"])
    from .ticket_serializers import change_dict
    q = change_dict(conn, ch)["quote"]
    steps.append(_step("重新报价并限定回程基础",
                       f"新报价 {q['quote_no']}：被操作基础仅限回程区段 500.00（去程 500 使用事实不删除）；"
                       f"回程新标准 600.00/促销 550.00；变更费 50；原子净追加 = 600+50−500 = {q['atomic_topup_yuan']}；"
                       f"私人延行 {q['private_yuan']} 单列个人承担。", "success"))
    res = ts.execute_atomic(conn, chen, ch["id"], "normal")
    ch = change_dict(conn, res["change"])
    pay = conn.execute("SELECT * FROM payment_orders WHERE id=?", (ch["topup_payment_id"],)).fetchone()
    svc.execute_payment(conn, _u(conn, "wang"), pay["id"], "normal")
    ts.close_change(conn, chen, ch["id"])
    out_after = conn.execute("SELECT status FROM ticket_segments WHERE id=?", (out_seg["id"],)).fetchone()["status"]
    ret_after = conn.execute("SELECT status FROM ticket_segments WHERE id=?", (ret_seg["id"],)).fetchone()["status"]
    steps.append(_step("落地核对与可读分解",
                       f"去程区段状态仍为 {out_after}（未删除）；回程区段 → {ret_after}（被原子换票替换）；"
                       f"新票含公务回程 600 与私人段 200；公司只补公务净追加 150.00，"
                       f"私人 200.00 由林晓个人承担（change.private_bear_cents 可查）；关单 completed。", "success"))
    conn.commit()
    return {"key": "ticket-quote-expired", "title": "报价过期 + 已用去程只改回程 + 私人延行分解", "ok": True,
            "steps": steps, "summary": "过期报价必须重报；可退/可换基础限未用回程区段；公务追加 150 可报，私人 200 自担。"}


# ---------------------------------------------------------------- 5. 两人同时改同票（并发）

def act_ticket_concurrent(conn, actor) -> dict[str, Any]:
    lin = _u(conn, "lin")
    t = _ticket_by_no(conn, "HC-TKT-20261208-RACE-1007")
    existing = _latest_change_for_ticket(conn, t["id"])
    if existing and existing["status"] not in ("completed", "cancelled", "manager_rejected"):
        return {"key": "ticket-concurrent", "title": "两人同时改同票：唯一活动改程，败方 409", "ok": True,
                "steps": [_step("并发竞争已在本基线执行",
                               f"TK7 上已有活动改程 {existing['code']}（状态 {existing['status']}），"
                               "部分唯一索引保证不会出现第二个并行改程；重置演示数据可重放双线程竞争。", "info")],
                "summary": "服务层预查 + 部分唯一索引双保险；并发下恰好一个改程成功，另一个被拒绝。"}
    seg = conn.execute("SELECT * FROM ticket_segments WHERE ticket_id=? ORDER BY seq LIMIT 1", (t["id"],)).fetchone()
    q = ts.create_quote(conn, lin, _canon_quote_payload(t, seg["id"], new_date="2026-12-09"))
    conn.commit()
    db_file = conn.execute("PRAGMA database_list").fetchall()[0][2]

    outcomes: list[dict[str, str]] = []
    barrier = threading.Barrier(2)

    def worker(tag: str) -> None:
        c = db_connect(db_file)
        try:
            u = c.execute("SELECT * FROM users WHERE username='lin'").fetchone()
            barrier.wait(timeout=10)
            try:
                ch = ts.create_change(c, u, {"quote_no": q["quote_no"],
                                              "reason": f"并发改同票尝试 {tag}"})
                c.commit()
                outcomes.append({"tag": tag, "result": "won", "code": ch["code"]})
            except ApiError as e:
                c.rollback()
                outcomes.append({"tag": tag, "result": f"blocked:{e.code}", "code": ""})
            except sqlite3.IntegrityError as e:
                c.rollback()
                outcomes.append({"tag": tag, "result": "blocked:integrity", "code": str(e)[:80]})
        finally:
            c.close()

    th1 = threading.Thread(target=worker, args=("A",))
    th2 = threading.Thread(target=worker, args=("B",))
    th1.start(); th2.start(); th1.join(); th2.join()
    won = [o for o in outcomes if o["result"] == "won"]
    blocked = [o for o in outcomes if o["result"].startswith("blocked")]
    steps = [
        _step("并发设定", f"票 {t['ticket_no']}（林晓，郑州方向 900 元）同一报价 {q['quote_no']}；"
                          "两个独立数据库连接/两个办理线程在屏障后同时提交改程。"),
        _step("数据库级串行化结果",
              "；".join(f"线程 {o['tag']} → {o['result']}" + (f"（{o['code']}）" if o["code"] else "")
                        for o in outcomes),
              "success" if len(won) == 1 and len(blocked) == 1 else "error"),
        _step("唯一活动改程约束",
              "ticket_changes 上对同一 old_ticket_id 的未终结单有部分唯一索引，加上服务层预查，"
              "保证同一张票不可能出现两个并行有效改程；落败方收到 ticket_change_in_progress/约束冲突并指向胜单。",
              "info"),
    ]
    conn.commit()
    ok = len(won) == 1 and len(blocked) == 1
    return {"key": "ticket-concurrent", "title": "两人同时改同票：唯一活动改程，败方 409", "ok": ok,
            "steps": steps, "summary": "服务层预查 + 部分唯一索引双保险；并发下恰好一个改程成功，另一个被拒绝。"}


# ---------------------------------------------------------------- 6. 退票失败双票处置（保留分支）

def act_ticket_dual_stuck(conn, actor) -> dict[str, Any]:
    chen = _u(conn, "chen")
    ch = conn.execute("SELECT * FROM ticket_changes WHERE code='CHG-20261206-DUAL9'").fetchone()
    old_t = conn.execute("SELECT * FROM ticket_tickets WHERE id=?", (ch["old_ticket_id"],)).fetchone()
    new_t = conn.execute("SELECT * FROM ticket_tickets WHERE id=?", (ch["new_ticket_id"],)).fetchone()
    rfd = conn.execute("SELECT * FROM ticket_refunds WHERE id=?", (ch["refund_id"],)).fetchone()
    steps = [_step("基线：分买后旧票退不成",
                   f"先买后退链路中新票 {new_t['ticket_no']}（促销 1100）已出票有效；旧票 {old_t['ticket_no']} "
                   f"退款 {rfd['refund_no']} 返回 {rfd['status']}（{rfd['fail_reason']}）；"
                   f"旧票当前状态仍为 {old_t['status']}、区段仍 available——系统没有伪作失效。", "warn"),
             _step("两张票现状与责任待办",
                   "改程单状态 dual_tickets；待办「dual_decision」要求财务重新确认保留或重试，"
                   "另有 old_ticket_followup 跟踪旧票去向；关单闸门包含未决待办与失败退款。", "warn")]
    if ch["status"] == "dual_kept" or ch["status"] == "completed":
        steps.append(_step("已作出保留决定", f"改程单当前状态 {ch['status']}；可在页面查看待办与关单拦截。", "info"))
        return {"key": "ticket-dual-stuck", "title": "旧票退不成：保双票 + 责任待办 + 禁止关账", "ok": True,
                "steps": steps, "summary": "失败不自动失效、不自动关账；保留决定留痕，后续待办仍拦截关单。"}
    ch = ts.dual_decision(conn, chen, ch["id"], "keep_both",
                          "演示：经与林晓确认，旧票保留用于 12 月下旬另一成都行程，后续再办理退票/使用")
    steps.append(_step("财务重新确认：保留两张票",
                       f"dual-decision=keep_both 后改程单 → {ch['status']}；dual_decision 待办关闭，"
                       "新增 old_ticket_followup 开放待办（旧票后续改用/再退）。", "success"))
    blocked = None
    try:
        ts.close_change(conn, chen, ch["id"])
    except ApiError as e:
        blocked = e
        steps.append(_step("关单闸门继续拦截",
                           f"尝试关单 → {e.status_code}/{e.code}：{e.message}", "blocked"))
    conn.commit()
    return {"key": "ticket-dual-stuck", "title": "旧票退不成：保两张现状、重新确认、不自动关账",
            "ok": blocked is not None, "steps": steps,
            "summary": "退票失败保双票与全部待办；确认保留后仍有后续责任待办，关单被闸门拒绝。"}


# ---------------------------------------------------------------- 7. 原子未知 + 出票回执丢失 → 查同操作恢复

def act_ticket_receipt_lost(conn, actor) -> dict[str, Any]:
    lin, zhou, chen, wang = _u(conn, "lin"), _u(conn, "zhou"), _u(conn, "chen"), _u(conn, "wang")
    t = _ticket_by_no(conn, "HC-TKT-20261208-CD-1004")
    existing = _latest_change_for_ticket(conn, t["id"])
    if existing and existing["status"] == "completed":
        return _already_done("ticket-receipt-lost", "原子换票未知：查同一操作号恢复票号状态，补 300 关单",
                             existing["code"], "重置后可重放。")
    seg = conn.execute("SELECT * FROM ticket_segments WHERE ticket_id=? AND status='available' ORDER BY seq LIMIT 1",
                       (t["id"],)).fetchone()
    steps = [_step("场景：补款/出票环节回执丢失、操作结果未知",
                   "对 TK4 旧票（1000 已报销基础）发起原子换票，票务端模拟 unknown_then_ok："
                   "首次执行只得到未知，出票回执号在渠道侧暂不可查；规则要求只查同一操作，不能重新发起或先退旧。", "warn")]
    q = ts.create_quote(conn, lin, _canon_quote_payload(t, seg["id"]))
    ch = ts.create_change(conn, lin, {"quote_no": q["quote_no"],
                                      "reason": "原子换票未知与回执丢失演练（TK4）"})
    ts.manager_approve_change(conn, zhou, ch["id"], {"max_additional_cents": 40000})
    ts.finance_verify_change(conn, chen, ch["id"], {"protocol": "atomic_swap"})
    res = ts.execute_atomic(conn, chen, ch["id"], "unknown_then_ok")
    op_no = res["op"]["op_no"]
    steps.append(_step("执行后状态未知", f"原子操作 {op_no} 状态 unknown；改程单 executing，"
                                        "生成 op_reconcile 待办；旧票未被假定失效。", "warn"))
    r1 = ts.query_op_and_reconcile(conn, chen, ch["id"])
    steps.append(_step("第 1 次查原操作", f"操作 {op_no} 仍为 {r1['op']['status']}（sim_step={r1['op']['sim_step']}），继续保留原单。",
                       "warn"))
    r2 = ts.query_op_and_reconcile(conn, chen, ch["id"])
    ch2 = change_dict(conn, r2["change"])
    steps.append(_step("第 2 次查同操作：最终票号与状态恢复",
                      f"操作 {op_no} → succeeded，网关流水 {r2['op']['gateway_ref']}；对账落地：旧票 "
                      f"{ch2['old_ticket']['ticket_no']} → {ch2['old_ticket']['status']}，"
                      f"新票 {ch2['new_ticket']['ticket_no']} 生效（回执/票号从同一操作结果恢复，无需重开）。", "success"))
    pay = conn.execute("SELECT * FROM payment_orders WHERE id=?", (ch2["topup_payment_id"],)).fetchone()
    svc.execute_payment(conn, wang, pay["id"], "normal")
    ts.close_change(conn, chen, ch2["id"])
    steps.append(_step("补款差额与关单", f"出纳执行差额 {pay['amount_cents']//100}.00 元到账；改程单 completed；"
                                       "全程同一操作号追踪，未重复出票/重复付款。", "success"))
    conn.commit()
    return {"key": "ticket-receipt-lost", "title": "出票回执丢失：未知只查同操作，恢复票号", "ok": True,
            "steps": steps, "summary": "未知保原操作；两次查询确认后才落地换票；新票号/状态可从操作结果复得。"}


def _already_done(key: str, title: str, code: str, hint: str) -> dict[str, Any]:
    return {"key": key, "title": title, "ok": True,
            "steps": [_step("该剧本已在当前数据上执行过", f"关联改程单 {code} 已处于终态。{hint}", "info")],
            "summary": f"{title}（如需完整重放，请用 admin 重置演示数据）"}


TICKET_ACTIONS = {
    "ticket-atomic": act_ticket_atomic,
    "ticket-buy-refund": act_ticket_buy_refund,
    "ticket-refund-chase": act_ticket_refund_chase,
    "ticket-quote-expired": act_ticket_quote_expired,
    "ticket-concurrent": act_ticket_concurrent,
    "ticket-dual-stuck": act_ticket_dual_stuck,
    "ticket-receipt-lost": act_ticket_receipt_lost,
}

TICKET_SCENARIOS = [
    {"key": "ticket-atomic", "title": "原子换票（补300/成本1300）",
     "desc": "林晓旧票1000已报销；标准新价1200+变更费100，原子接口一次失效旧票出新票，只补净差额300一笔，最终成本1300，无两张有效票。",
     "icon": "🔄"},
    {"key": "ticket-buy-refund", "title": "先买后退（净追加200/成本1200）",
     "desc": "促销新票1100先出并垫全额，旧票原路净退900（费100）；轧差后出纳只补200，最终成本1200；含两笔资金动作与1100临时占用。",
     "icon": "🛒"},
    {"key": "ticket-refund-chase", "title": "退款未知追原退款号",
     "desc": "种子退款 TFR-SEED-1003 回复未知：应退900不认回款，员工与财务继续追号；原单查询到账后冲减轧差、补200关单。",
     "icon": "🔎"},
    {"key": "ticket-quote-expired", "title": "报价过期·已用去程改回程·私人延行",
     "desc": "过期报价被拦后重报；往返票去程已用不删除，报价与可退基础限回程500；原子补150，私人重庆段200个人承担并可读分解。",
     "icon": "⏳"},
    {"key": "ticket-concurrent", "title": "两人同时改同票",
     "desc": "两个连接/线程屏障后同时对 TK7 同票提交改程：服务层预查+部分唯一索引保证恰好一个成功，另一个 409 并指向胜单。",
     "icon": "⚔️"},
    {"key": "ticket-dual-stuck", "title": "旧票退不成·双票责任待办",
     "desc": "种子 CHG-DUAL9 退票失败：新旧两票均有效，不伪作失效；财务确认保留双票并留痕，开放后续待办，关单闸门继续拦截。",
     "icon": "🚧"},
    {"key": "ticket-receipt-lost", "title": "出票回执丢失·查同操作恢复",
     "desc": "原子换票结果未知且回执暂不可查：只按同一操作号查询，第二次确认成功后恢复新票号与旧票状态，再补差额关单。",
     "icon": "🧾"},
]
