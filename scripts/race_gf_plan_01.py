#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""race_gf_plan_01 · ST-MOG-02 / GF-F01 双路抢立切向规划锁复现与收口脚本。

两路用法：

1. 服务层双路（默认，无需起服务）：
     python scripts/race_gf_plan_01.py
   - 甲路：对仍「待点收」的 ST-MOG-02 尝试立正式切向规划，必须被拒且正式列不涨；
   - 乙路：两名规划员线程同时给已点收石 ST-MOG-RACE-01 抢立正式规划，
     gem_gate 按石号锁 + plan_occupancy 同事务占用，只落一份；
   - 跨表联查账实对照（stone_intake / stone_receipt_snapshot / cut_plan /
     plan_occupancy / rough_grind），并把旁路影子行分流到 shadow 轨。

2. HTTP 双路（对在跑的 CherryPy 台）：
     python scripts/race_gf_plan_01.py --base http://127.0.0.1:13700
   会以 dispatcher/gemfacet 登录，经 /api 打待点收拒立与并发抢立。

退出码 0 = 收口全部成立；非 0 = 仍有假绿/双写。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

STONE_PENDING = "ST-MOG-02"
STONE_RACE = "ST-MOG-RACE-01"
PLAN_PENDING = "PL-MOG02-RACE"
PLAN_RACE_A = "PL-RACE-GF-01-A"
PLAN_RACE_B = "PL-RACE-GF-01-B"

_report: list[str] = []


def log(line: str = "") -> None:
    print(line)
    _report.append(line)


def _set_data_dir(data_dir: str) -> None:
    os.environ["GEMFACET_DATA"] = data_dir
    import db  # noqa: E402
    db.DATA_DIR = Path(data_dir)
    db.DB_PATH = Path(data_dir) / "gemfacet.sqlite3"


def run_service_mode(data_dir: str) -> int:
    _set_data_dir(data_dir)
    from db import connect, ensure_db, now_iso  # noqa: E402
    from services import gem_gate, plan_svc, stone_svc  # noqa: E402

    ensure_db()
    failures: list[str] = []

    log("=" * 72)
    log("race_gf_plan_01 · 服务层双路抢立规划锁")
    log(f"数据目录: {data_dir}")
    log("=" * 72)

    # ---- 夹具：ST-MOG-02 仍待点收 ---------------------------------------
    stone_svc.create_item({
        "stone_no": STONE_PENDING, "origin": "莫卧儿旧料·ST-MOG-02",
        "carat_raw": 18.62, "status": "待点收", "note": "race 夹具：待点收",
    }, "race-intake")
    lamp0 = stone_svc.plan_gate_lamp(STONE_PENDING)
    log(f"[夹具] {STONE_PENDING} 点收灯: lamp={lamp0['lamp']} allowed={lamp0['plan_allowed']}")
    log(f"[夹具] 拒因口径: {lamp0['reason']}")
    if lamp0["plan_allowed"]:
        failures.append("夹具灯不应为可立规划绿")

    # ---- 甲路：待点收上偷立正式规划（必须拒、行数不涨） -------------------
    before = len(plan_svc.list_items(500))
    rejected_reason = ""
    try:
        plan_svc.create_item({
            "plan_no": PLAN_PENDING, "stone_no": STONE_PENDING,
            "cut_style": "枕形", "status": "正式切向", "note": "race 甲路偷立",
        }, "race-planner-a")
        failures.append("甲路：待点收原石立正式规划竟成功（偷立未被拦）")
        log("[甲路] ✗ 偷立成功 —— 红灯复现？不，收口后不应出现")
    except ValueError as exc:
        rejected_reason = str(exc)
        log(f"[甲路] ✓ 写口拒绝: {rejected_reason}")
        if "待点收" not in rejected_reason:
            failures.append(f"甲路拒因未点明待点收: {rejected_reason!r}")
    after = len(plan_svc.list_items(500))
    if after != before:
        failures.append(f"甲路后 cut_plan 行数变化 {before} -> {after}（正式列涨）")
    with connect() as conn:
        pend_rows = conn.execute(
            "SELECT COUNT(*) AS c FROM cut_plan WHERE stone_no=?", (STONE_PENDING,)
        ).fetchone()["c"]
    if pend_rows != 0:
        failures.append(f"甲路后 {STONE_PENDING} 落下 {pend_rows} 行规划")
    log(f"[甲路] cut_plan 总数 {before} -> {after}；{STONE_PENDING} 规划行数={pend_rows}")

    # ---- 影子账：修复前旁路直写的偷立正式行（对账必须分流） --------------
    ts = now_iso()
    with connect() as conn:
        conn.execute(
            "INSERT INTO cut_plan(plan_no, stone_no, cut_style, status, note, actor,"
            " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            ("PL-MOG02-SHADOW", STONE_PENDING, "垫形", "正式切向",
             "race 影子账：旁路凭证双轨", "rogue", ts, ts),
        )
        conn.commit()

    # ---- 乙路：已点收石，两名规划员双线程同窗抢立 ------------------------
    race_stone = stone_svc.create_item({
        "stone_no": STONE_RACE, "origin": "双路争用石", "carat_raw": 9.99,
        "status": "待点收", "note": "race 乙路夹具",
    }, "race-intake")
    stone_svc.update_status(int(race_stone["id"]), "已点收", "race-receipt")
    log(f"[乙路] {STONE_RACE} 已点收并烙鉴证快照，开始双路并发抢立…")

    outcomes: list[dict] = []
    barrier = threading.Barrier(2)

    def race(actor: str, plan_no: str) -> None:
        barrier.wait(timeout=10)
        try:
            item = plan_svc.create_item({
                "plan_no": plan_no, "stone_no": STONE_RACE,
                "cut_style": "圆明亮式", "status": "正式切向", "note": f"{actor} 抢立",
            }, actor)
            outcomes.append({"actor": actor, "ok": True, "plan_no": item["plan_no"]})
        except Exception as exc:  # noqa: BLE001
            outcomes.append({"actor": actor, "ok": False,
                             "error_type": type(exc).__name__, "detail": str(exc)})

    threads = [threading.Thread(target=race, args=("race-planner-a", PLAN_RACE_A), name="race-a"),
               threading.Thread(target=race, args=("race-planner-b", PLAN_RACE_B), name="race-b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    ok = [o for o in outcomes if o["ok"]]
    bad = [o for o in outcomes if not o["ok"]]
    for o in outcomes:
        if o["ok"]:
            log(f"[乙路] ✓ {o['actor']} 落规划 {o['plan_no']}")
        else:
            log(f"[乙路] ✗ {o['actor']} 被拒（{o['error_type']}）: {o['detail']}")
    if len(ok) != 1:
        failures.append(f"乙路：成功路数={len(ok)}（应为 1），outcomes={outcomes}")
    if len(bad) != 1 or "占用" not in bad[0]["detail"] and "一份" not in bad[0]["detail"]:
        failures.append(f"乙路：败方拒因不合口径: {bad}")

    with connect() as conn:
        race_plan_rows = [dict(r) for r in conn.execute(
            "SELECT plan_no, status, actor FROM cut_plan WHERE stone_no=? ORDER BY id",
            (STONE_RACE,)).fetchall()]
        occ_rows = [dict(r) for r in conn.execute(
            "SELECT stone_no, plan_no, actor FROM plan_occupancy WHERE stone_no=?",
            (STONE_RACE,)).fetchall()]
    log(f"[乙路] cut_plan={race_plan_rows}")
    log(f"[乙路] plan_occupancy={occ_rows}")
    if len(race_plan_rows) != 1 or len(occ_rows) != 1:
        failures.append("乙路账实不符：规划行/占用格不是各 1")

    # ---- 跨表联查 · 账实对照 + 读集合分轨 --------------------------------
    board = gem_gate.plan_board()
    rec = gem_gate.reconcile()
    log("-" * 72)
    log(f"[对账] ok={rec['ok']} 违例 {len(rec['violations'])} 条：")
    for v in rec["violations"]:
        log(f"  - {v.get('kind')} stone={v.get('stone_no')} plan={v.get('plan_no')} :: {v.get('detail')}")
    log(f"[读集合] pending 芯片 {len(board['pending'])} 枚；formal 正式轨 {len(board['formal'])} 行；"
        f"trial 试切轨 {len(board['trial'])} 行；shadow 旁路影子轨 {len(board['shadow'])} 行；"
        f"occupancy {len(board['occupancy'])} 格")
    pending_nos = {c["stone_no"] for c in board["pending"]}
    formal_nos = {r["stone_no"] for r in board["formal"]}
    shadow_nos = {r["stone_no"] for r in board["shadow"]}
    if STONE_PENDING not in pending_nos:
        failures.append("读集合未把 ST-MOG-02 列入待点收分轨")
    if STONE_PENDING in formal_nos:
        failures.append("读集合把待点收 ST-MOG-02 并进正式规划轨（列表并成一行）")
    if STONE_PENDING not in shadow_nos:
        failures.append("影子正式行未分流到 shadow 旁路轨")
    mog_viol = [v for v in rec["violations"]
                if v.get("stone_no") == STONE_PENDING and v.get("kind") == "plan_on_pending_receipt"]
    if not mog_viol:
        failures.append("对账未查出 ST-MOG-02 待点收上的规划违例")

    # ---- 五页主链跨表账实速览（切向→原石→粗磨→精琢→证书） ---------------
    with connect() as conn:
        cross = {
            "stone_intake": conn.execute("SELECT stone_no,status FROM stone_intake ORDER BY id").fetchall(),
            "snapshot": conn.execute("SELECT stone_no,receipt_status,receipt_key FROM stone_receipt_snapshot").fetchall(),
            "cut_plan": conn.execute("SELECT stone_no,plan_no,status FROM cut_plan ORDER BY id").fetchall(),
            "rough_grind": conn.execute("SELECT stone_no,rough_no,status FROM rough_grind ORDER BY id").fetchall(),
        }
    log("-" * 72)
    log("[五页联查] 原石入库 / 鉴证快照 / 切向规划 / 粗磨台 账实：")
    for table, rows in cross.items():
        log(f"  {table}: " + json.dumps([dict(r) for r in rows], ensure_ascii=False))

    log("=" * 72)
    if failures:
        log("RACE_GF_PLAN_01_RESULT: FAIL")
        for f in failures:
            log(f"  ✗ {f}")
        return 1
    log("RACE_GF_PLAN_01_OK · 待点收拒立、拒因贴芯片、双路只落一份、影子双轨对账一致")
    return 0


def _http_request(base: str, method: str, path: str, body: dict | None, cookie: str | None):
    url = base.rstrip("/") + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if cookie:
        req.add_header("Cookie", cookie)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, resp.headers.get_all("Set-Cookie"), json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            payload = json.loads(raw or "{}")
        except json.JSONDecodeError:
            payload = {"detail": raw}
        return exc.code, exc.headers.get_all("Set-Cookie"), payload


def run_http_mode(base: str) -> int:
    log("=" * 72)
    log(f"race_gf_plan_01 · HTTP 双路模式 -> {base}")
    log("=" * 72)
    status, set_cookies, login = _http_request(base, "POST", "/api/login",
                                              {"username": "dispatcher", "password": "gemfacet"}, None)
    log(f"[login] status={status} ok={login.get('ok')}")
    if status != 200 or not login.get("ok"):
        log(f"登录失败: {login}")
        return 2
    cookie = "; ".join(c.split("=", 1)[0] + "=" + c.split("=", 1)[1].split(";")[0]
                       for c in (set_cookies or []) if "gemfacet_session=" in c)

    def api(method: str, path: str, body: dict | None = None):
        st, _, payload = _http_request(base, method, path, body, cookie)
        return st, payload

    # 准备待点收石（不传 status → 服务默认 待点收）。
    st, created = api("POST", "/api/stones", {
        "stone_no": STONE_PENDING, "origin": "HTTP-ST-MOG-02", "carat_raw": 18.62,
        "note": "http race 待点收"})
    log(f"[夹具] 建待点收石 status={st}")
    if st >= 400 and "UNIQUE" not in str(created):
        log(f"建石失败: {created}")
        return 2
    # 甲路：HTTP 立正式规划 → 期望 400 + 待点收拒因。
    st, rej = api("POST", "/api/plans", {
        "plan_no": PLAN_PENDING + "-HTTP", "stone_no": STONE_PENDING,
        "cut_style": "枕形", "status": "正式切向"})
    log(f"[甲路-HTTP] POST /api/plans -> {st} detail={rej.get('detail')}")
    if st != 400 or "待点收" not in str(rej.get("detail", "")):
        log("✗ 甲路 HTTP 收口不成立")
        return 1

    # 准备已点收争用石：建石 → 列表取 id → 状态改已点收。
    st, created = api("POST", "/api/stones", {
        "stone_no": STONE_RACE, "origin": "HTTP 双路争用", "carat_raw": 9.99})
    race_id = created.get("item", {}).get("id")
    if race_id is None:
        st, listing = api("GET", "/api/stones")
        race_id = next((r["id"] for r in listing.get("items", []) if r["stone_no"] == STONE_RACE), None)
    st, upd = api("POST", f"/api/stones/{race_id}/status", {"status": "已点收"})
    log(f"[夹具] {STONE_RACE} 点收 -> {st} status={upd.get('item', {}).get('status')}")

    results: list[tuple[str, int, dict]] = []
    barrier = threading.Barrier(2)

    def hit(plan_no: str) -> None:
        barrier.wait(timeout=10)
        st, payload = api("POST", "/api/plans", {
            "plan_no": plan_no, "stone_no": STONE_RACE,
            "cut_style": "圆明亮式", "status": "正式切向"})
        results.append((plan_no, st, payload))

    threads = [threading.Thread(target=hit, args=(PLAN_RACE_A + "-HTTP",)),
               threading.Thread(target=hit, args=(PLAN_RACE_B + "-HTTP",))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    for plan_no, st, payload in results:
        log(f"[乙路-HTTP] {plan_no} -> {st} {json.dumps(payload, ensure_ascii=False)[:220]}")
    successes = [r for r in results if r[1] == 200]
    if len(successes) != 1:
        log(f"✗ HTTP 双路成功数={len(successes)}（应 1）")
        return 1
    st, board = api("GET", "/api/gem/plan-board")
    log(f"[对账-HTTP] plan-board status={st} pending={len(board.get('pending', []))} "
        f"formal={len(board.get('formal', []))} shadow={len(board.get('shadow', []))} "
        f"violations={len(board.get('reconcile', {}).get('violations', []))}")
    log("RACE_GF_PLAN_01_HTTP_OK")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="ST-MOG-02 / GF-F01 双路抢立规划锁脚本")
    parser.add_argument("--data", default=os.environ.get("GEMFACET_DATA"),
                        help="服务层模式的数据目录（默认 $GEMFACET_DATA 或临时目录）")
    parser.add_argument("--base", default=None, help="HTTP 模式：CherryPy 台地址，如 http://127.0.0.1:13700")
    args = parser.parse_args()

    if args.base:
        return run_http_mode(args.base)

    data_dir = args.data or tempfile.mkdtemp(prefix="race_gf_plan_01_")
    if not args.data:
        log(f"(未传 --data，使用临时数据目录: {data_dir}；如需保留请传 --data)")
    rc = run_service_mode(data_dir)
    log_path = Path(data_dir) / "race_gf_plan_01.log"
    try:
        log_path.write_text("\n".join(_report) + "\n", encoding="utf-8")
        log(f"报告已写入: {log_path}")
    except OSError:
        pass
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
