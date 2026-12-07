#!/usr/bin/env python3
"""端到端验证：对全新临时 SQLite 库启动 FastAPI（TestClient + 真实种子），
按题目约束逐条断言业务不变量与六大场景。运行：
    cd backend && .venv/bin/python scripts/verify_e2e.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

DB_FILE = Path(tempfile.gettempdir()) / "hj_travel_verify.db"
for suffix in ("", "-wal", "-shm"):
    p = Path(str(DB_FILE) + suffix)
    if p.exists():
        p.unlink()
os.environ["APP_DB_PATH"] = str(DB_FILE)

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

PASS, FAIL = 0, 0
FAILURES: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✅ {name}")
    else:
        FAIL += 1
        FAILURES.append(f"{name} :: {detail}")
        print(f"  ❌ {name} —— {detail}")


def section(title: str) -> None:
    print(f"\n==== {title} ====")


client = TestClient(app, raise_server_exceptions=False)

with client:
    # ---------------------------------------------------------------- 0. 基础
    section("0. 健康检查与登录")
    r = client.get("/api/health")
    check("健康检查 200", r.status_code == 200 and r.json()["ok"] is True, r.text)

    accounts = {
        "admin": ("admin", "秦观澜"), "zhou": ("manager", "周建国"), "li": ("manager", "李海涛"),
        "chen": ("finance", "陈静"), "wang": ("cashier", "王秀兰"), "lin": ("employee", "林晓"),
        "sun": ("employee", "孙鹏"), "he": ("employee", "何静"), "zheng": ("employee", "郑凯"),
        "wu": ("employee", "吴迪"),
    }
    token: dict[str, str] = {}
    for username, (role, name) in accounts.items():
        r = client.post("/api/auth/login", json={"username": username, "password": "demo1234"})
        ok = r.status_code == 200 and r.json()["user"]["role"] == role and r.json()["user"]["name"] == name
        check(f"登录 {username}（{name}/{role}）", ok, r.text[:200])
        if r.status_code == 200:
            token[username] = r.json()["token"]
    r = client.post("/api/auth/login", json={"username": "lin", "password": "wrong"})
    check("错误密码被拒 401", r.status_code == 401, str(r.status_code))

    def H(u: str) -> dict:
        return {"Authorization": f"Bearer {token[u]}"}

    def _id(username: str) -> int:
        r = client.get("/api/users", headers=H("admin"))
        return next(u["id"] for u in r.json()["users"] if u["username"] == username)

    def api(method: str, path: str, user: str = "lin", **kw):
        return client.request(method, path, headers=H(user), **kw)

    r = client.get("/api/meta/accounts")
    check("账号指南含 10 个虚构人员", len(r.json()["accounts"]) == 10, r.text[:200])
    r = client.get("/api/meta/policy")
    check("政策文档声明净额协议", r.json()["company"]["settlement_protocol"] == "net_offset"
          and len(r.json()["articles"]) >= 10)

    # ---------------------------------------------------------------- 1. 主案例 canonical
    section("1. 主案例 C1：500 借款 + A600(酒店800/私200) 第0日 + B200 第3日 → 净额 300")
    r = api("GET", "/api/reports", "lin")
    rb1 = next(x for x in r.json()["reports"] if x["code"] == "RB-2026-1101-XA")
    r = api("GET", f"/api/reports/{rb1['id']}", "lin")
    rep1 = r.json()["report"]
    check("C1 报销单状态 settled（净额已付待关单）", rep1["status"] == "settled", rep1["status"])
    t = rep1["totals"]
    check("核定合计 E=80000 分（600+200，不是上传总额1000）", t["recognized_total"] == 80000, str(t))
    check("票据实付合计保留 100000（800+200）", t["paid_total"] == 100000, str(t))
    check("私人负担合计 20000 保留", t["private_total"] == 20000, str(t))
    hotel = next(l for l in rep1["lines"] if l["category"] == "住宿费")
    taxi = next(l for l in rep1["lines"] if l["category"] == "市内交通")
    check("酒店原票 80000 保留", hotel["paid_cents"] == 80000 and hotel["receipt"]["total_cents"] == 80000)
    check("酒店公务申报 60000 / 私人 20000", hotel["business_cents"] == 60000 and hotel["private_cents"] == 20000)
    check("财务认定酒店可报仅 60000（非80000）", hotel["recognized_cents"] == 60000 and hotel["status"] == "approved",
          str(hotel.get("recognized_cents")))
    check("A 行核准时间为第0日 2026-11-16", hotel["verified_at"].startswith("2026-11-16T09:30"), hotel["verified_at"])
    check("B 行曾因缺期间依据退回（return_count=1）", taxi["return_count"] == 1 and taxi["status"] == "approved",
          str(taxi.get("return_count")))
    check("B 行补证后第3日 2026-11-19 14:00 核准 20000",
          taxi["recognized_cents"] == 20000 and taxi["verified_at"].startswith("2026-11-19T14:00"), taxi["verified_at"])
    stl1 = rep1["settlement"]
    check("结算：借款余额 L=50000", stl1["loan_balance_cents"] == 50000, str(stl1))
    check("结算：轧差 offset=50000", stl1["offset_cents"] == 50000)
    check("结算：净额 net_payable=30000（第3日一笔）", stl1["net_payable_cents"] == 30000
          and stl1["repayment_due_cents"] == 0 and stl1["status"] == "completed", str(stl1))
    r = api("GET", f"/api/loans/{stl1['loan_id']}", "lin")
    loan1 = r.json()["loan"]
    net_pay = next(p for p in rep1["payments"] if p["kind"] == "net_settlement")
    ln_pay = next(p for p in loan1["payments"] if p["kind"] == "loan_disbursement")
    check("净额付款一笔 30000 已成功，时间 2026-11-19 15:10",
          net_pay["amount_cents"] == 30000 and net_pay["status"] == "succeeded"
          and net_pay["settled_at"].startswith("2026-11-19T15:10"), net_pay.get("settled_at"))
    check("借款放款 50000 单独一笔且已到账", ln_pay["amount_cents"] == 50000 and ln_pay["status"] == "succeeded")
    check("借款三态分离：批准500/到账500/未清0（抵后）",
          loan1["approved_cents"] == 50000 and loan1["disbursed_cents"] == 50000
          and loan1["offset_cents"] == 50000 and loan1["outstanding_cents"] == 0
          and loan1["status"] == "settled", str({k: loan1[k] for k in ('approved_cents','disbursed_cents','offset_cents','outstanding_cents','status')}))

    # ---------------------------------------------------------------- 2. 权限隔离
    section("2. 角色与数据隔离")
    lin_id = _id("lin")
    r = api("GET", "/api/trips", "lin")
    check("员工只能看到本人行程", all(t["employee_id"] == lin_id for t in r.json()["trips"]))
    check("员工行程列表含本人主案例行程", any(t["code"] == "TRIP-2026-1101-XA" for t in r.json()["trips"]))
    r = api("GET", "/api/reports", "he")
    he_reports = r.json()["reports"]
    check("何静只能看到本人报销单", all(x["employee_id"] == _id("he") for x in he_reports))
    he_rb = next(x for x in he_reports if x["code"] == "RB-2026-1203-BJ")
    r = api("GET", f"/api/reports/{he_rb['id']}", "lin")
    check("林晓不能查看何静的报销单 → 404", r.status_code == 404, str(r.status_code))
    r = api("GET", "/api/finance/queue", "lin")
    check("员工不能访问财务队列 → 403", r.status_code == 403)
    r = api("GET", "/api/finance/queue", "wang")
    check("出纳不能访问财务核定队列 → 403", r.status_code == 403)
    r = api("POST", f"/api/finance/lines/{hotel['id']}/approve",
            "wang", json={"recognized_cents": 1, "note": "出纳试图改金额"})
    check("出纳不能核定/改可报金额 → 403", r.status_code == 403, str(r.status_code))
    r = api("POST", f"/api/cashier/payments/{net_pay['id']}/execute", "chen")
    check("财务不能执行出纳付款 → 403", r.status_code == 403)
    # 经理自批拦截
    r = api("GET", "/api/trips", "zhou")
    self_trip = next(t for t in r.json()["trips"] if t["code"] == "TRIP-2026-1207-GR")
    r = api("POST", f"/api/trips/{self_trip['id']}/approve", "zhou",
            json={"scope_note": "我自己批自己", "approved_scope": {}})
    check("经理批准本人行程 → 403 self_approval_blocked",
          r.status_code == 403 and r.json()["error"]["code"] == "self_approval_blocked", r.text[:200])
    # 经理只能看直属团队 + 本人
    zhou_trips = {t["code"] for t in api("GET", "/api/trips", "zhou").json()["trips"]}
    check("周建国可见林晓/何静行程与本人行程",
          {"TRIP-2026-1101-XA", "TRIP-2026-1203-BJ", "TRIP-2026-1206-XY", "TRIP-2026-1207-GR"} <= zhou_trips,
          str(zhou_trips))
    check("周建国看不到二部孙鹏/郑凯行程", "TRIP-2026-1202-WN" not in zhou_trips)

    # ---------------------------------------------------------------- 3. 台账事实
    section("3. 事实台账与试算平衡")
    r = api("GET", "/api/ledger/balances", "admin")
    bal = {b["account"]: b["debit_minus_credit_cents"] for b in r.json()["balances"]}
    tb = r.json()["trial_balance"]
    check("台账借贷合计相等", tb["balanced"] and tb["debit_total_cents"] == tb["credit_total_cents"], str(tb))
    check("何静借款账户未清 14000（未知还款未入账）", bal.get(f"LOAN_RECV:{_id('he')}") == 14000, str(bal))
    check("林晓借款账户已轧平 0（含 7 张种子旧票借款全额抵偿）", bal.get(f"LOAN_RECV:{lin_id}") == 0)
    check("孙鹏/何静/郑凯报销应付账户为 0（已结算）",
          all(bal.get(f"PAYABLE_EMP:{uid}", 0) == 0 for uid in [_id("sun"), _id("he"), _id("zheng")]))
    # 种子中 TK3/TK9 两个在途先买后退单各有 1100 新票应付（退款未确认，尚未轧差）；
    # 负债类账户在 account_balances 中按 借-贷 汇总，故应付余额为 -220000
    check("林晓报销应付 = -220000（TK3/TK9 两个在途改程新票，各 1100）",
          bal.get(f"PAYABLE_EMP:{lin_id}") == -220000, str(bal.get(f"PAYABLE_EMP:{lin_id}")))
    check("票务退款应收账户初始为 0（无已确认退款）", bal.get(f"TICKET_REFUND_RECV:{lin_id}", 0) == 0)
    # 基线 6 条核定行 221000 + 7 条种子旧票基础行 700000 + TK3/TK9 新票行 220000
    check("差旅费用累计 1141000（基线 221000 + 退改签种子 920000）",
          bal.get("TRAVEL_EXPENSE") == 1141000, str(bal.get("TRAVEL_EXPENSE")))

    # ---------------------------------------------------------------- 4. C3 回执丢失
    section("4. C3 应还差额 + 还款回执丢失：未知不计清偿，原单查询到账")
    r = api("GET", f"/api/reports/{he_rb['id']}", "he")
    he_rep = r.json()["report"]
    stl3 = he_rep["settlement"]
    check("C3 结算：E=260 < L=400，应还差额 14000",
          stl3["recognized_total_cents"] == 26000 and stl3["loan_balance_cents"] == 40000
          and stl3["offset_cents"] == 26000 and stl3["repayment_due_cents"] == 14000
          and stl3["net_payable_cents"] == 0 and stl3["status"] == "awaiting_repayment", str(stl3))
    rep3 = next(p for p in he_rep["payments"] if p["kind"] == "repayment")
    check("C3 还款单状态 unknown（回执丢失）", rep3["status"] == "unknown" and rep3["receipt_ref"] == "BANK-RCPT-20261205-7781",
          rep3["status"])
    r = api("GET", f"/api/loans/{stl3['loan_id']}", "he")
    check("未知还款下借款未清仍为 14000", r.json()["loan"]["outstanding_cents"] == 14000)
    # 在途时重复发起 → 拒绝
    r = api("POST", "/api/repayments", "he",
            json={"settlement_id": stl3["id"], "amount_cents": 14000, "receipt_ref": "DUP-REF"})
    check("已有在途未知还款时重复发起 → 409 repayment_in_flight（不能换号多付）",
          r.status_code == 409 and r.json()["error"]["code"] == "repayment_in_flight", r.text[:200])
    # 关单闸门拦截
    r = api("POST", f"/api/finance/reports/{he_rb['id']}/close", "chen")
    check("应还未到账时关单 → 409 close_blocked", r.status_code == 409 and r.json()["error"]["code"] == "close_blocked", r.text[:200])
    # 出纳查询原单（种子预置 step=1，本次查询第 2 次确认到账）
    r = api("POST", f"/api/cashier/payments/{rep3['id']}/query", "wang")
    qp = r.json()["payment"]
    check("原单查询后渠道确认到账 succeeded", qp["status"] == "succeeded" and bool(qp["gateway_ref"]), str(qp["status"]))
    r = api("GET", f"/api/loans/{stl3['loan_id']}", "he")
    check("到账后借款未清 = 0", r.json()["loan"]["outstanding_cents"] == 0, str(r.json()["loan"]["outstanding_cents"]))
    r = api("GET", f"/api/reports/{he_rb['id']}", "he")
    check("结算单 completed 且关单条件可满足",
          r.json()["report"]["settlement"]["status"] == "completed"
          and r.json()["report"]["closure"]["can_close"] is True, str(r.json()["report"]["closure"]))
    r = api("POST", f"/api/finance/reports/{he_rb['id']}/close", "chen")
    check("何静 C3 关单成功", r.status_code == 200 and r.json()["report"]["status"] == "closed", r.text[:200])

    # ---------------------------------------------------------------- 5. 争票 + 改名
    section("5. 两单争同票与改名去重")
    r = api("GET", "/api/receipts", "lin")
    hotel_receipt = next(x for x in r.json()["receipts"] if x["receipt_no"] == "HOTEL-XA-FOLIO-088")
    # 林晓新建一张行程并经周建国批准
    r = api("POST", "/api/trips", "lin", json={
        "purpose": "E2E 争票临时行程", "destinations": ["测试市"], "start_date": "2026-12-15",
        "end_date": "2026-12-16", "submit": True})
    t_conf = r.json()["trip"]
    r = api("POST", f"/api/trips/{t_conf['id']}/approve", "zhou",
            json={"scope_note": "E2E 批准", "approved_scope": {"city": "测试市"}})
    check("争票临时行程经理批准", r.status_code == 200, r.text[:200])
    r = api("POST", "/api/reports", "lin", json={"trip_id": t_conf["id"], "title": "E2E 争票另一单"})
    rb_conf = r.json()["report"]
    r = api("POST", f"/api/reports/{rb_conf['id']}/lines", "lin", json={
        "receipt_id": hotel_receipt["id"], "category": "住宿费", "description": "重复认领同票",
        "payer_type": "self", "paid_cents": 80000, "business_cents": 60000, "private_cents": 20000,
        "period_basis": "x"})
    check("另一单认领已占用票据 → 409 receipt_occupied",
          r.status_code == 409 and r.json()["error"]["code"] == "receipt_occupied", r.text[:250])
    check("冲突详情指出原报销单 RB-2026-1101-XA",
          "RB-2026-1101-XA" in r.json()["error"]["message"], r.json()["error"]["message"])
    # 改名不生成新票
    r = api("POST", "/api/receipts", "lin", json={
        "receipt_no": "E2E-RENAME-001", "issuer": "改名测试酒店", "kind": "hotel", "total_cents": 10000,
        "file_name": "原件.jpg", "file_content": "e2e-rename-content-ABC"})
    rc1 = r.json()
    check("首次登记新建票据", r.status_code == 200 and rc1["created"] is True, r.text[:200])
    r = api("POST", "/api/receipts", "lin", json={
        "receipt_no": "E2E-RENAME-001", "issuer": "改名测试酒店", "kind": "hotel", "total_cents": 10000,
        "file_name": "改名后_副本.png", "file_content": "e2e-rename-content-ABC"})
    rc2 = r.json()
    check("同内容改名再登记 → 同一票据且 created=false（内容哈希去重）",
          r.status_code == 200 and rc2["created"] is False and rc2["receipt"]["id"] == rc1["receipt"]["id"]
          and rc2["dedup_reason"] == "content_hash", r.text[:250])
    check("两个文件名别名都保留",
          set(["原件.jpg", "改名后_副本.png"]) <= set(rc2["receipt"]["file_aliases"] + [rc2["receipt"]["file_name"]]),
          str(rc2["receipt"]["file_aliases"]))

    # ---------------------------------------------------------------- 6. 全新 E2E 完整净额流程
    section("6. 全新单据端到端：申请→批准行程→借款批准→放款→逐行→补证→核定→结算→付款→关单")
    r = api("POST", "/api/trips", "lin", json={
        "purpose": "E2E 完整流程：城东项目验收", "destinations": ["城东"], "start_date": "2026-12-20",
        "end_date": "2026-12-22"})
    t_e2e = r.json()["trip"]
    check("员工提交行程（默认 submit）", t_e2e["status"] == "submitted")
    # 行程未批准时申请借款 → 拒绝
    r = api("POST", "/api/loans", "lin", json={"trip_id": t_e2e["id"], "requested_cents": 50000})
    check("行程未经理批准时借款申请被拒 409", r.status_code == 409, r.text[:200])
    r = api("POST", f"/api/trips/{t_e2e['id']}/approve", "zhou",
            json={"scope_note": "批准城东 3 天", "approved_scope": {"city": "城东", "hotel_nights": 2}})
    check("经理批准行程范围", r.status_code == 200 and r.json()["trip"]["status"] == "approved")
    r = api("POST", "/api/loans", "lin", json={"trip_id": t_e2e["id"], "requested_cents": 50000, "reason": "E2E 备用金"})
    ln_e2e = r.json()["loan"]
    check("借款申请提交（submitted）", ln_e2e["status"] == "submitted" and ln_e2e["requested_cents"] == 50000)
    r = api("POST", f"/api/finance/loans/{ln_e2e['id']}/approve", "chen",
            json={"approved_cents": 50000, "note": "同意"})
    ln_e2e = r.json()["loan"]
    disb_order = r.json()["payment"]
    check("财务批准借款但尚未到账（approved；生成待执行放款指令）",
          ln_e2e["status"] == "approved" and ln_e2e["approved_cents"] == 50000
          and disb_order["status"] == "pending" and disb_order["kind"] == "loan_disbursement", r.text[:200])
    r = api("POST", f"/api/cashier/payments/{disb_order['id']}/execute", "wang", json={})
    check("出纳执行放款 → succeeded，借款变为 disbursed",
          r.status_code == 200 and r.json()["payment"]["status"] == "succeeded", r.text[:200])
    r = api("GET", f"/api/loans/{ln_e2e['id']}", "lin")
    check("借款实际到账 50000", r.json()["loan"]["disbursed_cents"] == 50000 and r.json()["loan"]["status"] == "disbursed")
    # 票据与报销单
    r = api("POST", "/api/receipts", "lin", json={
        "receipt_no": "E2E-HOTEL-900", "issuer": "城东宾馆", "kind": "hotel", "title": "城东住宿2晚",
        "total_cents": 60000, "service_start": "2026-12-20", "service_end": "2026-12-22",
        "period_evidence": "账单两晚", "file_name": "e2e_hotel.pdf",
        "sample": {"nights": [{"date": "2026-12-20", "cents": 30000}, {"date": "2026-12-21", "cents": 30000}]}})
    rc_h = r.json()["receipt"]
    r = api("POST", "/api/receipts", "lin", json={
        "receipt_no": "E2E-TAXI-901", "issuer": "城东出租", "kind": "taxi", "title": "缺期间打车票",
        "total_cents": 20000, "file_name": "e2e_taxi.jpg"})
    rc_t = r.json()["receipt"]
    r = api("POST", "/api/reports", "lin", json={"trip_id": t_e2e["id"], "title": "E2E 城东报销"})
    rb_e2e = r.json()["report"]
    r = api("POST", f"/api/reports/{rb_e2e['id']}/lines", "lin", json={
        "receipt_id": rc_h["id"], "category": "住宿费", "description": "城东住宿（全公务）",
        "payer_type": "self", "paid_cents": 60000, "business_cents": 60000, "private_cents": 0,
        "service_start": "2026-12-20", "service_end": "2026-12-22", "period_basis": "两晚明细"})
    line_a = r.json()["line"]
    check("添加费用行 A（600）", r.status_code == 200 and line_a["status"] == "draft")
    r = api("POST", f"/api/reports/{rb_e2e['id']}/lines", "lin", json={
        "receipt_id": rc_t["id"], "category": "市内交通", "description": "打车（无期间依据）",
        "payer_type": "self", "paid_cents": 20000, "business_cents": 20000, "private_cents": 0,
        "period_basis": ""})
    line_b = r.json()["line"]
    # 拆分不平 → 400
    r = api("POST", f"/api/reports/{rb_e2e['id']}/lines", "lin", json={
        "receipt_id": rc_t["id"], "category": "其他", "paid_cents": 10000,
        "business_cents": 9000, "private_cents": 0})
    check("公务+私人≠实付 → 400", r.status_code == 400, r.text[:150])
    r = api("POST", f"/api/reports/{rb_e2e['id']}/submit", "lin")
    check("提交报销单", r.status_code == 200 and r.json()["report"]["status"] == "submitted")
    # 财务：A 核准 600；B 退回补证
    r = api("POST", f"/api/finance/lines/{line_a['id']}/approve", "chen",
            json={"recognized_cents": 60000, "note": "全部公务"})
    check("A 核定 600", r.status_code == 200 and r.json()["line"]["recognized_cents"] == 60000, r.text[:200])
    r = api("POST", f"/api/finance/lines/{line_b['id']}/return", "chen",
            json={"reason": "缺少服务期间依据：请补充行程单/支付时间"})
    check("B 退回补证", r.status_code == 200 and r.json()["line"]["status"] == "returned")
    r = api("GET", f"/api/reports/{rb_e2e['id']}", "lin")
    check("报销单变为 needs_supplement", r.json()["report"]["status"] == "needs_supplement")
    # 补证沿用原行
    r = api("POST", f"/api/lines/{line_b['id']}/supplement", "lin",
            json={"evidence": "网约车行程单 E2E-DIDI-1：2026-12-21 18:40 城东高铁站→项目部", "file_name": "e2e_didi.png"})
    lb2 = r.json()["line"]
    check("补证后原行重新 submitted，return_count=1，票据身份不变",
          lb2["status"] == "submitted" and lb2["return_count"] == 1 and lb2["receipt_id"] == rc_t["id"])
    r = api("POST", f"/api/finance/lines/{line_b['id']}/approve", "chen",
            json={"recognized_cents": 20000, "note": "期间已补齐"})
    check("B 补证后核定 200", r.status_code == 200 and r.json()["line"]["status"] == "approved")
    r = api("GET", f"/api/reports/{rb_e2e['id']}", "chen")
    rep_e2e = r.json()["report"]
    check("全部终态后报销单 verified", rep_e2e["status"] == "verified" and rep_e2e["totals"]["recognized_total"] == 80000)
    # 结算
    r = api("POST", f"/api/finance/reports/{rb_e2e['id']}/settle", "chen")
    stl_e2e = r.json()["settlement"]
    check("E2E 结算：E=800 L=500 → offset500 净额300 一笔",
          stl_e2e["offset_cents"] == 50000 and stl_e2e["net_payable_cents"] == 30000
          and stl_e2e["repayment_due_cents"] == 0 and stl_e2e["status"] == "awaiting_payment", str(stl_e2e))
    net_e2e = next(p for p in r.json()["report"]["payments"] if p["kind"] == "net_settlement")
    check("生成唯一净额付款指令 30000 pending", net_e2e["status"] == "pending" and net_e2e["amount_cents"] == 30000)
    # 付款前关单被拦
    r = api("POST", f"/api/finance/reports/{rb_e2e['id']}/close", "chen")
    check("净额未付时关单 → 409", r.status_code == 409 and r.json()["error"]["code"] == "close_blocked")
    r = api("POST", f"/api/cashier/payments/{net_e2e['id']}/execute", "wang", json={})
    check("出纳执行净额付款 → succeeded", r.status_code == 200 and r.json()["payment"]["status"] == "succeeded", r.text[:200])
    r = api("POST", f"/api/finance/reports/{rb_e2e['id']}/close", "chen")
    check("付款到账后关单成功", r.status_code == 200 and r.json()["report"]["status"] == "closed", r.text[:200])
    r = api("GET", f"/api/loans/{ln_e2e['id']}", "lin")
    check("E2E 借款最终 closed 且未清 0", r.json()["loan"]["status"] == "closed"
          and r.json()["loan"]["outstanding_cents"] == 0)

    # ---------------------------------------------------------------- 7. 未知对外付款协议
    section("7. 对外付款未知：保原操作、查询推进、禁止重复发起")
    r = api("POST", "/api/trips", "lin", json={
        "purpose": "E2E 未知放款测试", "destinations": ["测试"], "start_date": "2026-12-25", "end_date": "2026-12-26"})
    t_unk = r.json()["trip"]
    api("POST", f"/api/trips/{t_unk['id']}/approve", "zhou", json={"scope_note": "ok", "approved_scope": {}})
    r = api("POST", "/api/loans", "lin", json={"trip_id": t_unk["id"], "requested_cents": 10000})
    ln_unk = r.json()["loan"]
    r = api("POST", f"/api/finance/loans/{ln_unk['id']}/approve", "chen", json={"approved_cents": 10000})
    pay_unk = r.json()["payment"]
    r = api("POST", f"/api/cashier/payments/{pay_unk['id']}/execute", "wang", json={"sim_script": "unknown_then_ok"})
    check("执行后渠道超时 → unknown", r.json()["payment"]["status"] == "unknown", r.text[:200])
    r = api("POST", f"/api/cashier/payments/{pay_unk['id']}/execute", "wang", json={})
    check("对 unknown 单再次执行 → 409 payment_unknown（只能查询）",
          r.status_code == 409 and r.json()["error"]["code"] == "payment_unknown", r.text[:200])
    r = api("POST", f"/api/cashier/payments/{pay_unk['id']}/query", "wang")
    check("第 1 次查询仍 unknown", r.json()["payment"]["status"] == "unknown")
    r = api("POST", f"/api/cashier/payments/{pay_unk['id']}/query", "wang")
    check("第 2 次查询确认 succeeded", r.json()["payment"]["status"] == "succeeded" and bool(r.json()["payment"]["gateway_ref"]))
    r = api("GET", f"/api/loans/{ln_unk['id']}", "lin")
    check("未知放款最终到账，借款 disbursed", r.json()["loan"]["disbursed_cents"] == 10000 and r.json()["loan"]["status"] == "disbursed")

    # ---------------------------------------------------------------- 8. 经理更换
    section("8. 经理更换与新经理审批")
    he_id = _id("he")
    li_id = _id("li")
    zhou_id = _id("zhou")
    r = api("POST", "/api/admin/org-change", "admin",
            json={"employee_id": he_id, "new_manager_id": li_id, "reason": "E2E 组织调整"})
    check("管理员执行经理更换", r.status_code == 200 and any(u["id"] == he_id and u["manager_id"] == li_id for u in r.json()["users"]),
          r.text[:200])
    r = api("GET", "/api/org-changes", "admin")
    check("组织变更留痕", any(c["employee_id"] == he_id and c["old_manager_id"] == zhou_id
                              and c["new_manager_id"] == li_id for c in r.json()["changes"]))
    r = api("GET", "/api/trips", "li")
    t_xy = next(t for t in r.json()["trips"] if t["code"] == "TRIP-2026-1206-XY")
    check("新经理李海涛队列出现何静咸阳行程", t_xy is not None and t_xy["status"] == "submitted")
    r = api("POST", f"/api/trips/{t_xy['id']}/approve", "li",
            json={"scope_note": "更换后批准咸阳移交", "approved_scope": {"city": "咸阳"}})
    check("新经理批准该行程成功", r.status_code == 200 and r.json()["trip"]["status"] == "approved", r.text[:200])
    r = api("POST", "/api/admin/org-change", "he",
            json={"employee_id": he_id, "new_manager_id": zhou_id})
    check("员工不能执行组织变更 → 403", r.status_code == 403)

    # ---------------------------------------------------------------- 9. 事后否认追偿链（C6）
    section("9. C6 已付费用被后证据否认 → 追偿调整（不删转账）→ 还款 → 关单")
    r = api("GET", "/api/reports", "zheng")
    rb_z = next(x for x in r.json()["reports"] if x["code"] == "RB-2026-1120-TC")
    r = api("GET", f"/api/reports/{rb_z['id']}", "chen")
    rep_z = r.json()["report"]
    l_hotel_z = next(l for l in rep_z["lines"] if l["receipt"]["receipt_no"] == "HOTEL-TC-FOLIO-312")
    r = api("GET", f"/api/loans/{rep_z['settlement']['loan_id']}", "chen")
    loan_z = r.json()["loan"]
    original_pays = rep_z["payments"] + loan_z["payments"]
    original_codes = {p["code"]: p for p in original_pays}
    check("C6 基线已关单且两笔原转账存在",
          rep_z["status"] == "closed" and "PAY-LN-TC06" in original_codes and "PAY-2026-1120-NET" in original_codes)
    r = api("POST", f"/api/finance/lines/{l_hotel_z['id']}/deny", "chen", json={
        "reason": "协查回函证实该期间未入住，账单流水不存在，费用证据被否认",
        "evidence": "虚构协查回函 HC-2026-1205-09"})
    check("财务开追偿调整 50000", r.status_code == 200 and r.json()["adjustment"]["amount_cents"] == 50000
          and r.json()["adjustment"]["status"] == "open", r.text[:250])
    adj = r.json()["adjustment"]
    r = api("GET", f"/api/reports/{rb_z['id']}", "chen")
    check("否认后关单闸门出现追偿未清 blocker",
          any(b["code"] == "adjustment_open" for b in r.json()["report"]["closure"]["blockers"]))
    r = api("POST", f"/api/finance/reports/{rb_z['id']}/close", "chen")
    check("追偿未清关单 → 409", r.status_code == 409 and r.json()["error"]["code"] == "close_blocked")
    r = api("POST", "/api/repayments", "zheng", json={
        "adjustment_id": adj["id"], "amount_cents": 50000,
        "receipt_ref": "BANK-RCPT-20261206-RECOVERY", "sim_script": "normal"})
    rec_pay = r.json()["payment"]
    check("郑凯发起追偿还款", r.status_code == 200 and rec_pay["kind"] == "recovery_repayment" and rec_pay["status"] == "pending")
    r = api("POST", f"/api/cashier/payments/{rec_pay['id']}/query", "wang")
    check("出纳查询确认追偿款到账", r.json()["payment"]["status"] == "succeeded")
    r = api("GET", f"/api/reports/{rb_z['id']}", "chen")
    check("追偿调整状态 repaid", r.json()["report"]["adjustments"][0]["status"] == "repaid")
    r = api("POST", f"/api/finance/reports/{rb_z['id']}/close", "chen")
    check("追偿结清后重新关单成功", r.status_code == 200 and r.json()["report"]["status"] == "closed", r.text[:200])
    r = api("GET", f"/api/reports/{rb_z['id']}", "chen")
    final_rep = r.json()["report"]
    r = api("GET", f"/api/loans/{final_rep['settlement']['loan_id']}", "chen")
    final_loan = r.json()["loan"]
    codes_now = {p["code"]: p for p in final_rep["payments"] + final_loan["payments"]}
    check("原真实转账仍在且金额/状态不变（未删未改）",
          codes_now.get("PAY-LN-TC06", {}).get("status") == "succeeded"
          and codes_now["PAY-LN-TC06"]["amount_cents"] == 60000
          and codes_now["PAY-2026-1120-NET"]["status"] == "succeeded"
          and codes_now["PAY-2026-1120-NET"]["amount_cents"] == 20000)
    r = api("GET", "/api/ledger/balances", "admin")
    check("追偿后台账仍平衡", r.json()["trial_balance"]["balanced"], str(r.json()["trial_balance"]))
    bal2 = {b["account"]: b["debit_minus_credit_cents"] for b in r.json()["balances"]}
    check("郑凯追偿应收已收回（RECOVERY_RECV:zheng = 0）",
          bal2.get(f"RECOVERY_RECV:{_id('zheng')}", 0) == 0, str(bal2))

    # ---------------------------------------------------------------- 10. 审计（在重置前核对本轮 E2E 全部关键动作留痕）
    section("10. 审计日志")
    r = api("GET", "/api/ledger/audit", "admin")
    actions = {l["action"] for l in r.json()["logs"]}
    for must in ["trip.approve", "loan.approve", "payment.succeeded", "line.approve",
                 "line.return", "line.supplement", "settlement.create", "report.close",
                 "line.deny_after_settlement", "org.change_manager", "repayment.submit"]:
        check(f"审计记录含 {must}", must in actions, str(sorted(actions))[:400])

    # ---------------------------------------------------------------- 11. 退改签：原子换票 canonical（TK1）
    section("11. 退改签 C1：原子换票 1000→标准1200+费100，补300一笔，最终成本1300")
    r = api("GET", "/api/tickets/tickets", "lin")
    tk1 = next(t for t in r.json()["tickets"] if t["ticket_no"] == "HC-TKT-20261208-CD-1001")
    seg1 = tk1["segments"][0]
    check("TK1 旧票稳定号/自然人/区段/有效状态", tk1["passenger_name"] == "林晓"
          and tk1["status"] == "valid" and seg1["price_cents"] == 100000 and seg1["status"] == "available")
    r = api("POST", "/api/tickets/quotes", "lin", json={
        "ticket_id": tk1["id"], "operated_segment_ids": [seg1["id"]],
        "target_segments": [{"service_date": "2026-12-10", "from_station": "西安北",
                             "to_station": "成都东", "carrier_no": "G2883", "scope": "business"}]})
    q1 = r.json()["quote"]
    check("报价演算对齐样例：标准1200/促销1100/退票费100净退900/原子费100/原子补300/先买净追加200",
          q1["business_standard_cents"] == 120000 and q1["business_promo_cents"] == 110000
          and q1["refund_fee_cents"] == 10000 and q1["refund_net_cents"] == 90000
          and q1["atomic_change_fee_cents"] == 10000 and q1["atomic_topup_cents"] == 30000
          and q1["buy_net_add_cents"] == 20000 and q1["old_base_cents"] == 100000, str(q1))
    r = api("POST", "/api/ticket-changes", "lin", json={"quote_no": q1["quote_no"],
                                                        "reason": "成都验收改期 12/08→12/10，同一旅客同一公务路线"})
    ch1 = r.json()["change"]
    check("员工提交改程单 submitted 且关联原报销单 RB-2026-1205-TK1",
          r.status_code == 200 and ch1["status"] == "submitted" and ch1["passenger_name"] == "林晓"
          and ch1["original_report"] and ch1["original_report"]["code"] == "RB-2026-1205-TK1", r.text[:250])
    r = api("POST", f"/api/ticket-changes/{ch1['id']}/manager-approve", "lin",
            json={"max_additional_cents": 40000})
    check("员工不能行使经理追加批准 → 403", r.status_code == 403, str(r.status_code))
    r = api("POST", f"/api/ticket-changes/{ch1['id']}/manager-approve", "zhou",
            json={"max_additional_cents": 40000, "note": "批准林晓 12/10 西安北→成都东公务目标，上限400"})
    ch1 = r.json()["change"]
    check("周建国批准公务范围与上限 40000（明确旅客+目标）",
          r.status_code == 200 and ch1["status"] == "manager_approved"
          and ch1["max_additional_cents"] == 40000
          and ch1["manager_scope"]["passenger_name"] == "林晓"
          and len(ch1["manager_scope"]["target_segments"]) == 1, r.text[:250])
    r = api("POST", f"/api/ticket-changes/{ch1['id']}/finance-verify", "wang",
            json={"protocol": "atomic_swap"})
    check("出纳不能做财务核票/协议选定 → 403", r.status_code == 403, str(r.status_code))
    r = api("POST", f"/api/ticket-changes/{ch1['id']}/finance-verify", "chen",
            json={"protocol": "atomic_swap", "note": "原票实付1000/已报销1000已核"})
    ch1 = r.json()["change"]
    check("财务核原票资金并选定原子协议 → finance_verified",
          ch1["status"] == "finance_verified" and ch1["protocol"] == "atomic_swap"
          and ch1["finance_check"]["reimbursed_cents"] == 100000, str(ch1.get("finance_check")))
    r = api("POST", f"/api/ticket-changes/{ch1['id']}/execute-atomic", "chen", json={})
    check("原子换票执行 200（正常脚本立即成功）", r.status_code == 200, r.text[:250])
    ch1 = r.json()["change"]
    check("原子成功后 funds_pending 且生成 30000 ticket_topup 差额指令",
          ch1["status"] == "funds_pending" and ch1["topup_payment"]
          and ch1["topup_payment"]["amount_cents"] == 30000
          and ch1["topup_payment"]["kind"] == "ticket_topup"
          and ch1["topup_payment"]["status"] == "pending", str(ch1.get("topup_payment")))
    check("旧票一次失效 changed_superseded/区段 changed；新票标准价 1200 有效",
          ch1["old_ticket"]["status"] == "changed_superseded"
          and all(s["status"] == "changed" for s in ch1["old_ticket"]["segments"])
          and ch1["new_ticket"] and ch1["new_ticket"]["status"] == "valid"
          and ch1["new_ticket"]["face_total_cents"] == 120000
          and ch1["new_ticket"]["ticket_no"] != tk1["ticket_no"],
          f"{ch1['old_ticket']['status']} / {ch1['new_ticket'] and ch1['new_ticket']['ticket_no']}")
    r = api("POST", f"/api/cashier/payments/{ch1['topup_payment']['id']}/execute", "wang", json={})
    check("出纳执行改程差额 300 → succeeded", r.status_code == 200
          and r.json()["payment"]["status"] == "succeeded", r.text[:200])
    r = api("POST", f"/api/ticket-changes/{ch1['id']}/close", "chen")
    check("差额到账后改程关单 completed", r.status_code == 200
          and r.json()["change"]["status"] == "completed", r.text[:200])
    ch1f = api("GET", f"/api/ticket-changes/{ch1['id']}", "lin").json()["change"]
    check("最终成本 = 旧票基础 1000 + 原子净追加 300 = 1300",
          ch1f["old_ticket"]["paid_cents"] == 100000 and ch1f["net_additional_cents"] == 30000
          and ch1f["old_ticket"]["paid_cents"] + ch1f["net_additional_cents"] == 130000,
          str((ch1f["old_ticket"]["paid_cents"], ch1f["net_additional_cents"])))
    check("原子链后台账仍平衡", api("GET", "/api/ledger/balances", "admin").json()["trial_balance"]["balanced"])

    # ---------------------------------------------------------------- 12. 先买后退 canonical（TK2）
    section("12. 退改签 C2：先买后退 垫1100→净退900→轧差补200，最终成本1200")
    tk2 = next(t for t in api("GET", "/api/tickets/tickets", "lin").json()["tickets"]
               if t["ticket_no"] == "HC-TKT-20261208-CD-1002")
    seg2 = tk2["segments"][0]
    q2 = api("POST", "/api/tickets/quotes", "lin", json={"ticket_id": tk2["id"],
        "operated_segment_ids": [seg2["id"]],
        "target_segments": [{"service_date": "2026-12-10", "from_station": "西安北",
                             "to_station": "成都东", "carrier_no": "G2883", "scope": "business"}]}
             ).json()["quote"]
    ch2 = api("POST", "/api/ticket-changes", "lin", json={"quote_no": q2["quote_no"],
                                                           "reason": "促销先买后退演练 TK2"}).json()["change"]
    api("POST", f"/api/ticket-changes/{ch2['id']}/manager-approve", "zhou",
        json={"max_additional_cents": 40000})
    api("POST", f"/api/ticket-changes/{ch2['id']}/finance-verify", "chen",
        json={"protocol": "buy_refund"})
    r = api("POST", f"/api/ticket-changes/{ch2['id']}/execute-buy-refund", "chen",
            json={"issue_script": "normal", "refund_script": "normal"})
    ch2 = r.json()["change"]
    check("先买后退成功：促销新票1100有效 + 退款 succeeded 净退900",
          r.status_code == 200 and ch2["new_ticket"]["face_total_cents"] == 110000
          and ch2["refunds"][0]["status"] == "succeeded"
          and ch2["refunds"][0]["confirmed_cents"] == 90000
          and ch2["confirmed_refund_cents"] == 90000 and ch2["expected_refund_cents"] == 90000,
          r.text[:300])
    check("退款原路打回原刷卡人（与旧票付款卡一致，含 ****1006）",
          ch2["refunds"][0]["target_account"] == ch2["old_ticket"]["payer_card_label"]
          and "****1006" in ch2["refunds"][0]["target_account"],
          ch2["refunds"][0]["target_account"])
    check("旧票 refunded；净追加200；差额付款20000 pending；状态 funds_pending",
          ch2["old_ticket"]["status"] == "refunded" and ch2["net_additional_cents"] == 20000
          and ch2["topup_payment"]["amount_cents"] == 20000
          and ch2["topup_payment"]["status"] == "pending" and ch2["status"] == "funds_pending",
          str((ch2["old_ticket"]["status"], ch2["net_additional_cents"], ch2.get("topup_payment"))))
    r = api("POST", f"/api/cashier/payments/{ch2['topup_payment']['id']}/execute", "wang", json={})
    check("出纳支付净差额 200 → succeeded", r.json()["payment"]["status"] == "succeeded", r.text[:150])
    r = api("POST", f"/api/ticket-changes/{ch2['id']}/close", "chen")
    check("先买后退关单 completed", r.status_code == 200
          and r.json()["change"]["status"] == "completed", r.text[:200])
    ch2f = api("GET", f"/api/ticket-changes/{ch2['id']}", "lin").json()["change"]
    check("最终成本 = 1000 + 净追加 200 = 1200",
          ch2f["old_ticket"]["paid_cents"] + ch2f["net_additional_cents"] == 120000,
          str(ch2f["net_additional_cents"]))
    bal2 = {b["account"]: b["debit_minus_credit_cents"]
            for b in api("GET", "/api/ledger/balances", "admin").json()["balances"]}
    check("退款应收账户经轧差后清零 TICKET_REFUND_RECV:lin=0（TK2 链）",
          bal2.get(f"TICKET_REFUND_RECV:{lin_id}", 0) == 0, str(bal2.get(f"TICKET_REFUND_RECV:{lin_id}")))
    # 此刻 TK1/TK2 已结清；种子 TK3（第13节处理）与 TK9（第17节保留双票）各留 1100 新票应付
    check("林晓报销应付余额 -220000（TK3/TK9 在途；TK1/TK2 已轧清）",
          bal2.get(f"PAYABLE_EMP:{lin_id}", 0) == -220000, str(bal2.get(f"PAYABLE_EMP:{lin_id}")))

    # ---------------------------------------------------------------- 13. 种子未知退款 TK3
    section("13. 退改签 C3：种子退款未知 → 追原退款号查询 → 认回款轧差补200")
    ch3 = next(c for c in api("GET", "/api/ticket-changes", "wang").json()["changes"]
               if c["code"] == "CHG-20261206-RFD3")
    rfd3 = ch3["refunds"][0]
    check("TK3 退款初始 unknown/confirmed=0/无差额付款/refund_tracking",
          rfd3["refund_no"] == "TFR-SEED-1003" and rfd3["status"] == "unknown"
          and rfd3["confirmed_cents"] == 0 and ch3["topup_payment"] is None
          and ch3["status"] == "refund_tracking", str(rfd3))
    r = api("POST", f"/api/ticket-refunds/{rfd3['id']}/query", "lin")
    check("按原退款号查询后确认到账900，自动轧差生成200差额",
          r.status_code == 200 and r.json()["refund"]["status"] == "succeeded"
          and r.json()["refund"]["confirmed_cents"] == 90000
          and r.json()["change"]["status"] == "funds_pending"
          and r.json()["change"]["topup_payment"]["amount_cents"] == 20000, r.text[:300])
    ch3q = r.json()["change"]
    api("POST", f"/api/cashier/payments/{ch3q['topup_payment']['id']}/execute", "wang", json={})
    check("TK3 追款完成后关单", api("POST", f"/api/ticket-changes/{ch3q['id']}/close", "chen")
          .json()["change"]["status"] == "completed")
    todos3 = api("GET", f"/api/ticket-changes/{ch3q['id']}", "chen").json()["change"]["todos"]
    check("退款追号待办随到账关闭", all(t["status"] == "done" for t in todos3
                                          if t["kind"].startswith("refund_chase")), str(todos3))

    # ---------------------------------------------------------------- 14. TK4 原子未知
    section("14. 退改签 C4：原子未知/回执丢失 → 查同一操作两次恢复票号")
    tk4 = next(t for t in api("GET", "/api/tickets/tickets", "lin").json()["tickets"]
               if t["ticket_no"] == "HC-TKT-20261208-CD-1004")
    q4 = api("POST", "/api/tickets/quotes", "lin", json={"ticket_id": tk4["id"],
        "operated_segment_ids": [tk4["segments"][0]["id"]],
        "target_segments": [{"service_date": "2026-12-10", "from_station": "西安北",
                             "to_station": "成都东", "carrier_no": "G2883", "scope": "business"}]}
             ).json()["quote"]
    ch4 = api("POST", "/api/ticket-changes", "lin", json={"quote_no": q4["quote_no"], "reason": "回执丢失演练 TK4"}).json()["change"]
    api("POST", f"/api/ticket-changes/{ch4['id']}/manager-approve", "zhou", json={"max_additional_cents": 40000})
    api("POST", f"/api/ticket-changes/{ch4['id']}/finance-verify", "chen", json={"protocol": "atomic_swap"})
    r = api("POST", f"/api/ticket-changes/{ch4['id']}/execute-atomic", "chen",
            json={"sim_script": "unknown_then_ok"})
    check("执行返回 unknown（保原操作）", r.json()["change"]["status"] == "executing"
          and r.json()["op"]["status"] == "unknown", r.text[:200])
    r1 = api("POST", f"/api/ticket-changes/{ch4['id']}/query", "chen", json={})
    check("第1次查同操作仍 unknown", r1.json()["op"]["status"] == "unknown", r1.text[:150])
    r2 = api("POST", f"/api/ticket-changes/{ch4['id']}/query", "chen", json={})
    ch4r = r2.json()["change"]
    check("第2次查询成功并对账：新票恢复/旧票失效/差额300",
          r2.json()["op"]["status"] == "succeeded" and bool(r2.json()["op"]["gateway_ref"])
          and ch4r["status"] == "funds_pending" and ch4r["new_ticket"]
          and ch4r["old_ticket"]["status"] == "changed_superseded"
          and ch4r["topup_payment"]["amount_cents"] == 30000, r.text[:300])
    api("POST", f"/api/cashier/payments/{ch4r['topup_payment']['id']}/execute", "wang", json={})
    check("TK4 补款后关单", api("POST", f"/api/ticket-changes/{ch4['id']}/close", "chen")
          .json()["change"]["status"] == "completed")

    # ---------------------------------------------------------------- 15. TK5 明确拒绝
    section("15. 退改签 C5：原子明确拒绝 → 旧票仍有效 → 取消")
    tk5 = next(t for t in api("GET", "/api/tickets/tickets", "lin").json()["tickets"]
               if t["ticket_no"] == "HC-TKT-20261208-CD-1005")
    q5 = api("POST", "/api/tickets/quotes", "lin", json={"ticket_id": tk5["id"],
        "operated_segment_ids": [tk5["segments"][0]["id"]],
        "target_segments": [{"service_date": "2026-12-10", "from_station": "西安北",
                             "to_station": "成都东", "scope": "business"}]}).json()["quote"]
    ch5 = api("POST", "/api/ticket-changes", "lin", json={"quote_no": q5["quote_no"], "reason": "原子拒绝演练 TK5"}).json()["change"]
    api("POST", f"/api/ticket-changes/{ch5['id']}/manager-approve", "zhou", json={"max_additional_cents": 40000})
    api("POST", f"/api/ticket-changes/{ch5['id']}/finance-verify", "chen", json={"protocol": "atomic_swap"})
    r = api("POST", f"/api/ticket-changes/{ch5['id']}/execute-atomic", "chen", json={"sim_script": "reject"})
    ch5r = r.json()["change"]
    check("原子明确拒绝：op_rejected/rejected/无新票",
          r.status_code == 200 and ch5r["status"] == "op_rejected"
          and r.json()["op"]["status"] == "rejected" and ch5r["new_ticket"] is None, r.text[:250])
    tk5_after = api("GET", f"/api/tickets/tickets/{tk5['id']}", "lin").json()["ticket"]
    check("拒绝后旧票仍 valid、区段仍 available",
          tk5_after["status"] == "valid" and tk5_after["segments"][0]["status"] == "available",
          str((tk5_after["status"], tk5_after["segments"][0]["status"])))
    r = api("POST", f"/api/ticket-changes/{ch5['id']}/cancel", "lin", json={"reason": "被拒后取消"})
    check("员工取消 → cancelled", r.status_code == 200
          and r.json()["change"]["status"] == "cancelled", r.text[:150])

    # ---------------------------------------------------------------- 16. TK6 过期/区段/私人
    section("16. 退改签 C6：报价过期拦截→重报价；限回程；私人延行分解")
    ch6 = next(c for c in api("GET", "/api/ticket-changes", "chen").json()["changes"]
               if c["code"] == "CHG-20261206-EXP6")
    tk6 = api("GET", f"/api/tickets/tickets/{ch6['old_ticket_id']}", "lin").json()["ticket"]
    out_seg = next(s for s in tk6["segments"] if s["seq"] == 1)
    ret_seg = next(s for s in tk6["segments"] if s["seq"] == 2)
    check("TK6 去程 used 事实、回程 available（各500）",
          out_seg["status"] == "used" and ret_seg["status"] == "available"
          and out_seg["price_cents"] == 50000 and ret_seg["price_cents"] == 50000)
    api("POST", f"/api/ticket-changes/{ch6['id']}/manager-approve", "zhou", json={"max_additional_cents": 40000})
    api("POST", f"/api/ticket-changes/{ch6['id']}/finance-verify", "chen", json={"protocol": "atomic_swap"})
    r = api("POST", f"/api/ticket-changes/{ch6['id']}/execute-atomic", "chen", json={})
    check("过期报价执行 → 409 quote_expired", r.status_code == 409
          and r.json()["error"]["code"] == "quote_expired", r.text[:250])
    r = api("POST", f"/api/ticket-changes/{ch6['id']}/requote", "lin")
    q6n = r.json()["change"]["quote"]
    check("重报价：基础限回程500/标准回程600/原子补150/私人200/净退450",
          r.status_code == 200 and q6n["old_base_cents"] == 50000
          and q6n["business_standard_cents"] == 60000 and q6n["atomic_topup_cents"] == 15000
          and q6n["private_cents"] == 20000 and q6n["refund_net_cents"] == 45000, str(q6n))
    r = api("POST", f"/api/ticket-changes/{ch6['id']}/execute-atomic", "chen", json={})
    ch6r = r.json()["change"]
    check("重报后原子成功：净追加150/私人承担200/差额15000/新票两段",
          ch6r["status"] == "funds_pending" and ch6r["net_additional_cents"] == 15000
          and ch6r["private_bear_cents"] == 20000 and ch6r["topup_payment"]["amount_cents"] == 15000
          and len(ch6r["new_ticket"]["segments"]) == 2, r.text[:300])
    check("新票价格分解 [200私人, 600公务]",
          sorted(s["price_cents"] for s in ch6r["new_ticket"]["segments"]) == [20000, 60000])
    out_after = next(s for s in ch6r["old_ticket"]["segments"] if s["seq"] == 1)
    ret_after = next(s for s in ch6r["old_ticket"]["segments"] if s["seq"] == 2)
    check("去程 used 不删除；回程 → changed",
          out_after["status"] == "used" and ret_after["status"] == "changed",
          f"{out_after['status']}/{ret_after['status']}")
    api("POST", f"/api/cashier/payments/{ch6r['topup_payment']['id']}/execute", "wang", json={})
    check("TK6 关单（公务150可报，私人200自担）",
          api("POST", f"/api/ticket-changes/{ch6['id']}/close", "chen").json()["change"]["status"] == "completed")

    # ---------------------------------------------------------------- 17. 冲突/非本人/失败重试/双票保留
    section("17. 退改签 C7：同票冲突 / 非本人票 / 退票失败重试 / 双票保留拦截关单")
    tk7 = next(t for t in api("GET", "/api/tickets/tickets", "lin").json()["tickets"]
               if t["ticket_no"] == "HC-TKT-20261208-RACE-1007")
    q7 = api("POST", "/api/tickets/quotes", "lin", json={"ticket_id": tk7["id"],
        "operated_segment_ids": [tk7["segments"][0]["id"]],
        "target_segments": [{"service_date": "2026-12-09", "from_station": "西安北",
                             "to_station": "郑州东", "carrier_no": "G2001", "scope": "business"}]}
             ).json()["quote"]
    c7a = api("POST", "/api/ticket-changes", "lin", json={"quote_no": q7["quote_no"], "reason": "并发胜方"})
    check("同票第一个改程成功", c7a.status_code == 200
          and c7a.json()["change"]["status"] == "submitted", c7a.text[:200])
    r = api("POST", "/api/ticket-changes", "lin", json={"quote_no": q7["quote_no"], "reason": "重复/第二人"})
    check("同票第二个改程 → 409 ticket_change_in_progress",
          r.status_code == 409 and r.json()["error"]["code"] == "ticket_change_in_progress", r.text[:250])
    tk8 = next(t for t in api("GET", "/api/tickets/tickets", "he").json()["tickets"]
               if t["ticket_no"] == "HC-TKT-20261212-LZ-1008")
    r = api("POST", "/api/tickets/quotes", "lin", json={"ticket_id": tk8["id"],
        "operated_segment_ids": [tk8["segments"][0]["id"]],
        "target_segments": [{"service_date": "2026-12-14", "from_station": "西安北",
                             "to_station": "兰州西", "scope": "business"}]})
    check("林晓对何静票报价 → 403 ticket_not_owner",
          r.status_code == 403 and r.json()["error"]["code"] == "ticket_not_owner", r.text[:200])
    q8 = api("POST", "/api/tickets/quotes", "he", json={"ticket_id": tk8["id"],
        "operated_segment_ids": [tk8["segments"][0]["id"]],
        "target_segments": [{"service_date": "2026-12-14", "from_station": "西安北",
                             "to_station": "兰州西", "carrier_no": "G3181", "scope": "business"}]}
             ).json()["quote"]
    check("何静本人报价：800→标准960/促销880/净退720/净追加160",
          q8["old_base_cents"] == 80000 and q8["business_standard_cents"] == 96000
          and q8["business_promo_cents"] == 88000 and q8["refund_net_cents"] == 72000
          and q8["buy_net_add_cents"] == 16000, str(q8))
    ch8 = api("POST", "/api/ticket-changes", "he", json={"quote_no": q8["quote_no"],
                                                          "reason": "TK8 退票失败重试演练"}).json()["change"]
    api("POST", f"/api/ticket-changes/{ch8['id']}/manager-approve", "li",
        json={"max_additional_cents": 20000})
    api("POST", f"/api/ticket-changes/{ch8['id']}/finance-verify", "chen", json={"protocol": "buy_refund"})
    r = api("POST", f"/api/ticket-changes/{ch8['id']}/execute-buy-refund", "chen",
            json={"issue_script": "normal", "refund_script": "fail"})
    ch8 = r.json()["change"]
    check("退款失败 → dual_tickets；失败退款留痕；新旧票均 valid；有 dual_decision 待办",
          ch8["status"] == "dual_tickets" and ch8["refunds"][0]["status"] == "failed"
          and ch8["old_ticket"]["status"] == "valid" and ch8["new_ticket"]["status"] == "valid"
          and any(t["kind"] == "dual_decision" and t["status"] == "open" for t in ch8["todos"]), r.text[:300])
    r = api("POST", f"/api/ticket-changes/{ch8['id']}/dual-decision", "chen",
            json={"decision": "retry_refund", "sim_script": "normal", "note": "重新退票"})
    ch8 = r.json()["change"]
    check("重试退票成功：第二次退款 succeeded、轧差补16000、funds_pending",
          r.status_code == 200 and ch8["status"] == "funds_pending"
          and len(ch8["refunds"]) == 2 and ch8["refunds"][-1]["status"] == "succeeded"
          and ch8["topup_payment"]["amount_cents"] == 16000, r.text[:300])
    api("POST", f"/api/cashier/payments/{ch8['topup_payment']['id']}/execute", "wang", json={})
    check("TK8 重试链关单", api("POST", f"/api/ticket-changes/{ch8['id']}/close", "chen")
          .json()["change"]["status"] == "completed")
    ch9 = next(c for c in api("GET", "/api/ticket-changes", "chen").json()["changes"]
               if c["code"] == "CHG-20261206-DUAL9")
    r = api("POST", f"/api/ticket-changes/{ch9['id']}/dual-decision", "chen",
            json={"decision": "keep_both", "note": "确认保留双票，旧票后续改用"})
    check("TK9 保留双票 → dual_kept 且有开放后续待办",
          r.status_code == 200 and r.json()["change"]["status"] == "dual_kept"
          and any(t["kind"] == "old_ticket_followup" and t["status"] == "open"
                  for t in r.json()["change"]["todos"]), r.text[:250])
    r = api("POST", f"/api/ticket-changes/{ch9['id']}/close", "chen")
    check("双票保留+待办未清 → 409 change_close_blocked",
          r.status_code == 409 and r.json()["error"]["code"] == "change_close_blocked"
          and any(b["code"] == "todo_open" for b in r.json()["error"]["details"]["blockers"]), r.text[:300])

    r = api("GET", "/api/ledger/audit", "admin")
    tactions = {l["action"] for l in r.json()["logs"]}
    for must in ["ticket.quote", "ticket.change.submit", "ticket.change.manager_approve",
                 "ticket.change.finance_verify", "ticket.atomic.execute", "ticket.atomic.succeeded",
                 "ticket.buy.issue", "ticket.refund.apply", "ticket.refund.succeeded",
                 "ticket.refund.failed", "ticket.change.requote", "ticket.dual.keep_both",
                 "ticket.change.close", "ticket.topup.succeeded"]:
        check(f"退改签审计含 {must}", must in tactions, str(sorted(tactions))[:500])
    balf = {b["account"]: b["debit_minus_credit_cents"]
            for b in api("GET", "/api/ledger/balances", "admin").json()["balances"]}
    check("全部退改签链后台账试算平衡",
          api("GET", "/api/ledger/balances", "admin").json()["trial_balance"]["balanced"])
    # TK3 已追款结清、TK1/2/4/6 已关单、TK8(何静) 重试结清；仅 TK9 保留双票挂 1100 新票应付
    check("终态林晓应付 = -110000（仅 TK9 双票保留分支的新票垫资未结）",
          balf.get(f"PAYABLE_EMP:{lin_id}", 0) == -110000, str(balf.get(f"PAYABLE_EMP:{lin_id}")))
    check("何静 TK8 链结清后应付为 0", balf.get(f"PAYABLE_EMP:{_id('he')}", 0) == 0,
          str(balf.get(f"PAYABLE_EMP:{_id('he')}")))
    check("所有票务退款应收账户终态为 0",
          all(v == 0 for k, v in balf.items() if k.startswith("TICKET_REFUND_RECV:")), str(balf))

    # ---------------------------------------------------------------- 18. 演示动作 + 重置
    section("18. 演示剧本动作端点（重置后逐个真实执行）")
    r = api("POST", "/api/demo/reset", "admin", json={})
    check("管理员重置演示数据", r.status_code == 200 and r.json()["counts"]["users"] == 10
          and r.json()["counts"]["ticket_changes"] == 3, r.text[:200])
    # 重置会清空 sessions，重新登录 admin 取得新令牌
    r = client.post("/api/auth/login", json={"username": "admin", "password": "demo1234"})
    token["admin"] = r.json()["token"]
    demo_keys = ["private-stay", "file-rename", "duplicate-receipt", "self-approve",
                 "manager-change", "receipt-lost", "denial-chain",
                 "ticket-atomic", "ticket-buy-refund", "ticket-refund-chase",
                 "ticket-quote-expired", "ticket-concurrent", "ticket-dual-stuck",
                 "ticket-receipt-lost"]
    for key in demo_keys:
        r = api("POST", "/api/demo/action", "admin", json={"key": key})
        ok = r.status_code == 200 and r.json()["ok"] and r.json()["result"]["ok"]
        nsteps = len(r.json().get("result", {}).get("steps", [])) if r.status_code == 200 else 0
        check(f"演示动作 {key} 执行成功（{nsteps} 步）", ok, r.text[:400])
    r = api("GET", "/api/meta/scenarios")
    check("场景目录含 14 个剧本（7 基线 + 7 退改签）", len(r.json()["scenarios"]) == 14,
          str(len(r.json()["scenarios"])))

    # 重置后的演示链也应留下关键审计
    r = api("GET", "/api/ledger/audit", "admin")
    actions_after = {l["action"] for l in r.json()["logs"]}
    for must in ["org.change_manager", "line.deny_after_settlement", "report.close",
                 "repayment.submit", "receipt.dedup", "ticket.atomic.succeeded",
                 "ticket.refund.succeeded", "ticket.dual.keep_both", "ticket.change.close",
                 "ticket.change.manager_approve"]:
        check(f"重置后演示审计含 {must}", must in actions_after, str(sorted(actions_after))[:500])

print(f"\n================ 验证结果：{PASS} 通过 / {FAIL} 失败 ================")
if FAIL:
    print("失败项：")
    for f in FAILURES:
        print(" -", f)
    sys.exit(1)
print("ALL E2E CHECKS PASSED")
