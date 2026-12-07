"""管理员：人员列表、组织变更、演示数据重置、演示剧本动作。"""
from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends

from ..db import get_db
from ..deps import current_user, require_roles
from ..seed import reset_demo, SEED_VERSION
from ..demo_actions import run_action
from ..serializers import user_brief
from .. import services
from ..schemas import OrgChangeIn, DemoActionIn

router = APIRouter(prefix="/api", tags=["admin-demo"])

ADMIN = require_roles("admin")


@router.get("/users")
def list_users(user: sqlite3.Row = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    # 经理需要看到本部门人员以便组织管理/审批；其余角色按范围返回
    if user["role"] == "employee":
        return {"users": [user_brief(user)]}
    rows = conn.execute("SELECT * FROM users WHERE active=1 ORDER BY id").fetchall()
    return {"users": [user_brief(r) for r in rows]}


@router.get("/org-changes")
def org_changes(user: sqlite3.Row = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    rows = conn.execute(
        """SELECT c.*, e.name AS employee_name, o.name AS old_manager_name,
                  n.name AS new_manager_name, a.name AS changed_by_name
           FROM org_changes c
           JOIN users e ON e.id=c.employee_id
           LEFT JOIN users o ON o.id=c.old_manager_id
           JOIN users n ON n.id=c.new_manager_id
           LEFT JOIN users a ON a.id=c.changed_by
           ORDER BY c.id DESC"""
    ).fetchall()
    return {"changes": [dict(r) for r in rows]}


@router.post("/admin/org-change")
def org_change(body: OrgChangeIn, user: sqlite3.Row = Depends(ADMIN),
              conn: sqlite3.Connection = Depends(get_db)):
    res = services.change_manager(conn, user, body.employee_id, body.new_manager_id, body.reason)
    rows = conn.execute("SELECT * FROM users ORDER BY id").fetchall()
    return {"change": res, "users": [user_brief(r) for r in rows]}


@router.post("/demo/reset")
def demo_reset(user: sqlite3.Row = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_db)):
    reset_demo(conn)
    counts = {}
    for t in ("users", "trips", "receipts", "reports", "expense_lines", "loans",
              "settlements", "payment_orders", "adjustments", "ledger_entries", "audit_logs",
              "ticket_tickets", "ticket_segments", "ticket_quotes", "ticket_changes",
              "ticket_ops", "ticket_refunds", "ticket_todos"):
        counts[t] = conn.execute(f"SELECT COUNT(*) c FROM {t}").fetchone()["c"]
    return {"ok": True, "seed_version": SEED_VERSION, "counts": counts}


@router.post("/demo/action")
def demo_action(body: DemoActionIn, user: sqlite3.Row = Depends(current_user),
               conn: sqlite3.Connection = Depends(get_db)):
    # 演示动作以当前登录身份执行；其中需要管理员/经理/财务/出纳身份的步骤由动作内部
    # 直接取对应用户行调用领域服务（本地模拟控制台，仅演示环境）。
    result = run_action(conn, user, body.key)
    return {"ok": True, "result": result}
