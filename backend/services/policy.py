# -*- coding: utf-8 -*-
"""琢链状态策略（宝石鉴证语义，非渥堆/轧染）。"""
from __future__ import annotations
from typing import Any

ALLOWED_STATUS = {
    "stone_intake": {"待点收", "已点收"},
    "cut_plan": {"试切", "正式切向"},
    "rough_grind": {"待开磨", "粗磨中", "粗磨完工"},
    "facet_cut": {"精琢中", "精琢齐"},
    "clarity_grade": {"待鉴", "净度已过", "退琢"},
    "carat_weigh": {"未复称", "已复称"},
    "mount_issue": {"草稿出证", "已出证"},
    "cert_seal": {"草稿证书", "已封存", "作废"},
}
RANKS = {"待定", "FL", "VVS", "VS", "SI", "退琢档"}

PAGE_HINTS = {
    "stones": "待点收原石不得立切向规划；点收键烙鉴证快照且拒回刷。",
    "plans": "待点收禁立切向规划；规划簿读已点收集合；同石号同窗双写只落一份（gem_gate 锁位 + plan_occupancy）；已点收后试切可改、正式切向后才开粗磨。",
    "roughs": "粗磨中禁改目标腰棱；未完禁精琢；未点收石的粗磨凭证只进旁路影子轨。",
    "facets": "面数未满禁鉴级；未齐禁净度。",
    "clarities": "净度未过禁克拉复称；退琢禁封证书。",
    "carats": "未复称禁镶托出证。",
    "mounts": "草稿出证不得对外冒充已封存。",
    "certificates": "草稿证书不得冒充已封存。",
}

# GF-F01 / ST-MOG-02 规划立约闸口径（策略说明面，与 plan_svc 写口、
# stone_svc 点收灯、gem_gate 锁位/对账同口径，禁止只补单处）。
PLAN_GATE_RULES = [
    "原石现行点收态必须为「已点收」，且点收键已烙入 stone_receipt_snapshot（拒回刷）",
    "待点收原石上的立规划写口一律拒绝，拒因须带石号并贴在切向芯片上",
    "规划簿只改读已点收集合；旁层 pending_receipt_fp 指纹册仅作只读归档/拆轨展示",
    "同一石号的并发立规划由 gem_gate 按石号锁串行，plan_occupancy 与 cut_plan 同事务",
    "切向读集合把待点收芯片与正式规划拆成独立分轨，列表不得并成一行",
    "修复前偷立的规划影子进 shadow 旁路轨，由 gem_gate.reconcile 跨表账实对照",
]

def validate_status(table: str, status: str) -> None:
    allowed = ALLOWED_STATUS.get(table)
    if not allowed:
        raise ValueError(f"未知表 {table}")
    if status not in allowed:
        raise ValueError(f"状态「{status}」非法，允许：{' / '.join(sorted(allowed))}")

def validate_rank(rank: str) -> None:
    if rank not in RANKS:
        raise ValueError("净度档只能是 FL / VVS / VS / SI / 待定 / 退琢档")

def transition_note(table: str, old: str, new: str) -> str:
    return f"{table} 从 {old} 改为 {new}；琢链联读须重算。"

def seal_gate_text() -> list[str]:
    return [
        "原石须已点收",
        "切向须正式定档",
        "粗磨须完工",
        "精琢须齐",
        "净度须已过且非退琢",
        "须已克拉复称",
        "镶托须已出证",
    ]

def policy_bundle() -> dict[str, Any]:
    return {
        "allowed_status": {k: sorted(v) for k, v in ALLOWED_STATUS.items()},
        "ranks": sorted(RANKS),
        "page_hints": [{"slug": k, "hint": v} for k, v in PAGE_HINTS.items()],
        "seal_gates": seal_gate_text(),
        "plan_gate_rules": PLAN_GATE_RULES,
        "note": "本台不使用扣留匣/齐套贯验/放行证/溶样插标语义。",
    }
