/* 宝石切磨鉴证台 · plans（切向规划：待点收 / 正式规划 分轨芯片板） */
(function () {
  function chipLamp(tone, text) {
    const cls = tone === "ok" ? "lamp-green" : tone === "bad" ? "lamp-red" : "lamp-unknown";
    return `<span class="gf-lamp ${cls}"><span class="lamp-dot"></span>${GF.esc(text)}</span>`;
  }

  function renderPlanBoard() {
    const host = document.getElementById("plan-board");
    if (!host) return Promise.resolve();
    return GF.api("GET", "/api/gem/plan-board").then((board) => {
      const rec = board.reconcile || {};
      const recLine = rec.ok
        ? `<p class="gf-rec ok">账实对照：全部一致（${rec.counts ? rec.counts.plans : 0} 条规划 / ${rec.counts ? rec.counts.occupancy : 0} 格占用）</p>`
        : `<p class="gf-rec bad">账实对照：发现 ${rec.violations.length} 条不符 —— 待点收禁立、同窗只落一份</p>`;

      const pendingChips = (board.pending || []).map((c) => `
        <article class="gf-chip gf-chip-pending">
          <header>${chipLamp(c.tone || "bad", "待点收 · 禁立")}<strong class="gf-chip-no">${GF.esc(c.stone_no)}</strong></header>
          <p class="gf-reject-reason">拒因：${GF.esc(c.reason || "原石仍待点收，禁立切向规划")}</p>
        </article>`).join("") || "<p class='muted'>无待点收原石</p>";

      const formalChips = (board.formal || []).map((c) => `
        <article class="gf-chip gf-chip-formal">
          <header>${chipLamp(c.tone || "ok", "已点收 · 可立")}<strong class="gf-chip-no">${GF.esc(c.plan_no)}</strong></header>
          <p class="gf-chip-line">原石 <b>${GF.esc(c.stone_no)}</b> · ${GF.esc(c.cut_style)} · ${GF.esc(c.status)}</p>
          <p class="gf-chip-meta">操作人 ${GF.esc(c.actor || "")} · ${GF.esc(c.created_at || "")}</p>
        </article>`).join("") || "<p class='muted'>正式切向列暂无规划</p>";

      const trialChips = (board.trial || []).map((c) => `
        <article class="gf-chip gf-chip-trial">
          <header>${chipLamp(c.tone || "warn", "已点收 · 试切")}<strong class="gf-chip-no">${GF.esc(c.plan_no)}</strong></header>
          <p class="gf-chip-line">原石 <b>${GF.esc(c.stone_no)}</b> · ${GF.esc(c.cut_style)} · ${GF.esc(c.status)}</p>
        </article>`).join("") || "<p class='muted'>无试切规划</p>";

      const shadowChips = (board.shadow || []).map((c) => `
        <article class="gf-chip gf-chip-shadow">
          <header>${chipLamp(c.tone || "bad", "旁路影子 · 只读归档")}<strong class="gf-chip-no">${GF.esc(c.plan_no)}</strong></header>
          <p class="gf-chip-line">原石 <b>${GF.esc(c.stone_no)}</b> · ${GF.esc(c.cut_style)} · ${GF.esc(c.status)}</p>
          <p class="gf-reject-reason">拒因：${GF.esc(c.reject_reason || "该规划落在未点收集合")}</p>
        </article>`).join("") || "<p class='muted'>无旁路影子行</p>";

      host.innerHTML = `
        ${recLine}
        <section class="gf-board-group">
          <h3>① 待点收原石（本闸拒立，拒因贴芯片）<span class="gf-count">${(board.pending || []).length}</span></h3>
          <div class="gf-chip-row">${pendingChips}</div>
        </section>
        <section class="gf-board-group">
          <h3>② 正式切向规划（现行正式列，已点收）<span class="gf-count">${(board.formal || []).length}</span></h3>
          <div class="gf-chip-row">${formalChips}</div>
        </section>
        <section class="gf-board-group">
          <h3>③ 试切规划（已点收，可改后转正式）<span class="gf-count">${(board.trial || []).length}</span></h3>
          <div class="gf-chip-row">${trialChips}</div>
        </section>
        <section class="gf-board-group gf-board-shadow">
          <h3>④ 旁路影子 / 对账异常（只读归档，不并正式行）<span class="gf-count">${(board.shadow || []).length}</span></h3>
          <div class="gf-chip-row">${shadowChips}</div>
        </section>`;
    }).catch((ex) => {
      host.innerHTML = `<p class="muted">芯片板加载失败：${GF.esc(String(ex.message || ex))}</p>`;
    });
  }

  GF.bindPage({
    active: "plans",
    apiBase: "/api/plans",
    preferredKeys: ["id", "plan_no", "stone_no", "cut_style", "status", "note"],
    formMap: {},
    afterRefresh: renderPlanBoard,
  });

  document.getElementById("btn-board-refresh")?.addEventListener("click", renderPlanBoard);

  // 提交被拒时 common.js 会闪拒因；再补一次芯片板刷新，确保新拒因即时贴到芯片。
  document.getElementById("action-form")?.addEventListener("submit", () => {
    setTimeout(renderPlanBoard, 600);
  }, true);
})();
