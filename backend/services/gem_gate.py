# -*- coding: utf-8 -*-
"""琢链只读联检 + GF-F01 规划闸口（点收集合 / 争用锁位 / 账实对照 / 分轨读集合）。"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Any, Iterator

from db import connect


class PlanGateError(ValueError):
    """规划闸口拒绝（待点收禁立 / 占用冲突）；仍是 ValueError，API 层统一 400。"""

    def __init__(self, message: str, *, code: str = "PLAN_GATE_REJECTED", stone_no: str | None = None):
        super().__init__(message)
        self.code = code
        self.stone_no = stone_no


# ---------------------------------------------------------------------------
# 争用锁位：按石号的进程内准入锁。跨进程互斥由 plan_occupancy 主键 +
# cut_plan 同事务插入兜底（见 plan_svc.create_item）。
# ---------------------------------------------------------------------------
_lock_guard = threading.Lock()
_plan_locks: dict[str, threading.Lock] = {}


def plan_lock(stone_no: str) -> threading.Lock:
    """取（或建）某原石号专属的规划立约锁。"""
    key = str(stone_no)
    with _lock_guard:
        lk = _plan_locks.get(key)
        if lk is None:
            lk = threading.Lock()
            _plan_locks[key] = lk
        return lk


@contextmanager
def plan_admission(stone_no: str) -> Iterator[None]:
    """规划写口的按石号临界区：同窗双路在此串行，锁内再做点收态复核与占用落库。"""
    lk = plan_lock(stone_no)
    lk.acquire()
    try:
        yield
    finally:
        lk.release()


def _one(sql: str, args: tuple[Any, ...]) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute(sql, args).fetchone()
    return dict(r) if r else None


def latest_stone(stone_no: str):
    return _one("SELECT * FROM stone_intake WHERE stone_no=? ORDER BY id DESC LIMIT 1", (stone_no,))

def latest_plan(stone_no: str):
    return _one("SELECT * FROM cut_plan WHERE stone_no=? ORDER BY id DESC LIMIT 1", (stone_no,))

def latest_rough(stone_no: str):
    return _one("SELECT * FROM rough_grind WHERE stone_no=? ORDER BY id DESC LIMIT 1", (stone_no,))

def latest_facet(stone_no: str):
    return _one("SELECT * FROM facet_cut WHERE stone_no=? ORDER BY id DESC LIMIT 1", (stone_no,))

def latest_clarity(stone_no: str):
    return _one("SELECT * FROM clarity_grade WHERE stone_no=? ORDER BY id DESC LIMIT 1", (stone_no,))

def latest_carat(stone_no: str):
    return _one("SELECT * FROM carat_weigh WHERE stone_no=? ORDER BY id DESC LIMIT 1", (stone_no,))

def latest_mount(stone_no: str):
    return _one("SELECT * FROM mount_issue WHERE stone_no=? ORDER BY id DESC LIMIT 1", (stone_no,))

def latest_cert(stone_no: str):
    return _one("SELECT * FROM cert_seal WHERE stone_no=? ORDER BY id DESC LIMIT 1", (stone_no,))

def stone_ready(stone_no: str) -> bool:
    s = latest_stone(stone_no)
    return bool(s and s.get("status") == "已点收")

def plan_fixed(stone_no: str) -> bool:
    p = latest_plan(stone_no)
    return bool(p and p.get("status") == "正式切向")

def rough_done(stone_no: str) -> bool:
    r = latest_rough(stone_no)
    return bool(r and r.get("status") == "粗磨完工")

def facet_aligned(stone_no: str) -> bool:
    f = latest_facet(stone_no)
    return bool(f and f.get("status") == "精琢齐" and int(f.get("face_count") or 0) >= 52)

def clarity_pass(stone_no: str) -> bool:
    c = latest_clarity(stone_no)
    return bool(c and c.get("status") == "净度已过" and c.get("rank") in ("FL", "VVS", "VS", "SI"))

def carat_done(stone_no: str) -> bool:
    w = latest_carat(stone_no)
    return bool(w and w.get("status") == "已复称")

def mount_issued(stone_no: str) -> bool:
    m = latest_mount(stone_no)
    return bool(m and m.get("status") == "已出证")

def explain_blockers(stone_no: str) -> list[str]:
    reasons: list[str] = []
    s = latest_stone(stone_no)
    if not s:
        return ["原石号不存在"]
    if s.get("status") != "已点收":
        reasons.append("原石仍待点收")
    p = latest_plan(stone_no)
    if not p:
        reasons.append("尚无切向规划")
    elif p.get("status") != "正式切向":
        reasons.append("切向仍为试切")
    r = latest_rough(stone_no)
    if not r:
        reasons.append("尚无粗磨记录")
    elif r.get("status") == "待开磨":
        reasons.append("粗磨尚未开台")
    elif r.get("status") == "粗磨中":
        reasons.append("粗磨仍在进行")
    elif r.get("status") != "粗磨完工":
        reasons.append(f"粗磨状态异常：{r.get('status')}")
    f = latest_facet(stone_no)
    if not f:
        reasons.append("尚无精琢记录")
    elif f.get("status") == "精琢中":
        reasons.append("精琢仍未齐")
    elif f.get("status") != "精琢齐":
        reasons.append("精琢未齐")
    c = latest_clarity(stone_no)
    if not c:
        reasons.append("尚无净度鉴级")
    elif c.get("status") == "待鉴":
        reasons.append("净度仍待鉴")
    elif c.get("status") == "退琢":
        reasons.append("净度判为退琢")
    elif c.get("status") != "净度已过":
        reasons.append("净度未过")
    w = latest_carat(stone_no)
    if not w:
        reasons.append("尚无克拉复称")
    elif w.get("status") != "已复称":
        reasons.append("克拉未复称")
    m = latest_mount(stone_no)
    if not m:
        reasons.append("尚无镶托出证")
    elif m.get("status") != "已出证":
        reasons.append("镶托仍为草稿")
    return reasons

def can_seal_cert(stone_no: str) -> dict[str, Any]:
    blockers = explain_blockers(stone_no)
    return {"ok": not blockers, "blockers": blockers, "stone_no": stone_no}

def snapshot(stone_no: str) -> dict[str, Any]:
    return {
        "stone_no": stone_no,
        "stone": latest_stone(stone_no),
        "plan": latest_plan(stone_no),
        "rough": latest_rough(stone_no),
        "facet": latest_facet(stone_no),
        "clarity": latest_clarity(stone_no),
        "carat": latest_carat(stone_no),
        "mount": latest_mount(stone_no),
        "cert": latest_cert(stone_no),
        "flags": {
            "stone_ok": stone_ready(stone_no),
            "plan_ok": plan_fixed(stone_no),
            "rough_ok": rough_done(stone_no),
            "facet_ok": facet_aligned(stone_no),
            "clarity_ok": clarity_pass(stone_no),
            "carat_ok": carat_done(stone_no),
            "mount_ok": mount_issued(stone_no),
        },
        "blockers": explain_blockers(stone_no),
    }

def lab_overview() -> dict[str, Any]:
    with connect() as conn:
        stones = [dict(r) for r in conn.execute(
            "SELECT stone_no, status FROM stone_intake ORDER BY id DESC LIMIT 40"
        ).fetchall()]
        pending_rough = int(conn.execute(
            "SELECT COUNT(*) AS c FROM rough_grind WHERE status!='粗磨完工'"
        ).fetchone()["c"])
        draft_cert = int(conn.execute(
            "SELECT COUNT(*) AS c FROM cert_seal WHERE status='草稿证书'"
        ).fetchone()["c"])
        reject = int(conn.execute(
            "SELECT COUNT(*) AS c FROM clarity_grade WHERE status='退琢'"
        ).fetchone()["c"])
    risky = [
        {"stone_no": x["stone_no"], "blockers": explain_blockers(x["stone_no"])}
        for x in stones[:15]
        if explain_blockers(x["stone_no"])
    ]
    return {
        "stones": stones,
        "pending_rough": pending_rough,
        "draft_certs": draft_cert,
        "reject_clarity": reject,
        "risky": risky,
        "note": "总览只读；非纺织/渥堆字段。",
    }

def triage_queue(limit: int = 20) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = [str(r["stone_no"]) for r in conn.execute(
            "SELECT stone_no FROM stone_intake ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()]
    out: list[dict[str, Any]] = []
    for stone_no in rows:
        blockers = explain_blockers(stone_no)
        if blockers:
            out.append({"stone_no": stone_no, "blocker_count": len(blockers), "top": blockers[:3]})
    out.sort(key=lambda x: (-x["blocker_count"], x["stone_no"]))
    return out

def gem_report(stone_no: str) -> dict[str, Any]:
    return {
        "stone_no": stone_no,
        "snapshot": snapshot(stone_no),
        "seal": can_seal_cert(stone_no),
        "blockers": explain_blockers(stone_no),
    }


# ---------------------------------------------------------------------------
# GF-F01 闸口读模型：已点收集合 / 跨表账实对照 / 切向分轨芯片板
# ---------------------------------------------------------------------------
def received_collection() -> list[dict[str, Any]]:
    """规划簿改读的「已点收集合」：现行已点收 且 鉴证快照有点收键烙印。"""
    from services import stone_svc
    stone_svc.sync_receipt_registries()
    with connect() as conn:
        rows = conn.execute(
            "SELECT s.stone_no AS stone_no, s.status AS receipt_status,"
            " snap.receipt_key AS receipt_key, snap.stamped_at AS stamped_at"
            " FROM stone_intake s"
            " JOIN stone_receipt_snapshot snap ON snap.stone_no = s.stone_no"
            " WHERE s.status = '已点收' ORDER BY s.id"
        ).fetchall()
    return [dict(r) for r in rows]


def reconcile() -> dict[str, Any]:
    """跨表联查 · 同库账实对照：点收态 ↔ 快照 ↔ 规划行 ↔ 占用登记 ↔ 粗磨旁路凭证。"""
    from services import stone_svc
    stone_svc.sync_receipt_registries()

    violations: list[dict[str, Any]] = []
    with connect() as conn:
        stones = {str(r["stone_no"]): dict(r) for r in conn.execute("SELECT * FROM stone_intake").fetchall()}
        snaps = {str(r["stone_no"]): dict(r) for r in conn.execute("SELECT * FROM stone_receipt_snapshot").fetchall()}
        plans = [dict(r) for r in conn.execute("SELECT * FROM cut_plan ORDER BY id").fetchall()]
        occ = [dict(r) for r in conn.execute(
            "SELECT * FROM plan_occupancy ORDER BY created_at, stone_no"
        ).fetchall()]
        roughs = [dict(r) for r in conn.execute("SELECT * FROM rough_grind ORDER BY id").fetchall()]

    admitted = {
        no for no, s in stones.items()
        if str(s.get("status") or "") == "已点收" and no in snaps
    }

    # 1) 规划行落在未点收集合 —— ST-MOG-02 假绿/偷立的核心违例。
    for p in plans:
        no = str(p["stone_no"])
        if no not in admitted:
            cur = stones.get(no)
            cur_status = cur.get("status") if cur else None
            violations.append({
                "kind": "plan_on_pending_receipt",
                "severity": "bad" if p.get("status") == "正式切向" else "warn",
                "stone_no": no,
                "plan_no": p.get("plan_no"),
                "plan_status": p.get("status"),
                "current_receipt_status": cur_status,
                "detail": (
                    f"规划 {p.get('plan_no')}（{p.get('status')}）落在未点收集合 {no}"
                    f"（现行点收态={cur_status or '原石不存在'}），切向边与点收态对不上"
                ),
            })

    # 2) 占用登记与规划行账实；同石号多行 = 双写叠行。
    plan_nos_by_stone: dict[str, list[str]] = {}
    for p in plans:
        plan_nos_by_stone.setdefault(str(p["stone_no"]), []).append(str(p["plan_no"]))
    for o in occ:
        no = str(o["stone_no"])
        if str(o["plan_no"]) not in plan_nos_by_stone.get(no, []):
            violations.append({
                "kind": "occupancy_without_plan", "severity": "bad",
                "stone_no": no, "plan_no": o.get("plan_no"),
                "detail": f"占用登记 {no}->{o.get('plan_no')} 在 cut_plan 中找不到对应规划行",
            })
        if len(plan_nos_by_stone.get(no, [])) > 1:
            violations.append({
                "kind": "double_plan_rows", "severity": "bad",
                "stone_no": no, "plan_nos": plan_nos_by_stone[no],
                "detail": f"同一石号 {no} 叠了 {len(plan_nos_by_stone[no])} 条规划行，同窗双写未只落一份",
            })

    # 3) 粗磨台旁路凭证挂在未点收石上 —— 影子双轨分流的下游痕迹。
    for r in roughs:
        no = str(r["stone_no"])
        if no not in admitted:
            violations.append({
                "kind": "bypass_voucher_on_blocked_stone", "severity": "warn",
                "stone_no": no, "rough_no": r.get("rough_no"), "plan_no": r.get("plan_no"),
                "detail": (
                    f"粗磨旁路凭证 {r.get('rough_no')}（{r.get('status')}）挂在未点收石 {no}，"
                    "应随影子轨只读归档，不得回流现行正式链"
                ),
            })

    # 4) 现行已点收却缺快照烙印（正常 sync 会补；检出即口径破损）。
    for no, s in stones.items():
        if str(s.get("status") or "") == "已点收" and no not in snaps:
            violations.append({
                "kind": "receipt_snapshot_missing", "severity": "bad", "stone_no": no,
                "detail": f"原石 {no} 现行已点收，但鉴证快照表无点收键烙印",
            })

    return {
        "ok": not violations,
        "violations": violations,
        "counts": {
            "stones": len(stones), "snapshots": len(snaps), "plans": len(plans),
            "occupancy": len(occ), "roughs": len(roughs), "violations": len(violations),
        },
    }


def plan_board(limit: int = 200) -> dict[str, Any]:
    """切向读集合：把待点收原石与正式规划拆开成独立分轨，列表不得并成一行。

    - pending：待点收原石芯片（红灯 + 贴在芯片上的拒因，取自 stone_svc 点收灯/指纹册）；
    - formal：已点收石的「正式切向」现行规划芯片（绿灯）；
    - trial：已点收石的「试切」规划；
    - shadow：未点收石上已落的规划（含修复前偷立的正式行 / 旁路影子），只读归档对照；
    - occupancy：规划占用登记；reconcile：跨表账实对照。
    """
    from services import stone_svc
    lamps = {str(l["stone_no"]): l for l in stone_svc.receipt_lamps(limit)}
    with connect() as conn:
        plans = [dict(r) for r in conn.execute(
            "SELECT * FROM cut_plan ORDER BY id DESC LIMIT ?", (limit * 2,)
        ).fetchall()]
        occ = [dict(r) for r in conn.execute(
            "SELECT * FROM plan_occupancy ORDER BY created_at DESC, stone_no LIMIT ?", (limit,)
        ).fetchall()]

    pending: list[dict[str, Any]] = []
    formal: list[dict[str, Any]] = []
    trial: list[dict[str, Any]] = []
    shadow: list[dict[str, Any]] = []

    for lamp in lamps.values():
        if not lamp.get("plan_allowed"):
            pending.append(lamp)
    pending.sort(key=lambda x: str(x.get("stone_no")))

    for p in plans:
        no = str(p["stone_no"])
        lamp = lamps.get(no) or stone_svc.plan_gate_lamp(no)
        chip = {
            **p,
            "lamp": lamp.get("lamp"),
            "tone": lamp.get("tone"),
            "plan_allowed": bool(lamp.get("plan_allowed")),
            "reject_reason": "" if lamp.get("plan_allowed") else lamp.get("reason", ""),
        }
        if lamp.get("plan_allowed"):
            if p.get("status") == "正式切向":
                formal.append(chip)
            else:
                trial.append(chip)
        else:
            shadow.append(chip)

    return {
        "title": "切向规划读集合 · 待点收 / 正式规划 分轨",
        "rule": "待点收原石禁立切向规划；同一石号同窗双写只落一份；影子行入旁路轨只读归档。",
        "pending": pending,
        "formal": formal,
        "trial": trial,
        "shadow": shadow,
        "occupancy": occ,
        "reconcile": reconcile(),
    }


def self_check() -> dict[str, Any]:
    return {
        "helpers": [
            "stone_ready", "plan_fixed", "rough_done", "facet_aligned",
            "clarity_pass", "carat_done", "mount_issued", "explain_blockers", "can_seal_cert",
            "plan_lock", "plan_admission", "PlanGateError", "received_collection",
            "reconcile", "plan_board",
        ],
    }
