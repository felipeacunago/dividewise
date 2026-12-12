// DivideWise — interfaz web (español). Sin paso de build: módulo ES.
// La identidad la entrega IAP (cuenta de Google); no hay login propio.

const cfg = window.DW_CONFIG || {};

const view = document.getElementById("view");
const nav = document.getElementById("nav");
const modal = document.getElementById("modal");
const modalBody = document.getElementById("modal-body");

const CATEGORIES = {
  comida: ["🍽️", "Comida"],
  supermercado: ["🛒", "Supermercado"],
  transporte: ["🚗", "Transporte"],
  alojamiento: ["🏠", "Alojamiento"],
  entretenimiento: ["🎉", "Entretenimiento"],
  servicios: ["💡", "Servicios"],
  otros: ["🧾", "Otros"],
};
const COMMON_CURRENCIES = ["CLP", "USD", "EUR", "ARS", "PEN", "COP", "MXN", "BRL", "UYU", "BOB"];
const OTHER_CURRENCIES = (
  "AED AFN ALL AMD AOA AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BSD BTN BWP BYN BZD CAD CDF CHF CNY CRC CUP CVE CZK " +
  "DJF DKK DOP DZD EGP ERN ETB FJD FKP GBP GEL GHS GIP GMD GNF GTQ GYD HKD HNL HTG HUF IDR ILS INR IQD IRR ISK JMD JOD " +
  "JPY KES KGS KHR KMF KPW KRW KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MYR MZN " +
  "NAD NGN NIO NOK NPR NZD OMR PAB PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD SHP SOS SRD SSP STN " +
  "SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX UZS VES VND VUV WST XAF XCD XOF XPF YER ZAR ZMW"
).split(" ");
// Igual que ZERO_DECIMAL_CURRENCIES en app/service.py.
const ZERO_DECIMAL_CURRENCIES = ["CLP", "JPY", "KRW", "PYG", "VND", "ISK", "UGX", "XAF", "XOF"];
const SPLIT_LABELS = { equal: "Partes iguales", exact: "Montos exactos", percent: "Porcentajes", shares: "Partes" };

let me = null;

// ------------------------------------------------------------------ utilidades

const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

const decimalsFor = (cur) => (ZERO_DECIMAL_CURRENCIES.includes(cur) ? 0 : 2);

function fmt(amount, currency = "CLP") {
  const d = decimalsFor(currency);
  try {
    return new Intl.NumberFormat("es-CL", { style: "currency", currency, minimumFractionDigits: d, maximumFractionDigits: d }).format(amount);
  } catch {
    return `${currency} ${Number(amount).toFixed(d)}`;
  }
}

const currencyNames = new Intl.DisplayNames("es", { type: "currency" });

function currencyOptions(selected) {
  const option = (c) => `<option value="${c}" ${c === selected ? "selected" : ""}>${c} · ${esc(currencyNames.of(c))}</option>`;
  const common = COMMON_CURRENCIES.includes(selected) || OTHER_CURRENCIES.includes(selected) ? COMMON_CURRENCIES : [selected, ...COMMON_CURRENCIES];
  return `<optgroup label="Frecuentes">${common.map(option).join("")}</optgroup><optgroup label="Todas">${OTHER_CURRENCIES.map(option).join("")}</optgroup>`;
}

const today = () => new Date().toLocaleDateString("sv-SE"); // YYYY-MM-DD local
const initials = (name) => (name || "?").split(/\s+/).filter(Boolean).slice(0, 2).map((p) => p[0].toUpperCase()).join("");

function fmtDate(iso, opts = { day: "numeric", month: "short", year: "numeric" }) {
  if (!iso) return "";
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("es-CL", opts);
}

let toastTimer;
function toast(msg, isError = false) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.className = "show" + (isError ? " error" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.className = ""), 3500);
}

const ERRORS = {
  "You are not a member of this group": "No eres miembro de este grupo.",
  "Group not found": "Grupo no encontrado.",
  "Expense not found": "Gasto no encontrado.",
  "This member has expenses or payments and cannot be removed": "Este miembro tiene gastos o pagos y no se puede eliminar.",
  "Currency must be a 3-letter ISO code, e.g. CLP": "Moneda no válida.",
  "Only the group creator can delete it": "Solo quien creó el grupo puede eliminarlo.",
};
function translateError(msg) {
  if (!msg) return "Ocurrió un error.";
  if (ERRORS[msg]) return ERRORS[msg];
  if (/Exact amounts add up to/.test(msg)) return "Los montos exactos no suman el total del gasto.";
  if (/Percentages must add up to 100/.test(msg)) return "Los porcentajes deben sumar 100.";
  if (/already a member called/.test(msg)) return "Ya hay un miembro con ese nombre.";
  if (/already in the group/.test(msg)) return "Ese correo ya está en el grupo.";
  return msg;
}

async function api(path, { method = "GET", body } = {}) {
  const res = await fetch(`/api${path}`, {
    method,
    credentials: "same-origin",
    // With X-Requested-With, IAP answers 401 when the session expired instead of redirecting to Google.
    headers: { "Content-Type": "application/json", "X-Requested-With": "XMLHttpRequest" },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (res.status === 401) {
    // A button, because the home screen app has no reload. Not automatic: it would lose a half-filled form.
    document.getElementById("expired").hidden = false;
    throw new Error("Tu sesión venció. Vuelve a entrar con Google.");
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const j = await res.json();
      detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch {}
    throw new Error(translateError(detail));
  }
  return res.status === 204 ? null : res.json();
}

function openModal(html, onMount) {
  modalBody.innerHTML = html;
  modal.showModal();
  modalBody.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", () => modal.close()));
  onMount?.(modalBody);
}
modal.addEventListener("click", (e) => { if (e.target === modal) modal.close(); });

function confirmDialog(message, okLabel = "Eliminar") {
  return new Promise((resolve) => {
    openModal(
      `<p>${esc(message)}</p>
       <div class="modal-actions"><button class="secondary" data-close>Cancelar</button><button class="danger" id="ok">${esc(okLabel)}</button></div>`,
      (root) => {
        root.querySelector("#ok").onclick = () => { modal.close(); resolve(true); };
        modal.addEventListener("close", () => resolve(false), { once: true });
      }
    );
  });
}

async function withBusy(button, fn) {
  const label = button?.innerHTML;
  if (button) { button.disabled = true; button.innerHTML = "Guardando…"; }
  try { return await fn(); }
  catch (e) { toast(e.message, true); }
  finally { if (button) { button.disabled = false; button.innerHTML = label; } }
}

// ------------------------------------------------------------------ grupos

async function renderGroups() {
  view.innerHTML = `<p class="muted center">Cargando grupos…</p>`;
  const [groups, dashboard] = await Promise.all([api("/groups"), api("/dashboard")]);
  const totals = {};
  groups.forEach((g) => g.my_balances.forEach((b) => (totals[b.currency] = (totals[b.currency] || 0) + b.amount)));
  const totalText = Object.entries(totals)
    .filter(([, v]) => Math.abs(v) > 0.004)
    .map(([cur, v]) => `<span class="${v > 0 ? "pos" : "neg"}">${v > 0 ? "Te deben" : "Debes"} ${fmt(Math.abs(v), cur)}</span>`)
    .join(" · ");

  view.innerHTML = `
    <div class="card">
      <div class="row between"><div><h1>Hola, ${esc(me.display_name)} 👋</h1>
      <div class="summary">${totalText || `<span class="muted">Estás al día en todos tus grupos.</span>`}</div></div></div>
    </div>
    <div class="card" id="dashboard"></div>
    <div class="card">
      <div class="row between"><h2>Tus grupos</h2><button id="new-group" class="small">+ Nuevo grupo</button></div>
      ${groups.length ? `<ul class="list">${groups.map((g) => `
        <li><a class="item" href="#/g/${g.id}">
          <span class="avatar">${esc(initials(g.name))}</span>
          <span class="grow truncate"><b>${esc(g.name)}</b><br><span class="small muted">${esc(g.currency)}</span></span>
          <span class="amount small">${balanceText(g.my_balances)}</span>
        </a></li>`).join("")}</ul>`
      : `<div class="empty">Aún no tienes grupos. Crea uno para empezar a dividir gastos.</div>`}
    </div>`;
  view.querySelector("#new-group").onclick = newGroupDialog;
  drawDashboard(view.querySelector("#dashboard"), dashboard);
}

// Gastos del usuario en un período del 19 al 18 del mes siguiente. offset 0 = período en curso, -1 = anterior…
function drawDashboard(root, data) {
  const day = (iso) => fmtDate(iso, { day: "numeric", month: "short" });
  root.innerHTML = `
    <div class="row between wrap">
      <div><h2>Tus gastos</h2><div class="small muted">${data.offset === 0 ? "Período en curso" : data.offset === -1 ? "Período anterior" : `Hace ${-data.offset} períodos`}</div></div>
      <div class="row period">
        <button class="secondary small" data-go="-1" aria-label="Período anterior">‹</button>
        <span>${day(data.date_from)} – ${fmtDate(data.date_to)}</span>
        <button class="secondary small" data-go="1" aria-label="Período siguiente" ${data.offset === 0 ? "disabled" : ""}>›</button>
      </div>
    </div>
    ${data.currencies.length ? data.currencies.map((c) => `
      <section class="spend">
        <div class="spend-total">${fmt(c.my_share, c.currency)}</div>
        <div class="small muted">Tu parte de ${c.expense_count} ${c.expense_count === 1 ? "gasto" : "gastos"} en ${esc(c.currency)} · pagaste ${fmt(c.i_paid, c.currency)} · período previo ${fmt(c.previous_my_share, c.currency)}</div>
        ${c.categories.length ? `<ul class="bars">${c.categories.map((x) => {
          const [icon, name] = CATEGORIES[x.category] || [CATEGORIES.otros[0], x.category];
          const pct = (x.my_share / c.my_share) * 100;
          return `<li title="${esc(name)}: ${pct.toFixed(0)}% del total"><span class="truncate">${icon} ${esc(name)}</span>
            <span><span class="bar" style="width:${pct.toFixed(1)}%"></span></span><span class="amount">${fmt(x.my_share, c.currency)}</span></li>`;
        }).join("")}</ul>` : ""}
      </section>`).join("")
    : `<div class="empty">No tienes gastos en este período.</div>`}`;
  root.querySelectorAll("[data-go]").forEach((b) => (b.onclick = async () => {
    root.querySelectorAll("[data-go]").forEach((x) => (x.disabled = true));
    try { drawDashboard(root, await api(`/dashboard?offset=${data.offset + Number(b.dataset.go)}`)); }
    catch (e) { toast(e.message, true); drawDashboard(root, data); }
  }));
}

// balances: [{ currency, amount }], solo las monedas con saldo pendiente.
function balanceText(balances, labels = ["te deben", "debes"]) {
  if (!balances.length) return `<span class="muted">al día</span>`;
  return balances.map(({ currency, amount }) =>
    `<span class="${amount > 0 ? "pos" : "neg"}">${amount > 0 ? labels[0] : labels[1]} <b>${fmt(Math.abs(amount), currency)}</b></span>`
  ).join("<br>");
}

const pendingBalances = (member) => member.balances.filter((b) => b.balance).map((b) => ({ currency: b.currency, amount: b.balance }));

function newGroupDialog() {
  openModal(
    `<h2>Nuevo grupo</h2>
     <form id="f">
       <label for="gname">Nombre</label><input id="gname" required placeholder="Ej: Viaje a Pucón">
       <label for="gcur">Moneda principal</label>
       <select id="gcur">${currencyOptions("CLP")}</select>
       <p class="small muted">Es la que se propone al agregar un gasto; cada gasto puede usar otra.</p>
       <div class="modal-actions"><button type="button" class="secondary" data-close>Cancelar</button><button type="submit">Crear</button></div>
     </form>`,
    (root) => {
      root.querySelector("#gname").focus();
      root.querySelector("#f").onsubmit = async (e) => {
        e.preventDefault();
        await withBusy(e.submitter, async () => {
          const g = await api("/groups", { method: "POST", body: { name: root.querySelector("#gname").value, currency: root.querySelector("#gcur").value } });
          modal.close();
          location.hash = `#/g/${g.id}`;
        });
      };
    }
  );
}

// ------------------------------------------------------------------ detalle de grupo

let groupState = null;
let activeTab = "gastos";

async function renderGroup(groupId) {
  if (!groupState || groupState.group.id !== groupId) {
    view.innerHTML = `<p class="muted center">Cargando grupo…</p>`;
    activeTab = "gastos";
  }
  const [detail, expenses, settlements] = await Promise.all([
    api(`/groups/${groupId}`),
    api(`/groups/${groupId}/expenses?limit=500`),
    api(`/groups/${groupId}/settlements`),
  ]);
  groupState = { ...detail, expenses, settlements };
  drawGroup();
}

function memberName(id) {
  const m = groupState.members.find((x) => x.id === id);
  if (!m) return "—";
  return m.id === groupState.me.id ? "Tú" : m.display_name;
}

function drawGroup() {
  const { group, members, me: myMember } = groupState;
  const mine = members.find((m) => m.id === myMember.id);
  view.innerHTML = `
    <div class="card">
      <div class="row between">
        <div class="grow"><a href="#/" class="small">← Grupos</a><h1 class="truncate">${esc(group.name)}</h1>
          <div class="summary">${mine ? balanceText(pendingBalances(mine), ["Te deben", "Debes"]) : ""}</div>
        </div>
        <button class="secondary small" id="settle">Liquidar</button>
      </div>
    </div>
    <div class="tabs">
      ${["gastos", "saldos", "miembros"].map((t) => `<button data-tab="${t}" class="${t === activeTab ? "active" : ""}">${t[0].toUpperCase() + t.slice(1)}</button>`).join("")}
    </div>
    <div id="tab"></div>
    <button class="fab" id="add-expense">+ Agregar gasto</button>`;
  view.querySelectorAll("[data-tab]").forEach((b) => (b.onclick = () => { activeTab = b.dataset.tab; drawGroup(); }));
  view.querySelector("#add-expense").onclick = () => expenseDialog();
  view.querySelector("#settle").onclick = () => settleDialog();
  const tab = view.querySelector("#tab");
  if (activeTab === "gastos") drawExpenses(tab);
  else if (activeTab === "saldos") drawBalances(tab);
  else drawMembers(tab);
}

function drawExpenses(root) {
  const { expenses, settlements, me: myMember } = groupState;
  const items = [
    ...expenses.map((e) => ({ kind: "expense", date: e.expense_date, created: e.created_at, data: e })),
    ...settlements.map((s) => ({ kind: "payment", date: s.settled_on, created: s.created_at, data: s })),
  ].sort((a, b) => (b.date + b.created).localeCompare(a.date + a.created));

  if (!items.length) {
    root.innerHTML = `<div class="card empty">No hay gastos todavía. Usa “Agregar gasto” para registrar el primero.</div>`;
    return;
  }
  root.innerHTML = `<div class="card"><ul class="list">${items.map((it) => {
    const d = it.date;
    const dateBox = `<span class="date-box">${fmtDate(d, { month: "short" }).replace(".", "")}<b>${Number(d.slice(8, 10))}</b></span>`;
    if (it.kind === "payment") {
      const s = it.data;
      return `<li><div class="item row" data-payment="${s.id}">${dateBox}<span class="cat">💸</span>
        <span class="grow"><b>${esc(memberName(s.from_member))}</b> pagó a <b>${esc(memberName(s.to_member))}</b>${s.notes ? `<br><span class="small muted">${esc(s.notes)}</span>` : ""}</span>
        <span class="amount">${fmt(s.amount, s.currency)}</span></div></li>`;
    }
    const e = it.data;
    const myShare = (e.expense_splits || []).find((s) => s.member_id === myMember.id)?.amount || 0;
    const iPaid = e.paid_by === myMember.id;
    const mineDelta = (iPaid ? Number(e.amount) : 0) - Number(myShare);
    const [icon] = CATEGORIES[e.category] || CATEGORIES.otros;
    let mineText = `<span class="muted small">no participas</span>`;
    if (Math.abs(mineDelta) >= 0.005) mineText = mineDelta > 0 ? `<span class="pos small">te deben<br>${fmt(mineDelta, e.currency)}</span>` : `<span class="neg small">debes<br>${fmt(-mineDelta, e.currency)}</span>`;
    else if (myShare > 0 || iPaid) mineText = `<span class="muted small">sin saldo</span>`;
    return `<li><a href="#" class="item" data-expense="${e.id}">${dateBox}<span class="cat">${icon}</span>
      <span class="grow truncate"><b>${esc(e.description)}</b>${e.source === "mcp" ? `<span class="badge">Claude</span>` : ""}<br>
      <span class="small muted">${esc(memberName(e.paid_by))} pagó ${fmt(e.amount, e.currency)}</span></span>
      <span class="amount">${mineText}</span></a></li>`;
  }).join("")}</ul></div>`;

  root.querySelectorAll("[data-expense]").forEach((a) =>
    a.addEventListener("click", (ev) => { ev.preventDefault(); showExpense(groupState.expenses.find((x) => x.id === a.dataset.expense)); })
  );
  root.querySelectorAll("[data-payment]").forEach((el) =>
    el.addEventListener("click", async () => {
      if (await confirmDialog("¿Eliminar este pago?")) {
        try { await api(`/settlements/${el.dataset.payment}`, { method: "DELETE" }); toast("Pago eliminado."); renderGroup(groupState.group.id); }
        catch (e) { toast(e.message, true); }
      }
    })
  );
}

function showExpense(e) {
  const cur = e.currency;
  const [icon, catName] = CATEGORIES[e.category] || CATEGORIES.otros;
  openModal(
    `<div class="row"><span class="cat">${icon}</span><div class="grow"><h2>${esc(e.description)}</h2>
       <div class="muted small">${fmtDate(e.expense_date)} · ${esc(catName)}${e.source === "mcp" ? " · agregado por Claude" : ""}</div></div></div>
     <h1 class="mt">${fmt(e.amount, cur)}</h1>
     <p><b>${esc(memberName(e.paid_by))}</b> pagó · ${esc(SPLIT_LABELS[e.split_type] || "")}</p>
     <ul class="list">${(e.expense_splits || []).map((s) => `<li class="row between"><span>${esc(memberName(s.member_id))}</span><span>${fmt(s.amount, cur)}</span></li>`).join("")}</ul>
     ${e.notes ? `<p class="muted">${esc(e.notes)}</p>` : ""}
     <div class="modal-actions"><button class="danger" id="del">Eliminar</button><button class="secondary" id="edit">Editar</button><button data-close>Cerrar</button></div>`,
    (root) => {
      root.querySelector("#edit").onclick = () => expenseDialog(e);
      root.querySelector("#del").onclick = async () => {
        if (!(await confirmDialog(`¿Eliminar “${e.description}”?`))) return;
        try { await api(`/expenses/${e.id}`, { method: "DELETE" }); toast("Gasto eliminado."); renderGroup(groupState.group.id); }
        catch (err) { toast(err.message, true); }
      };
    }
  );
}

function expenseDialog(existing = null) {
  const { group, members, me: myMember } = groupState;
  let cur = existing?.currency || group.currency;
  const stepFor = (c) => (decimalsFor(c) ? "0.01" : "1");
  let splitType = existing?.split_type || "equal";
  const prevSplits = Object.fromEntries((existing?.expense_splits || []).map((s) => [s.member_id, Number(s.amount)]));
  const included = new Set(existing ? Object.keys(prevSplits) : members.map((m) => m.id));

  openModal(
    `<h2>${existing ? "Editar gasto" : "Agregar gasto"}</h2>
     <form id="f">
       <label for="desc">Descripción</label><input id="desc" required placeholder="Ej: Supermercado" value="${esc(existing?.description || "")}">
       <div class="row">
         <div class="grow"><label for="amt">Monto</label><input id="amt" type="number" inputmode="decimal" min="0" step="${stepFor(cur)}" required value="${existing ? Number(existing.amount) : ""}"></div>
         <div class="grow"><label for="cur">Moneda</label><select id="cur">${currencyOptions(cur)}</select></div>
       </div>
       <label for="date">Fecha</label><input id="date" type="date" value="${existing?.expense_date || today()}">
       <div class="row">
         <div class="grow"><label for="payer">Pagado por</label><select id="payer">${members.map((m) => `<option value="${m.id}" ${m.id === (existing?.paid_by || myMember.id) ? "selected" : ""}>${esc(m.id === myMember.id ? `${m.display_name} (tú)` : m.display_name)}</option>`).join("")}</select></div>
         <div class="grow"><label for="cat">Categoría</label><select id="cat">${Object.entries(CATEGORIES).map(([k, [i, n]]) => `<option value="${k}" ${k === (existing?.category || "otros") ? "selected" : ""}>${i} ${n}</option>`).join("")}</select></div>
       </div>
       <label>Dividir</label>
       <div class="seg" id="seg">${Object.entries(SPLIT_LABELS).map(([k, v]) => `<button type="button" data-split="${k}">${v}</button>`).join("")}</div>
       <div class="split-grid mt" id="splits"></div>
       <p class="small muted" id="split-hint"></p>
       <label for="notes">Notas (opcional)</label><textarea id="notes" rows="2">${esc(existing?.notes || "")}</textarea>
       <div class="modal-actions"><button type="button" class="secondary" data-close>Cancelar</button><button type="submit">Guardar</button></div>
     </form>`,
    (root) => {
      const amt = root.querySelector("#amt");
      const splitsEl = root.querySelector("#splits");
      const hint = root.querySelector("#split-hint");
      const values = {};
      if (existing && existing.split_type === "exact") Object.assign(values, prevSplits);

      function drawSplits() {
        root.querySelectorAll("[data-split]").forEach((b) => b.classList.toggle("active", b.dataset.split === splitType));
        splitsEl.innerHTML = members.map((m) => `
          <input type="checkbox" data-member="${m.id}" ${included.has(m.id) ? "checked" : ""} id="cb-${m.id}">
          <label for="cb-${m.id}" style="margin:0;color:var(--text)">${esc(m.id === myMember.id ? `${m.display_name} (tú)` : m.display_name)}</label>
          ${splitType === "equal"
            ? `<span class="amount small muted" data-preview="${m.id}"></span>`
            : `<input type="number" step="any" min="0" data-value="${m.id}" value="${values[m.id] ?? ""}" placeholder="${splitType === "percent" ? "%" : splitType === "shares" ? "partes" : cur}" ${included.has(m.id) ? "" : "disabled"}>`}
        `).join("");
        splitsEl.querySelectorAll("[data-member]").forEach((cb) => (cb.onchange = () => { cb.checked ? included.add(cb.dataset.member) : included.delete(cb.dataset.member); drawSplits(); }));
        splitsEl.querySelectorAll("[data-value]").forEach((inp) => (inp.oninput = () => { values[inp.dataset.value] = inp.value; updateHint(); }));
        updateHint();
      }

      function updateHint() {
        const total = Number(amt.value) || 0;
        const ids = [...included];
        if (splitType === "equal") {
          const each = ids.length ? total / ids.length : 0;
          splitsEl.querySelectorAll("[data-preview]").forEach((el) => (el.textContent = included.has(el.dataset.preview) ? fmt(each, cur) : ""));
          hint.textContent = ids.length ? `${ids.length} persona(s), ${fmt(each, cur)} c/u aprox.` : "Selecciona al menos una persona.";
        } else {
          const sum = ids.reduce((a, id) => a + (Number(values[id]) || 0), 0);
          if (splitType === "exact") hint.textContent = `Asignado ${fmt(sum, cur)} de ${fmt(total, cur)}${Math.abs(sum - total) > 0.004 ? ` — faltan ${fmt(total - sum, cur)}` : " ✓"}`;
          if (splitType === "percent") hint.textContent = `Suma: ${sum}%${Math.abs(sum - 100) > 0.0001 ? " (debe ser 100%)" : " ✓"}`;
          if (splitType === "shares") hint.textContent = `Total de partes: ${sum}`;
        }
      }

      root.querySelectorAll("[data-split]").forEach((b) => (b.onclick = () => { splitType = b.dataset.split; for (const k in values) delete values[k]; drawSplits(); }));
      amt.oninput = updateHint;
      root.querySelector("#cur").onchange = (ev) => { cur = ev.target.value; amt.step = stepFor(cur); drawSplits(); };
      drawSplits();
      if (!existing) root.querySelector("#desc").focus();

      root.querySelector("#f").onsubmit = async (ev) => {
        ev.preventDefault();
        const participants = [...included];
        if (!participants.length) return toast("Selecciona al menos una persona.", true);
        const body = {
          description: root.querySelector("#desc").value,
          amount: amt.value,
          currency: cur,
          paid_by: root.querySelector("#payer").value,
          participants,
          split_type: splitType,
          split_values: splitType === "equal" ? null : Object.fromEntries(participants.map((id) => [id, Number(values[id]) || 0])),
          expense_date: root.querySelector("#date").value || null,
          category: root.querySelector("#cat").value,
          notes: root.querySelector("#notes").value || null,
        };
        await withBusy(ev.submitter, async () => {
          if (existing) await api(`/expenses/${existing.id}`, { method: "PUT", body });
          else await api(`/groups/${group.id}/expenses`, { method: "POST", body });
          modal.close();
          toast(existing ? "Gasto actualizado." : "Gasto agregado.");
          renderGroup(group.id);
        });
      };
    }
  );
}

function drawBalances(root) {
  const { members, suggested_payments } = groupState;
  root.innerHTML = `
    <div class="card"><h2>Saldos</h2><ul class="list">${members.map((m) => `
      <li class="row"><span class="avatar">${esc(initials(m.display_name))}</span>
        <span class="grow">${esc(memberName(m.id))}${m.balances.filter((b) => b.total_paid || b.total_share).map((b) => `<br><span class="small muted">pagó ${fmt(b.total_paid, b.currency)} · su parte ${fmt(b.total_share, b.currency)}</span>`).join("")}</span>
        <span class="amount small">${balanceText(pendingBalances(m), m.id === groupState.me.id ? ["te deben", "debes"] : ["le deben", "debe"])}</span>
      </li>`).join("")}</ul></div>
    <div class="card"><h2>Pagos sugeridos</h2>
      ${suggested_payments.length ? `<ul class="list">${suggested_payments.map((t, i) => `
        <li class="row"><span class="grow"><b>${esc(memberName(t.from_member))}</b> → <b>${esc(memberName(t.to_member))}</b></span>
          <span>${fmt(t.amount, t.currency)}</span><button class="secondary small" data-pay="${i}">Registrar</button></li>`).join("")}</ul>`
      : `<div class="empty">Todos están al día 🎉</div>`}
    </div>`;
  root.querySelectorAll("[data-pay]").forEach((b) => (b.onclick = () => settleDialog(suggested_payments[Number(b.dataset.pay)])));
}

function settleDialog(prefill = null) {
  const { group, members, me: myMember, suggested_payments } = groupState;
  const mine = prefill || suggested_payments.find((t) => t.from_member === myMember.id || t.to_member === myMember.id) || suggested_payments[0];
  const opts = (sel) => members.map((m) => `<option value="${m.id}" ${m.id === sel ? "selected" : ""}>${esc(memberName(m.id))}</option>`).join("");
  openModal(
    `<h2>Registrar pago</h2>
     <form id="f">
       <div class="row"><div class="grow"><label for="from">Quién paga</label><select id="from">${opts(mine?.from_member || myMember.id)}</select></div>
       <div class="grow"><label for="to">A quién</label><select id="to">${opts(mine?.to_member || members.find((m) => m.id !== myMember.id)?.id)}</select></div></div>
       <div class="row"><div class="grow"><label for="amt">Monto</label><input id="amt" type="number" step="any" min="0" required value="${mine?.amount ?? ""}"></div>
       <div class="grow"><label for="cur">Moneda</label><select id="cur">${currencyOptions(mine?.currency || group.currency)}</select></div></div>
       <p class="small muted">El pago solo descuenta deudas en esa misma moneda.</p>
       <label for="date">Fecha</label><input id="date" type="date" value="${today()}">
       <label for="notes">Notas (opcional)</label><input id="notes">
       <div class="modal-actions"><button type="button" class="secondary" data-close>Cancelar</button><button type="submit">Guardar pago</button></div>
     </form>`,
    (root) => {
      root.querySelector("#f").onsubmit = async (ev) => {
        ev.preventDefault();
        await withBusy(ev.submitter, async () => {
          await api(`/groups/${group.id}/settlements`, {
            method: "POST",
            body: {
              from_member: root.querySelector("#from").value,
              to_member: root.querySelector("#to").value,
              amount: root.querySelector("#amt").value,
              currency: root.querySelector("#cur").value,
              settled_on: root.querySelector("#date").value || null,
              notes: root.querySelector("#notes").value || null,
            },
          });
          modal.close();
          toast("Pago registrado.");
          renderGroup(group.id);
        });
      };
    }
  );
}

function drawMembers(root) {
  const { group, members, me: myMember } = groupState;
  const isCreator = group.created_by === me.id;
  root.innerHTML = `
    <div class="card"><h2>Miembros</h2><ul class="list">${members.map((m) => `
      <li class="row"><span class="avatar">${esc(initials(m.display_name))}</span>
        <span class="grow truncate">${esc(m.display_name)}${m.id === myMember.id ? " (tú)" : ""}<br>
        <span class="small muted">${m.user_id ? esc(m.email || "con cuenta") : m.email ? `invitado: ${esc(m.email)}` : "sin cuenta"}</span></span>
        ${m.id !== myMember.id ? `<button class="link small" data-remove="${m.id}">Quitar</button>` : ""}
      </li>`).join("")}</ul></div>
    <div class="card"><h2>Agregar persona</h2>
      <p class="small muted">Si agregas su correo, cuando se registre en DivideWise verá este grupo automáticamente.</p>
      <form id="add">
        <label for="mname">Nombre</label><input id="mname" required>
        <label for="memail">Correo (opcional)</label><input id="memail" type="email">
        <button class="mt" type="submit">Agregar</button>
      </form></div>
    <div class="card"><h2>Grupo</h2>
      <form id="rename" class="inline-input"><input id="gname" value="${esc(group.name)}" required><button class="secondary" type="submit">Renombrar</button></form>
      ${isCreator ? `<button class="danger mt" id="delete-group">Eliminar grupo</button>` : ""}
    </div>`;
  root.querySelector("#add").onsubmit = async (ev) => {
    ev.preventDefault();
    await withBusy(ev.submitter, async () => {
      await api(`/groups/${group.id}/members`, { method: "POST", body: { display_name: root.querySelector("#mname").value, email: root.querySelector("#memail").value || null } });
      toast("Persona agregada.");
      renderGroup(group.id);
    });
  };
  root.querySelector("#rename").onsubmit = async (ev) => {
    ev.preventDefault();
    await withBusy(ev.submitter, async () => {
      await api(`/groups/${group.id}`, { method: "PATCH", body: { name: root.querySelector("#gname").value } });
      toast("Grupo renombrado.");
      renderGroup(group.id);
    });
  };
  root.querySelectorAll("[data-remove]").forEach((b) => (b.onclick = async () => {
    if (!(await confirmDialog("¿Quitar a esta persona del grupo?", "Quitar"))) return;
    try { await api(`/groups/${group.id}/members/${b.dataset.remove}`, { method: "DELETE" }); toast("Persona quitada."); renderGroup(group.id); }
    catch (e) { toast(e.message, true); }
  }));
  root.querySelector("#delete-group")?.addEventListener("click", async () => {
    if (!(await confirmDialog(`¿Eliminar “${group.name}” con todos sus gastos? No se puede deshacer.`))) return;
    try { await api(`/groups/${group.id}`, { method: "DELETE" }); toast("Grupo eliminado."); location.hash = "#/"; }
    catch (e) { toast(e.message, true); }
  });
}

// ------------------------------------------------------------------ ajustes

async function renderSettings() {
  view.innerHTML = `<p class="muted center">Cargando…</p>`;
  const [tokens, connections] = await Promise.all([api("/tokens"), api("/connections")]);
  const mcpUrl = cfg.mcpUrl || "(no configurada)";
  view.innerHTML = `
    <div class="card"><h2>Tu perfil</h2>
      <p class="small muted">${esc(me.email || "")}</p>
      <form id="profile" class="inline-input"><input id="dname" value="${esc(me.display_name)}" required><button class="secondary" type="submit">Guardar</button></form>
    </div>
    <div class="card"><h2>Conectar con Claude (MCP)</h2>
      <p>DivideWise tiene un servidor MCP para que Claude pueda agregar gastos y revisar saldos por ti.
        Al conectarlo, Claude abrirá una pantalla de autorización aquí y la conexión se renovará sola.</p>
      <h3>URL del servidor MCP</h3><pre>${esc(mcpUrl)}</pre>
      <p class="small"><b>Claude (web y escritorio):</b> Configuración → Conectores → Agregar conector personalizado, y pega la URL.</p>
      <p class="small"><b>Claude Code (terminal):</b></p>
      <pre>claude mcp add --transport http dividewise ${esc(mcpUrl)}</pre>
      <p class="small muted">Luego, dentro de Claude Code, usa <code>/mcp</code> para autorizar.</p>
      <h3 class="mt">Aplicaciones conectadas</h3>
      ${connections.length ? `<ul class="list">${connections.map((c) => `
        <li class="row"><span class="grow"><b>${esc(c.client_name)}</b><br>
          <span class="small muted">última renovación ${fmtDate(c.last_refreshed_at)} · expira el ${fmtDate(c.expires_at)} si no se usa</span></span>
          <button class="danger small" data-disconnect="${esc(c.client_id)}">Desconectar</button></li>`).join("")}</ul>`
      : `<p class="muted small">Ninguna aplicación conectada.</p>`}
    </div>
    <div class="card"><h2>Tokens de API (avanzado)</h2>
      <p class="small muted">Para clientes MCP que no soportan autorización OAuth: crea un token y envíalo en el encabezado <code>Authorization: Bearer …</code>.</p>
      <form id="new-token">
        <div class="inline-input">
          <input id="tname" placeholder="Nombre del token (ej: Claude Code)" value="Claude" aria-label="Nombre del token">
          <select id="texp" aria-label="Vencimiento" style="width:auto">
            <option value="30">Vence en 30 días</option>
            <option value="90" selected>Vence en 90 días</option>
            <option value="365">Vence en 1 año</option>
            <option value="">Sin vencimiento</option>
          </select>
          <button type="submit">Crear token</button>
        </div>
        <p class="small muted">El token da acceso completo a tus grupos. Revócalo si ya no lo usas.</p>
      </form>
      <div id="token-out"></div>
      <h3 class="mt">Tus tokens</h3>
      ${tokens.length ? `<ul class="list">${tokens.map((t) => {
        const expired = t.expires_at && new Date(t.expires_at) <= new Date();
        const expiry = !t.expires_at ? "sin vencimiento" : expired ? `<span class="neg">venció el ${fmtDate(t.expires_at)}</span>` : `vence el ${fmtDate(t.expires_at)}`;
        return `
        <li class="row"><span class="grow"><b>${esc(t.name)}</b> <code>${esc(t.token_prefix)}…</code><br>
          <span class="small muted">creado ${fmtDate(t.created_at)} · ${expiry}${t.last_used_at ? ` · último uso ${fmtDate(t.last_used_at)}` : " · sin uso"}</span></span>
          <button class="danger small" data-revoke="${t.id}">${expired ? "Eliminar" : "Revocar"}</button></li>`;
      }).join("")}</ul>`
      : `<p class="muted small">No tienes tokens.</p>`}
    </div>`;
  view.querySelectorAll("[data-disconnect]").forEach((b) => (b.onclick = async () => {
    if (!(await confirmDialog("¿Desconectar esta aplicación? Tendrá que pedir autorización de nuevo.", "Desconectar"))) return;
    try { await api(`/connections/${encodeURIComponent(b.dataset.disconnect)}`, { method: "DELETE" }); toast("Aplicación desconectada."); renderSettings(); }
    catch (e) { toast(e.message, true); }
  }));
  view.querySelector("#profile").onsubmit = async (ev) => {
    ev.preventDefault();
    await withBusy(ev.submitter, async () => {
      const p = await api("/me", { method: "PATCH", body: { display_name: view.querySelector("#dname").value } });
      me.display_name = p.display_name;
      toast("Perfil actualizado.");
    });
  };
  view.querySelector("#new-token").onsubmit = async (ev) => {
    ev.preventDefault();
    await withBusy(ev.submitter, async () => {
      const exp = view.querySelector("#texp").value;
      const t = await api("/tokens", { method: "POST", body: { name: view.querySelector("#tname").value, expires_in_days: exp ? Number(exp) : null } });
      const out = view.querySelector("#token-out");
      out.innerHTML = `
        <div class="card mt" style="border-color:var(--brand)">
          <p><b>Copia tu token ahora</b>, no se volverá a mostrar:</p><pre>${esc(t.token)}</pre>
          <p class="small">Claude Code con token fijo (en vez de OAuth):</p>
          <pre>claude mcp add --transport http dividewise ${esc(mcpUrl)} --header "Authorization: Bearer ${esc(t.token)}"</pre>
          <p class="small">Otros clientes MCP: usa la URL de arriba y envía el token en el encabezado <code>Authorization: Bearer …</code>.</p>
          ${t.expires_at ? `<p class="small muted">Vence el ${fmtDate(t.expires_at)}.</p>` : ""}
          <button class="secondary small" id="refresh">Listo</button>
        </div>`;
      out.querySelector("#refresh").onclick = renderSettings;
    });
  };
  view.querySelectorAll("[data-revoke]").forEach((b) => (b.onclick = async () => {
    if (!(await confirmDialog("¿Revocar este token? Claude dejará de tener acceso con él.", "Revocar"))) return;
    try { await api(`/tokens/${b.dataset.revoke}`, { method: "DELETE" }); toast("Token revocado."); renderSettings(); }
    catch (e) { toast(e.message, true); }
  }));
}

// ------------------------------------------------------------------ router

async function route() {
  try {
    if (!me) {
      me = await api("/me");
      nav.hidden = false;
      document.getElementById("who").textContent = me.email;
    }
    const hash = location.hash || "#/";
    nav.querySelectorAll("a").forEach((a) => a.classList.toggle("active", a.getAttribute("href") === hash));
    const g = hash.match(/^#\/g\/([0-9a-f-]+)/);
    if (g) await renderGroup(g[1]);
    else if (hash.startsWith("#/ajustes")) await renderSettings();
    else { groupState = null; await renderGroups(); }
  } catch (e) {
    view.innerHTML = `<div class="card"><p>${esc(e.message)}</p><a href="#/">Volver al inicio</a></div>`;
  }
}

document.getElementById("sign-in").onclick = () => location.reload();
window.addEventListener("hashchange", route);
route();
