# -*- coding: utf-8 -*-
"""宝石切磨鉴证台 · 切向规划（宝石切磨主链；GF-F01 点收闸 + 争用占用）。"""
from __future__ import annotations

import sqlite3
from typing import Any

from db import audit, connect, now_iso


def list_items(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM cut_plan ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def get_item(item_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM cut_plan WHERE id=?", (item_id,)).fetchone()
    return dict(r) if r else None


def board() -> dict[str, Any]:
    """切向读集合分轨（待点收芯片 / 正式规划 / 试切 / 影子旁路），委托 gem_gate。"""
    from services import gem_gate
    return gem_gate.plan_board()


def create_item(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    data = dict(payload or {})
    data.setdefault("status", '试切')
    data.setdefault("note", '')
    data.setdefault("actor", 'system')
    if data.get("plan_no") in (None, ""):
        raise ValueError("plan_no不能为空")
    if data.get("stone_no") in (None, ""):
        raise ValueError("stone_no不能为空")
    if data.get("cut_style") in (None, ""):
        raise ValueError("cut_style不能为空")
    if data.get("status") in (None, ""):
        raise ValueError("status不能为空")

    data["created_at"] = now_iso()
    data["updated_at"] = now_iso()
    data["actor"] = actor or data.get("actor") or "system"
    cols = ['plan_no', 'stone_no', 'cut_style', 'status', 'note', 'actor', 'created_at', 'updated_at']
    values = [data.get(c) for c in cols]
    ph = ", ".join("?" for _ in cols)

    stone_no = str(data["stone_no"])
    plan_no = str(data["plan_no"])

    # 延迟导入：服务间依赖方向为 plan_svc → stone_svc（点收态）/ gem_gate（锁与闸），
    # 避免包初始化期的任何循环导入。
    from services import gem_gate, stone_svc

    # 争用锁位：同一石号的立规划写口串行；锁内复核点收态并完成占用+插入同事务。
    with gem_gate.plan_admission(stone_no):
        lamp = stone_svc.plan_gate_lamp(stone_no)
        if not lamp.get("plan_allowed"):
            reason = lamp.get("reason") or f"原石 {stone_no} 未点收，禁立切向规划"
            try:
                audit("cut_plan", None, "gate_reject", reason, str(actor or "system"))
            except Exception:  # 审计失败不得掩盖闸口拒绝
                pass
            raise gem_gate.PlanGateError(reason, code="PENDING_RECEIPT", stone_no=stone_no)

        item_id: int | None = None
        try:
            with connect() as conn:
                # 占用登记与规划行同一事务：plan_occupancy.stone_no 主键是
                # 跨线程/跨进程的最终互斥，保证同窗双写只落一份。
                conn.execute(
                    "INSERT INTO plan_occupancy(stone_no, plan_no, actor, created_at)"
                    " VALUES (?,?,?,?)",
                    (stone_no, plan_no, str(data["actor"]), data["created_at"]),
                )
                cur = conn.execute(
                    "INSERT INTO cut_plan (" + ", ".join(cols) + ") VALUES (" + ph + ")",
                    values,
                )
                conn.commit()
                item_id = int(cur.lastrowid)
        except sqlite3.IntegrityError as exc:
            existing_occ: dict[str, Any] | None = None
            existing_plan_no: str | None = None
            with connect() as conn2:
                row = conn2.execute(
                    "SELECT plan_no, actor FROM plan_occupancy WHERE stone_no=?", (stone_no,)
                ).fetchone()
                if row:
                    existing_occ = dict(row)
                row2 = conn2.execute(
                    "SELECT plan_no FROM cut_plan WHERE plan_no=?", (plan_no,)
                ).fetchone()
                if row2:
                    existing_plan_no = str(row2["plan_no"])

            if existing_occ is not None:
                reason = (
                    f"原石 {stone_no} 已被规划 {existing_occ.get('plan_no')} 占用"
                    f"（登记人 {existing_occ.get('actor') or 'system'}）；"
                    f"同一石号同窗双写只落一份，本次规划 {plan_no} 拒绝写入"
                )
                try:
                    audit("cut_plan", None, "gate_reject", reason, str(actor or "system"))
                except Exception:
                    pass
                raise gem_gate.PlanGateError(
                    reason, code="PLAN_OCCUPIED", stone_no=stone_no
                ) from exc
            if existing_plan_no is not None:
                reason = f"规划号 {plan_no} 已存在，不得重复立规划"
                try:
                    audit("cut_plan", None, "gate_reject", reason, str(actor or "system"))
                except Exception:
                    pass
                raise ValueError(reason) from exc
            raise

    audit("cut_plan", item_id, "create", "切向规划写入", actor)
    item = get_item(item_id or -1)
    if not item:
        raise ValueError("写入后读取失败")
    return item


def update_status(item_id: int, status: str, actor: str) -> dict[str, Any]:
    if not status:
        raise ValueError("状态不能为空")
    from services.policy import transition_note, validate_status
    validate_status("cut_plan", status)
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    with connect() as conn:
        conn.execute(
            "UPDATE cut_plan SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), item_id),
        )
        conn.commit()
    audit("cut_plan", item_id, "status", transition_note("cut_plan", str(old.get("status")), status), actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    return item


def search_keyword(kw: str) -> list[dict[str, Any]]:
    kw = (kw or "").strip()
    rows = list_items(500)
    if not kw:
        return rows
    return [r for r in rows if kw in "|".join(str(v) for v in r.values())]


def summarize() -> dict[str, Any]:
    rows = list_items(500)
    by: dict[str, int] = {}
    for r in rows:
        st = str(r.get("status") or "未知")
        by[st] = by.get(st, 0) + 1
    return {"title": "切向规划", "total": len(rows), "by_status": by}


def page_bundle() -> dict[str, Any]:
    return {
        "service": "plan_svc.py",
        "title": "切向规划",
        "table": "cut_plan",
        "summary": summarize(),
        "note": (
            "切向规划写口只服务本工序；立规划前须核原石点收灯：待点收禁立，"
            "点收键读 stone_receipt_snapshot 已点收集合；同一石号按 gem_gate 锁位 + "
            "plan_occupancy 占用，同窗双写只落一份；分轨读集合见 /api/gem/plan-board。"
        ),
    }


def stone_snapshot(stone_no: str) -> dict[str, Any]:
    with connect() as conn:
        stone = conn.execute("SELECT * FROM stone_intake WHERE stone_no=? ORDER BY id DESC LIMIT 1", (stone_no,)).fetchone()
        plan = conn.execute("SELECT * FROM cut_plan WHERE stone_no=? ORDER BY id DESC LIMIT 1", (stone_no,)).fetchone()
        rough = conn.execute("SELECT * FROM rough_grind WHERE stone_no=? ORDER BY id DESC LIMIT 1", (stone_no,)).fetchone()
        facet = conn.execute("SELECT * FROM facet_cut WHERE stone_no=? ORDER BY id DESC LIMIT 1", (stone_no,)).fetchone()
        clarity = conn.execute("SELECT * FROM clarity_grade WHERE stone_no=? ORDER BY id DESC LIMIT 1", (stone_no,)).fetchone()
        carat = conn.execute("SELECT * FROM carat_weigh WHERE stone_no=? ORDER BY id DESC LIMIT 1", (stone_no,)).fetchone()
        mount = conn.execute("SELECT * FROM mount_issue WHERE stone_no=? ORDER BY id DESC LIMIT 1", (stone_no,)).fetchone()
        cert = conn.execute("SELECT * FROM cert_seal WHERE stone_no=? ORDER BY id DESC LIMIT 1", (stone_no,)).fetchone()
    return {
        "stone_no": stone_no,
        "stone": dict(stone) if stone else None,
        "plan": dict(plan) if plan else None,
        "rough": dict(rough) if rough else None,
        "facet": dict(facet) if facet else None,
        "clarity": dict(clarity) if clarity else None,
        "carat": dict(carat) if carat else None,
        "mount": dict(mount) if mount else None,
        "cert": dict(cert) if cert else None,
    }


def gem_check_01() -> str:
    """鉴证台值班核对 1：切向规划与邻工序对照。"""
    s = summarize()
    return '切向规划核对1 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_02() -> str:
    """鉴证台值班核对 2：切向规划与邻工序对照。"""
    s = summarize()
    return '切向规划核对2 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_03() -> str:
    """鉴证台值班核对 3：切向规划与邻工序对照。"""
    s = summarize()
    return '切向规划核对3 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_04() -> str:
    """鉴证台值班核对 4：切向规划与邻工序对照。"""
    s = summarize()
    return '切向规划核对4 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_05() -> str:
    """鉴证台值班核对 5：切向规划与邻工序对照。"""
    s = summarize()
    return '切向规划核对5 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_06() -> str:
    """鉴证台值班核对 6：切向规划与邻工序对照。"""
    s = summarize()
    return '切向规划核对6 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_07() -> str:
    """鉴证台值班核对 7：切向规划与邻工序对照。"""
    s = summarize()
    return '切向规划核对7 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_08() -> str:
    """鉴证台值班核对 8：切向规划与邻工序对照。"""
    s = summarize()
    return '切向规划核对8 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_09() -> str:
    """鉴证台值班核对 9：切向规划与邻工序对照。"""
    s = summarize()
    return '切向规划核对9 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_10() -> str:
    """鉴证台值班核对 10：切向规划与邻工序对照。"""
    s = summarize()
    return '切向规划核对10 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_11() -> str:
    """鉴证台值班核对 11：切向规划与邻工序对照。"""
    s = summarize()
    return '切向规划核对11 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_12() -> str:
    """鉴证台值班核对 12：切向规划与邻工序对照。"""
    s = summarize()
    return '切向规划核对12 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_13() -> str:
    """鉴证台值班核对 13：切向规划与邻工序对照。"""
    s = summarize()
    return '切向规划核对13 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_14() -> str:
    """鉴证台值班核对 14：切向规划与邻工序对照。"""
    s = summarize()
    return '切向规划核对14 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_15() -> str:
    """鉴证台值班核对 15：切向规划与邻工序对照。"""
    s = summarize()
    return '切向规划核对15 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_16() -> str:
    """鉴证台值班核对 16：切向规划与邻工序对照。"""
    s = summarize()
    return '切向规划核对16 total=' + str(s['total']) + ' by=' + str(s['by_status'])


def gem_bundle() -> list[str]:
    return [fn() for fn in [gem_check_01, gem_check_02, gem_check_03, gem_check_04, gem_check_05, gem_check_06, gem_check_07, gem_check_08, gem_check_09, gem_check_10, gem_check_11, gem_check_12, gem_check_13, gem_check_14, gem_check_15, gem_check_16]]
