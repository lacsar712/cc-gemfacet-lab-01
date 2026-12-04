# -*- coding: utf-8 -*-
"""GF-F01 · 红测丙（gem_gate 争用锁位 + plan_svc 同事务占用登记）。

工单 ST-MOG-02 争用场景：两名规划员同时给同一石号立规划，修复前两条正式行叠成
两条（cut_plan 对 stone_no 无占用约束、写口无 per-stone 锁）。

收口口径：

* gem_gate 提供按石号的争用锁位（plan_admission / plan_lock）；
* plan_svc 在锁内把「占用登记 plan_occupancy（stone_no 主键）」与
  cut_plan 插入放在同一事务；
* 双路并发时恰好一路成功、一路拿到明确拒因（ValueError，含「占用/只落一份」语义）；
* cut_plan 该石号只落一行，plan_occupancy 只占一格。

修复前本文件必须先红（两路都成功 / 行数=2）。
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import db  # noqa: E402
from db import connect, ensure_db  # noqa: E402
from services import gem_gate, plan_svc, stone_svc  # noqa: E402

STONE_NO = "ST-MOG-RACE-01"
PLAN_A = "PL-RACE-GF-01-A"
PLAN_B = "PL-RACE-GF-01-B"


@pytest.fixture()
def gf_lab(tmp_path, monkeypatch):
    data_dir = tmp_path / "gfdata"
    monkeypatch.setenv("GEMFACET_DATA", str(data_dir))
    monkeypatch.setattr(db, "DATA_DIR", data_dir)
    monkeypatch.setattr(db, "DB_PATH", data_dir / "gemfacet.sqlite3")
    ensure_db()
    return data_dir


def _receive_stone() -> dict:
    stone = stone_svc.create_item(
        {
            "stone_no": STONE_NO,
            "origin": "争用夹具·双规划员同窗",
            "carat_raw": 9.99,
            "status": "待点收",
            "note": "并发抢立规划锁夹具",
        },
        "intake-clerk",
    )
    return stone_svc.update_status(int(stone["id"]), "已点收", "receipt-clerk")


def test_c_two_planners_race_same_stone_only_one_plan_lands(gf_lab):
    stone = _receive_stone()
    assert stone["status"] == "已点收"

    # 锁位契约：gem_gate 必须暴露按石号的准入锁。
    assert callable(getattr(gem_gate, "plan_admission", None)), "gem_gate 缺 plan_admission 争用锁位"
    assert callable(getattr(gem_gate, "plan_lock", None)), "gem_gate 缺 plan_lock"

    outcomes: list[dict] = []
    barrier = threading.Barrier(2)

    def plan(actor: str, plan_no: str) -> None:
        barrier.wait(timeout=10)  # 两路同时冲进写口，放大竞争窗口
        try:
            item = plan_svc.create_item(
                {
                    "plan_no": plan_no,
                    "stone_no": STONE_NO,
                    "cut_style": "圆明亮式",
                    "status": "正式切向",
                    "note": f"{actor} 抢立",
                },
                actor,
            )
            outcomes.append({"actor": actor, "ok": True, "plan_no": item["plan_no"], "id": item["id"]})
        except Exception as exc:  # 败方必须是明确业务拒绝，而不是裸 sqlite 崩溃
            outcomes.append({
                "actor": actor, "ok": False,
                "error_type": type(exc).__name__, "detail": str(exc),
            })

    t1 = threading.Thread(target=plan, args=("planner-a", PLAN_A), name="planner-a")
    t2 = threading.Thread(target=plan, args=("planner-b", PLAN_B), name="planner-b")
    t1.start(); t2.start()
    t1.join(timeout=30); t2.join(timeout=30)
    assert not t1.is_alive() and not t2.is_alive(), "并发写线程超时未结束"

    ok = [o for o in outcomes if o["ok"]]
    rejected = [o for o in outcomes if not o["ok"]]

    assert len(outcomes) == 2, f"两路都应有结果：{outcomes}"
    assert len(ok) == 1, f"同窗双写必须只落一份，实际成功 {len(ok)} 路：{outcomes}"
    assert len(rejected) == 1, f"败方必须收到明确拒因，实际：{outcomes}"
    assert rejected[0]["error_type"] in ("ValueError", "PlanGateError"), rejected[0]
    detail = rejected[0]["detail"]
    assert ("占用" in detail or "一份" in detail or "已存在" in detail), detail

    # 账实：cut_plan 该石号仅一行，且就是胜方规划号。
    rows = [r for r in plan_svc.list_items(500) if r["stone_no"] == STONE_NO]
    assert len(rows) == 1, f"正式行叠成两条：{[dict(r) if not isinstance(r, dict) else r for r in rows]}"
    assert rows[0]["plan_no"] in (PLAN_A, PLAN_B)
    assert rows[0]["status"] == "正式切向"

    with connect() as conn:
        occ_rows = conn.execute(
            "SELECT * FROM plan_occupancy WHERE stone_no=?", (STONE_NO,)
        ).fetchall()
        plan_count = conn.execute(
            "SELECT COUNT(*) AS c FROM cut_plan WHERE stone_no=?", (STONE_NO,)
        ).fetchone()["c"]
    assert plan_count == 1
    assert len(occ_rows) == 1, f"占用登记必须只占一格：{[dict(r) for r in occ_rows]}"
    assert dict(occ_rows[0])["plan_no"] == rows[0]["plan_no"]

    # 锁可重入语义之外：锁表按石号隔离，不同石号互不阻塞（同进程串行化不串号）。
    other = stone_svc.create_item(
        {"stone_no": "ST-MOG-RACE-02", "origin": "对照石", "carat_raw": 5.0, "status": "已点收"},
        "intake-clerk",
    )
    stone_svc.update_status(int(other["id"]), "已点收", "receipt-clerk")
    other_plan = plan_svc.create_item(
        {"plan_no": "PL-RACE-GF-02", "stone_no": "ST-MOG-RACE-02",
         "cut_style": "椭圆", "status": "正式切向"},
        "planner-c",
    )
    assert other_plan["stone_no"] == "ST-MOG-RACE-02"
