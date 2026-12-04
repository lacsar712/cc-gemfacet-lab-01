/* 宝石切磨鉴证台 · stones（原石入库：点收芯片 + 对账灯） */
(function () {
  function renderReceiptLamps() {
    const host = document.getElementById("receipt-lamps");
    if (!host) return Promise.resolve();
    return GF.api("GET", "/api/stones/lamps").then((data) => {
      const items = data.items || [];
      if (!items.length) {
        host.innerHTML = "<p class='muted'>暂无原石</p>";
        return;
      }
      const rows = items.map((l) => {
        const cls = l.lamp === "green" ? "lamp-green" : l.lamp === "red" ? "lamp-red" : "lamp-unknown";
        const label = l.lamp === "green" ? "可立规划 · 绿" : l.lamp === "red" ? "待点收禁立 · 红" : "状态未知";
        return `<tr>
          <td><b>${GF.esc(l.stone_no)}</b></td>
          <td><span class="${GF.STATUS_CLASS[l.receipt_status] || ""}">${GF.esc(l.receipt_status || "—")}</span></td>
          <td><span class="gf-lamp ${cls}"><span class="lamp-dot"></span>${GF.esc(label)}</span></td>
          <td class="gf-lamp-reason">${GF.esc(l.reason || "")}</td>
          <td class="mono">${GF.esc(l.receipt_key || "—")}</td>
        </tr>`;
      }).join("");
      host.innerHTML = `<table class="data gf-lamp-table">
        <thead><tr><th>原石号</th><th>点收态</th><th>对账灯（立规划口径）</th><th>灯语 / 拒因</th><th>点收键</th></tr></thead>
        <tbody>${rows}</tbody></table>`;
    }).catch((ex) => {
      host.innerHTML = `<p class="muted">对账灯加载失败：${GF.esc(String(ex.message || ex))}</p>`;
    });
  }

  GF.bindPage({
    active: "stones",
    apiBase: "/api/stones",
    preferredKeys: ["id", "stone_no", "origin", "carat_raw", "status", "note"],
    formMap: {
      carat_raw: (v) => Number(v),
    },
    afterRefresh: renderReceiptLamps,
  });

  document.getElementById("btn-lamp-refresh")?.addEventListener("click", renderReceiptLamps);

  // 点收状态提交后（如把 ST-MOG-02 点收）即时重算灯板。
  document.getElementById("action-form")?.addEventListener("submit", () => {
    setTimeout(renderReceiptLamps, 700);
  }, true);
})();
