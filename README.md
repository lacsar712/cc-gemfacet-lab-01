# cc-gemfacet-lab · 宝石切磨鉴证台

其他垂类 · 宝石切磨鉴证与证书封存。

- 后端：CherryPy + SQLite  
- 前端：多 HTML 真翻页 + 左侧双栏宝石青紫  
- 端口：**13700**  
- 账号：`dispatcher` / `gemfacet`（写）或 `observer` / `gemfacet`（只读）

## 主链八页

原石入库 → 切向规划 → 粗磨台 → 精琢面 → 净度鉴级 → 克拉复称 → 镶托出证 → 证书封存

## 本地

```powershell
cd claude-workspace\scripts
python _smoke_lab_access.py --dir ..\cc-gemfacet-lab --keep-up
# http://127.0.0.1:13700/login
```

## GF-F01 / ST-MOG-02 · 待点收禁立切向规划 + 同窗双写只落一份

闸口口径（三面同改，禁止单处补丁齐绿）：

- **策略说明**：`backend/services/policy.py` 的 `PLAN_GATE_RULES` 与各页提示。
- **点收芯片/对账灯（stone_svc）**：点收键烙入 `stone_receipt_snapshot`（触发器拒回刷/拒删），
  旁层 `pending_receipt_fp` 为待点收指纹册（归档镜像）；`plan_gate_lamp()` / `receipt_lamps()`
  是规划席与对账共用的红/绿口径——现行「已点收」且快照有键才亮绿。
- **立规划写口（plan_svc）**：`create_item()` 在 `gem_gate.plan_admission(stone_no)`
  按石号锁内先过点收闸，再把 `plan_occupancy`（`stone_no` 主键）与 `cut_plan`
  插入放同一事务；待点收抛 `PlanGateError(code=PENDING_RECEIPT)`，占用冲突抛
  `PlanGateError(code=PLAN_OCCUPIED)`，API 统一 400 并带石号与拒因。
- **争用锁位/账实对照（gem_gate）**：`plan_lock/plan_admission` 进程内按石号锁 +
  SQLite 占用主键双保险；`plan_board()` 把待点收芯片、正式轨、试切轨、旁路影子轨拆开，
  `reconcile()` 跨表联查点收态↔快照↔规划↔占用↔粗磨旁路凭证。
- **前端**：`/plans` 切向芯片板（拒因贴芯片、四轨分列）、`/stones` 点收对账灯表；
  新接口 `GET /api/gem/plan-board`、`GET /api/gem/reconcile`、`GET /api/stones/lamps`，
  `/api/stone/<no>/cross` 附带 `lamp`。

红测（先红后绿）：

```bash
python -m pytest tests/test_gf_f01_a.py tests/test_gf_f01_b.py tests/test_gf_f01_c.py -v
```

- `test_gf_f01_a`：待点收 ST-MOG-02 立正式规划必须被拒、`cut_plan` 不涨、点收态不回刷、拒因上芯片并留审计。
- `test_gf_f01_b`：对账灯不得把待点收误标绿；影子正式行进 shadow 轨；`reconcile` 必报违例。
- `test_gf_f01_c`：两名规划员双线程同窗抢立同一石号，恰一路成功、占用与规划各一行。

双路抢锁脚本（服务层双线程，或对在跑服务打 HTTP 双路）：

```bash
python scripts/race_gf_plan_01.py --data /tmp/gf-race
python scripts/race_gf_plan_01.py --base http://127.0.0.1:13700
```

