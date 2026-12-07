"""SQLite 连接与 schema。所有金额列为 INTEGER，单位：人民币分。"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = BASE_DIR / "data" / "app.db"


def db_path() -> Path:
    p = Path(os.environ.get("APP_DB_PATH", str(DEFAULT_DB_PATH)))
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


SCHEMA_SQL = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS app_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('employee','manager','finance','cashier','admin')),
    department TEXT NOT NULL DEFAULT '',
    manager_id INTEGER REFERENCES users(id),
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS org_changes (
    id INTEGER PRIMARY KEY,
    employee_id INTEGER NOT NULL REFERENCES users(id),
    old_manager_id INTEGER REFERENCES users(id),
    new_manager_id INTEGER NOT NULL REFERENCES users(id),
    reason TEXT NOT NULL DEFAULT '',
    changed_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    last_seen TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trips (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    employee_id INTEGER NOT NULL REFERENCES users(id),
    purpose TEXT NOT NULL,
    destinations TEXT NOT NULL DEFAULT '[]',
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK(status IN ('draft','submitted','approved','rejected','cancelled','completed')),
    scope_note TEXT NOT NULL DEFAULT '',
    approved_scope_json TEXT NOT NULL DEFAULT '{}',
    submitted_manager_id INTEGER REFERENCES users(id),
    submitted_at TEXT,
    approved_by INTEGER REFERENCES users(id),
    approved_at TEXT,
    approve_note TEXT NOT NULL DEFAULT '',
    rejected_by INTEGER REFERENCES users(id),
    rejected_at TEXT,
    reject_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_trips_employee ON trips(employee_id);
CREATE INDEX IF NOT EXISTS idx_trips_status ON trips(status);

CREATE TABLE IF NOT EXISTS receipts (
    id INTEGER PRIMARY KEY,
    receipt_no TEXT NOT NULL,
    issuer TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'other',
    title TEXT NOT NULL DEFAULT '',
    total_cents INTEGER NOT NULL CHECK(total_cents >= 0),
    currency TEXT NOT NULL DEFAULT 'CNY',
    service_start TEXT,
    service_end TEXT,
    period_evidence TEXT NOT NULL DEFAULT '',
    file_name TEXT NOT NULL DEFAULT '',
    file_aliases TEXT NOT NULL DEFAULT '[]',
    content_sha256 TEXT NOT NULL DEFAULT '',
    sample_json TEXT NOT NULL DEFAULT '{}',
    registered_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE(receipt_no, issuer)
);
CREATE INDEX IF NOT EXISTS idx_receipts_hash ON receipts(content_sha256);

CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    employee_id INTEGER NOT NULL REFERENCES users(id),
    trip_id INTEGER NOT NULL REFERENCES trips(id),
    title TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK(status IN ('draft','submitted','needs_supplement','verified','settling','settled','closed','cancelled')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    submitted_at TEXT,
    closed_at TEXT,
    reopen_count INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_reports_employee ON reports(employee_id);
CREATE INDEX IF NOT EXISTS idx_reports_trip ON reports(trip_id);

CREATE TABLE IF NOT EXISTS expense_lines (
    id INTEGER PRIMARY KEY,
    report_id INTEGER NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL DEFAULT 1,
    receipt_id INTEGER NOT NULL REFERENCES receipts(id),
    category TEXT NOT NULL DEFAULT '其他',
    description TEXT NOT NULL DEFAULT '',
    payer_type TEXT NOT NULL DEFAULT 'self'
        CHECK(payer_type IN ('self','company','third_party')),
    payer_name TEXT NOT NULL DEFAULT '',
    paid_cents INTEGER NOT NULL CHECK(paid_cents >= 0),
    business_cents INTEGER NOT NULL DEFAULT 0 CHECK(business_cents >= 0),
    private_cents INTEGER NOT NULL DEFAULT 0 CHECK(private_cents >= 0),
    service_start TEXT,
    service_end TEXT,
    period_basis TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK(status IN ('draft','submitted','approved','returned','rejected','denied','cancelled')),
    recognized_cents INTEGER,
    verify_note TEXT NOT NULL DEFAULT '',
    verified_by INTEGER REFERENCES users(id),
    verified_at TEXT,
    supplement_request TEXT NOT NULL DEFAULT '',
    supplement_evidence TEXT NOT NULL DEFAULT '',
    supplement_file TEXT NOT NULL DEFAULT '',
    returned_at TEXT,
    return_count INTEGER NOT NULL DEFAULT 0,
    denied_reason TEXT NOT NULL DEFAULT '',
    denied_by INTEGER REFERENCES users(id),
    denied_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lines_report ON expense_lines(report_id);
-- 一张票据在“有效占用”状态下只能被一条费用行认领（硬约束兜底；服务层另有完整占用判定）
CREATE UNIQUE INDEX IF NOT EXISTS ux_lines_receipt_active
    ON expense_lines(receipt_id)
    WHERE status IN ('draft','submitted','approved','returned');

CREATE TABLE IF NOT EXISTS loans (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    trip_id INTEGER NOT NULL REFERENCES trips(id),
    employee_id INTEGER NOT NULL REFERENCES users(id),
    requested_cents INTEGER NOT NULL CHECK(requested_cents > 0),
    approved_cents INTEGER,
    status TEXT NOT NULL DEFAULT 'submitted'
        CHECK(status IN ('submitted','approved','disbursed','settled','closed','rejected','cancelled')),
    reason TEXT NOT NULL DEFAULT '',
    submitted_at TEXT NOT NULL,
    approved_by INTEGER REFERENCES users(id),
    approved_at TEXT,
    approve_note TEXT NOT NULL DEFAULT '',
    rejected_by INTEGER REFERENCES users(id),
    rejected_at TEXT,
    reject_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_loans_employee ON loans(employee_id);
CREATE INDEX IF NOT EXISTS idx_loans_trip ON loans(trip_id);

CREATE TABLE IF NOT EXISTS settlements (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    report_id INTEGER NOT NULL UNIQUE REFERENCES reports(id),
    trip_id INTEGER NOT NULL REFERENCES trips(id),
    employee_id INTEGER NOT NULL REFERENCES users(id),
    loan_id INTEGER NOT NULL REFERENCES loans(id),
    recognized_total_cents INTEGER NOT NULL,
    loan_balance_cents INTEGER NOT NULL,
    offset_cents INTEGER NOT NULL,
    net_payable_cents INTEGER NOT NULL,
    repayment_due_cents INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'open'
        CHECK(status IN ('open','awaiting_payment','awaiting_repayment','completed')),
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS adjustments (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    report_id INTEGER NOT NULL REFERENCES reports(id),
    line_id INTEGER REFERENCES expense_lines(id),
    employee_id INTEGER NOT NULL REFERENCES users(id),
    amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
    kind TEXT NOT NULL DEFAULT 'recovery',
    reason TEXT NOT NULL,
    evidence TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open'
        CHECK(status IN ('open','partially_repaid','repaid')),
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL,
    repaid_cents INTEGER NOT NULL DEFAULT 0,
    resolved_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_adjustments_report ON adjustments(report_id);
CREATE INDEX IF NOT EXISTS idx_adjustments_employee ON adjustments(employee_id);

CREATE TABLE IF NOT EXISTS payment_orders (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    direction TEXT NOT NULL CHECK(direction IN ('out','in')),
    kind TEXT NOT NULL CHECK(kind IN ('loan_disbursement','net_settlement','repayment','recovery_repayment','ticket_topup')),
    employee_id INTEGER NOT NULL REFERENCES users(id),
    amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending','succeeded','failed','unknown')),
    account_label TEXT NOT NULL DEFAULT '',
    receipt_ref TEXT NOT NULL DEFAULT '',
    sim_script TEXT NOT NULL DEFAULT 'normal',
    sim_step INTEGER NOT NULL DEFAULT 0,
    query_count INTEGER NOT NULL DEFAULT 0,
    gateway_ref TEXT NOT NULL DEFAULT '',
    fail_reason TEXT NOT NULL DEFAULT '',
    loan_id INTEGER REFERENCES loans(id),
    report_id INTEGER REFERENCES reports(id),
    settlement_id INTEGER REFERENCES settlements(id),
    adjustment_id INTEGER REFERENCES adjustments(id),
    ticket_change_id INTEGER,
    created_by INTEGER REFERENCES users(id),
    executed_by INTEGER REFERENCES users(id),
    executed_at TEXT,
    settled_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_payments_status ON payment_orders(status);
CREATE INDEX IF NOT EXISTS idx_payments_loan ON payment_orders(loan_id);
CREATE INDEX IF NOT EXISTS idx_payments_settlement ON payment_orders(settlement_id);
CREATE INDEX IF NOT EXISTS idx_payments_adjustment ON payment_orders(adjustment_id);

CREATE TABLE IF NOT EXISTS ledger_entries (
    id INTEGER PRIMARY KEY,
    event_key TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    account TEXT NOT NULL,
    direction TEXT NOT NULL CHECK(direction IN ('debit','credit')),
    amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
    ref_type TEXT NOT NULL DEFAULT '',
    ref_id INTEGER,
    memo TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ledger_account ON ledger_entries(account);
CREATE INDEX IF NOT EXISTS idx_ledger_event ON ledger_entries(event_key);
CREATE INDEX IF NOT EXISTS idx_ledger_time ON ledger_entries(occurred_at, id);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY,
    actor_id INTEGER REFERENCES users(id),
    actor_name TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL DEFAULT '',
    entity_id TEXT NOT NULL DEFAULT '',
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_time ON audit_logs(created_at);

-- ================================================================
-- 差旅票证退改签子系统（本地虚构票务端 HJ-TICKET，不连接真实航空/铁路）
-- ================================================================

-- 票务端票证：稳定票号、自然人旅客、服务日期路线、可用区段、当前有效状态
CREATE TABLE IF NOT EXISTS ticket_tickets (
    id INTEGER PRIMARY KEY,
    ticket_no TEXT NOT NULL UNIQUE,
    provider TEXT NOT NULL DEFAULT 'HJ-TICKET',
    kind TEXT NOT NULL DEFAULT 'train' CHECK(kind IN ('train','flight','bus','other')),
    title TEXT NOT NULL DEFAULT '',
    passenger_name TEXT NOT NULL,
    passenger_id_no TEXT NOT NULL DEFAULT '',
    employee_id INTEGER REFERENCES users(id),
    status TEXT NOT NULL DEFAULT 'valid'
        CHECK(status IN ('valid','partial_used','used','changed_superseded','refunded','partially_refunded','void')),
    currency TEXT NOT NULL DEFAULT 'CNY',
    face_total_cents INTEGER NOT NULL DEFAULT 0 CHECK(face_total_cents >= 0),
    paid_cents INTEGER NOT NULL DEFAULT 0 CHECK(paid_cents >= 0),
    payer_card_label TEXT NOT NULL DEFAULT '',
    purchase_ref TEXT NOT NULL DEFAULT '',
    purchased_at TEXT,
    remark TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tt_passenger ON ticket_tickets(passenger_name);
CREATE INDEX IF NOT EXISTS idx_tt_employee ON ticket_tickets(employee_id);
CREATE INDEX IF NOT EXISTS idx_tt_status ON ticket_tickets(status);

-- 票证可用区段（去程已使用事实不删除；改期/退票只能针对 available 区段）
CREATE TABLE IF NOT EXISTS ticket_segments (
    id INTEGER PRIMARY KEY,
    ticket_id INTEGER NOT NULL REFERENCES ticket_tickets(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL DEFAULT 1,
    service_date TEXT NOT NULL,
    from_station TEXT NOT NULL,
    to_station TEXT NOT NULL,
    carrier_no TEXT NOT NULL DEFAULT '',
    price_cents INTEGER NOT NULL CHECK(price_cents >= 0),
    scope_hint TEXT NOT NULL DEFAULT 'business' CHECK(scope_hint IN ('business','private')),
    status TEXT NOT NULL DEFAULT 'available'
        CHECK(status IN ('available','used','refunded','changed')),
    used_at TEXT,
    UNIQUE(ticket_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_ts_ticket ON ticket_segments(ticket_id);

-- 报价单（报价包：同一批改程两种执行协议的完整演算；有有效期，过期必须重新报价）
CREATE TABLE IF NOT EXISTS ticket_quotes (
    id INTEGER PRIMARY KEY,
    quote_no TEXT NOT NULL UNIQUE,
    ticket_id INTEGER NOT NULL REFERENCES ticket_tickets(id),
    target_json TEXT NOT NULL DEFAULT '{}',
    operated_segment_ids_json TEXT NOT NULL DEFAULT '[]',
    old_base_cents INTEGER NOT NULL DEFAULT 0,
    refund_fee_rate_bp INTEGER NOT NULL DEFAULT 1000,
    refund_fee_cents INTEGER NOT NULL DEFAULT 0,
    refund_net_cents INTEGER NOT NULL DEFAULT 0,
    business_standard_cents INTEGER NOT NULL DEFAULT 0,
    business_promo_cents INTEGER NOT NULL DEFAULT 0,
    private_cents INTEGER NOT NULL DEFAULT 0,
    atomic_change_fee_cents INTEGER NOT NULL DEFAULT 0,
    atomic_topup_cents INTEGER NOT NULL DEFAULT 0,
    buy_advance_cents INTEGER NOT NULL DEFAULT 0,
    buy_net_add_cents INTEGER NOT NULL DEFAULT 0,
    expires_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','used','expired')),
    sim_script TEXT NOT NULL DEFAULT 'normal',
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tq_ticket ON ticket_quotes(ticket_id);
CREATE INDEX IF NOT EXISTS idx_tq_status ON ticket_quotes(status);

-- 改程申请主单：员工发起 → 经理追加批准（明确旅客/行程目标/上限）→ 财务核原票资金
-- → 选定协议真实执行 → 资金差额 → 关单；关联原报销单与改程追加报销单
CREATE TABLE IF NOT EXISTS ticket_changes (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    employee_id INTEGER NOT NULL REFERENCES users(id),
    old_ticket_id INTEGER NOT NULL REFERENCES ticket_tickets(id),
    original_report_id INTEGER REFERENCES reports(id),
    original_line_id INTEGER REFERENCES expense_lines(id),
    change_trip_id INTEGER REFERENCES trips(id),
    change_report_id INTEGER REFERENCES reports(id),
    quote_id INTEGER REFERENCES ticket_quotes(id),
    quote_snapshot_json TEXT NOT NULL DEFAULT '{}',
    reason TEXT NOT NULL,
    target_json TEXT NOT NULL DEFAULT '{}',
    passenger_name TEXT NOT NULL,
    operated_segment_ids_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'submitted' CHECK(status IN (
        'submitted','manager_rejected','manager_approved','finance_verified','executing',
        'op_rejected','atomic_done','new_issued','refund_tracking','dual_tickets','dual_kept',
        'funds_pending','funds_settled','completed','cancelled')),
    protocol TEXT CHECK(protocol IN ('atomic_swap','buy_refund')),
    exec_stage TEXT NOT NULL DEFAULT '',
    manager_scope_json TEXT NOT NULL DEFAULT '{}',
    max_additional_cents INTEGER,
    manager_note TEXT NOT NULL DEFAULT '',
    approved_by INTEGER REFERENCES users(id),
    approved_at TEXT,
    rejected_by INTEGER REFERENCES users(id),
    rejected_at TEXT,
    reject_reason TEXT NOT NULL DEFAULT '',
    finance_note TEXT NOT NULL DEFAULT '',
    finance_check_json TEXT NOT NULL DEFAULT '{}',
    verified_by INTEGER REFERENCES users(id),
    verified_at TEXT,
    new_ticket_id INTEGER REFERENCES ticket_tickets(id),
    atomic_op_id INTEGER,
    issue_op_id INTEGER,
    refund_id INTEGER,
    topup_payment_id INTEGER REFERENCES payment_orders(id),
    old_base_cents INTEGER NOT NULL DEFAULT 0,
    expected_refund_cents INTEGER NOT NULL DEFAULT 0,
    confirmed_refund_cents INTEGER NOT NULL DEFAULT 0,
    net_additional_cents INTEGER NOT NULL DEFAULT 0,
    private_bear_cents INTEGER NOT NULL DEFAULT 0,
    employee_advance_cents INTEGER NOT NULL DEFAULT 0,
    cap_check_json TEXT NOT NULL DEFAULT '{}',
    closure_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    closed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_tc_employee ON ticket_changes(employee_id);
CREATE INDEX IF NOT EXISTS idx_tc_status ON ticket_changes(status);
CREATE INDEX IF NOT EXISTS idx_tc_old_ticket ON ticket_changes(old_ticket_id);
-- 同一旧票存在未终结改程时，禁止第二个改程（两人/重复同时改同票的数据库级兜底）
CREATE UNIQUE INDEX IF NOT EXISTS ux_ticket_change_active
    ON ticket_changes(old_ticket_id)
    WHERE status NOT IN ('completed','cancelled','manager_rejected');

-- 票务端操作流水：报价/出票/换票/退票/查询，操作号稳定，未知只查同一操作
CREATE TABLE IF NOT EXISTS ticket_ops (
    id INTEGER PRIMARY KEY,
    op_no TEXT NOT NULL UNIQUE,
    op_type TEXT NOT NULL CHECK(op_type IN ('quote','issue','atomic_change','refund','query')),
    change_id INTEGER REFERENCES ticket_changes(id),
    ticket_id INTEGER REFERENCES ticket_tickets(id),
    new_ticket_id INTEGER REFERENCES ticket_tickets(id),
    refund_id INTEGER,
    request_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending','succeeded','rejected','unknown','failed')),
    sim_script TEXT NOT NULL DEFAULT 'normal',
    sim_step INTEGER NOT NULL DEFAULT 0,
    query_count INTEGER NOT NULL DEFAULT 0,
    amount_cents INTEGER NOT NULL DEFAULT 0,
    fee_cents INTEGER NOT NULL DEFAULT 0,
    receipt_ref TEXT NOT NULL DEFAULT '',
    gateway_ref TEXT NOT NULL DEFAULT '',
    fail_reason TEXT NOT NULL DEFAULT '',
    applied_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_top_change ON ticket_ops(change_id);
CREATE INDEX IF NOT EXISTS idx_top_status ON ticket_ops(status);

-- 原票退款追踪：退款号稳定；应退≠已回款，未知/失败都保留追踪与责任
CREATE TABLE IF NOT EXISTS ticket_refunds (
    id INTEGER PRIMARY KEY,
    refund_no TEXT NOT NULL UNIQUE,
    change_id INTEGER REFERENCES ticket_changes(id),
    ticket_id INTEGER NOT NULL REFERENCES ticket_tickets(id),
    segment_ids_json TEXT NOT NULL DEFAULT '[]',
    gross_cents INTEGER NOT NULL DEFAULT 0,
    fee_cents INTEGER NOT NULL DEFAULT 0,
    net_cents INTEGER NOT NULL DEFAULT 0,
    confirmed_cents INTEGER NOT NULL DEFAULT 0,
    target_account TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending','succeeded','unknown','rejected','failed')),
    sim_script TEXT NOT NULL DEFAULT 'normal',
    sim_step INTEGER NOT NULL DEFAULT 0,
    query_count INTEGER NOT NULL DEFAULT 0,
    op_id INTEGER REFERENCES ticket_ops(id),
    receipt_ref TEXT NOT NULL DEFAULT '',
    gateway_ref TEXT NOT NULL DEFAULT '',
    fail_reason TEXT NOT NULL DEFAULT '',
    attempt INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    confirmed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_trf_change ON ticket_refunds(change_id);
CREATE INDEX IF NOT EXISTS idx_trf_status ON ticket_refunds(status);

-- 责任待办：退款追号、出票回执核对、双票处置、报价重核等
CREATE TABLE IF NOT EXISTS ticket_todos (
    id INTEGER PRIMARY KEY,
    change_id INTEGER NOT NULL REFERENCES ticket_changes(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    assignee_role TEXT NOT NULL DEFAULT 'finance',
    assignee_id INTEGER REFERENCES users(id),
    status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','done','cancelled')),
    anchor_ref TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    resolved_by INTEGER REFERENCES users(id),
    resolve_note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_ttodo_change ON ticket_todos(change_id);
CREATE INDEX IF NOT EXISTS idx_ttodo_status ON ticket_todos(status);
"""


def connect(db_file: Path | str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_file or db_path()), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_SQL)
    _migrate(conn)
    conn.commit()


def _migrate(conn: sqlite3.Connection) -> None:
    """对旧版数据库做幂等小迁移（新库 schema 已含全部列，这里只补历史库）。"""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(payment_orders)").fetchall()}
    if cols and "ticket_change_id" not in cols:
        conn.execute("ALTER TABLE payment_orders ADD COLUMN ticket_change_id INTEGER")


def get_db():
    """FastAPI 依赖：每请求一个连接。"""
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
