# -*- coding: utf-8 -*-
"""SQLite · 宝石切磨鉴证台（GF-F01：点收快照 / 待点收指纹册 / 规划占用登记）。"""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

DEFAULT_DATA_DIR = Path("/data")
DATA_DIR = Path(os.environ.get("GEMFACET_DATA", str(DEFAULT_DATA_DIR)))
DB_PATH = DATA_DIR / "gemfacet.sqlite3"


def data_dir() -> Path:
    """每次调用按当前环境解析，保证测试 monkeypatch.setenv 后立即换库。"""
    return Path(os.environ.get("GEMFACET_DATA", str(DEFAULT_DATA_DIR)))


def db_path() -> Path:
    return data_dir() / "gemfacet.sqlite3"


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS stone_intake (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    stone_no TEXT NOT NULL UNIQUE,
    origin TEXT NOT NULL,
    carat_raw REAL NOT NULL,
    status TEXT NOT NULL DEFAULT '待点收',
    note TEXT,
    actor TEXT NOT NULL DEFAULT 'system',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cut_plan (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_no TEXT NOT NULL UNIQUE,
    stone_no TEXT NOT NULL,
    cut_style TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT '试切',
    note TEXT,
    actor TEXT NOT NULL DEFAULT 'system',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rough_grind (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rough_no TEXT NOT NULL UNIQUE,
    stone_no TEXT NOT NULL,
    plan_no TEXT NOT NULL,
    grit REAL NOT NULL,
    status TEXT NOT NULL DEFAULT '待开磨',
    note TEXT,
    actor TEXT NOT NULL DEFAULT 'system',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS facet_cut (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    facet_no TEXT NOT NULL UNIQUE,
    stone_no TEXT NOT NULL,
    face_count INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT '精琢中',
    note TEXT,
    actor TEXT NOT NULL DEFAULT 'system',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS clarity_grade (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    clarity_no TEXT NOT NULL UNIQUE,
    stone_no TEXT NOT NULL,
    grade REAL NOT NULL,
    rank TEXT NOT NULL DEFAULT '待定',
    status TEXT NOT NULL DEFAULT '待鉴',
    note TEXT,
    actor TEXT NOT NULL DEFAULT 'system',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS carat_weigh (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    weigh_no TEXT NOT NULL UNIQUE,
    stone_no TEXT NOT NULL,
    carat_final REAL NOT NULL,
    status TEXT NOT NULL DEFAULT '未复称',
    note TEXT,
    actor TEXT NOT NULL DEFAULT 'system',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mount_issue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mount_no TEXT NOT NULL UNIQUE,
    stone_no TEXT NOT NULL,
    mount_style TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT '草稿出证',
    note TEXT,
    actor TEXT NOT NULL DEFAULT 'system',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cert_seal (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cert_no TEXT NOT NULL UNIQUE,
    stone_no TEXT NOT NULL,
    mount_no TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT '草稿证书',
    note TEXT,
    actor TEXT NOT NULL DEFAULT 'system',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_trail (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity TEXT NOT NULL,
    entity_id INTEGER,
    action TEXT NOT NULL,
    detail TEXT NOT NULL,
    actor TEXT NOT NULL,
    created_at TEXT NOT NULL
);
-- GF-F01 口径一：点收键烙进鉴证快照表。stone_no 主键 + 点收键指纹，
-- 只允许烙印（INSERT OR IGNORE），触发器拒绝任何回刷/删除，规划簿只认此已点收集合。
CREATE TABLE IF NOT EXISTS stone_receipt_snapshot (
    stone_no TEXT PRIMARY KEY,
    receipt_status TEXT NOT NULL DEFAULT '已点收',
    receipt_key TEXT NOT NULL,
    stamp_actor TEXT NOT NULL DEFAULT 'system',
    stamped_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS trg_receipt_snapshot_no_update
BEFORE UPDATE ON stone_receipt_snapshot
BEGIN
    SELECT RAISE(ABORT, '点收鉴证快照已烙定，拒绝回刷');
END;
CREATE TRIGGER IF NOT EXISTS trg_receipt_snapshot_no_delete
BEFORE DELETE ON stone_receipt_snapshot
BEGIN
    SELECT RAISE(ABORT, '点收鉴证快照只作归档，拒绝删除');
END;
-- GF-F01 口径二：旁层待点收指纹册（只读归档侧的待点收集合指纹），
-- 切向读集合用它把待点收原石拆成独立芯片轨；规划写口不读本册作准入。
CREATE TABLE IF NOT EXISTS pending_receipt_fp (
    stone_no TEXT PRIMARY KEY,
    fp TEXT NOT NULL,
    receipt_status TEXT NOT NULL DEFAULT '待点收',
    origin TEXT,
    recorded_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
-- GF-F01 口径三：规划占用登记。同一石号只占一格，与 cut_plan 插入同事务，
-- 配合 gem_gate 按石号线程锁，保证同窗双写只落一份。
CREATE TABLE IF NOT EXISTS plan_occupancy (
    stone_no TEXT PRIMARY KEY,
    plan_no TEXT NOT NULL,
    actor TEXT NOT NULL DEFAULT 'system',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cut_plan_stone ON cut_plan(stone_no);
"""

BUSINESS_TABLES = (
    "stone_intake", "cut_plan", "rough_grind", "facet_cut",
    "clarity_grade", "carat_weigh", "mount_issue", "cert_seal",
)

# GF-F01 闸口口径表：无统一 status 列，不进状态直方图，只做计数/联查。
GATE_TABLES = (
    "stone_receipt_snapshot", "pending_receipt_fp", "plan_occupancy",
)

# 规划闸口新增的三张口径表也允许 count_table 走查。
AUDIT_TABLE = "audit_trail"
COUNTABLE_TABLES = BUSINESS_TABLES + GATE_TABLES + (AUDIT_TABLE,)


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_db() -> None:
    d = data_dir()
    d.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path()) as conn:
        conn.execute("PRAGMA busy_timeout=5000")
        conn.executescript(SCHEMA_SQL)
        conn.commit()


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    ensure_db()
    conn = sqlite3.connect(db_path(), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    try:
        yield conn
    finally:
        conn.close()


def audit(entity: str, entity_id: int | None, action: str, detail: str, actor: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO audit_trail(entity, entity_id, action, detail, actor, created_at) VALUES (?,?,?,?,?,?)",
            (entity, entity_id, action, detail, actor, now_iso()),
        )
        conn.commit()


def count_table(table: str) -> int:
    if table not in COUNTABLE_TABLES:
        raise ValueError(f"未知表 {table}")
    with connect() as conn:
        return int(conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()["c"])


def table_status_histogram(table: str) -> dict[str, int]:
    if table not in BUSINESS_TABLES:
        raise ValueError(f"未知表 {table}")
    with connect() as conn:
        rows = conn.execute(f"SELECT status, COUNT(*) AS c FROM {table} GROUP BY status").fetchall()
    return {str(r["status"]): int(r["c"]) for r in rows}


def recent_audit(limit: int = 30) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM audit_trail ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def health_snapshot() -> dict[str, Any]:
    return {
        "ok": True,
        "db": str(db_path()),
        "counts": {t: count_table(t) for t in BUSINESS_TABLES},
        "gate_counts": {t: count_table(t) for t in GATE_TABLES},
        "hist": {t: table_status_histogram(t) for t in BUSINESS_TABLES},
        "chain": "stone→plan→rough→facet→clarity→carat→mount→cert",
    }
