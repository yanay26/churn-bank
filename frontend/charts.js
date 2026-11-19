// Графики без внешних библиотек: полосы, круговая диаграмма, кривые, тепловая карта

const COLORS = {
  высокий: "#B3261E", средний: "#E0A030", низкий: "#A9C2E0",
  "социально-демографические": "#8A97A8", финансовые: "#E0A030", продуктовые: "#1E4D8C",
  поведенческие: "#B3261E", цифровые: "#2E8B87", коммуникационные: "#7A5BA8",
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
    return `${COLORS[g]} ${from}% ${acc * 100}%`;
  });
  const label = ["высокий", "средний", "низкий"].map((g) => `${g} ${fmtPct(groups[g].share)}`).join(", ");
  return `<div class="donut" role="img" aria-label="Группы риска: ${label}" style="background: conic-gradient(${parts.join(",")})">
    <div class="donut-hole"><b style="font-size:20px">${fmtInt(total)}</b><span class="sub">клиентов</span></div></div>`;
}

// Горизонтальные полосы. rows: [{label, value, color, text}], max — значение на всю ширину
function barChart(rows, max, opts = {}) {
  const line = opts.line != null ? `<div style="position:absolute;top:-3px;bottom:-3px;left:${(opts.line / max) * 100}%;border-left:2px dashed #5B6573"></div>` : "";
  return `<div class="bars">${rows.map((r) => `
    <div class="bar-row">
      <div class="stack"><span>${esc(r.label)}</span>${r.note ? `<span class="sub">${esc(r.note)}</span>` : ""}</div>
      <div class="bar-track" style="height:${opts.height || 16}px;${opts.bg ? "background:#F0F2F5;border-radius:4px" : ""}">
        <div class="bar-fill" style="width:${Math.max(0, (r.value / max) * 100)}%;background:${r.color}"></div>${line}
      </div>
      <span class="bar-val">${esc(r.text)}</span>
    </div>`).join("")}</div>`;
}

// Линейный график в квадрате 0..1 (кривые PR, ROC, калибровка).
// series: [{points: [[x, y], ...], color, width}], diag — пунктир по диагонали, base — пунктир на уровне y
function curveChart(series, opts) {
  const X = (x) => 30 + x * 260, Y = (y) => 180 - y * 160;
  const path = (pts) => pts.map(([x, y]) => `${X(x).toFixed(1)},${Y(y).toFixed(1)}`).join(" ");
  const extra = (opts.diag ? `<line x1="30" y1="180" x2="290" y2="20" stroke="#9AA8BA" stroke-dasharray="4 4"/>` : "")
    + (opts.base != null ? `<line x1="30" y1="${Y(opts.base)}" x2="290" y2="${Y(opts.base)}" stroke="#9AA8BA" stroke-dasharray="4 4"/>` : "");
  const lines = series.map((s) => `<polyline points="${path(s.points)}" fill="none" stroke="${s.color}" stroke-width="${s.width || 2}"/>`
    + (s.dots ? s.points.map(([x, y]) => `<circle cx="${X(x)}" cy="${Y(y)}" r="3.5" fill="${s.color}"/>`).join("") : "")).join("");
  // подписи осей: 0 и 1 у делений, название оси отдельно
  return `<svg viewBox="0 0 310 214" role="img" aria-label="${esc(opts.title)}" class="chart">
    <line x1="30" y1="180" x2="290" y2="180" stroke="#C9D0DA"/><line x1="30" y1="20" x2="30" y2="180" stroke="#C9D0DA"/>
    ${extra}${lines}
    <text x="30" y="192" font-size="9" fill="#5B6573" text-anchor="middle">0</text><text x="290" y="192" font-size="9" fill="#5B6573" text-anchor="middle">1</text>
    <text x="24" y="183" font-size="9" fill="#5B6573" text-anchor="end">0</text><text x="24" y="23" font-size="9" fill="#5B6573" text-anchor="end">1</text>
    <text x="160" y="208" font-size="10" fill="#5B6573" text-anchor="middle">${esc(opts.x)}</text>
    <text x="30" y="12" font-size="10" fill="#5B6573">${esc(opts.y)}</text></svg>`;
}

// Тепловая карта корреляций
function heatmap(names, values) {
  const n = names.length;
  let html = `<div class="heat" role="img" aria-label="Корреляции признаков" style="grid-template-columns:110px repeat(${n}, minmax(0,1fr))"><span></span>`;
  html += names.map((nm) => `<span class="colname">${esc(nm)}</span>`).join("");
  values.forEach((row, i) => {
    html += `<span class="name">${esc(names[i])}</span>`;
    row.forEach((v) => {
      const a = Math.min(1, Math.abs(v) / 0.35);
      const bg = v >= 0 ? `rgba(179,38,30,${(a * 0.85).toFixed(2)})` : `rgba(61,111,168,${(a * 0.85).toFixed(2)})`;
      html += `<span class="cell" style="background:${bg};color:${a > 0.6 ? "#fff" : "#1B2430"}">${v === 1 ? "1" : fmt2(v)}</span>`;
    });
  });
  return html + "</div>";
}

// Вклад признаков в прогноз клиента (процентные пункты), полосы вправо и влево от центра
function waterfall(items) {
  const max = Math.max(10, ...items.map((i) => Math.abs(i.pp)));
  return items.map((i) => {
    const w = (Math.abs(i.pp) / max) * 100;
    const pos = i.pp > 0 ? `<div style="width:${w}%;background:#B3261E;border-radius:0 4px 4px 0"></div>` : "";
    const neg = i.pp < 0 ? `<div style="width:${w}%;background:#3D6FA8;border-radius:4px 0 0 4px"></div>` : "";
    const sign = i.pp > 0 ? "+" : i.pp < 0 ? "−" : "";
    return `<div class="wf-row"><span>${esc(i.text)}</span>
      <div class="wf-bar"><div class="wf-half left">${neg}</div><div class="wf-half">${pos}</div></div>
      <span class="num" style="text-align:right;font-weight:600;color:${i.pp > 0 ? "#8C1D18" : "#1E4D8C"}">${sign}${Math.abs(i.pp).toFixed(1).replace(".", ",")} п.п.</span></div>`;
  }).join("");
}

// Цвет точки по значению признака: синий (низкое) -> жёлтый -> красный (высокое)
function swarmColor(u) {
  const mix = (a, b, t) => Math.round(a + (b - a) * t);
  if (u < 0.5) { const t = u * 2; return `rgb(${mix(61, 224, t)},${mix(111, 160, t)},${mix(168, 48, t)})`; }
  const t = (u - 0.5) * 2; return `rgb(${mix(224, 179, t)},${mix(160, 38, t)},${mix(48, 30, t)})`;
}

// Точечный график SHAP: каждая точка — клиент. features — порядок строк, names — подписи
function beeswarm(swarm, features, names) {
  const all = features.flatMap((f) => swarm[f].map((d) => Math.abs(d[0])));
  const lim = Math.max(...all, 1e-9);
  let seed = 7;
  const rnd = () => { seed = (seed * 9301 + 49297) % 233280; return seed / 233280; };
  return features.map((f) => `<div class="swarm-row"><span>${esc(names[f] || f)}</span><div class="swarm-track"><div class="mid"></div>${
    swarm[f].map(([v, u]) => `<span class="pt" style="left:calc(${50 + (v / lim) * 48}% - 3px);top:${4 + Math.round(rnd() * 18)}px;background:${swarmColor(u)}"></span>`).join("")
  }</div></div>`).join("");
}