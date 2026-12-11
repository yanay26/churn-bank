// Графики без внешних библиотек: полосы, столбики, круговая диаграмма, кривые

const COLORS = {
  высокий: "#C2574C", средний: "#E0A64B", низкий: "#CCD8EC",
  // основной цвет, светлый цвет второстепенных полос и цвет «снижает риск»
  основной: "#30489A", светлый: "#B7C4E2", минус: "#7590CC",
};

// Защита от вставки HTML из данных
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

const nf = new Intl.NumberFormat("ru-RU");
const fmtInt = (x) => nf.format(Math.round(x));
const fmtPct = (x, d = 1) => (x * 100).toFixed(d).replace(".", ",") + " %";
// Вероятность клиента: не показываем «100 %» и «0 %», модель не бывает уверена полностью
const fmtProb = (p) => Math.min(99, Math.max(1, Math.round(p * 100))) + " %";
const fmt2 = (x) => x.toFixed(2).replace(".", ",");
// Суммы в условных единицах: валюта в исходном наборе данных не указана
const fmtMoney = (x) => (x >= 1e6 ? (x / 1e6).toFixed(1).replace(".", ",") + " млн у.е." : fmtInt(x) + " у.е.");

// Круговая диаграмма групп риска
function donutChart(groups, total) {
  let acc = 0;
  const parts = ["высокий", "средний", "низкий"].map((g) => {
    const from = acc * 100;
    acc += groups[g].share;
    // тонкий белый промежуток между частями кольца
    return `${COLORS[g]} ${from}% ${Math.max(from, acc * 100 - 0.6)}%, #fff ${Math.max(from, acc * 100 - 0.6)}% ${acc * 100}%`;
  });
  const label = ["высокий", "средний", "низкий"].map((g) => `${g} ${fmtPct(groups[g].share)}`).join(", ");
  return `<div class="donut" role="img" aria-label="Группы риска: ${label}" style="background: conic-gradient(${parts.join(",")})">
    <div class="donut-hole"><b class="num">${fmtInt(total)}</b><span class="sub">клиентов</span></div></div>`;
}

// Горизонтальные полосы. rows: [{label, value, color, text, strong}], strong выделяет строку жирным, max соответствует всей ширине, round даёт тонкую полосу на светлой дорожке
function barChart(rows, max, opts = {}) {
  const line = opts.line != null ? `<div style="position:absolute;top:-3px;bottom:-3px;left:${(opts.line / max) * 100}%;border-left:2px dashed #69728A"></div>` : "";
  return `<div class="bars">${rows.map((r) => `
    <div class="bar-row${r.strong ? " strong" : ""}">
      <div class="stack"><span>${esc(r.label)}</span>${r.note ? `<span class="sub">${esc(r.note)}</span>` : ""}</div>
      <div class="bar-track${opts.round ? " round" : ""}" style="height:${opts.height || 16}px;${opts.bg ? "background:#F0F2F5;border-radius:4px" : ""}">
        <div class="bar-fill" style="width:${Math.max(0, (r.value / max) * 100)}%;background:${r.color}"></div>${line}
      </div>
      <span class="bar-val">${esc(r.text)}</span>
    </div>`).join("")}</div>`;
}

// Вертикальные столбики для упорядоченных групп. rows: [{label, note, value, color, text}]
function columnChart(rows, max, opts = {}) {
  const line = opts.line != null ? `<div class="col-line" style="bottom:${(opts.line / max) * 100}%"></div>` : "";
  return `<div class="cols" style="--n:${rows.length}">
    <div class="col-plot">${rows.map((r) => `
      <div class="col"><span class="col-val">${esc(r.text)}</span><div class="col-fill" style="height:${Math.max(0, (r.value / max) * 100)}%;background:${r.color}"></div></div>`).join("")}${line}
    </div>
    <div class="col-labels">${rows.map((r) => `<div class="stack"><span>${esc(r.label)}</span>${r.note ? `<span class="sub">${esc(r.note)}</span>` : ""}</div>`).join("")}</div>
  </div>`;
}

// Линейный график в квадрате 0..1 (калибровочная кривая).
// series: [{points: [[x, y], ...], color, width}], diag — пунктир по диагонали, base — пунктир на уровне y
function curveChart(series, opts) {
  const X = (x) => 30 + x * 260, Y = (y) => 180 - y * 160;
  const path = (pts) => pts.map(([x, y]) => `${X(x).toFixed(1)},${Y(y).toFixed(1)}`).join(" ");
  const extra = (opts.diag ? `<line x1="30" y1="180" x2="290" y2="20" stroke="#B4BDCC" stroke-dasharray="4 4"/>` : "")
    + (opts.base != null ? `<line x1="30" y1="${Y(opts.base)}" x2="290" y2="${Y(opts.base)}" stroke="#B4BDCC" stroke-dasharray="4 4"/>` : "");
  const lines = series.map((s) => `<polyline points="${path(s.points)}" fill="none" stroke="${s.color}" stroke-width="${s.width || 2}"/>`
    + (s.dots ? s.points.map(([x, y]) => `<circle cx="${X(x)}" cy="${Y(y)}" r="3.5" fill="${s.color}"/>`).join("") : "")).join("");
  // подписи осей: 0 и 1 у делений, название оси отдельно
  return `<svg viewBox="0 0 310 214" role="img" aria-label="${esc(opts.title)}" class="chart">
    <line x1="30" y1="180" x2="290" y2="180" stroke="#D5DBE6"/><line x1="30" y1="20" x2="30" y2="180" stroke="#D5DBE6"/>
    ${extra}${lines}
    <text x="30" y="192" font-size="9" fill="#69728A" text-anchor="middle">0</text><text x="290" y="192" font-size="9" fill="#69728A" text-anchor="middle">1</text>
    <text x="24" y="183" font-size="9" fill="#69728A" text-anchor="end">0</text><text x="24" y="23" font-size="9" fill="#69728A" text-anchor="end">1</text>
    <text x="160" y="208" font-size="10" fill="#69728A" text-anchor="middle">${esc(opts.x)}</text>
    <text x="30" y="12" font-size="10" fill="#69728A">${esc(opts.y)}</text></svg>`;
}

// Каскад SHAP: от среднего клиента к прогнозу, каждая полоса начинается там, где закончилась предыдущая.
// items: [{text, pp}] по убыванию влияния, pp в процентных пунктах; base и prob в долях
function waterfall(items, base, prob) {
  const W = 740, L = 250, R = 670, top = 34, H = 26, G = 32, n = items.length;
  // концы полос считаем снизу вверх: нижняя полоса стартует от среднего клиента
  let s = base * 100;
  const ends = [];
  for (let k = n - 1; k >= 0; k--) { const a = s; s += items[k].pp; ends[k] = [a, s]; }
  const all = ends.flat().concat(base * 100, prob * 100);
  const step = Math.max(...all) - Math.min(...all) > 50 ? 25 : 10;
  const lo = Math.max(0, Math.floor((Math.min(...all) - 3) / step) * step);
  const hi = Math.min(100, Math.ceil((Math.max(...all) + 3) / step) * step);
  const x = (p) => L + ((p - lo) / (hi - lo)) * (R - L);
  const bottom = top + n * G;
  let o = "";
  for (let t = lo; t <= hi; t += step) {
    o += `<line x1="${x(t)}" y1="${top - 8}" x2="${x(t)}" y2="${bottom}" stroke="#EEF0F4"/>`
      + `<text x="${x(t)}" y="${bottom + 18}" font-size="12" text-anchor="middle" fill="#69728A">${t} %</text>`;
  }
  // точка отсчёта внизу и итог сверху
  o += `<line x1="${x(base * 100)}" y1="${top - 8}" x2="${x(base * 100)}" y2="${bottom + 4}" stroke="#69728A" stroke-dasharray="3 3"/>`
    + `<text x="${x(base * 100)}" y="${bottom + 36}" font-size="13" text-anchor="middle" fill="#69728A">средний клиент ${Math.round(base * 100)} %</text>`
    + `<line x1="${x(prob * 100)}" y1="${top - 14}" x2="${x(prob * 100)}" y2="${top + H}" stroke="#69728A" stroke-dasharray="3 3"/>`
    + `<text x="${x(prob * 100)}" y="${top - 18}" font-size="14" font-weight="600" text-anchor="${x(prob * 100) > R - 50 ? "end" : x(prob * 100) < L + 50 ? "start" : "middle"}" fill="#27324A">прогноз ${fmtProb(prob)}</text>`;
  items.forEach((it, k) => {
    const y = top + k * G, [a, b] = ends[k];
    const l = x(Math.min(a, b)), r = x(Math.max(a, b)), w = r - l, tip = Math.min(7, w);
    const col = it.pp >= 0 ? COLORS.высокий : COLORS.минус;
    o += `<text x="${L - 12}" y="${y + H / 2 + 4}" font-size="14" text-anchor="end" fill="#27324A">${esc(it.text)}</text>`;
    if (w > 0.5) {
      const pts = it.pp >= 0
        ? `${l},${y} ${r - tip},${y} ${r},${y + H / 2} ${r - tip},${y + H} ${l},${y + H}`
        : `${r},${y} ${l + tip},${y} ${l},${y + H / 2} ${l + tip},${y + H} ${r},${y + H}`;
      o += `<polygon points="${pts}" fill="${col}" stroke="${col}" stroke-width="1.5" stroke-linejoin="round"/>`;
    } else {
      o += `<line x1="${l}" y1="${y + 3}" x2="${l}" y2="${y + H - 3}" stroke="#B4BDCC"/>`;
    }
    // тонкая связка к началу следующей полосы
    if (k < n - 1) o += `<line x1="${x(ends[k + 1][1])}" y1="${y + H}" x2="${x(ends[k + 1][1])}" y2="${y + G}" stroke="#B4BDCC" stroke-dasharray="2 2"/>`;
    const sign = it.pp > 0 ? "+" : it.pp < 0 ? "−" : "";
    const lab = `${sign}${Math.abs(it.pp).toFixed(1).replace(".", ",")} п.п.`;
    // подпись снаружи полосы: у отрицательной слева, но если слева не хватает места до названий признаков, то справа
    const right = it.pp >= 0 || l - 6 - lab.length * 7 < L + 4;
    o += w > 70
      ? `<text x="${(l + r) / 2}" y="${y + H / 2 + 4}" font-size="12" font-weight="600" text-anchor="middle" fill="#fff">${lab}</text>`
      : `<text x="${right ? r + 6 : l - 6}" y="${y + H / 2 + 4}" font-size="12" font-weight="600" text-anchor="${right ? "start" : "end"}" fill="${it.pp === 0 ? "#69728A" : it.pp > 0 ? "#A8443A" : "#5A76B8"}">${lab}</text>`;
  });
  return `<svg class="wf" viewBox="0 0 ${W} ${bottom + 46}" role="img" aria-label="Каскад вкладов признаков от ${Math.round(base * 100)} % до ${fmtProb(prob)}">${o}</svg>`;
}