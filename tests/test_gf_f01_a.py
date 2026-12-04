# -*- coding: utf-8 -*-
"""GF-F01 · 红测甲（plan_svc 立规划写口）。

工单 ST-MOG-02：原石 ``ST-MOG-02`` 仍停在「待点收」，却被写成「正式切向」规划，
正式列行数变多。本闸口径：

* 待点收原石上的立规划写口必须拒绝（含 status=正式切向）；
* ``cut_plan`` 正式列（该石号）一行都不得涨；
* 原石点收态不得被规划写口回刷，仍为「待点收」；
* 拒因必须可在切向读集合（切向芯片）上读到并贴在芯片上；
* 拒绝动作须留审计痕。

本文件在修复前必须先红（DID NOT RAISE / 行数变多）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import db  # noqa: E402
from db import ensure_db  # noqa: E402
from services import gem_gate, plan_svc, stone_svc  # noqa: E402

STONE_NO = "ST-MOG-02"
PLAN_NO = "PL-MOG02-FORMAL"


@pytest.fixture()
def gf_lab(tmp_path, monkeypatch):
    """每个用例独立临时库；同时兼容 import 期绑定路径的旧 db 与动态解析的新 db。"""
    data_dir = tmp_path / "gfdata"
    monkeypatch.setenv("GEMFACET_DATA", str(data_dir))
    monkeypatch.setattr(db, "DATA_DIR", data_dir)
    monkeypatch.setattr(db, "DB_PATH", data_dir / "gemfacet.sqlite3")
    ensure_db()
    return data_dir


def _seed_pending_stone() -> dict:
    return stone_svc.create_item(
        {
            "stone_no": STONE_NO,
            "origin": "莫卧儿旧料·ST-MOG-02",
            "carat_raw": 18.62,
            "status": "待点收",
            "note": "ST-MOG-02 仍停待点收，禁止立切向规划",
        },
        "intake-clerk",
    )


def test_a_pending_stone_formal_plan_write_is_rejected_and_register_kept_flat(gf_lab):
    stone = _seed_pending_stone()
    assert stone["status"] == "待点收"

    before_all = plan_svc.list_items(500)
    before_stone = [r for r in before_all if r["stone_no"] == STONE_NO]
    assert before_stone == []  # 夹具起点：该石号无规划行

    # 规划席尝试给待点收原石立「正式切向」规划 —— 修复前这里会偷立成功。
    with pytest.raises(ValueError) as exc_info:
        plan_svc.create_item(
            {
                "plan_no": PLAN_NO,
                "stone_no": STONE_NO,
                "cut_style": "枕形明亮式",
                "status": "正式切向",
                "note": "偷立：待点收原石进正式列",
            },
            "planner-desk-01",
        )

    reason = str(exc_info.value)
    assert "待点收" in reason, f"拒因必须点明待点收，实际：{reason!r}"
    assert "ST-MOG-02" in reason, f"拒因必须带石号，实际：{reason!r}"
    # 闸口异常应携带稳定码，便于 API/芯片贴因。
    assert getattr(exc_info.value, "code", "") in ("PENDING_RECEIPT", ""), reason

    # 收口一：规划正式列不涨（整表与该石号都不得有新行）。
    after_all = plan_svc.list_items(500)
    after_stone = [r for r in after_all if r["stone_no"] == STONE_NO]
    assert after_stone == [], f"待点收原石不得落下规划行，实际：{after_stone}"
    assert len(after_all) == len(before_all), (
        f"cut_plan 行数变多：before={len(before_all)} after={len(after_all)}"
    )
    with db.connect() as conn:
        raw = conn.execute(
            "SELECT COUNT(*) AS c FROM cut_plan WHERE stone_no=?", (STONE_NO,)
        ).fetchone()["c"]
        occ = conn.execute(
            "SELECT COUNT(*) AS c FROM plan_occupancy WHERE stone_no=?", (STONE_NO,)
        ).fetchone()["c"] if _has_table(conn, "plan_occupancy") else 0
    assert raw == 0
    assert occ == 0, "被拒写口不得占用规划槽位"

    # 收口二：原石仍待点收，点收态未被规划写口回刷。
    again = stone_svc.get_item(int(stone["id"]))
    assert again is not None
    assert again["status"] == "待点收"

    # 收口三：拒因贴在切向芯片上 —— 切向读集合的待点收分轨里必须带同一条拒因。
    board = gem_gate.plan_board()
    pending_chip = next((c for c in board["pending"] if c["stone_no"] == STONE_NO), None)
    assert pending_chip is not None, "切向读集合必须把待点收原石单列为芯片，不得与正式规划并成一行"
    assert pending_chip["lamp"] == "red"
    assert pending_chip["plan_allowed"] is False
    assert "待点收" in pending_chip["reason"]

    # 收口四：拒绝动作留审计痕，可供对账追溯。
    audits = db.recent_audit(100)
    assert any(
        a.get("entity") == "cut_plan" and a.get("action") == "gate_reject"
        and "待点收" in str(a.get("detail"))
        for a in audits
    ), f"缺少 gate_reject 审计：{audits[:5]}"


def _has_table(conn, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None
