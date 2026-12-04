# -*- coding: utf-8 -*-
"""GF-F01 · 红测乙（stone_svc 点收芯片 / 对账灯 + gem_gate 账实对照）。

工单 ST-MOG-02：对账灯把「待点收」原石误标成「可立规划」绿；切向边与点收态对不上。
本测先把一条偷立的正式规划以旁路直写方式沉成影子行（模拟修复前已落库的脏账 /
琢台旁路凭证双轨），然后核对：

* stone_svc 的点收对账灯对 ST-MOG-02 必须是红（plan_allowed=False），不得绿；
* 灯上拒因必须来自点收态（待点收），而不是来自规划行存在与否；
* gem_gate.plan_board() 必须把待点收原石与正式规划拆成不同分轨，
  影子正式行只能进 shadow/对账异常轨，不得在 formal 轨里亮绿；
* gem_gate.reconcile() 必须跨表查出 plan_on_pending_receipt 违例（账实对照）。

修复前本文件必须先红（缺灯契约 / 误绿 / 无对账违例）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import db  # noqa: E402
from db import connect, ensure_db, now_iso  # noqa: E402
from services import gem_gate, stone_svc  # noqa: E402

STONE_NO = "ST-MOG-02"
SHADOW_PLAN_NO = "PL-MOG02-SHADOW"


@pytest.fixture()
def gf_lab(tmp_path, monkeypatch):
    data_dir = tmp_path / "gfdata"
    monkeypatch.setenv("GEMFACET_DATA", str(data_dir))
    monkeypatch.setattr(db, "DATA_DIR", data_dir)
    monkeypatch.setattr(db, "DB_PATH", data_dir / "gemfacet.sqlite3")
    ensure_db()
    return data_dir


def _emplace_shadow_formal_plan() -> None:
    """绕过规划写口，把偷立的正式规划直接沉表（影子账 / 旁路凭证）。"""
    ts = now_iso()
    with connect() as conn:
        conn.execute(
            "INSERT INTO cut_plan(plan_no, stone_no, cut_style, status, note, actor,"
            " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            (SHADOW_PLAN_NO, STONE_NO, "垫形", "正式切向",
             "修复前偷立：影子沉进琢台旁路", "rogue-planner", ts, ts),
        )
        conn.commit()


def test_b_reconciliation_lamp_must_not_show_green_for_pending_stone(gf_lab):
    stone_svc.create_item(
        {
            "stone_no": STONE_NO,
            "origin": "莫卧儿旧料·ST-MOG-02",
            "carat_raw": 18.62,
            "status": "待点收",
            "note": "ST-MOG-02 仍待点收",
        },
        "intake-clerk",
    )
    _emplace_shadow_formal_plan()

    # 既有联读里 plan_ok 只看规划行状态 —— 这正是「假绿」来源：
    # 影子正式行让 plan_ok=True，但原石点收态仍是待点收。
    raw_snap = gem_gate.snapshot(STONE_NO)
    assert raw_snap["stone"]["status"] == "待点收"
    assert raw_snap["flags"]["stone_ok"] is False
    assert raw_snap["flags"]["plan_ok"] is True  # 记录假绿的客观来源

    # 点收芯片 / 对账灯（stone_svc  owns 点收态）：必须红。
    lamp = stone_svc.plan_gate_lamp(STONE_NO)
    assert lamp["exists"] is True
    assert lamp["receipt_status"] == "待点收"
    assert lamp["plan_allowed"] is False, "待点收原石的对账灯不得标成可立规划绿"
    assert lamp["lamp"] == "red"
    assert lamp["tone"] == "bad"
    assert "待点收" in lamp["reason"]
    assert STONE_NO in lamp["reason"]

    # 列表详情三面之一：切向读集合分轨，不得并成一行绿芯片。
    board = gem_gate.plan_board()
    pending = board["pending"]
    formal = board["formal"]
    shadow = board["shadow"]

    pending_chip = next((c for c in pending if c["stone_no"] == STONE_NO), None)
    assert pending_chip is not None, "待点收原石必须出现在 pending 分轨"
    assert pending_chip["lamp"] == "red"
    assert "待点收" in pending_chip["reason"]

    green_formal = [
        r for r in formal
        if r["stone_no"] == STONE_NO and r.get("lamp") == "green"
    ]
    assert green_formal == [], "待点收原石不得在正式规划轨亮绿"

    shadow_chip = next((r for r in shadow if r["plan_no"] == SHADOW_PLAN_NO), None)
    assert shadow_chip is not None, "偷立影子正式行必须进旁路影子轨归档对照"
    assert shadow_chip["status"] == "正式切向"
    assert shadow_chip["lamp"] == "red"
    assert "待点收" in str(shadow_chip.get("reject_reason") or "")

    # 跨表联查 · 同库账实对照：必须报出这条违例。
    rec = gem_gate.reconcile()
    assert rec["ok"] is False
    hit = [
        v for v in rec["violations"]
        if v.get("stone_no") == STONE_NO and v.get("kind") == "plan_on_pending_receipt"
    ]
    assert hit, f"对账必须查出待点收上的正式规划违例，实际 violations={rec['violations']}"
    assert hit[0].get("plan_no") == SHADOW_PLAN_NO

    # stone_svc 批量灯口径与单灯一致（原石页对账灯面板用）。
    lamps = {x["stone_no"]: x for x in stone_svc.receipt_lamps()}
    assert STONE_NO in lamps
    assert lamps[STONE_NO]["plan_allowed"] is False
    assert lamps[STONE_NO]["lamp"] == "red"
