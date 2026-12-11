// DivideWise — interfaz web (español). Sin paso de build: módulo ES + supabase-js por CDN.

const cfg = window.DW_CONFIG || {};
const sb = window.supabase.createClient(cfg.supabaseUrl, cfg.supabasePublishableKey);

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
const CURRENCIES = ["CLP", "USD", "EUR", "ARS", "PEN", "COP", "MXN", "BRL", "UYU", "BOB"];
const SPLIT_LABELS = { equal: "Partes iguales", exact: "Montos exactos", percent: "Porcentajes", shares: "Partes" };

let session = null;
let me = null;
let recoveryMode = false;

// ------------------------------------------------------------------ utilidades

const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

const decimalsFor = (cur) => (["CLP", "JPY", "KRW", "PYG"].includes(cur) ? 0 : 2);

function fmt(amount, currency = "CLP") {
  const d = decimalsFor(currency);
  try {
    return new Intl.NumberFormat("es-CL", { style: "currency", currency, minimumFractionDigits: d, maximumFractionDigits: d }).format(amount);
  } catch {
    return `${currency} ${Number(amount).toFixed(d)}`;
  }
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
  "Invalid login credentials": "Correo o contraseña incorrectos.",
  "Email not confirmed": "Debes confirmar tu correo antes de entrar. Revisa tu bandeja de entrada.",
  "User already registered": "Ya existe una cuenta con ese correo.",
  "You are not a member of this group": "No eres miembro de este grupo.",
  "Group not found": "Grupo no encontrado.",
  "Expense not found": "Gasto no encontrado.",
  "This member has expenses or payments and cannot be removed": "Este miembro tiene gastos o pagos y no se puede eliminar.",
  "Only the group creator can delete it": "Solo quien creó el grupo puede eliminarlo.",
};
function translateError(msg) {
  if (!msg) return "Ocurrió un error.";
  if (ERRORS[msg]) return ERRORS[msg];
  if (/^Password should be at least/.test(msg)) return "La contraseña debe tener al menos 6 caracteres.";
  if (/Exact amounts add up to/.test(msg)) return "Los montos exactos no suman el total del gasto.";
  if (/Percentages must add up to 100/.test(msg)) return "Los porcentajes deben sumar 100.";
  if (/already a member called/.test(msg)) return "Ya hay un miembro con ese nombre.";
  if (/already in the group/.test(msg)) return "Ese correo ya está en el grupo.";
  return msg;
}

async function api(path, { method = "GET", body } = {}) {
  const { data } = await sb.auth.getSession();
  const token = data.session?.access_token;
  const res = await fetch(`/api${path}`, {
    method,
    headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (res.status === 401) {
    await sb.auth.signOut();
    throw new Error("Tu sesión expiró. Vuelve a entrar.");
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

// ------------------------------------------------------------------ autenticación

function renderAuth(mode = "login") {
  nav.hidden = true;
  const titles = { login: "Entrar", signup: "Crear cuenta", reset: "Recuperar contraseña", newpass: "Nueva contraseña" };
  view.innerHTML = `
    <div class="auth">
      <div class="hero"><span class="logo">÷</span><h1>DivideWise</h1><p class="muted">Divide gastos con amigos, sin enredos.</p></div>
      <div class="card">
        <h2>${titles[mode]}</h2>
        <form id="auth-form">
          ${mode === "signup" ? `<label for="name">Tu nombre</label><input id="name" required autocomplete="name">` : ""}
          ${mode !== "newpass" ? `<label for="email">Correo</label><input id="email" type="email" required autocomplete="email">` : ""}
          ${mode !== "reset" ? `<label for="password">Contraseña</label><input id="password" type="password" required minlength="6" autocomplete="${mode === "login" ? "current-password" : "new-password"}">` : ""}
          <button class="full mt" type="submit">${titles[mode]}</button>
        </form>
        <hr>
        <div class="small center">
          ${mode === "login" ? `¿No tienes cuenta? <a href="#" data-mode="signup">Regístrate</a><br><a href="#" data-mode="reset">¿Olvidaste tu contraseña?</a>` : ""}
          ${mode === "signup" || mode === "reset" ? `¿Ya tienes cuenta? <a href="#" data-mode="login">Entrar</a>` : ""}
        </div>
      </div>
    </div>`;
  view.querySelectorAll("[data-mode]").forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); renderAuth(a.dataset.mode); }));
  const form = view.querySelector("#auth-form");
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = form.querySelector("button");
    const email = form.email?.value.trim();
    const password = form.password?.value;
    await withBusy(btn, async () => {
      if (mode === "login") {
        const { error } = await sb.auth.signInWithPassword({ email, password });
        if (error) throw new Error(translateError(error.message));
      } else if (mode === "signup") {
        const { data, error } = await sb.auth.signUp({
          email, password,
          options: { data: { display_name: form.name.value.trim() }, emailRedirectTo: location.origin },
        });
        if (error) throw new Error(translateError(error.message));
        if (!data.session) {
          view.querySelector(".card").innerHTML = `<h2>Revisa tu correo 📬</h2><p>Te enviamos un enlace a <b>${esc(email)}</b> para confirmar tu cuenta. Después vuelve y entra.</p><button class="secondary full" id="back">Volver a entrar</button>`;
          view.querySelector("#back").onclick = () => renderAuth("login");
        }
      } else if (mode === "reset") {
        const { error } = await sb.auth.resetPasswordForEmail(email, { redirectTo: location.origin });
        if (error) throw new Error(translateError(error.message));
        toast("Te enviamos un enlace para cambiar tu contraseña.");
      } else if (mode === "newpass") {
        const { error } = await sb.auth.updateUser({ password });
        if (error) throw new Error(translateError(error.message));
        recoveryMode = false;
        toast("Contraseña actualizada.");
        route();
      }
    });
  });
}

// ------------------------------------------------------------------ grupos

async function renderGroups() {
  view.innerHTML = `<p class="muted center">Cargando grupos…</p>`;
  const groups = await api("/groups");
  const totals = {};
  groups.forEach((g) => (totals[g.currency] = (totals[g.currency] || 0) + g.my_balance));
  const totalText = Object.entries(totals)
    .filter(([, v]) => Math.abs(v) > 0.004)
    .map(([cur, v]) => `<span class="${v > 0 ? "pos" : "neg"}">${v > 0 ? "Te deben" : "Debes"} ${fmt(Math.abs(v), cur)}</span>`)
    .join(" · ");

  view.innerHTML = `
    <div class="card">
      <div class="row between"><div><h1>Hola, ${esc(me.display_name)} 👋</h1>
      <div class="summary">${totalText || `<span class="muted">Estás al día en todos tus grupos.</span>`}</div></div></div>
    </div>
    <div class="card">
      <div class="row between"><h2>Tus grupos</h2><button id="new-group" class="small">+ Nuevo grupo</button></div>
      ${groups.length ? `<ul class="list">${groups.map((g) => `
        <li><a class="item" href="#/g/${g.id}">
          <span class="avatar">${esc(initials(g.name))}</span>
          <span class="grow truncate"><b>${esc(g.name)}</b><br><span class="small muted">${esc(g.currency)}</span></span>
          <span class="amount small">${balanceText(g.my_balance, g.currency)}</span>
        </a></li>`).join("")}</ul>`
      : `<div class="empty">Aún no tienes grupos. Crea uno para empezar a dividir gastos.</div>`}
    </div>`;
  view.querySelector("#new-group").onclick = newGroupDialog;
}

function balanceText(balance, currency) {
  if (Math.abs(balance) < 0.005) return `<span class="muted">al día</span>`;
  return balance > 0
    ? `<span class="pos">te deben<br><b>${fmt(balance, currency)}</b></span>`
    : `<span class="neg">debes<br><b>${fmt(-balance, currency)}</b></span>`;
}

function newGroupDialog() {
  openModal(
    `<h2>Nuevo grupo</h2>
     <form id="f">
       <label for="gname">Nombre</label><input id="gname" required placeholder="Ej: Viaje a Pucón">
       <label for="gcur">Moneda</label>
       <select id="gcur">${CURRENCIES.map((c) => `<option>${c}</option>`).join("")}</select>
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
          <div class="summary">${mine && Math.abs(mine.balance) >= 0.005
            ? (mine.balance > 0 ? `<span class="pos">Te deben ${fmt(mine.balance, group.currency)}</span>` : `<span class="neg">Debes ${fmt(-mine.balance, group.currency)}</span>`)
            : `<span class="muted">Estás al día</span>`}</div>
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
  const { group, expenses, settlements, me: myMember } = groupState;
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
        <span class="amount">${fmt(s.amount, group.currency)}</span></div></li>`;
    }
    const e = it.data;
    const myShare = (e.expense_splits || []).find((s) => s.member_id === myMember.id)?.amount || 0;
    const iPaid = e.paid_by === myMember.id;
    const mineDelta = (iPaid ? Number(e.amount) : 0) - Number(myShare);
    const [icon] = CATEGORIES[e.category] || CATEGORIES.otros;
    let mineText = `<span class="muted small">no participas</span>`;
    if (Math.abs(mineDelta) >= 0.005) mineText = mineDelta > 0 ? `<span class="pos small">te deben<br>${fmt(mineDelta, group.currency)}</span>` : `<span class="neg small">debes<br>${fmt(-mineDelta, group.currency)}</span>`;
    else if (myShare > 0 || iPaid) mineText = `<span class="muted small">sin saldo</span>`;
    return `<li><a href="#" class="item" data-expense="${e.id}">${dateBox}<span class="cat">${icon}</span>
      <span class="grow truncate"><b>${esc(e.description)}</b>${e.source === "mcp" ? `<span class="badge">Claude</span>` : ""}<br>
      <span class="small muted">${esc(memberName(e.paid_by))} pagó ${fmt(e.amount, group.currency)}</span></span>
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
  const cur = groupState.group.currency;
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
  const cur = group.currency;
  const step = decimalsFor(cur) ? "0.01" : "1";
  let splitType = existing?.split_type || "equal";
  const prevSplits = Object.fromEntries((existing?.expense_splits || []).map((s) => [s.member_id, Number(s.amount)]));
  const included = new Set(existing ? Object.keys(prevSplits) : members.map((m) => m.id));

  openModal(
    `<h2>${existing ? "Editar gasto" : "Agregar gasto"}</h2>
     <form id="f">
       <label for="desc">Descripción</label><input id="desc" required placeholder="Ej: Supermercado" value="${esc(existing?.description || "")}">
       <div class="row">
         <div class="grow"><label for="amt">Monto (${esc(cur)})</label><input id="amt" type="number" inputmode="decimal" min="0" step="${step}" required value="${existing ? Number(existing.amount) : ""}"></div>
         <div class="grow"><label for="date">Fecha</label><input id="date" type="date" value="${existing?.expense_date || today()}"></div>
       </div>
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
      drawSplits();
      if (!existing) root.querySelector("#desc").focus();

      root.querySelector("#f").onsubmit = async (ev) => {
        ev.preventDefault();
        const participants = [...included];
        if (!participants.length) return toast("Selecciona al menos una persona.", true);
        const body = {
          description: root.querySelector("#desc").value,
          amount: amt.value,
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
  const { group, members, suggested_payments } = groupState;
  const cur = group.currency;
  root.innerHTML = `
    <div class="card"><h2>Saldos</h2><ul class="list">${members.map((m) => `
      <li class="row"><span class="avatar">${esc(initials(m.display_name))}</span>
        <span class="grow">${esc(memberName(m.id))}<br><span class="small muted">pagó ${fmt(m.total_paid, cur)} · su parte ${fmt(m.total_share, cur)}</span></span>
        <span class="amount">${Math.abs(m.balance) < 0.005 ? `<span class="muted">al día</span>` : m.balance > 0 ? `<span class="pos">le deben<br><b>${fmt(m.balance, cur)}</b></span>` : `<span class="neg">debe<br><b>${fmt(-m.balance, cur)}</b></span>`}</span>
      </li>`).join("")}</ul></div>
    <div class="card"><h2>Pagos sugeridos</h2>
      ${suggested_payments.length ? `<ul class="list">${suggested_payments.map((t, i) => `
        <li class="row"><span class="grow"><b>${esc(memberName(t.from_member))}</b> → <b>${esc(memberName(t.to_member))}</b></span>
          <span>${fmt(t.amount, cur)}</span><button class="secondary small" data-pay="${i}">Registrar</button></li>`).join("")}</ul>`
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
       <div class="row"><div class="grow"><label for="amt">Monto (${esc(group.currency)})</label><input id="amt" type="number" step="any" min="0" required value="${mine?.amount ?? ""}"></div>
       <div class="grow"><label for="date">Fecha</label><input id="date" type="date" value="${today()}"></div></div>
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
  const tokens = await api("/tokens");
  const mcpUrl = `${location.origin}/mcp`;
  view.innerHTML = `
    <div class="card"><h2>Tu perfil</h2>
      <p class="small muted">${esc(me.email || "")}</p>
      <form id="profile" class="inline-input"><input id="dname" value="${esc(me.display_name)}" required><button class="secondary" type="submit">Guardar</button></form>
    </div>
    <div class="card"><h2>Conectar con Claude (MCP)</h2>
      <p>DivideWise tiene un servidor MCP para que Claude pueda agregar gastos y revisar saldos por ti. Crea un token y úsalo para conectar.</p>
      <form id="new-token" class="inline-input"><input id="tname" placeholder="Nombre del token (ej: Claude Code)" value="Claude"><button type="submit">Crear token</button></form>
      <div id="token-out"></div>
      <h3 class="mt">Tokens activos</h3>
      ${tokens.length ? `<ul class="list">${tokens.map((t) => `
        <li class="row"><span class="grow"><b>${esc(t.name)}</b> <code>${esc(t.token_prefix)}…</code><br>
          <span class="small muted">creado ${fmtDate(t.created_at)}${t.last_used_at ? ` · último uso ${fmtDate(t.last_used_at)}` : " · sin uso"}</span></span>
          <button class="danger small" data-revoke="${t.id}">Revocar</button></li>`).join("")}</ul>`
      : `<p class="muted small">No tienes tokens.</p>`}
      <h3 class="mt">URL del servidor MCP</h3><pre>${esc(mcpUrl)}</pre>
    </div>`;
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
      const t = await api("/tokens", { method: "POST", body: { name: view.querySelector("#tname").value } });
      const out = view.querySelector("#token-out");
      out.innerHTML = `
        <div class="card mt" style="border-color:var(--brand)">
          <p><b>Copia tu token ahora</b>, no se volverá a mostrar:</p><pre>${esc(t.token)}</pre>
          <p class="small">Claude Code (terminal):</p>
          <pre>claude mcp add --transport http dividewise ${esc(mcpUrl)} --header "Authorization: Bearer ${esc(t.token)}"</pre>
          <p class="small">Clientes que solo aceptan una URL:</p>
          <pre>${esc(mcpUrl)}?token=${esc(t.token)}</pre>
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
  if (recoveryMode) return renderAuth("newpass");
  if (!session) { me = null; return renderAuth("login"); }
  nav.hidden = false;
  try {
    if (!me) me = await api("/me");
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

document.getElementById("logout").onclick = async () => { await sb.auth.signOut(); location.hash = "#/"; };
window.addEventListener("hashchange", route);

sb.auth.onAuthStateChange((event, newSession) => {
  const changed = (session?.user?.id || null) !== (newSession?.user?.id || null);
  session = newSession;
  if (event === "PASSWORD_RECOVERY") { recoveryMode = true; route(); return; }
  if (changed || event === "INITIAL_SESSION") { me = null; route(); }
});
