# -*- coding: utf-8 -*-
"""宝石切磨鉴证台 · 原石入库（GF-F01：点收键烙快照 · 点收对账灯）。"""
from __future__ import annotations

import hashlib
from typing import Any

from db import audit, connect, now_iso

PENDING_STATUS = "待点收"
RECEIVED_STATUS = "已点收"


def receipt_key_for(stone_no: str, status: str, stamp_moment: str, actor: str = "") -> str:
    """点收键：把石号 + 点收态 + 点收时刻 + 操作人烙成确定性指纹。"""
    raw = f"{stone_no}|{status}|{stamp_moment}|{actor}".encode("utf-8")
    return "rk_" + hashlib.sha256(raw).hexdigest()[:24]


def pending_fingerprint(stone: dict[str, Any]) -> str:
    """旁层待点收指纹册用的原石现状指纹。"""
    raw = "|".join(str(stone.get(k) or "") for k in
                    ("stone_no", "status", "origin", "updated_at", "actor")).encode("utf-8")
    return "fp_" + hashlib.sha256(raw).hexdigest()[:24]


def sync_receipt_registries() -> dict[str, int]:
    """点收口径落库（幂等）。

    * ``stone_receipt_snapshot``（鉴证快照表）：现行「已点收」原石的点收键只烙印一次，
      已存在则 ``INSERT OR IGNORE`` —— 表上触发器拒绝 UPDATE/DELETE，即「拒回刷」；
    * ``pending_receipt_fp``（旁层待点收指纹册）：旁层归档镜像，随原石现状 UPSERT，
      规划写口不读它作准入，切向读集合用它拆待点收芯片轨。
    """
    ts = now_iso()
    snapshot_rows = 0
    pending_rows = 0
    total = 0
    with connect() as conn:
        stones = [dict(r) for r in conn.execute("SELECT * FROM stone_intake ORDER BY id").fetchall()]
        for s in stones:
            total += 1
            if str(s.get("status") or "") == RECEIVED_STATUS:
                key = receipt_key_for(
                    str(s["stone_no"]), RECEIVED_STATUS,
                    str(s.get("updated_at") or ts), str(s.get("actor") or "system"),
                )
                cur = conn.execute(
                    "INSERT OR IGNORE INTO stone_receipt_snapshot("
                    "stone_no, receipt_status, receipt_key, stamp_actor, stamped_at, updated_at"
                    ") VALUES (?,?,?,?,?,?)",
                    (str(s["stone_no"]), RECEIVED_STATUS, key,
                     str(s.get("actor") or "system"), ts, str(s.get("updated_at") or ts)),
                )
                snapshot_rows += int(cur.rowcount or 0)
            conn.execute(
                "INSERT INTO pending_receipt_fp(stone_no, fp, receipt_status, origin, recorded_at, updated_at)"
                " VALUES (?,?,?,?,?,?)"
                " ON CONFLICT(stone_no) DO UPDATE SET"
                " fp=excluded.fp, receipt_status=excluded.receipt_status,"
                " origin=excluded.origin, updated_at=excluded.updated_at",
                (str(s["stone_no"]), pending_fingerprint(s),
                 str(s.get("status") or PENDING_STATUS), s.get("origin"), ts, ts),
            )
            if str(s.get("status") or "") == PENDING_STATUS:
                pending_rows += 1
        conn.commit()
    return {"stones": total, "snapshot_new_stamps": snapshot_rows, "pending_fp": pending_rows}


def plan_gate_lamp(stone_no: str, *, sync: bool = True) -> dict[str, Any]:
    """原石点收芯片 / 对账灯：规划席与对账共用的唯一点收态口径。

    绿灯（plan_allowed=True）必须同时满足：现行 stone_intake 状态为「已点收」
    且鉴证快照里有点收键烙印；其余一律红灯并附拒因。
    ``sync=False`` 仅供已先做过一次 ``sync_receipt_registries`` 的批量调用复用。
    """
    if sync:
        sync_receipt_registries()
    with connect() as conn:
        stone = conn.execute(
            "SELECT * FROM stone_intake WHERE stone_no=? ORDER BY id DESC LIMIT 1", (stone_no,)
        ).fetchone()
        snap = conn.execute(
            "SELECT * FROM stone_receipt_snapshot WHERE stone_no=?", (stone_no,)
        ).fetchone()
        fp = conn.execute(
            "SELECT * FROM pending_receipt_fp WHERE stone_no=?", (stone_no,)
        ).fetchone()

    fp_d = dict(fp) if fp else None
    if stone is None:
        return {
            "stone_no": stone_no, "exists": False, "stone_id": None,
            "receipt_status": None, "receipt_key": None, "stamped": False,
            "plan_allowed": False, "lamp": "unknown", "tone": "muted",
            "reason": f"原石号 {stone_no} 不存在，无点收态可核，禁立切向规划",
            "pending_fp": fp_d["fp"] if fp_d else None,
        }

    s = dict(stone)
    snap_d = dict(snap) if snap else None
    status = str(s.get("status") or "")
    stamped = bool(snap_d and snap_d.get("receipt_status") == RECEIVED_STATUS)
    base = {
        "stone_no": stone_no,
        "exists": True,
        "stone_id": s.get("id"),
        "receipt_status": status or None,
        "receipt_key": snap_d["receipt_key"] if snap_d else None,
        "stamped": stamped,
        "pending_fp": fp_d["fp"] if fp_d else None,
    }
    if status == RECEIVED_STATUS and stamped:
        return {
            **base,
            "plan_allowed": True,
            "lamp": "green",
            "tone": "ok",
            "reason": f"原石 {stone_no} 已点收，点收键 {snap_d['receipt_key']} 已烙鉴证快照，可立切向规划",
        }
    return {
        **base,
        "plan_allowed": False,
        "lamp": "red",
        "tone": "bad",
        "reason": (
            f"原石 {stone_no} 仍待点收（现行点收态={status or '未知'}），"
            "点收键未烙入鉴证快照；本闸禁立切向规划"
        ),
    }


def receipt_lamps(limit: int = 200) -> list[dict[str, Any]]:
    """原石页对账灯面板：每枚原石一颗灯（先统一同步一次口径册）。"""
    sync_receipt_registries()
    with connect() as conn:
        rows = conn.execute(
            "SELECT stone_no FROM stone_intake ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [plan_gate_lamp(str(r["stone_no"]), sync=False) for r in rows]


def list_items(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM stone_intake ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def get_item(item_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM stone_intake WHERE id=?", (item_id,)).fetchone()
    return dict(r) if r else None


def create_item(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    data = dict(payload or {})
    data.setdefault("status", PENDING_STATUS)
    data.setdefault("note", '')
    data.setdefault("actor", 'system')
    if data.get("stone_no") in (None, ""):
        raise ValueError("stone_no不能为空")
    if data.get("origin") in (None, ""):
        raise ValueError("origin不能为空")
    if data.get("carat_raw") in (None, ""):
        raise ValueError("carat_raw不能为空")
    if data.get("status") in (None, ""):
        raise ValueError("status不能为空")
    data["carat_raw"] = float(data["carat_raw"])

    data["created_at"] = now_iso()
    data["updated_at"] = now_iso()
    data["actor"] = actor or data.get("actor") or "system"
    cols = ['stone_no', 'origin', 'carat_raw', 'status', 'note', 'actor', 'created_at', 'updated_at']
    values = [data.get(c) for c in cols]
    ph = ", ".join("?" for _ in cols)
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO stone_intake (" + ", ".join(cols) + ") VALUES (" + ph + ")",
            values,
        )
        conn.commit()
        item_id = int(cur.lastrowid)
    audit("stone_intake", item_id, "create", "原石入库写入", actor)
    sync_receipt_registries()
    item = get_item(item_id)
    if not item:
        raise ValueError("写入后读取失败")
    return item


def update_status(item_id: int, status: str, actor: str) -> dict[str, Any]:
    if not status:
        raise ValueError("状态不能为空")
    from services.policy import transition_note, validate_status
    validate_status("stone_intake", status)
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    with connect() as conn:
        conn.execute(
            "UPDATE stone_intake SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), item_id),
        )
        conn.commit()
    audit("stone_intake", item_id, "status", transition_note("stone_intake", str(old.get("status")), status), actor)
    # 点收态变更后立刻把点收键烙进鉴证快照（已存在则拒回刷）并刷新指纹册。
    sync_receipt_registries()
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
    lamps: dict[str, int] = {}
    for lamp in receipt_lamps(500):
        lamps[lamp["lamp"]] = lamps.get(lamp["lamp"], 0) + 1
    return {"title": "原石入库", "total": len(rows), "by_status": by, "lamps": lamps}


def page_bundle() -> dict[str, Any]:
    return {
        "service": "stone_svc.py",
        "title": "原石入库",
        "table": "stone_intake",
        "summary": summarize(),
        "note": "原石入库写口只服务本工序；点收键烙 stone_receipt_snapshot 且拒回刷；待点收不得立切向规划。",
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
        "lamp": plan_gate_lamp(stone_no),
    }


def gem_check_01() -> str:
    """鉴证台值班核对 1：原石入库与邻工序对照。"""
    s = summarize()
    return '原石入库核对1 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_02() -> str:
    """鉴证台值班核对 2：原石入库与邻工序对照。"""
    s = summarize()
    return '原石入库核对2 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_03() -> str:
    """鉴证台值班核对 3：原石入库与邻工序对照。"""
    s = summarize()
    return '原石入库核对3 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_04() -> str:
    """鉴证台值班核对 4：原石入库与邻工序对照。"""
    s = summarize()
    return '原石入库核对4 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_05() -> str:
    """鉴证台值班核对 5：原石入库与邻工序对照。"""
    s = summarize()
    return '原石入库核对5 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_06() -> str:
    """鉴证台值班核对 6：原石入库与邻工序对照。"""
    s = summarize()
    return '原石入库核对6 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_07() -> str:
    """鉴证台值班核对 7：原石入库与邻工序对照。"""
    s = summarize()
    return '原石入库核对7 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_08() -> str:
    """鉴证台值班核对 8：原石入库与邻工序对照。"""
    s = summarize()
    return '原石入库核对8 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_09() -> str:
    """鉴证台值班核对 9：原石入库与邻工序对照。"""
    s = summarize()
    return '原石入库核对9 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_10() -> str:
    """鉴证台值班核对 10：原石入库与邻工序对照。"""
    s = summarize()
    return '原石入库核对10 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_11() -> str:
    """鉴证台值班核对 11：原石入库与邻工序对照。"""
    s = summarize()
    return '原石入库核对11 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_12() -> str:
    """鉴证台值班核对 12：原石入库与邻工序对照。"""
    s = summarize()
    return '原石入库核对12 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_13() -> str:
    """鉴证台值班核对 13：原石入库与邻工序对照。"""
    s = summarize()
    return '原石入库核对13 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_14() -> str:
    """鉴证台值班核对 14：原石入库与邻工序对照。"""
    s = summarize()
    return '原石入库核对14 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_15() -> str:
    """鉴证台值班核对 15：原石入库与邻工序对照。"""
    s = summarize()
    return '原石入库核对15 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def gem_check_16() -> str:
    """鉴证台值班核对 16：原石入库与邻工序对照。"""
    s = summarize()
    return '原石入库核对16 total=' + str(s['total']) + ' by=' + str(s['by_status'])


def gem_bundle() -> list[str]:
    return [fn() for fn in [gem_check_01, gem_check_02, gem_check_03, gem_check_04, gem_check_05, gem_check_06, gem_check_07, gem_check_08, gem_check_09, gem_check_10, gem_check_11, gem_check_12, gem_check_13, gem_check_14, gem_check_15, gem_check_16]]
