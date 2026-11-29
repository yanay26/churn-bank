// Интерфейс системы: вход, главная, «О модели», «История», «Пользователи». Данные приходят от сервера FastAPI

const state = {
  token: localStorage.getItem("token"),
  username: localStorage.getItem("username"),
  role: localStorage.getItem("role"),   // analyst, manager или admin
  runId: localStorage.getItem("runId"),
  run: null,           // итоги текущего прогноза
  file: null,          // выбранный файл
  filters: { risk_group: "", factor: "", q: "", sort: "priority" },
  page: 1,
  pageSize: 10,
  selected: null,      // клиент, по которому открыто объяснение
  cut: 0,              // выбранный разрез в «Анализе данных»
  model: null,         // данные «О модели»
  modelSel: null,      // модель, выбранная в таблице сравнения
};

const view = document.getElementById("view");
const $ = (sel) => document.querySelector(sel);

// ---------- Запросы к серверу ----------

async function api(path, opts = {}) {
  const headers = opts.headers || {};
  if (state.token) headers.Authorization = "Bearer " + state.token;
  const resp = await fetch(path, { ...opts, headers });
  if (resp.status === 401 && path !== "/auth/login") {
    logout();
    throw new Error("Сессия истекла, войдите заново");
  }
  if (!resp.ok) {
    let msg = "Ошибка сервера (" + resp.status + ")";
    try { msg = (await resp.json()).detail || msg; } catch (e) { /* ответ не JSON */ }
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  return opts.raw ? resp : resp.json();
}

function query(params) {
  const q = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => { if (v !== "" && v != null) q.set(k, v); });
  return q.toString();
}

// Скачивание файла с токеном: обычная ссылка не передаёт заголовок авторизации
async function download(runId, params) {
  const resp = await api(`/forecasts/${runId}/download?${query(params)}`, { raw: true });
  const url = URL.createObjectURL(await resp.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = `clients_forecast_${runId}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}

// ---------- Вход и выход ----------

function logout() {
  ["token", "username", "role", "runId"].forEach((k) => localStorage.removeItem(k));
  Object.assign(state, { token: null, username: null, role: null, runId: null, run: null, model: null });
  location.hash = "#login";
  render();
}

function renderLogin() {
  view.innerHTML = `
  <div class="login-wrap"><div class="login">
    <div class="brand">
      <svg width="40" height="40" viewBox="0 0 40 40" aria-hidden="true"><rect width="40" height="40" rx="10" fill="#1E4D8C"></rect><path d="M10 27 L17 19 L22 23 L30 13" stroke="#FFFFFF" stroke-width="2.6" fill="none" stroke-linecap="round" stroke-linejoin="round"></path><circle cx="30" cy="13" r="2.6" fill="#F2B544"></circle></svg>
      <div>Прогноз оттока клиентов<small>Информационная система коммерческого банка</small></div>
    </div>
    <form id="login-form">
      <h1>Вход</h1>
      <div class="field"><label for="login">Логин</label><input class="input" id="login" autocomplete="username" required></div>
      <div class="field"><label for="pass">Пароль</label><input class="input" id="pass" type="password" autocomplete="current-password" required></div>
      <button class="btn" type="submit">Войти</button>
      <div class="error" id="login-error" role="alert"></div>
    </form>
  </div></div>`;

  $("#login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = new URLSearchParams({ username: $("#login").value, password: $("#pass").value });
    try {
      const res = await api("/auth/login", { method: "POST", body });
      state.token = res.access_token;
      state.username = res.username;
      state.role = res.role;
      localStorage.setItem("token", res.access_token);
      localStorage.setItem("username", res.username);
      localStorage.setItem("role", res.role);
      location.hash = "#" + startPage();
    } catch (err) {
      $("#login-error").textContent = err.message;
    }
  });
}

// ---------- Главная ----------

async function renderMain() {
  view.innerHTML = `<div class="page">${uploadCard()}<div id="results" class="results"></div></div>`;
  bindUpload();
  if (!state.run && state.runId) {
    try { state.run = await api(`/forecasts/${state.runId}`); } catch (e) { state.runId = null; localStorage.removeItem("runId"); }
  }
  if (state.run) renderResults();
}

function uploadCard() {
  const f = state.file;
  const check = state.run ? checkLine(state.run) : "";
  return `<section class="card">
    <h1>Загрузка данных клиентов</h1>
    <div class="upload">
      <label class="drop" id="drop" for="file">
        <svg width="36" height="36" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="#1E4D8C" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"></path><path d="M14 3v5h5"></path><path d="M9 14h6M9 17h4"></path></svg>
        <div class="stack" style="flex:1;min-width:0">
          <span class="drop-name">${f ? esc(f.name) : "Выберите или перетащите файл"}</span>
          <span class="sub">${f ? (f.size / 1024).toFixed(0) + " КБ" : "CSV или Excel с данными клиентов"}</span>
        </div>
        <span class="btn ghost">${f ? "Другой файл" : "Выбрать файл"}</span>
      </label>
      <input type="file" id="file" accept=".csv,.xlsx,.xls" hidden>
      <button class="btn" id="run-btn" type="button" ${f ? "" : "disabled"}>Рассчитать прогноз</button>
    </div>
    <div class="error" id="upload-error" role="alert"></div>
    ${check}
  </section>`;
}

// Строка «Файл принят», группы признаков раскрываются по клику
function checkLine(run) {
  const c = run.check;
  const dropped = c.dropped_columns.length ? `. Исключены персональные и служебные данные: ${esc(c.dropped_columns.join(", "))}` : "";
  const removed = c.rows_in - c.rows_out;
  const cls = { есть: "ok", частично: "part", нет: "no" };
  return `<details class="check">
    <summary><svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="#1F6B45" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12l5 5 9-10"></path></svg>
      ${esc(run.file_name)}: принято ${fmtInt(c.rows_out)} клиентов${removed ? ` (отброшено строк с ошибками: ${fmtInt(removed)})` : ""}${dropped}</summary>
    <div class="groups">${Object.values(c.groups).map((g) => `
      <div class="group-box"><div class="head-line"><b style="font-size:13px">${esc(g.name)}</b><span class="badge ${cls[g.status]}">${esc(g.status)}</span></div>
      <span class="sub">${g.columns.length ? esc(g.columns.join(", ")) : "нет в файле"}</span></div>`).join("")}</div>
  </details>`;
}

function bindUpload() {
  const input = $("#file"), drop = $("#drop");
  const choose = (file) => { if (file) { state.file = file; renderMain(); } };
  input.addEventListener("change", () => choose(input.files[0]));
  drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => { e.preventDefault(); choose(e.dataTransfer.files[0]); });

  $("#run-btn").addEventListener("click", async () => {
    const btn = $("#run-btn");
    btn.disabled = true;
    btn.textContent = "Считаем…";
    const form = new FormData();
    form.append("file", state.file);
    try {
      state.run = await api("/forecasts", { method: "POST", body: form });
      state.runId = String(state.run.forecast_id);
      localStorage.setItem("runId", state.runId);
      Object.assign(state, { file: null, page: 1, selected: null, filters: { risk_group: "", factor: "", q: "", sort: "priority" } });
      renderMain();
    } catch (err) {
      $("#upload-error").textContent = err.message;
      btn.disabled = false;
      btn.textContent = "Рассчитать прогноз";
    }
  });
}

function renderResults() {
  const s = state.run.summary;
  const groupRow = (g, title, range) => `<div style="display:flex;align-items:center;gap:8px">
    <span class="dot" style="width:12px;height:12px;background:${COLORS[g]}"></span>
    <span><b>${title}</b> (${range}) · ${fmtInt(s.groups[g].count)} · ${fmtPct(s.groups[g].share)}</span></div>`;
  const usedGroups = [...new Set(s.importance.map((i) => i.group))];

  $("#results").innerHTML = `
  <section class="stack" style="gap:24px">
    <h2 style="font-size:22px">Результаты</h2>
    <div class="kpis">
      <div class="kpi hero"><span class="cap">Ожидаемый отток</span>
        <div style="display:flex;align-items:baseline;gap:14px;flex-wrap:wrap"><span class="val">${fmtInt(s.expected_churn)} клиентов</span><span class="pct">${fmtPct(s.expected_share)}</span></div>
</div>
      <div class="kpi"><span class="cap">Клиентов в расчёте</span><span class="val">${fmtInt(s.clients)}</span></div>
      ${s.balance_at_risk != null ? `<div class="kpi"><span class="cap">Остатки на счетах клиентов высокого риска</span><span class="val">${fmtMoney(s.balance_at_risk)}</span></div>` : ""}
    </div>
    <div class="row">
      <div class="card tight" style="flex:1 1 360px"><h3>Группы риска</h3>
        <div class="donut-wrap center">${donutChart(s.groups, s.clients)}
          <div class="stack" style="gap:12px">${groupRow("высокий", "Высокий", "от 50 %")}${groupRow("средний", "Средний", "30–50 %")}${groupRow("низкий", "Низкий", "до 30 %")}</div>
        </div></div>
      <div class="card tight" style="flex:2 1 520px">
        <h3>Что сильнее всего влияет на отток</h3>
        ${barChart(s.importance.map((i) => ({ label: i.name, value: i.share, color: COLORS[i.group], text: fmtPct(i.share) })), s.importance[0].share, { height: 14 })}
        <div class="legend">${usedGroups.map((g) => `<span><span class="dot" style="background:${COLORS[g]}"></span>${esc(g)}</span>`).join("")}</div>
      </div>
    </div>
  </section>

  <section class="card">
    <div class="head-line">
      <div class="stack"><h2>Клиенты</h2><span class="sub">Нажмите на строку, чтобы увидеть объяснение по клиенту.</span></div>
      <button class="btn outline" id="dl-btn" type="button"><svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4v11"></path><path d="M7 10l5 5 5-5"></path><path d="M5 20h14"></path></svg>Скачать список (CSV)</button>
    </div>
    <div class="filters">
      <div class="field"><label for="f-group">Группа риска</label>
        <select class="select" id="f-group"><option value="">Все группы</option><option>высокий</option><option>средний</option><option>низкий</option></select></div>
      <div class="field"><label for="f-factor">Фактор риска</label><select class="select" id="f-factor"><option value="">Все факторы</option></select></div>
      <div class="field"><label for="f-sort">Сортировка</label>
        <select class="select" id="f-sort"><option value="priority">По приоритету (вероятность × ценность)</option><option value="probability">По вероятности ухода</option></select></div>
      <div class="field"><label for="f-q">Поиск по ID клиента</label><input class="input" id="f-q" type="search" placeholder="например, 15634602"></div>
    </div>
    <div id="clients"><div class="spinner">Загрузка…</div></div>
  </section>

  <section class="card" id="explain" hidden></section>

  <section class="row" style="align-items:flex-start">
      <div class="card tight" style="flex:3 1 560px" id="segments"></div>
      <div class="card tight" style="flex:2 1 420px">
        <div class="stack"><h3>Корреляции признаков</h3><span class="sub">Как признаки связаны между собой и с прогнозом ухода (коэффициент Пирсона)</span></div>
        ${heatmap(s.analysis.corr.names, s.analysis.corr.values)}
        <div class="legend"><span>−1</span><span style="flex:1;height:8px;border-radius:4px;background:linear-gradient(90deg,#3D6FA8,#F4F6F9,#B3261E)"></span><span>+1</span></div>
      </div>
  </section>`;

  $("#f-group").value = state.filters.risk_group;
  $("#f-q").value = state.filters.q;
  $("#f-sort").value = state.filters.sort;
  $("#f-sort").addEventListener("change", (e) => { state.filters.sort = e.target.value; state.page = 1; loadClients(); });
  $("#f-group").addEventListener("change", (e) => { state.filters.risk_group = e.target.value; state.page = 1; loadClients(); });
  $("#f-factor").addEventListener("change", (e) => { state.filters.factor = e.target.value; state.page = 1; loadClients(); });
  let timer;
  $("#f-q").addEventListener("input", (e) => {
    clearTimeout(timer);
    timer = setTimeout(() => { state.filters.q = e.target.value.trim(); state.page = 1; loadClients(); }, 300);
  });
  $("#dl-btn").addEventListener("click", () => download(state.runId, state.filters).catch((e) => alertBox(e.message)));

  renderSegments();
  loadClients();
}

function alertBox(msg) {
  $("#clients").insertAdjacentHTML("afterbegin", `<div class="error" role="alert">${esc(msg)}</div>`);
}

const riskClass = { высокий: "high", средний: "medium", низкий: "low" };

async function loadClients() {
  const box = $("#clients");
  let data;
  try {
    data = await api(`/forecasts/${state.runId}/clients?${query({ ...state.filters, page: state.page, page_size: state.pageSize })}`);
  } catch (e) { box.innerHTML = `<div class="error">${esc(e.message)}</div>`; return; }

  // варианты фильтра по фактору приходят с сервера
  const sel = $("#f-factor");
  sel.innerHTML = `<option value="">Все факторы</option>` + data.factors.map((f) => `<option>${esc(f)}</option>`).join("");
  sel.value = state.filters.factor;

  const pages = Math.max(1, Math.ceil(data.total / state.pageSize));
  if (!data.rows.length) { box.innerHTML = `<div class="empty">Клиентов с такими условиями нет</div>`; return; }

  box.innerHTML = `<div class="table-box"><table>
    <thead><tr><th scope="col">ID клиента</th><th scope="col">Вероятность ухода</th><th scope="col">Группа</th><th scope="col">Ценность</th><th scope="col">Главный фактор риска</th></tr></thead>
    <tbody>${data.rows.map((r) => `<tr class="click ${r.client_id === state.selected ? "selected" : ""}" data-id="${esc(r.client_id)}" tabindex="0">
      <td class="num"><b style="font-weight:500">${esc(r.client_id)}</b></td>
      <td><div class="pbar"><div class="track"><div class="fill" style="width:${r.probability * 100}%;background:${COLORS[r.risk_group]}"></div></div><b class="num">${fmtProb(r.probability)}</b></div></td>
      <td><span class="badge ${riskClass[r.risk_group]}">${esc(r.risk_group)}</span></td>
      <td>${esc(r.value)}</td><td>${esc(r.main_factor)}</td></tr>`).join("")}</tbody></table></div>
    <div class="pager"><span>${fmtInt((state.page - 1) * state.pageSize + 1)}–${fmtInt(Math.min(state.page * state.pageSize, data.total))} из ${fmtInt(data.total)}</span>
      <div class="pages">${pagerButtons(pages)}</div></div>`;

  box.querySelectorAll("tr.click").forEach((tr) => {
    const open = () => showExplain(tr.dataset.id);
    tr.addEventListener("click", open);
    tr.addEventListener("keydown", (e) => { if (e.key === "Enter") open(); });
  });
  box.querySelectorAll(".pages button[data-p]").forEach((b) => b.addEventListener("click", () => { state.page = Number(b.dataset.p); loadClients(); }));

  if (!state.selected) showExplain(data.rows[0].client_id, false);
}

// Кнопки страниц: первая, последняя и соседние с текущей
function pagerButtons(pages) {
  const p = state.page;
  const nums = [...new Set([1, p - 1, p, p + 1, pages])].filter((n) => n >= 1 && n <= pages).sort((a, b) => a - b);
  let html = `<button type="button" aria-label="Предыдущая страница" data-p="${p - 1}" ${p === 1 ? "disabled" : ""}>‹</button>`;
  nums.forEach((n, i) => {
    if (i && n - nums[i - 1] > 1) html += `<button type="button" disabled>…</button>`;
    html += `<button type="button" data-p="${n}" class="${n === p ? "cur" : ""}">${n}</button>`;
  });
  return html + `<button type="button" aria-label="Следующая страница" data-p="${p + 1}" ${p === pages ? "disabled" : ""}>›</button>`;
}

async function showExplain(id, scroll = true) {
  state.selected = id;
  document.querySelectorAll("#clients tr.click").forEach((tr) => tr.classList.toggle("selected", tr.dataset.id === id));
  const box = $("#explain");
  let e;
  try { e = await api(`/forecasts/${state.runId}/clients/${encodeURIComponent(id)}`); } catch (err) { return; }
  box.hidden = false;
  box.innerHTML = `
    <div class="head-line">
      <div class="stack"><h2>Почему клиент ${esc(e.client_id)} в группе риска</h2><span class="sub">Вклад каждого признака в прогноз (SHAP), в процентных пунктах вероятности</span></div>
      <div style="display:flex;gap:10px;align-items:center"><span class="badge ${riskClass[e.risk_group]}">${esc(e.risk_group)} риск</span><b style="font-size:28px">${fmtProb(e.probability)}</b></div>
    </div>
    <div class="row" style="gap:24px">
      <div class="stack" style="flex:3 1 560px;gap:10px">
        <div class="wf-row sub"><span>Средний клиент (точка отсчёта)</span><div style="height:1px;background:#E3E7ED"></div><b class="num" style="text-align:right">${Math.round(e.base * 100)} %</b></div>
        ${waterfall(e.contributions)}
        <div class="wf-row"><b>Прогноз для клиента</b><div style="height:1px;background:#E3E7ED"></div><b class="num" style="text-align:right">${fmtProb(e.probability)}</b></div>
        <div class="legend"><span><span class="dot" style="background:#B3261E"></span>повышает риск</span><span><span class="dot" style="background:#3D6FA8"></span>снижает риск</span></div>
      </div>
      <div class="stack" style="flex:2 1 320px;gap:12px">
        <div class="box grey"><span class="sub">Главный фактор риска</span><b style="font-size:15px">${esc(e.main_factor)}</b></div>
        <div class="box blue"><span class="sub" style="color:#1E4D8C;font-weight:600">Рекомендуемое действие</span><span style="font-size:15px;line-height:1.5">${esc(e.action || "Действий не требуется")}</span></div>
        <div class="grid" style="grid-template-columns:1fr 1fr">
          <div class="group-box"><span class="sub">Ценность</span><b>${esc(e.value)}</b></div>
          <div class="group-box"><span class="sub">Остаток на счетах</span><b>${e.balance != null ? fmtInt(e.balance) + " у.е." : "—"}</b></div>
        </div>
      </div>
    </div>`;
  if (scroll) box.scrollIntoView({ behavior: "smooth", block: "start" });
}

// Средняя вероятность ухода по сегментам с переключателем разреза
function renderSegments() {
  const a = state.run.summary.analysis;
  const avg = state.run.summary.expected_share;
  if (!a.segments.length) { $("#segments").innerHTML = `<h3>Прогноз ухода по сегментам</h3><div class="empty">Нет данных для разрезов</div>`; return; }
  const seg = a.segments[Math.min(state.cut, a.segments.length - 1)];
  const max = Math.max(...seg.rows.map((r) => r.mean_p), avg) * 1.1;
  $("#segments").innerHTML = `
    <div class="head-line"><h3>Прогноз ухода по сегментам</h3>
      <div class="tabs" role="group" aria-label="Разрез">${a.segments.map((s, i) => `<button type="button" data-i="${i}" aria-pressed="${i === state.cut}" class="${i === state.cut ? "on" : ""}">${esc(s.name)}</button>`).join("")}</div></div>
    ${barChart(seg.rows.map((r) => ({ label: r.label, note: fmtInt(r.count) + " кл.", value: r.mean_p, color: r.mean_p > avg ? "#B3261E" : "#3D6FA8", text: fmtPct(r.mean_p) })), max, { line: avg, height: 26, bg: true })}
    <div class="legend"><span><span style="width:18px;border-top:2px dashed #5B6573"></span>среднее ${fmtPct(avg)}</span></div>`;
  $("#segments").querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => { state.cut = Number(b.dataset.i); renderSegments(); }));
}

// ---------- О модели ----------

const MODEL_COLORS = { CatBoost: "#1E4D8C", RandomForest: "#E0A030", LogisticRegression: "#8A97A8" };
const MODEL_NAMES = { CatBoost: "CatBoost", RandomForest: "Random Forest", LogisticRegression: "Logistic Regression" };
const BALANCING_NAMES = { weights: "взвешивание классов", smote: "SMOTENC" };

async function renderModel() {
  view.innerHTML = `<div class="page"><div class="spinner">Загрузка…</div></div>`;
  if (!state.model) {
    try { [state.model, state.models] = await Promise.all([api("/model"), api("/models")]); }
    catch (e) { view.innerHTML = `<div class="page"><div class="card error">${esc(e.message)}</div></div>`; return; }
  }
  const m = state.model;
  state.modelSel = state.modelSel || m.model;
  const rows = m.comparison.filter((r) => r.balancing === m.balancing);
  const sel = rows.find((r) => r.model === state.modelSel) || rows[0];

  const cards = [
    ["PR-AUC", fmt2(sel.pr_auc), `Качество поиска уходящих клиентов при всех порогах. У случайного выбора ${fmt2(m.val_churned / m.val_size)}.`],
    ["Recall (полнота)", fmtPct(sel.recall, 0), "Доля найденных моделью среди всех ушедших клиентов."],
    ["Precision (точность)", fmtPct(sel.precision, 0), "Доля действительно ушедших среди клиентов, отмеченных моделью."],
    ["ROC-AUC", fmt2(sel.roc_auc), "Вероятность того, что модель оценит уходящего клиента выше лояльного."],
  ];
  const series = (key) => rows.map((r) => ({ points: m.curves[r.model][key], color: MODEL_COLORS[r.model], width: r.model === sel.model ? 3.5 : 1.8 }));
  const order = Object.keys(m.importance);
  const legend = `<div class="legend">${rows.map((r) => `<span><span style="width:16px;height:3px;background:${MODEL_COLORS[r.model]}"></span>${MODEL_NAMES[r.model]}</span>`).join("")}</div>`;

  view.innerHTML = `<div class="page">
    <h1 style="font-size:24px">О модели</h1>

    <section class="card">
      <div class="stack"><h2 style="font-size:18px">Сравнение моделей</h2><span class="sub">Нажмите на строку, чтобы посмотреть подробности ниже.</span></div>
      <div class="table-box"><table>
        <thead><tr><th scope="col">Модель</th><th scope="col" style="background:#E8EFF8;color:#1E4D8C">PR-AUC</th><th scope="col">ROC-AUC</th><th scope="col">Precision</th><th scope="col">Recall</th><th scope="col">F1</th></tr></thead>
        <tbody>${rows.map((r) => `<tr class="click ${r.model === sel.model ? "selected" : ""}" data-m="${r.model}" tabindex="0">
          <td><b>${MODEL_NAMES[r.model]}</b> ${r.model === m.model ? `<span class="badge ok">используется</span>` : ""}</td>
          <td class="num" style="background:#F5F8FC"><b>${fmt2(r.pr_auc)}</b></td><td class="num">${fmt2(r.roc_auc)}</td>
          <td class="num">${fmtPct(r.precision, 0)}</td><td class="num">${fmtPct(r.recall, 0)}</td><td class="num">${fmt2(r.f1)}</td></tr>`).join("")}</tbody></table></div>
    </section>

    <div class="head-line" style="justify-content:flex-start"><h2 style="font-size:18px">Качество модели ${MODEL_NAMES[sel.model]}</h2>
      <span class="sub">на проверочной части: ${fmtInt(m.val_size)} клиентов, из них ${fmtInt(m.val_churned)} ушли</span></div>
    <section class="grid" style="grid-template-columns:repeat(4,minmax(0,1fr))">${cards.map(([n, v, t]) => `
      <div class="kpi" style="padding:18px"><span class="sub">${n}</span><span class="val" style="font-size:26px">${v}</span><span style="font-size:13px;line-height:1.45;color:#3A4452">${t}</span></div>`).join("")}</section>

    <section class="grid" style="grid-template-columns:repeat(2,minmax(0,1fr));gap:16px">
      <div class="card tight"><h3>Кривая «точность — полнота» (PR)</h3>
        ${curveChart(series("pr"), { x: "Recall", y: "Precision", base: m.val_churned / m.val_size, title: "PR-кривые моделей" })}
        ${legend}
        <span class="sub">Пунктир показывает результат случайного выбора</span></div>
      <div class="card tight"><h3>ROC-кривая</h3>
        ${curveChart(series("roc"), { x: "Доля ложных тревог", y: "Полнота", diag: true, title: "ROC-кривые моделей" })}
        ${legend}
        <span class="sub">Пунктир показывает результат случайного выбора</span></div>
    </section>

    <section class="row">
      <div class="card tight" style="flex:1 1 380px"><h3>Матрица ошибок</h3>
        <div class="cm"><span></span><span class="sub" style="text-align:center">Прогноз: уйдёт</span><span class="sub" style="text-align:center">Прогноз: останется</span>
          <span class="sub" style="display:flex;align-items:center">Факт: ушёл</span>
          <div class="c" style="background:#1E4D8C;color:#fff"><b>${fmtInt(sel.tp)}</b>найдены</div>
          <div class="c" style="background:#FBE9E7;color:#8C1D18"><b>${fmtInt(sel.fn)}</b>пропущены</div>
          <span class="sub" style="display:flex;align-items:center">Факт: остался</span>
          <div class="c" style="background:#FFF1D6;color:#7A4A00"><b>${fmtInt(sel.fp)}</b>лишний контакт</div>
          <div class="c" style="background:#E8EFF8;color:#1E4D8C"><b>${fmtInt(sel.tn)}</b>верно</div></div></div>
      <div class="card tight" style="flex:1 1 380px"><h3>Калибровка ${MODEL_NAMES[m.model]}: можно ли верить процентам</h3>
        ${curveChart([{ points: m.calibration, color: "#1E4D8C", width: 2.5, dots: true }], { x: "Прогноз модели", y: "Фактически ушли", diag: true, title: "Калибровочная кривая" })}
        <span style="font-size:13px;line-height:1.45;color:#3A4452">Чем ближе точки к диагонали, тем точнее проценты: среди клиентов с прогнозом около 60 % действительно уходят около 60 %. Brier score: ${fmt2(m.metrics.brier)}.</span></div>
    </section>

    <section class="card tight">
      <div class="stack"><h3>Как значения признаков влияют на риск (${MODEL_NAMES[m.model]})</h3>
        <span class="sub">Каждая точка — клиент. Правее центра — признак повышает риск, левее — снижает. Цвет — значение признака.</span></div>
      <div class="stack" style="gap:6px">${beeswarm(m.swarm, order, m.feature_names)}</div>
      <div class="legend" style="justify-content:space-between;padding-left:192px"><span>← снижает риск</span>
        <span>значение признака: низкое <span style="width:80px;height:8px;border-radius:4px;background:linear-gradient(90deg,#3D6FA8,#E0A030,#B3261E)"></span> высокое</span><span>повышает риск →</span></div>
    </section>

    <section class="card">
      <div class="stack"><h2 style="font-size:18px">Обученные модели</h2><span class="sub">Каждое обучение записывается в базу. Новые прогнозы строит действующая модель.</span></div>
      <div class="table-box"><table>
        <thead><tr><th scope="col">№</th><th scope="col">Дата обучения</th><th scope="col">Алгоритм</th><th scope="col">Балансировка</th><th scope="col">Порог</th><th scope="col">PR-AUC</th><th scope="col">ROC-AUC</th><th scope="col">Статус</th></tr></thead>
        <tbody>${(state.models || []).map((r) => `<tr><td><b>${r.id}</b></td><td class="num">${esc(r.trained_at)}</td>
          <td>${esc(MODEL_NAMES[r.algorithm] || r.algorithm)}</td><td>${esc(BALANCING_NAMES[r.balancing] || r.balancing || "—")}</td>
          <td class="num">${r.threshold != null ? fmt2(r.threshold) : "—"}</td><td class="num">${r.pr_auc != null ? fmt2(r.pr_auc) : "—"}</td>
          <td class="num">${r.roc_auc != null ? fmt2(r.roc_auc) : "—"}</td>
          <td>${r.is_active ? `<span class="badge ok">действующая</span>` : `<span class="sub">—</span>`}</td></tr>`).join("")}</tbody></table></div>
    </section>
  </div>`;

  view.querySelectorAll("tr[data-m]").forEach((tr) => tr.addEventListener("click", () => { state.modelSel = tr.dataset.m; renderModel(); }));
}

// ---------- История ----------

const ROLE_NAMES = { admin: "Администратор", analyst: "Аналитик", manager: "Менеджер" };

// Статус публикации в таблице истории
function statusCell(r) {
  if (!r.published) return `<span class="badge no">черновик</span>`;
  return `<div class="stack" style="gap:2px"><span class="badge ok" style="align-self:flex-start">опубликован</span>
    <span class="sub" style="font-size:12px">${esc(r.published_by)}, ${esc(r.published_at)}</span></div>`;
}

function historyActions(r) {
  if (!r.can_open) return "";
  const pub = r.can_publish
    ? `<button type="button" class="link-btn" data-pub="${r.id}" data-on="${r.published ? 0 : 1}">${r.published ? "Снять с публикации" : "Опубликовать"}</button>` : "";
  return `<div style="display:flex;gap:12px;justify-content:flex-end;flex-wrap:wrap">
    <button type="button" class="link-btn" data-open="${r.id}">Открыть</button><button type="button" class="link-btn" data-csv="${r.id}">CSV</button>${pub}</div>`;
}

async function renderHistory() {
  view.innerHTML = `<div class="page"><div class="spinner">Загрузка…</div></div>`;
  let runs;
  try { runs = await api("/forecasts"); } catch (e) { view.innerHTML = `<div class="page"><div class="card error">${esc(e.message)}</div></div>`; return; }
  const manager = state.role === "manager";
  const high = (r) => `${fmtInt(r.n_high)} (${fmtPct(r.n_high / r.n_clients)})`;
  const churn = (r) => fmtInt(r.expected_churn);

  // менеджер видит только опубликованные прогнозы, поэтому колонок меньше
  const head = manager
    ? `<th scope="col">№</th><th scope="col">Опубликован</th><th scope="col">Файл</th><th scope="col">Клиентов</th><th scope="col">Высокий риск</th><th scope="col">Ожидаемый отток</th><th scope="col">Опубликовал</th><th scope="col"><span hidden>Действия</span></th>`
    : `<th scope="col">№</th><th scope="col">Дата и время</th><th scope="col">Файл</th><th scope="col">Модель</th><th scope="col">Клиентов</th><th scope="col">Высокий риск</th><th scope="col">Ожидаемый отток</th><th scope="col">Пользователь</th><th scope="col">Статус</th><th scope="col"><span hidden>Действия</span></th>`;
  const row = (r) => manager
    ? `<tr><td><b>${r.id}</b></td><td class="num">${esc(r.published_at)}</td><td class="sub">${esc(r.file_name)}</td>
        <td class="num">${fmtInt(r.n_clients)}</td><td class="num">${high(r)}</td><td class="num">${churn(r)}</td>
        <td>${esc(r.published_by)}</td><td>${historyActions(r)}</td></tr>`
    : `<tr><td><b>${r.id}</b></td><td class="num">${esc(r.created_at)}</td>
        <td class="sub">${esc(r.file_name)}</td>
        <td>${esc(MODEL_NAMES[r.model_name] || r.model_name || "—")}</td>
        <td class="num">${fmtInt(r.n_clients)}</td><td class="num">${high(r)}</td><td class="num">${churn(r)}</td>
        <td class="sub">${esc(r.username)}</td><td>${statusCell(r)}</td><td>${historyActions(r)}</td></tr>`;

  view.innerHTML = `<div class="page">
    <div class="stack"><h1 style="font-size:24px">${manager ? "Опубликованные результаты" : "История прогнозов"}</h1>
      ${manager ? `<span class="sub">Прогнозы, которые аналитики передали для работы с клиентами</span>` : ""}</div>
    <div class="error" id="hist-error" role="alert"></div>
    <section class="card" style="padding:8px">${runs.length ? `<div class="table-box" style="border:none"><table>
      <thead><tr>${head}</tr></thead><tbody>${runs.map(row).join("")}</tbody></table></div>`
      : `<div class="empty">${manager ? "Опубликованных результатов пока нет" : "Прогнозов пока нет"}</div>`}</section></div>`;

  view.querySelectorAll("[data-open]").forEach((b) => b.addEventListener("click", () => {
    Object.assign(state, { runId: b.dataset.open, run: null, page: 1, selected: null, filters: { risk_group: "", factor: "", q: "", sort: "priority" } });
    localStorage.setItem("runId", state.runId);
    location.hash = manager ? "#run" : "#main";
  }));
  view.querySelectorAll("[data-csv]").forEach((b) => b.addEventListener("click", () => download(b.dataset.csv, {})));
  view.querySelectorAll("[data-pub]").forEach((b) => b.addEventListener("click", async () => {
    b.disabled = true;
    try {
      await api(`/forecasts/${b.dataset.pub}/${b.dataset.on === "1" ? "publish" : "unpublish"}`, { method: "POST" });
      renderHistory();
    } catch (e) { $("#hist-error").textContent = e.message; b.disabled = false; }
  }));
}

// ---------- Опубликованный прогноз (для менеджера) ----------

async function renderRun() {
  if (!state.runId) { location.hash = "#history"; return; }
  view.innerHTML = `<div class="page"><div class="spinner">Загрузка…</div></div>`;
  try { state.run = await api(`/forecasts/${state.runId}`); } catch (e) {
    view.innerHTML = `<div class="page"><div class="card error">${esc(e.message)}</div></div>`; return;
  }
  const i = state.run.info;
  view.innerHTML = `<div class="page">
    <section class="card tight"><div class="head-line">
      <div class="stack"><h1 style="font-size:22px">Прогноз № ${i.id}</h1>
        <span class="sub">${esc(i.file_name)} · расчёт ${esc(i.created_at)} · опубликовал ${esc(i.published_by || "—")}, ${esc(i.published_at || "")}</span></div>
      <a href="#history" class="link-btn">← К списку результатов</a></div></section>
    <div id="results" class="results"></div></div>`;
  renderResults();
}

// ---------- Пользователи (только администратор) ----------

// роль администратора назначается только на сервере, в списке её нет
const roleOptions = (sel) => Object.entries(ROLE_NAMES).filter(([k]) => k !== "admin" || k === sel).map(([k, v]) => `<option value="${k}" ${k === sel ? "selected" : ""}>${v}</option>`).join("");

async function renderUsers() {
  view.innerHTML = `<div class="page"><div class="spinner">Загрузка…</div></div>`;
  let users, roles;
  try { [users, roles] = await Promise.all([api("/users"), api("/roles")]); } catch (e) { view.innerHTML = `<div class="page"><div class="card error">${esc(e.message)}</div></div>`; return; }

  view.innerHTML = `<div class="page">
    <h1 style="font-size:24px">Пользователи</h1>

    <section class="card">
      <h2 style="font-size:18px">Новый пользователь</h2>
      <form id="new-user" class="filters">
        <div class="field"><label for="nu-login">Логин</label><input class="input" id="nu-login" required autocomplete="off"></div>
        <div class="field"><label for="nu-pass">Пароль (не короче 8 символов)</label><input class="input" id="nu-pass" type="password" required autocomplete="new-password"></div>
        <div class="field"><label for="nu-role">Роль</label><select class="select" id="nu-role">${roleOptions("analyst")}</select></div>
        <button class="btn" type="submit">Создать</button>
      </form>
      <div class="error" id="nu-error" role="alert"></div>
      <div class="stack" style="gap:4px;margin-top:8px">${roles.map((r) => `<span class="sub"><b>${esc(ROLE_NAMES[r.name] || r.name)}</b>: ${esc(r.description)}</span>`).join("")}</div>
    </section>

    <section class="card" style="padding:8px"><div class="table-box" style="border:none"><table>
      <thead><tr><th scope="col">Логин</th><th scope="col">Роль</th><th scope="col">Статус</th><th scope="col">Создан</th><th scope="col"><span hidden>Действия</span></th></tr></thead>
      <tbody>${users.map((u) => {
        const me = u.username === state.username;
        const locked = me || u.role === "admin";
        return `<tr><td><b>${esc(u.username)}</b>${me ? ` <span class="sub">(вы)</span>` : ""}</td>
        <td><select class="select" data-role="${u.id}" ${locked ? "disabled" : ""} aria-label="Роль ${esc(u.username)}">${roleOptions(u.role)}</select></td>
        <td><span class="badge ${u.is_active ? "ok" : "no"}">${u.is_active ? "активен" : "отключён"}</span></td>
        <td class="num">${esc(u.created_at)}</td>
        <td>${locked ? "" : `<button type="button" class="link-btn" data-active="${u.id}" data-on="${u.is_active ? 0 : 1}">${u.is_active ? "Отключить" : "Включить"}</button>`}</td></tr>`;
      }).join("")}</tbody></table></div>
      <div class="error" id="users-error" role="alert" style="padding:0 12px"></div></section>

    <section class="card">
      <h2 style="font-size:18px">Смена пароля</h2>
      <form id="new-pass" class="filters">
        <div class="field"><label for="np-user">Пользователь</label><select class="select" id="np-user">${users.filter((u) => u.role !== "admin" || u.username === state.username).map((u) => `<option value="${u.id}">${esc(u.username)}</option>`).join("")}</select></div>
        <div class="field"><label for="np-pass">Новый пароль</label><input class="input" id="np-pass" type="password" required autocomplete="new-password"></div>
        <button class="btn outline" type="submit">Сменить пароль</button>
      </form>
      <div class="error" id="np-msg" role="alert"></div>
    </section>
  </div>`;

  const patch = (id, body) => api(`/users/${id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

  $("#new-user").addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = { username: $("#nu-login").value.trim(), password: $("#nu-pass").value, role: $("#nu-role").value };
    try {
      await api("/users", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      renderUsers();
    } catch (err) { $("#nu-error").textContent = err.message; }
  });
  view.querySelectorAll("[data-role]").forEach((sel) => sel.addEventListener("change", async () => {
    try { await patch(sel.dataset.role, { role: sel.value }); renderUsers(); } catch (err) { $("#users-error").textContent = err.message; }
  }));
  view.querySelectorAll("[data-active]").forEach((b) => b.addEventListener("click", async () => {
    try { await patch(b.dataset.active, { is_active: b.dataset.on === "1" }); renderUsers(); } catch (err) { $("#users-error").textContent = err.message; }
  }));
  $("#new-pass").addEventListener("submit", async (e) => {
    e.preventDefault();
    const msg = $("#np-msg");
    try {
      await patch($("#np-user").value, { password: $("#np-pass").value });
      $("#np-pass").value = "";
      msg.style.color = "var(--ok)";
      msg.textContent = "Пароль изменён";
    } catch (err) { msg.style.color = ""; msg.textContent = err.message; }
  });
}

// ---------- Переходы между страницами ----------

// Какие страницы доступны каждой роли. Первая в списке открывается после входа
const PAGES = {
  admin: ["main", "model", "history", "users"],
  analyst: ["main", "model", "history"],
  manager: ["history", "run"],
};
const startPage = () => (PAGES[state.role] || ["main"])[0];

async function render() {
  const logged = Boolean(state.token);
  $("#topbar").hidden = !logged;
  if (!logged) return renderLogin();

  // старый вход без сохранённой роли: узнаём её у сервера
  if (!state.role) {
    try { state.role = (await api("/auth/me")).role; localStorage.setItem("role", state.role); } catch (e) { return; }
  }
  let page = (location.hash || "#" + startPage()).slice(1);
  if (!PAGES[state.role].includes(page)) { location.hash = "#" + startPage(); return; }

  $("#username").textContent = state.username || "";
  $("#userrole").textContent = ROLE_NAMES[state.role] || "";
  document.querySelectorAll(".nav a").forEach((a) => {
    a.hidden = !a.dataset.roles.split(" ").includes(state.role);
    a.classList.toggle("active", a.dataset.page === page || (page === "run" && a.dataset.page === "history"));
  });
  if (page === "model") return renderModel();
  if (page === "history") return renderHistory();
  if (page === "users") return renderUsers();
  if (page === "run") return renderRun();
  return renderMain();
}

$("#logout").addEventListener("click", logout);
window.addEventListener("hashchange", render);
render();