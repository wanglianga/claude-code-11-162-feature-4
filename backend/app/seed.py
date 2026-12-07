"""演示种子数据：虚构公司、10 个人员、主案例（500 借款 / A600 第0日 / B200 第3日 /
酒店 800 认 600 私 200）以及代付、经理更换、争票、回执丢失、事后否认追偿等场景基线。

所有金额均为整数分；历史时间用 timeutil.at 显式指定，保证“第0日/第3日”台账可复算。
"""
from __future__ import annotations

import json
import sqlite3

from . import ledger as L
from .audit import audit
from .db import init_db
from .policy import SAMPLE_RECEIPTS
from .security import hash_password
from .timeutil import at, iso

SEED_VERSION = "hj-travel-demo-v2-tickets-20261206"

ALL_TABLES = [
    "ticket_todos", "ticket_refunds", "ticket_ops", "ticket_changes", "ticket_quotes",
    "ticket_segments", "ticket_tickets",
    "ledger_entries", "audit_logs", "payment_orders", "adjustments", "settlements",
    "expense_lines", "reports", "receipts", "loans", "org_changes", "sessions",
    "trips", "users", "app_meta",
]


def reset_demo(conn: sqlite3.Connection) -> None:
    conn.executescript("".join(f"DROP TABLE IF EXISTS {t};" for t in ALL_TABLES))
    init_db(conn)
    seed_demo(conn)


def seed_if_empty(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT value FROM app_meta WHERE key='seed_version'").fetchone()
    if row and row["value"] == SEED_VERSION:
        return False
    if row is not None:
        # 旧版本基线：演示库直接重置到包含退改签子系统的新基线（数据均为虚构演示数据）
        reset_demo(conn)
        return True
    seed_demo(conn)
    return True


# ---------------------------------------------------------------- 小工具

def _uid(conn, username: str) -> int:
    return conn.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()["id"]


def _insert_user(conn, username, name, role, dept, manager_username, pw_hash):
    mgr = _uid(conn, manager_username) if manager_username else None
    cur = conn.execute(
        "INSERT INTO users (username,password_hash,name,role,department,manager_id,active,created_at)"
        " VALUES (?,?,?,?,?,?,1,?)",
        (username, pw_hash, name, role, dept, mgr, at("2026-01-05", "09:00")),
    )
    return cur.lastrowid


def _trip(conn, code, emp, purpose, dests, sdate, edate, status, submitted_at,
          mgr_at_submit, approved_by=None, approved_at=None, scope_note="", scope=None,
          approve_note="", reject_reason=""):
    cur = conn.execute(
        """INSERT INTO trips (code,employee_id,purpose,destinations,start_date,end_date,status,
              scope_note,approved_scope_json,submitted_manager_id,submitted_at,approved_by,
              approved_at,approve_note,rejected_by,rejected_at,reject_reason,created_at,updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (code, emp, purpose, json.dumps(dests, ensure_ascii=False), sdate, edate, status,
         scope_note, json.dumps(scope or {}, ensure_ascii=False), mgr_at_submit, submitted_at,
         approved_by, approved_at, approve_note, None, None, reject_reason,
         submitted_at, approved_at or submitted_at),
    )
    return cur.lastrowid


def _receipt(conn, code_no, issuer, kind, title, total, reg_by, created, *,
             ss=None, se=None, period="", file_name="", aliases=None, sha="", sample=None):
    cur = conn.execute(
        """INSERT INTO receipts (receipt_no,issuer,kind,title,total_cents,currency,service_start,
              service_end,period_evidence,file_name,file_aliases,content_sha256,sample_json,
              registered_by,created_at)
           VALUES (?,?,?,?,?,'CNY',?,?,?,?,?,?,?,?,?)""",
        (code_no, issuer, kind, title, total, ss, se, period, file_name,
         json.dumps(aliases or ([file_name] if file_name else []), ensure_ascii=False),
         sha or f"seed-sha-{code_no}", json.dumps(sample or {}, ensure_ascii=False), reg_by, created),
    )
    return cur.lastrowid


def _report(conn, code, emp, trip, title, status, created, submitted=None, closed=None, reopen=0):
    cur = conn.execute(
        """INSERT INTO reports (code,employee_id,trip_id,title,status,created_at,updated_at,
              submitted_at,closed_at,reopen_count)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (code, emp, trip, title, status, created, closed or submitted or created,
         submitted, closed, reopen),
    )
    return cur.lastrowid


def _line(conn, report, seq, receipt, category, desc, payer_type, payer_name, paid, biz, priv,
          status, created, updated, *, recognized=None, note="", verified_by=None, verified_at=None,
          ss=None, se=None, basis="", supp_req="", supp_ev="", supp_file="", returned_at=None,
          ret_count=0, denied_reason="", denied_by=None, denied_at=None):
    cur = conn.execute(
        """INSERT INTO expense_lines (report_id,seq,receipt_id,category,description,payer_type,
              payer_name,paid_cents,business_cents,private_cents,service_start,service_end,
              period_basis,status,recognized_cents,verify_note,verified_by,verified_at,
              supplement_request,supplement_evidence,supplement_file,returned_at,return_count,
              denied_reason,denied_by,denied_at,created_at,updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (report, seq, receipt, category, desc, payer_type, payer_name, paid, biz, priv,
         ss, se, basis, status, recognized, note, verified_by, verified_at,
         supp_req, supp_ev, supp_file, returned_at, ret_count,
         denied_reason, denied_by, denied_at, created, updated),
    )
    return cur.lastrowid


def _loan(conn, code, emp, trip, requested, status, submitted, *, approved=None, approved_by=None,
          approved_at=None, approve_note="", reason="差旅备用金借款（虚构政策）"):
    cur = conn.execute(
        """INSERT INTO loans (code,trip_id,employee_id,requested_cents,approved_cents,status,reason,
              submitted_at,approved_by,approved_at,approve_note,rejected_by,rejected_at,reject_reason,
              created_at,updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (code, trip, emp, requested, approved, status, reason,
         submitted, approved_by, approved_at, approve_note, None, None, "",
         submitted, approved_at or submitted),
    )
    return cur.lastrowid


def _payment(conn, code, direction, kind, emp, amount, status, created, updated, *,
             account="", receipt_ref="", script="normal", step=0, qcount=0, gw="",
             fail="", loan=None, report=None, settlement=None, adjustment=None,
             created_by=None, executed_by=None, executed_at=None, settled_at=None):
    cur = conn.execute(
        """INSERT INTO payment_orders (code,direction,kind,employee_id,amount_cents,status,
              account_label,receipt_ref,sim_script,sim_step,query_count,gateway_ref,fail_reason,
              loan_id,report_id,settlement_id,adjustment_id,created_by,executed_by,executed_at,
              settled_at,created_at,updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (code, direction, kind, emp, amount, status, account, receipt_ref, script, step,
         qcount, gw, fail, loan, report, settlement, adjustment, created_by, executed_by,
         executed_at, settled_at, created, updated),
    )
    return cur.lastrowid


def _settlement(conn, code, report, trip, emp, loan, E, Lbal, off, net, due, status, created,
               created_by, completed=None):
    cur = conn.execute(
        """INSERT INTO settlements (code,report_id,trip_id,employee_id,loan_id,
              recognized_total_cents,loan_balance_cents,offset_cents,net_payable_cents,
              repayment_due_cents,status,created_by,created_at,completed_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (code, report, trip, emp, loan, E, Lbal, off, net, due, status, created_by, created, completed),
    )
    return cur.lastrowid


def _adjustment(conn, code, report, line, emp, amount, reason, evidence, status, created,
                created_by, repaid=0, resolved=None):
    cur = conn.execute(
        """INSERT INTO adjustments (code,report_id,line_id,employee_id,amount_cents,kind,reason,
              evidence,status,created_by,created_at,repaid_cents,resolved_at)
           VALUES (?,?,?,?,?,'recovery',?,?,?,?,?,?,?,?)""",
        (code, report, line, emp, amount, reason, evidence, status, created_by, created, repaid, resolved),
    )
    return cur.lastrowid


def _ledger(conn, key, ts, lines):
    L.post_entries(conn, lines, occurred_at=ts, event_key=key)


# ---------------------------------------------------------------- 主种子

def seed_demo(conn: sqlite3.Connection) -> None:
    pw = hash_password("demo1234")

    # ---- 人员（ID 顺序即插入顺序）----
    admin = _insert_user(conn, "admin", "秦观澜", "admin", "综合管理部（公司管理层）", None, pw)
    zhou = _insert_user(conn, "zhou", "周建国", "manager", "工程一部 · 项目经理", "admin", pw)
    li = _insert_user(conn, "li", "李海涛", "manager", "工程二部 · 项目经理", "admin", pw)
    chen = _insert_user(conn, "chen", "陈静", "finance", "财务部 · 财务复核", None, pw)
    wang = _insert_user(conn, "wang", "王秀兰", "cashier", "财务部 · 出纳", "chen", pw)
    lin = _insert_user(conn, "lin", "林晓", "employee", "工程一部 · 施工员", "zhou", pw)
    sun = _insert_user(conn, "sun", "孙鹏", "employee", "工程二部 · 施工员", "li", pw)
    he = _insert_user(conn, "he", "何静", "employee", "工程一部 · 资料员", "zhou", pw)
    zheng = _insert_user(conn, "zheng", "郑凯", "employee", "工程二部 · 测量员", "li", pw)
    wu = _insert_user(conn, "wu", "吴迪", "employee", "工程一部 · 安全员", "zhou", pw)

    audit(conn, actor_id=admin, actor_name="秦观澜", action="seed.init",
          entity_type="system", entity_id=SEED_VERSION,
          detail={"company": "宏基建工集团有限公司（虚构）", "accounts": 10},
          at=at("2026-12-06", "08:00"))

    # ================================================================
    # 案例 C1（主案例）：林晓 · 西安 · 800 旅店认 600 + 200 交通补证
    # 借款 500 已到账；A=600 第0日(11/16)核准；B=200 第3日(11/19)核准；
    # 当日净额结算：抵 500，第3日一笔付 300。
    # ================================================================
    t1 = _trip(
        conn, "TRIP-2026-1101-XA", lin,
        "西安经开区厂房项目主体结构验收与现场协调",
        ["陕西省西安市", "西安经济技术开发区"], "2026-11-10", "2026-11-13", "approved",
        at("2026-11-06", "10:12"), zhou, approved_by=zhou, approved_at=at("2026-11-06", "15:40"),
        scope_note="批准西安公务区间 2026-11-10 至 2026-11-13；旅店仅限公务三晚（11/10、11/11、11/12 入住，每晚限额200元）。"
                   "11/13 晚为员工私人延住（第四晚），不在批准范围，不予报销。",
        scope={"city": "西安", "hotel_business_nights": 3, "nightly_limit_cents": 20000,
               "private_extension_night": "2026-11-13"},
        approve_note="公务范围与晚数已核对，私人延住自担。",
    )
    r_hotel = _receipt(
        conn, "HOTEL-XA-FOLIO-088", "西安锦绣商务酒店（经开区店）", "hotel", "住宿结账单（4晚）",
        80000, lin, at("2026-11-15", "09:05"), ss="2026-11-10", se="2026-11-14",
        period="结账单 FOLIO-088 附逐晚房费明细", file_name="西安酒店账单_088.pdf",
        aliases=["西安酒店账单_088_改名扫描件.pdf"], sha="seed-sha-hotel-xa-088",
        sample=SAMPLE_RECEIPTS[0]["receipt"]["sample"],
    )
    r_taxi = _receipt(
        conn, "TAXI-XA-RCPT-221", "西安市出租汽车总公司", "taxi", "出租车通用机打发票（票面缺日期）",
        20000, lin, at("2026-11-15", "09:10"), period="", file_name="出租车票_221.jpg",
        sha="seed-sha-taxi-xa-221", sample=SAMPLE_RECEIPTS[1]["receipt"]["sample"],
    )
    ln1 = _loan(conn, "LN-2026-1101-500", lin, t1, 50000, "settled",
                at("2026-11-07", "09:20"), approved=50000, approved_by=chen,
                approved_at=at("2026-11-07", "11:05"), approve_note="同意备用金借款 500 元")
    p_ln1 = _payment(
        conn, "PAY-LN-XA01", "out", "loan_disbursement", lin, 50000, "succeeded",
        at("2026-11-07", "11:05"), at("2026-11-09", "10:20"),
        account=f"模拟银行·招商银行储蓄卡 ****{1000 + lin:04d}（林晓）",
        gw="GW20261109102000XA01", loan=ln1, created_by=chen, executed_by=wang,
        executed_at=at("2026-11-09", "10:20"), settled_at=at("2026-11-09", "10:20"),
    )
    _ledger(conn, "SEED-LN-XA01", at("2026-11-09", "10:20"), [
        (L.sub(L.ACCOUNT_LOAN_RECV, lin), "debit", 50000, "loan", ln1, "林晓借款 LN-2026-1101-500 实际到账"),
        (L.ACCOUNT_CASH, "credit", 50000, "payment", p_ln1, "模拟资金账户放款 PAY-LN-XA01"),
    ])

    rb1 = _report(conn, "RB-2026-1101-XA", lin, t1, "西安经开区项目差旅报销", "settled",
                  at("2026-11-15", "09:40"), submitted=at("2026-11-15", "10:00"))
    l1 = _line(
        conn, rb1, 1, r_hotel, "住宿费", "西安锦绣酒店4晚：公务三晚+私人延住一晚",
        "self", "林晓", 80000, 60000, 20000, "approved",
        at("2026-11-15", "09:45"), at("2026-11-16", "09:30"),
        recognized=60000, verified_by=chen, verified_at=at("2026-11-16", "09:30"),
        note="按经理批准公务三晚×200 认定可报 600.00 元；第四晚私人延住 200.00 元个人负担。原票 800.00 与个人负担 200.00 均留存，未按票据总额认定。",
        ss="2026-11-10", se="2026-11-14",
        basis="酒店结账单逐晚明细：11/10-11/12 公务三晚各200；11/13 私人延住200",
    )
    l2 = _line(
        conn, rb1, 2, r_taxi, "市内交通", "西安市区/机场至经开区项目部打车",
        "self", "林晓", 20000, 20000, 0, "approved",
        at("2026-11-15", "09:50"), at("2026-11-19", "14:00"),
        recognized=20000, verified_by=chen, verified_at=at("2026-11-19", "14:00"),
        note="期间依据补齐，乘车时间与批准行程一致，认定 200.00 元。",
        ss="2026-11-13", se="2026-11-13",
        basis="补证：网约车行程单 DIDI-20261113-77（2026-11-13 08:12 咸阳机场T3→经开区项目部）",
        supp_req="缺少服务期间依据：出租车票未载明乘车日期与起止地点，无法对应批准的出差区间，请补充行程单等期间证据。",
        supp_ev="网约车行程单 DIDI-20261113-77：2026-11-13 08:12，西安咸阳国际机场T3 → 西安经开区厂房项目部，金额200.00元。",
        supp_file="网约车行程单_DIDI-77.png", returned_at=at("2026-11-16", "10:05"), ret_count=1,
    )
    _ledger(conn, "SEED-LINE-L1", at("2026-11-16", "09:30"), [
        (L.ACCOUNT_EXPENSE, "debit", 60000, "expense_line", l1, "西安酒店公务三晚费用认定 600.00"),
        (L.sub(L.ACCOUNT_PAYABLE, lin), "credit", 60000, "expense_line", l1, "应付林晓报销款（酒店公务部分）"),
    ])
    _ledger(conn, "SEED-LINE-L2", at("2026-11-19", "14:00"), [
        (L.ACCOUNT_EXPENSE, "debit", 20000, "expense_line", l2, "西安打车费用认定 200.00（补证后）"),
        (L.sub(L.ACCOUNT_PAYABLE, lin), "credit", 20000, "expense_line", l2, "应付林晓报销款（交通）"),
    ])
    stl1 = _settlement(
        conn, "STL-2026-1101-XA", rb1, t1, lin, ln1, 80000, 50000, 50000, 30000, 0,
        "completed", at("2026-11-19", "14:05"), chen, completed=at("2026-11-19", "15:10"),
    )
    _ledger(conn, "SEED-STL-OFF1", at("2026-11-19", "14:05"), [
        (L.sub(L.ACCOUNT_PAYABLE, lin), "debit", 50000, "settlement", stl1, "净额轧差：合规费用抵林晓已到账借款 500.00"),
        (L.sub(L.ACCOUNT_LOAN_RECV, lin), "credit", 50000, "settlement", stl1, "林晓借款被合规报销抵偿 500.00"),
    ])
    p_net1 = _payment(
        conn, "PAY-2026-1101-NET", "out", "net_settlement", lin, 30000, "succeeded",
        at("2026-11-19", "14:05"), at("2026-11-19", "15:10"),
        account=f"模拟银行·招商银行储蓄卡 ****{1000 + lin:04d}（林晓）",
        gw="GW20261119151000NET1", loan=ln1, report=rb1, settlement=stl1,
        created_by=chen, executed_by=wang, executed_at=at("2026-11-19", "15:08"),
        settled_at=at("2026-11-19", "15:10"),
    )
    _ledger(conn, "SEED-PAY-NET1", at("2026-11-19", "15:10"), [
        (L.sub(L.ACCOUNT_PAYABLE, lin), "debit", 30000, "settlement", stl1, "净额付款一笔 300.00（800 核定 − 500 借款）"),
        (L.ACCOUNT_CASH, "credit", 30000, "payment", p_net1, "模拟资金账户支付净额 PAY-2026-1101-NET"),
    ])
    audit(conn, actor_id=chen, actor_name="陈静", action="settlement.create",
          entity_type="settlement", entity_id=stl1,
          detail={"recognized": 80000, "offset": 50000, "net_payable": 30000, "protocol": "net_offset"},
          at=at("2026-11-19", "14:05"))
    audit(conn, actor_id=wang, actor_name="王秀兰", action="payment.succeeded",
          entity_type="payment", entity_id=p_net1, detail={"code": "PAY-2026-1101-NET"},
          at=at("2026-11-19", "15:10"))

    # ================================================================
    # 案例 C2：孙鹏 · 渭南 · 350 工作餐由同事吴迪代付；借款 300，净额付 50
    # ================================================================
    t2 = _trip(conn, "TRIP-2026-1202-WN", sun,
                "渭南临渭区市政道路测量与放线", ["陕西省渭南市"], "2026-12-01", "2026-12-03",
                "approved", at("2026-11-24", "09:30"), li, approved_by=li,
                approved_at=at("2026-11-25", "11:00"),
                scope_note="批准渭南测量出差 12/01-12/03，据实报销交通与工作餐。",
                scope={"city": "渭南"}, approve_note="注意登记真实付款人。")
    r_meal = _receipt(conn, "MEAL-WN-118", "渭南临渭区老陕面馆", "meal", "项目组工作餐结账单",
                      35000, sun, at("2026-12-04", "09:00"), ss="2026-12-02", se="2026-12-02",
                      period="结账单 No.118 载明用餐日期 2026-12-02", file_name="面馆结账单_118.jpg",
                      sha="seed-sha-meal-wn-118", sample=SAMPLE_RECEIPTS[2]["receipt"]["sample"])
    ln2 = _loan(conn, "LN-2026-1202-300", sun, t2, 30000, "settled",
                at("2026-11-25", "14:00"), approved=30000, approved_by=chen,
                approved_at=at("2026-11-26", "09:30"))
    p_ln2 = _payment(conn, "PAY-LN-WN02", "out", "loan_disbursement", sun, 30000, "succeeded",
                     at("2026-11-26", "09:30"), at("2026-11-28", "09:15"),
                     account=f"模拟银行·工行储蓄卡 ****{1000 + sun:04d}（孙鹏）",
                     gw="GW20261128091500WN02", loan=ln2, created_by=chen, executed_by=wang,
                     executed_at=at("2026-11-28", "09:15"), settled_at=at("2026-11-28", "09:15"))
    _ledger(conn, "SEED-LN-WN02", at("2026-11-28", "09:15"), [
        (L.sub(L.ACCOUNT_LOAN_RECV, sun), "debit", 30000, "loan", ln2, "孙鹏借款到账 300.00"),
        (L.ACCOUNT_CASH, "credit", 30000, "payment", p_ln2, "放款 PAY-LN-WN02"),
    ])
    rb2 = _report(conn, "RB-2026-1202-WN", sun, t2, "渭南测量差旅报销", "settled",
                  at("2026-12-04", "09:20"), submitted=at("2026-12-04", "09:40"))
    l3 = _line(conn, rb2, 1, r_meal, "餐饮费", "渭南项目工作餐，同事吴迪现场代付",
               "third_party", "吴迪（工程一部安全员，同项目）", 35000, 35000, 0, "approved",
               at("2026-12-04", "09:45"), at("2026-12-04", "16:20"),
               recognized=35000, verified_by=chen, verified_at=at("2026-12-04", "16:20"),
               note="真实付款人为第三方吴迪（账单付款记录+员工说明一致）；费用归属孙鹏公务，予以认定。"
                    "报销款付给报销人孙鹏，由其与代付人自行结清；系统保留代付事实。",
               ss="2026-12-02", se="2026-12-02",
               basis="结账单日期对应渭南行程；吴迪微信付款记录可核")
    _ledger(conn, "SEED-LINE-L3", at("2026-12-04", "16:20"), [
        (L.ACCOUNT_EXPENSE, "debit", 35000, "expense_line", l3, "渭南工作餐费用认定（吴迪代付）350.00"),
        (L.sub(L.ACCOUNT_PAYABLE, sun), "credit", 35000, "expense_line", l3, "应付孙鹏报销款"),
    ])
    stl2 = _settlement(conn, "STL-2026-1202-WN", rb2, t2, sun, ln2, 35000, 30000, 30000, 5000, 0,
                       "completed", at("2026-12-04", "16:30"), chen, completed=at("2026-12-05", "10:05"))
    _ledger(conn, "SEED-STL-OFF2", at("2026-12-04", "16:30"), [
        (L.sub(L.ACCOUNT_PAYABLE, sun), "debit", 30000, "settlement", stl2, "轧差抵孙鹏借款 300.00"),
        (L.sub(L.ACCOUNT_LOAN_RECV, sun), "credit", 30000, "settlement", stl2, "借款被报销抵偿 300.00"),
    ])
    p_net2 = _payment(conn, "PAY-2026-1202-NET", "out", "net_settlement", sun, 5000, "succeeded",
                      at("2026-12-04", "16:30"), at("2026-12-05", "10:05"),
                      account=f"模拟银行·工行储蓄卡 ****{1000 + sun:04d}（孙鹏）",
                      gw="GW20261205100500NET2", loan=ln2, report=rb2, settlement=stl2,
                      created_by=chen, executed_by=wang, executed_at=at("2026-12-05", "10:02"),
                      settled_at=at("2026-12-05", "10:05"))
    _ledger(conn, "SEED-PAY-NET2", at("2026-12-05", "10:05"), [
        (L.sub(L.ACCOUNT_PAYABLE, sun), "debit", 5000, "settlement", stl2, "净额付款 50.00"),
        (L.ACCOUNT_CASH, "credit", 5000, "payment", p_net2, "支付净额 PAY-2026-1202-NET"),
    ])

    # ================================================================
    # 案例 C3：何静 · 宝鸡 · E=260 < L=400 → 应还差额 140；
    # 员工还款回执丢失，渠道查询未知 → 未到账不算清偿（经理更换案例的同一人）
    # ================================================================
    t3 = _trip(conn, "TRIP-2026-1203-BJ", he,
                "宝鸡项目部资料复核与合同归档", ["陕西省宝鸡市"], "2026-12-02", "2026-12-04",
                "approved", at("2026-11-25", "09:00"), zhou, approved_by=zhou,
                approved_at=at("2026-11-26", "10:00"),
                scope_note="批准宝鸡资料复核出差 12/02-12/04，高铁据实报销。",
                scope={"city": "宝鸡"})
    r_train = _receipt(conn, "TRAIN-BJ-G6721", "中国铁路12306", "train", "西安北↔宝鸡南高铁往返电子客票",
                       26000, he, at("2026-12-05", "10:10"), ss="2026-12-02", se="2026-12-04",
                       period="电子客票 G6721/G6728 乘车日期与行程一致", file_name="高铁票_宝鸡往返.pdf",
                       sha="seed-sha-train-bj", sample={
                           "trains": [
                               {"no": "G6721", "date": "2026-12-02", "from": "西安北", "to": "宝鸡南", "cents": 13000},
                               {"no": "G6728", "date": "2026-12-04", "from": "宝鸡南", "to": "西安北", "cents": 13000},
                           ], "total_cents": 26000})
    ln3 = _loan(conn, "LN-2026-1203-400", he, t3, 40000, "disbursed",
                at("2026-11-26", "11:00"), approved=40000, approved_by=chen,
                approved_at=at("2026-11-26", "14:00"))
    p_ln3 = _payment(conn, "PAY-LN-BJ03", "out", "loan_disbursement", he, 40000, "succeeded",
                     at("2026-11-26", "14:00"), at("2026-11-27", "09:40"),
                     account=f"模拟银行·建行储蓄卡 ****{1000 + he:04d}（何静）",
                     gw="GW20261127094000BJ03", loan=ln3, created_by=chen, executed_by=wang,
                     executed_at=at("2026-11-27", "09:40"), settled_at=at("2026-11-27", "09:40"))
    _ledger(conn, "SEED-LN-BJ03", at("2026-11-27", "09:40"), [
        (L.sub(L.ACCOUNT_LOAN_RECV, he), "debit", 40000, "loan", ln3, "何静借款到账 400.00"),
        (L.ACCOUNT_CASH, "credit", 40000, "payment", p_ln3, "放款 PAY-LN-BJ03"),
    ])
    rb3 = _report(conn, "RB-2026-1203-BJ", he, t3, "宝鸡资料复核差旅报销", "settling",
                  at("2026-12-05", "10:20"), submitted=at("2026-12-05", "10:40"))
    l4 = _line(conn, rb3, 1, r_train, "交通费", "西安北-宝鸡南高铁往返",
               "self", "何静", 26000, 26000, 0, "approved",
               at("2026-12-05", "10:45"), at("2026-12-05", "11:00"),
               recognized=26000, verified_by=chen, verified_at=at("2026-12-05", "11:00"),
               note="高铁往返期间与行程一致，认定 260.00 元。",
               ss="2026-12-02", se="2026-12-04", basis="12306 电子客票日期/车次与批准行程一致")
    _ledger(conn, "SEED-LINE-L4", at("2026-12-05", "11:00"), [
        (L.ACCOUNT_EXPENSE, "debit", 26000, "expense_line", l4, "宝鸡高铁费用认定 260.00"),
        (L.sub(L.ACCOUNT_PAYABLE, he), "credit", 26000, "expense_line", l4, "应付何静报销款"),
    ])
    stl3 = _settlement(conn, "STL-2026-1203-BJ", rb3, t3, he, ln3, 26000, 40000, 26000, 0, 14000,
                       "awaiting_repayment", at("2026-12-05", "11:10"), chen)
    _ledger(conn, "SEED-STL-OFF3", at("2026-12-05", "11:10"), [
        (L.sub(L.ACCOUNT_PAYABLE, he), "debit", 26000, "settlement", stl3, "合规费用抵借款 260.00"),
        (L.sub(L.ACCOUNT_LOAN_RECV, he), "credit", 26000, "settlement", stl3, "借款被报销抵偿 260.00"),
    ])
    # 员工已提交还款并给了回执号，但渠道查询结果未知（回执丢失/查无流水）
    p_rep3 = _payment(
        conn, "PAY-REP-BJ03", "in", "repayment", he, 14000, "unknown",
        at("2026-12-05", "16:20"), at("2026-12-05", "17:02"),
        account=f"模拟银行·建行储蓄卡 ****{1000 + he:04d}（何静）汇入公司模拟账户",
        receipt_ref="BANK-RCPT-20261205-7781", script="unknown_then_ok", step=1, qcount=1,
        loan=ln3, report=rb3, settlement=stl3, created_by=he,
    )
    audit(conn, actor_id=wang, actor_name="王秀兰", action="payment.query_still_unknown",
          entity_type="payment", entity_id=p_rep3,
          detail={"code": "PAY-REP-BJ03", "receipt_ref": "BANK-RCPT-20261205-7781",
                  "note": "回执号在渠道侧查无对应流水（回执丢失/信息不全），状态未知，借款未清偿"},
          at=at("2026-12-05", "17:02"))

    # ================================================================
    # 案例 C4：何静第二份行程，已提交给原经理周建国；经理更换演示后由李海涛批准
    # ================================================================
    t4 = _trip(conn, "TRIP-2026-1206-XY", he,
               "咸阳项目竣工资料移交与档案室对接", ["陕西省咸阳市"], "2026-12-08", "2026-12-09",
               "submitted", at("2026-12-05", "18:30"), zhou)

    # ================================================================
    # 案例 C5：经理周建国本人的行程（自批拦截演示）；其直属经理为管理员秦观澜
    # ================================================================
    t5 = _trip(conn, "TRIP-2026-1207-GR", zhou,
               "集团月度工程质量巡检（经理本人出差）", ["陕西省西安市", "陕西省咸阳市"],
               "2026-12-07", "2026-12-08", "submitted", at("2026-12-05", "20:00"), admin)

    # ================================================================
    # 案例 C6：郑凯 · 铜川 · 已关单；后续证据否认酒店 500 → 演示时开追偿调整
    # 基线保持“干净已关单”，由演示动作/验证脚本触发否认链。
    # ================================================================
    t6 = _trip(conn, "TRIP-2026-1120-TC", zheng,
               "铜川新区基坑测量与土方复核", ["陕西省铜川市"], "2026-11-20", "2026-11-22",
               "completed", at("2026-11-15", "09:00"), li, approved_by=li,
               approved_at=at("2026-11-15", "14:00"),
               scope_note="批准铜川测量出差 11/20-11/22，住宿两晚据实。",
               scope={"city": "铜川", "hotel_nights": 2})
    r_hotel_tc = _receipt(conn, "HOTEL-TC-FOLIO-312", "铜川新区宜居住宿", "hotel",
                          "住宿账单（2晚）", 50000, zheng, at("2026-11-23", "08:50"),
                          ss="2026-11-20", se="2026-11-22", period="账单两晚明细",
                          file_name="铜川酒店账单_312.pdf", sha="seed-sha-hotel-tc-312",
                          sample={"folio_no": "312", "nights": [
                              {"date": "2026-11-20", "amount_cents": 25000},
                              {"date": "2026-11-21", "amount_cents": 25000}], "total_cents": 50000})
    r_taxi_tc = _receipt(conn, "TAXI-TC-556", "铜川市出租汽车公司", "taxi", "铜川项目交通票",
                         30000, zheng, at("2026-11-23", "08:55"), ss="2026-11-21", se="2026-11-21",
                         period="票据日期与现场复核行程对应", file_name="铜川打车票_556.jpg",
                         sha="seed-sha-taxi-tc-556", sample={"amount_cents": 30000, "date": "2026-11-21"})
    ln6 = _loan(conn, "LN-2026-1120-600", zheng, t6, 60000, "closed",
                at("2026-11-16", "09:00"), approved=60000, approved_by=chen,
                approved_at=at("2026-11-16", "10:30"))
    p_ln6 = _payment(conn, "PAY-LN-TC06", "out", "loan_disbursement", zheng, 60000, "succeeded",
                     at("2026-11-16", "10:30"), at("2026-11-18", "10:00"),
                     account=f"模拟银行·农行储蓄卡 ****{1000 + zheng:04d}（郑凯）",
                     gw="GW20261118100000TC06", loan=ln6, created_by=chen, executed_by=wang,
                     executed_at=at("2026-11-18", "10:00"), settled_at=at("2026-11-18", "10:00"))
    _ledger(conn, "SEED-LN-TC06", at("2026-11-18", "10:00"), [
        (L.sub(L.ACCOUNT_LOAN_RECV, zheng), "debit", 60000, "loan", ln6, "郑凯借款到账 600.00"),
        (L.ACCOUNT_CASH, "credit", 60000, "payment", p_ln6, "放款 PAY-LN-TC06"),
    ])
    rb6 = _report(conn, "RB-2026-1120-TC", zheng, t6, "铜川基坑测量差旅报销", "closed",
                  at("2026-11-23", "09:00"), submitted=at("2026-11-23", "09:05"),
                  closed=at("2026-11-24", "15:00"))
    l5 = _line(conn, rb6, 1, r_hotel_tc, "住宿费", "铜川住宿两晚", "self", "郑凯",
               50000, 50000, 0, "approved", at("2026-11-23", "09:10"), at("2026-11-23", "09:20"),
               recognized=50000, verified_by=chen, verified_at=at("2026-11-23", "09:20"),
               note="两晚住宿与行程一致，认定 500.00 元。", ss="2026-11-20", se="2026-11-22",
               basis="酒店账单两晚明细")
    l6 = _line(conn, rb6, 2, r_taxi_tc, "交通费", "铜川现场打车", "self", "郑凯",
               30000, 30000, 0, "approved", at("2026-11-23", "09:15"), at("2026-11-23", "09:40"),
               recognized=30000, verified_by=chen, verified_at=at("2026-11-23", "09:40"),
               note="交通票据与行程对应，认定 300.00 元。", ss="2026-11-21", se="2026-11-21",
               basis="票据日期对应现场复核")
    _ledger(conn, "SEED-LINE-L5", at("2026-11-23", "09:20"), [
        (L.ACCOUNT_EXPENSE, "debit", 50000, "expense_line", l5, "铜川住宿费用认定 500.00"),
        (L.sub(L.ACCOUNT_PAYABLE, zheng), "credit", 50000, "expense_line", l5, "应付郑凯报销款"),
    ])
    _ledger(conn, "SEED-LINE-L6", at("2026-11-23", "09:40"), [
        (L.ACCOUNT_EXPENSE, "debit", 30000, "expense_line", l6, "铜川交通费用认定 300.00"),
        (L.sub(L.ACCOUNT_PAYABLE, zheng), "credit", 30000, "expense_line", l6, "应付郑凯报销款"),
    ])
    stl6 = _settlement(conn, "STL-2026-1120-TC", rb6, t6, zheng, ln6, 80000, 60000, 60000, 20000, 0,
                       "completed", at("2026-11-23", "10:00"), chen, completed=at("2026-11-24", "11:00"))
    _ledger(conn, "SEED-STL-OFF6", at("2026-11-23", "10:00"), [
        (L.sub(L.ACCOUNT_PAYABLE, zheng), "debit", 60000, "settlement", stl6, "轧差抵郑凯借款 600.00"),
        (L.sub(L.ACCOUNT_LOAN_RECV, zheng), "credit", 60000, "settlement", stl6, "借款被报销抵偿 600.00"),
    ])
    p_net6 = _payment(conn, "PAY-2026-1120-NET", "out", "net_settlement", zheng, 20000, "succeeded",
                      at("2026-11-23", "10:00"), at("2026-11-24", "11:00"),
                      account=f"模拟银行·农行储蓄卡 ****{1000 + zheng:04d}（郑凯）",
                      gw="GW20261124110000NET6", loan=ln6, report=rb6, settlement=stl6,
                      created_by=chen, executed_by=wang, executed_at=at("2026-11-24", "10:58"),
                      settled_at=at("2026-11-24", "11:00"))
    _ledger(conn, "SEED-PAY-NET6", at("2026-11-24", "11:00"), [
        (L.sub(L.ACCOUNT_PAYABLE, zheng), "debit", 20000, "settlement", stl6, "净额付款 200.00"),
        (L.ACCOUNT_CASH, "credit", 20000, "payment", p_net6, "支付净额 PAY-2026-1120-NET"),
    ])
    conn.execute("UPDATE loans SET status='closed' WHERE id=?", (ln6,))
    audit(conn, actor_id=chen, actor_name="陈静", action="report.close",
          entity_type="report", entity_id=rb6,
          detail={"code": "RB-2026-1120-TC", "note": "费用/借款/现金均结清，首次关单"},
          at=at("2026-11-24", "15:00"))

    # ================================================================
    # 退改签子系统种子：虚构票务端 9 张票 + 标准演算案例 + 全部异常基线
    # ================================================================
    from .seed_tickets import seed_ticket_cases
    seed_ticket_cases(conn, _uid)

    conn.execute("INSERT INTO app_meta (key,value) VALUES ('seed_version',?)", (SEED_VERSION,))
    conn.commit()
