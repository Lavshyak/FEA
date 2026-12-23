"use strict";

const CLAIM_KINDS = (() => {
  const node = document.getElementById("claim-kinds");
  if (!node) return {};
  try {
    return JSON.parse(node.textContent || "{}");
  } catch {
    return {};
  }
})();

const KNOWN_ACTIONS = Object.keys(CLAIM_KINDS).length
  ? Object.keys(CLAIM_KINDS)
  : [
    "issue.read",
    "issue.create",
    "issue.update",
    "issue.delete",
    "issue.comment.read",
    "issue.comment.create",
    "issue.comment.update",
    "issue.comment.delete",
    "issue.label.read",
    "issue.label.write",
    "project.read",
    "project.create",
    "project.update",
    "project.delete",
    "project.column.create",
    "project.column.update",
    "project.column.delete",
    "project.column.move",
    "project.column.default",
    "project.issue.list",
    "project.issue.add",
    "project.issue.remove",
    "project.issue.move",
  ];

function claimKind(action) {
  return CLAIM_KINDS[action] || "readwrite";
}

function claimSupports(action, kind) {
  const actionKind = claimKind(action);
  return actionKind === "readwrite" || actionKind === kind;
}

function normalizeClaimValue(action, value) {
  if (!value || value === "x") return "";
  const text = String(value);
  const actionKind = claimKind(action);
  if (actionKind === "read") return text.includes("r") ? "r" : "";
  if (actionKind === "write") return text.includes("w") ? "w" : "";
  return ["r", "w", "rw"].includes(text) ? text : "";
}

function claimKindLabel(action) {
  const actionKind = claimKind(action);
  if (actionKind === "read") return "только чтение";
  if (actionKind === "write") return "только запись";
  return "чтение и запись";
}

const ACTION_LABELS = {
  "issue.read": "Чтение ишуев",
  "issue.create": "Создание ишуев",
  "issue.update": "Обновление ишуев",
  "issue.delete": "Удаление ишуев",
  "issue.comment.read": "Чтение комментариев",
  "issue.comment.create": "Создание комментариев",
  "issue.comment.update": "Редактирование комментариев",
  "issue.comment.delete": "Удаление комментариев",
  "issue.label.read": "Чтение лейблов",
  "issue.label.write": "Изменение лейблов ишуя",
  "project.read": "Чтение проектов",
  "project.create": "Создание проектов",
  "project.update": "Изменение проектов",
  "project.delete": "Удаление проектов",
  "project.column.create": "Создание колонок проекта",
  "project.column.update": "Изменение колонок проекта",
  "project.column.delete": "Удаление колонок проекта",
  "project.column.move": "Перемещение колонок проекта",
  "project.column.default": "Колонка проекта по умолчанию",
  "project.issue.list": "Список ишуев проекта",
  "project.issue.add": "Добавление ишуя в проект",
  "project.issue.remove": "Удаление ишуя из проекта",
  "project.issue.move": "Перемещение ишуя в проекте",
};

const state = {
  csrf: "",
  user: null,
  forgejoUsers: [],
  tokens: [],
  feaUsers: [],
  activeTab: "tokens",
  editor: null,
  forgejoModal: { mode: "add", userId: null },
  reissueTokenId: null,
  confirmResolve: null,
  refreshTimer: null,
};

const REISSUE_MINUTES_KEY = "fea.reissueMinutes";
const DEFAULT_REISSUE_MINUTES = 60;
const MAX_REISSUE_MINUTES = 5256000;

function getSavedReissueMinutes() {
  try {
    const raw = window.localStorage.getItem(REISSUE_MINUTES_KEY);
    const value = Number.parseInt(raw || "", 10);
    if (Number.isInteger(value) && value >= 1 && value <= MAX_REISSUE_MINUTES) {
      return value;
    }
  } catch (err) {
    // localStorage may be unavailable (private mode / disabled storage).
  }
  return DEFAULT_REISSUE_MINUTES;
}

function saveReissueMinutes(value) {
  try {
    window.localStorage.setItem(REISSUE_MINUTES_KEY, String(value));
  } catch (err) {
    // Persisting the preference is best-effort.
  }
}

const $ = (id) => document.getElementById(id);

const FEA_ROOT_PATH =
  document.querySelector('meta[name="fea-root-path"]')?.content || "";

function make(tag, options = {}, children = []) {
  const node = document.createElement(tag);
  if (options.className) node.className = options.className;
  if (options.text !== undefined) node.textContent = options.text;
  if (options.title) node.title = options.title;
  if (options.type && tag === "button") node.type = options.type;
  if (options.id) node.id = options.id;
  if (options.disabled) node.disabled = true;
  if (options.attrs) {
    for (const [key, value] of Object.entries(options.attrs)) {
      if (value !== undefined && value !== null) node.setAttribute(key, String(value));
    }
  }
  for (const child of children) {
    if (child === null || child === undefined) continue;
    node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
  }
  return node;
}

class ApiError extends Error {
  constructor(message, status, code) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

let toastTimer = null;
function toast(message, kind = "") {
  const box = $("toast");
  box.textContent = message;
  box.className = `toast${kind ? ` ${kind}` : ""}`;
  box.hidden = false;
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    box.hidden = true;
  }, kind === "error" ? 6000 : 3800);
}

async function api(path, options = {}) {
  const method = (options.method || "GET").toUpperCase();
  const headers = { Accept: "application/json", ...(options.headers || {}) };
  const init = {
    method,
    credentials: "same-origin",
    headers,
  };
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(options.body);
  }
  if (state.csrf && !["GET", "HEAD"].includes(method)) {
    headers["X-FEA-CSRF"] = state.csrf;
  }
  let response;
  try {
    response = await fetch(`${FEA_ROOT_PATH}/api/v1${path}`, init);
  } catch (err) {
    throw new ApiError("Нет соединения с сервером FEA", 0, "NETWORK_ERROR");
  }
  const text = await response.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch (err) {
      data = null;
    }
  }
  if (!response.ok) {
    const code = data?.error?.code || `HTTP_${response.status}`;
    const message = data?.error?.message || `Ошибка HTTP ${response.status}`;
    const error = new ApiError(message, response.status, code);
    if (response.status === 401 && !path.startsWith("/auth/")) {
      loseSession();
    } else if (code === "PASSWORD_CHANGE_REQUIRED") {
      if (state.user) state.user.must_change_password = true;
      showPasswordView();
    }
    throw error;
  }
  return data;
}

// ---- formatting ---------------------------------------------------------

function isAdmin() {
  return state.user && state.user.role === "admin";
}

function plural(n, forms) {
  const abs = Math.abs(n) % 100;
  const last = abs % 10;
  if (abs > 10 && abs < 20) return forms[2];
  if (last > 1 && last < 5) return forms[1];
  if (last === 1) return forms[0];
  return forms[2];
}

function formatRemaining(seconds) {
  if (seconds <= 0) return "срок истёк";
  const days = Math.floor(seconds / 86400);
  if (days > 0) return `${days} ${plural(days, ["день", "дня", "дней"])}`;
  const hours = Math.floor(seconds / 3600);
  if (hours > 0) return `${hours} ${plural(hours, ["час", "часа", "часов"])}`;
  const minutes = Math.floor(seconds / 60);
  if (minutes > 0) return `${minutes} ${plural(minutes, ["минута", "минуты", "минут"])}`;
  return "меньше минуты";
}

function dateOnly(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toISOString().slice(0, 10);
}

function localDateTime(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("ru-RU", { dateStyle: "short", timeStyle: "medium" });
}

function tokenStatusLabel(status) {
  return { active: "активен", expired: "истёк", revoked: "отозван" }[status] || status;
}

function userStatusLabel(status) {
  return { active: "активна", expired: "истекла", disabled: "отключён" }[status] || status;
}

function claimBadge(claim, right, compact = false) {
  const badge = make("span", { className: `claim-badge ${right}`, title: `${claim}: ${right}` }, [
    make("span", { text: claim }),
    make("span", { className: "right", text: right }),
  ]);
  if (compact) {
    const row = make("div", { className: "badge-row compact" }, [badge]);
    return row;
  }
  return badge;
}

function badgesForClaims(claims) {
  const holder = make("div", { className: "badge-row" });
  let count = 0;
  for (const action of KNOWN_ACTIONS) {
    const value = claims?.[action];
    if (value && value !== "x") {
      holder.appendChild(claimBadge(action, value));
      count += 1;
    }
  }
  if (!count) holder.appendChild(make("span", { className: "muted small", text: "нет выданных прав" }));
  return holder;
}

// ---- session and screens ------------------------------------------------

function applySession(payload) {
  state.user = payload.fea_user;
  state.csrf = payload.csrf_token || "";
}

function hideAllViews() {
  $("auth-view").hidden = true;
  $("password-view").hidden = true;
  $("app-view").hidden = true;
}

function showAuthView() {
  hideAllViews();
  $("auth-view").hidden = false;
  $("login-error").hidden = true;
  $("login-password").value = "";
  setTimeout(() => $("login-username").focus(), 0);
}

function showPasswordView() {
  hideAllViews();
  $("password-view").hidden = false;
  $("password-error").hidden = true;
  $("password-current").value = "";
  $("password-new").value = "";
  $("password-confirm").value = "";
  const who = state.user ? ` (${state.user.username})` : "";
  $("password-intro").textContent = `Смените временный пароль${who}. До смены пароля control API недоступен.`;
  setTimeout(() => $("password-current").focus(), 0);
}

function showAppView() {
  hideAllViews();
  $("app-view").hidden = false;
  $("current-username").textContent = state.user.username;
  $("current-role").textContent = state.user.role;
  $("tab-fea-users-btn").hidden = !isAdmin();
  $("tab-audit-btn").hidden = !isAdmin();
  $("add-forgejo-user-btn").hidden = false;
  if (isAdmin()) {
    $("tokens-title").textContent = "Токены действий";
    $("tokens-subtitle").textContent =
      "Токены действий (action) сгруппированы по пользователям Forgejo. Секреты показываются только один раз — при выпуске или перевыпуске.";
  } else {
    $("tokens-title").textContent = "Мои токены";
    $("tokens-subtitle").textContent =
      "Вы видите только собственные токены. Можно добавлять пользователей Forgejo и выпускать для них action-токены; control-токены создаёт администратор.";
  }
  if (!isAdmin() && !["tokens"].includes(state.activeTab)) state.activeTab = "tokens";
  switchTab(state.activeTab, false);
}

function stopRefreshTimer() {
  if (state.refreshTimer) {
    clearTimeout(state.refreshTimer);
    state.refreshTimer = null;
  }
}

function scheduleRefresh(expiresAt) {
  stopRefreshTimer();
  const expiry = expiresAt ? new Date(expiresAt).getTime() : NaN;
  const untilExpiry = Number.isFinite(expiry) ? expiry - Date.now() - 60000 : 240000;
  const delay = Math.max(30000, Math.min(untilExpiry, 300000));
  state.refreshTimer = setTimeout(async () => {
    if (!state.user || state.user.must_change_password) return;
    try {
      const result = await api("/auth/refresh", { method: "POST" });
      state.csrf = result.csrf_token || state.csrf;
      scheduleRefresh(result.expires_at);
    } catch (err) {
      if (!(err instanceof ApiError) || err.status !== 401) {
        scheduleRefresh(new Date(Date.now() + 240000).toISOString());
      }
    }
  }, delay);
}

function loseSession() {
  stopRefreshTimer();
  state.user = null;
  state.csrf = "";
  state.tokens = [];
  state.forgejoUsers = [];
  closeAllModals();
  showAuthView();
}

function logout() {
  api("/auth/logout", { method: "POST" }).catch(() => {}).finally(() => {
    loseSession();
    toast("Вы вышли из системы");
  });
}

async function init() {
  bindEvents();
  try {
    const session = await api("/auth/session");
    applySession(session);
    if (state.user.must_change_password) {
      showPasswordView();
    } else {
      showAppView();
      scheduleRefresh(session.expires_at);
      await loadData();
    }
  } catch (err) {
    showAuthView();
  }
}

async function login(event) {
  event.preventDefault();
  const errorBox = $("login-error");
  errorBox.hidden = true;
  const username = $("login-username").value.trim();
  const password = $("login-password").value;
  if (!username || !password) {
    errorBox.textContent = "Введите логин и пароль";
    errorBox.hidden = false;
    return;
  }
  const button = $("login-submit");
  button.disabled = true;
  button.textContent = "Вход…";
  try {
    const result = await api("/auth/login", { method: "POST", body: { username, password } });
    applySession(result);
    $("login-password").value = "";
    if (state.user.must_change_password) {
      showPasswordView();
    } else {
      showAppView();
      scheduleRefresh(result.expires_at);
      await loadData();
    }
  } catch (err) {
    errorBox.textContent = err.message || "Не удалось войти";
    errorBox.hidden = false;
  } finally {
    button.disabled = false;
    button.textContent = "Войти";
  }
}

async function changePassword(event) {
  event.preventDefault();
  const errorBox = $("password-error");
  errorBox.hidden = true;
  const current = $("password-current").value;
  const next = $("password-new").value;
  const confirm = $("password-confirm").value;
  if (next.length < 8) {
    errorBox.textContent = "Новый пароль должен быть не короче 8 символов";
    errorBox.hidden = false;
    return;
  }
  if (next !== confirm) {
    errorBox.textContent = "Новый пароль и подтверждение не совпадают";
    errorBox.hidden = false;
    return;
  }
  const button = $("password-submit");
  button.disabled = true;
  try {
    const result = await api("/auth/password", {
      method: "POST",
      body: { current_password: current, new_password: next },
    });
    // Backend revokes all sessions on password change; sign in again.
    loseSession();
    $("login-username").value = result.fea_user.username;
    toast("Пароль изменён. Войдите с новым паролем.", "success");
  } catch (err) {
    errorBox.textContent = err.message;
    errorBox.hidden = false;
  } finally {
    button.disabled = false;
  }
}

async function logoutFromPasswordView() {
  try {
    await api("/auth/logout", { method: "POST" });
  } catch (err) {
    // Cookie may already be invalid; the UI still returns to login.
  }
  loseSession();
}

// ---- tabs and data loading ---------------------------------------------

function switchTab(tab, load = true) {
  state.activeTab = tab;
  document.querySelectorAll(".tab").forEach((button) => {
    button.classList.toggle("active", button.dataset.tab === tab);
  });
  $("tab-tokens").hidden = tab !== "tokens";
  $("tab-fea-users").hidden = tab !== "fea-users";
  $("tab-audit").hidden = tab !== "audit";
  if (!load) return;
  if (tab === "tokens") loadData().catch(handleLoadError);
  if (tab === "fea-users") loadFeaUsers().catch(handleLoadError);
  if (tab === "audit") loadAudit().catch(handleLoadError);
}

function handleLoadError(err) {
  if (err instanceof ApiError && err.status === 401) return;
  toast(err.message || "Не удалось загрузить данные", "error");
}

async function loadData() {
  if (!state.user) return;
  const [fj, tokens] = await Promise.all([api("/forgejo-users"), api("/tokens")]);
  state.forgejoUsers = fj.items;
  state.tokens = tokens.items;
  renderTokens();
}

async function loadFeaUsers() {
  if (!isAdmin()) return;
  const result = await api("/fea-users");
  state.feaUsers = result.items;
  renderFeaUsers();
}

async function loadAudit() {
  if (!isAdmin()) return;
  const result = await api("/audit", {});
  renderAudit(result.items);
}

// ---- token dashboard ----------------------------------------------------

function renderTokens() {
  const holder = $("groups");
  holder.replaceChildren();
  const groups = new Map();

  for (const user of state.forgejoUsers) {
    groups.set(`fj:${user.id}`, { user, tokens: [] });
  }
  const actionTokens = state.tokens.filter((token) => token.kind === "action");
  for (const token of actionTokens) {
    const key = token.forgejo_user_id !== null && token.forgejo_user_id !== undefined
      ? `fj:${token.forgejo_user_id}`
      : "fj:unknown";
    if (!groups.has(key)) {
      groups.set(key, {
        user: {
          id: null,
          username: token.forgejo_username || "Неизвестный пользователь Forgejo",
          status: "expired",
          updated_at: null,
        },
        tokens: [],
      });
    }
    groups.get(key).tokens.push(token);
  }

  const controlTokens = state.tokens.filter((token) => token.kind === "control");
  if (controlTokens.length) {
    groups.set("control", {
      user: null,
      title: "Токены управления",
      subtitle: "Токены управления (control) привязаны к пользователям FEA, а не к Forgejo.",
      tokens: controlTokens,
    });
  }

  for (const [key, group] of groups) {
    holder.appendChild(renderTokenGroup(key, group));
  }

  const isEmpty = groups.size === 0 || (state.tokens.length === 0 && state.forgejoUsers.length === 0);
  $("tokens-empty").hidden = !isEmpty;
}

function renderTokenGroup(key, group) {
  const section = make("section", { className: "fj-group" });
  const head = make("div", { className: "fj-group-head" });
  const title = make("div", { className: "fj-title" });

  if (key === "control") {
    title.appendChild(make("h2", { text: group.title }));
    title.appendChild(make("span", { className: "token-kind", text: "control" }));
    head.appendChild(title);
    head.appendChild(make("span", { className: "muted small", text: group.subtitle }));
  } else {
    const user = group.user;
    title.appendChild(make("h2", { text: user.username }));
    if (user.id !== null) {
      title.appendChild(make("span", { className: `status-pill ${user.status}`, text: userStatusLabel(user.status) }));
      const patHint = user.has_pat
        ? `PAT задан${user.pat_checked_at ? `, проверен ${localDateTime(user.pat_checked_at)}` : ""}`
        : "PAT не задан — используется fallback FEA_FORGEJO_TOKEN, если он настроен";
      title.appendChild(make("span", {
        className: `status-pill ${user.has_pat ? "active" : "disabled"}`,
        text: user.has_pat ? "PAT задан" : "PAT не задан",
        title: patHint,
      }));
      if (user.updated_at) {
        title.appendChild(make("span", { className: "muted small", text: `сессия обновлена ${localDateTime(user.updated_at)}` }));
      }
    } else {
      title.appendChild(make("span", { className: "token-kind", text: "Forgejo" }));
    }
    head.appendChild(title);

    if (user.id !== null) {
      const actions = make("div", { className: "fj-actions" });
      const updateBtn = make("button", {
        className: "btn small ghost",
        type: "button",
        text: "Обновить cookie",
      });
      updateBtn.addEventListener("click", () => openForgejoModal("update", user, "cookie"));
      const patBtn = make("button", {
        className: "btn small ghost",
        type: "button",
        text: user.has_pat ? "Изменить PAT" : "Задать PAT",
      });
      patBtn.addEventListener("click", () => openForgejoModal("update", user, "pat"));
      const addBtn = make("button", {
        className: "btn small primary",
        type: "button",
        text: "+ Добавить токен действий",
      });
      addBtn.addEventListener("click", () => openTokenEditor({ mode: "create", forgejoUserId: user.id }));
      actions.append(updateBtn, patBtn, addBtn);
      head.appendChild(actions);
    }
  }
  section.appendChild(head);

  if (group.tokens.length === 0) {
    section.appendChild(make("div", { className: "group-empty", text: "У этого пользователя Forgejo пока нет токенов." }));
  } else {
    const list = make("div", { className: "token-list" });
    for (const token of group.tokens) list.appendChild(renderTokenRow(token));
    section.appendChild(list);
  }
  return section;
}

function renderTokenRow(token) {
  const row = make("div", { className: "token-row" });
  const main = make("div", { className: "token-main" });
  const left = make("div", { className: "token-left" });

  const nameLine = make("div", { className: "token-name-line" }, [
    make("span", { className: "token-name", text: token.name }),
    make("span", { className: "token-kind", text: token.kind }),
    make("span", { className: `status-pill ${token.status}`, text: tokenStatusLabel(token.status) }),
  ]);
  left.appendChild(nameLine);

  const meta = make("div", { className: "token-meta" }, [
    make("span", { text: `до ${dateOnly(token.expires_at)} (${formatRemaining(token.remaining_seconds)})` }),
    make("span", { text: `создан ${dateOnly(token.created_at)}` }),
  ]);
  if (token.owner_username) {
    meta.appendChild(make("span", { text: `владелец ${token.owner_username}` }));
  }
  if (token.last_used_at) {
    meta.appendChild(make("span", { text: `использован ${localDateTime(token.last_used_at)}` }));
  }
  left.appendChild(meta);

  if (token.description) {
    left.appendChild(make("div", { className: "token-desc", text: token.description }));
  }

  const scopes = [];
  if (Array.isArray(token.claims?.repos) && token.claims.repos.length) {
    scopes.push(`repos: ${token.claims.repos.join(", ")}`);
  }
  if (Array.isArray(token.claims?.projects) && token.claims.projects.length) {
    scopes.push(`projects: ${token.claims.projects.join(", ")}`);
  }
  if (scopes.length) {
    left.appendChild(make("div", { className: "muted small", text: `Ограничения — ${scopes.join(" · ")}` }));
  }
  left.appendChild(badgesForClaims(token.claims));
  main.appendChild(left);

  const actions = make("div", { className: "token-actions" });
  const editBtn = make("button", { className: "btn small", type: "button", text: "Изменить" });
  editBtn.addEventListener("click", () => openTokenEditor({ mode: "edit", token }));
  actions.appendChild(editBtn);

  if (token.status === "active" || (token.status === "revoked" && token.remaining_seconds > 0)) {
    const reissueBtn = make("button", { className: "btn small", type: "button", text: "Перевыпустить" });
    reissueBtn.addEventListener("click", () => reissueToken(token));
    actions.appendChild(reissueBtn);
  }
  const reissueTtlBtn = make("button", {
    className: "btn small",
    type: "button",
    text: `Перевыпустить на ${getSavedReissueMinutes()} мин`,
  });
  reissueTtlBtn.addEventListener("click", () => openReissueModal(token));
  actions.appendChild(reissueTtlBtn);

  if (token.status !== "revoked") {
    const revokeBtn = make("button", { className: "btn small ghost", type: "button", text: "Отозвать" });
    revokeBtn.addEventListener("click", () => revokeToken(token));
    actions.appendChild(revokeBtn);
  }
  const deleteBtn = make("button", { className: "btn small danger", type: "button", text: "Удалить" });
  deleteBtn.addEventListener("click", () => deleteToken(token));
  actions.appendChild(deleteBtn);
  main.appendChild(actions);
  row.appendChild(main);
  return row;
}

async function reissueToken(token) {
  const ok = await confirmDialog(
    `Перевыпустить секрет токена «${token.name}»? Старый секрет перестанет действовать сразу, claims и срок сохранятся${token.status === "revoked" ? ", а отозванный токен снова станет активным" : ""}.`,
    "Перевыпустить",
    false
  );
  if (!ok) return;
  try {
    const result = await api(`/tokens/${token.id}/reissue`, { method: "POST" });
    await loadData();
    showSecretModal(
      "Новый секрет токена",
      result.token,
      "Новый секрет показывается один раз. Старый секрет уже недействителен — скопируйте новый сейчас."
    );
  } catch (err) {
    toast(err.message, "error");
  }
}

function openReissueModal(token) {
  state.reissueTokenId = token.id;
  $("reissue-modal-title").textContent = `Перевыпустить токен «${token.name}»`;
  $("reissue-minutes").value = String(getSavedReissueMinutes());
  $("reissue-error").hidden = true;
  $("reissue-confirm").disabled = false;
  $("reissue-confirm").textContent = "Перевыпустить";
  $("reissue-modal").hidden = false;
  setTimeout(() => {
    $("reissue-minutes").focus();
    $("reissue-minutes").select();
  }, 0);
}

async function submitReissue(event) {
  event.preventDefault();
  const errorBox = $("reissue-error");
  errorBox.hidden = true;
  const raw = $("reissue-minutes").value.trim();
  const minutes = Number(raw);
  if (!/^\d+$/.test(raw) || !Number.isInteger(minutes) || minutes < 1 || minutes > MAX_REISSUE_MINUTES) {
    errorBox.textContent = `Укажите целое число минут от 1 до ${MAX_REISSUE_MINUTES}`;
    errorBox.hidden = false;
    return;
  }
  const tokenId = state.reissueTokenId;
  if (!tokenId) return;
  const button = $("reissue-confirm");
  button.disabled = true;
  button.textContent = "Перевыпуск…";
  try {
    saveReissueMinutes(minutes);
    const result = await api(`/tokens/${tokenId}/reissue`, {
      method: "POST",
      body: { ttl_minutes: minutes },
    });
    $("reissue-modal").hidden = true;
    state.reissueTokenId = null;
    await loadData();
    showSecretModal(
      `Новый секрет токена (${minutes} мин)`,
      result.token,
      `Новый секрет действует до ${localDateTime(result.expires_at)}. Старый секрет уже недействителен — скопируйте новый сейчас.`
    );
  } catch (err) {
    errorBox.textContent = err.message;
    errorBox.hidden = false;
  } finally {
    if (!$("reissue-modal").hidden) {
      button.disabled = false;
      button.textContent = "Перевыпустить";
    }
  }
}

async function deleteToken(token) {
  const ok = await confirmDialog(
    `Удалить токен «${token.name}» навсегда? Он сразу перестанет действовать, восстановить его будет нельзя.`,
    "Удалить",
    true
  );
  if (!ok) return;
  try {
    await api(`/tokens/${token.id}/delete`, { method: "POST" });
    toast("Токен удалён", "success");
    await loadData();
  } catch (err) {
    toast(err.message, "error");
  }
}

async function revokeToken(token) {
  const ok = await confirmDialog(
    `Отозвать токен «${token.name}»? Все запросы с ним начнут получать 401.`,
    "Отозвать",
    true
  );
  if (!ok) return;
  try {
    const result = await api(`/tokens/${token.id}`, { method: "DELETE" });
    toast(result.revoked ? "Токен отозван" : "Токен уже был отозван", "success");
    await loadData();
  } catch (err) {
    toast(err.message, "error");
  }
}

// ---- Forgejo user modal (cookie + PAT) -----------------------------------

function findForgejoUser(userId) {
  if (userId === null || userId === undefined || userId === "") return null;
  return state.forgejoUsers.find((user) => Number(user.id) === Number(userId)) || null;
}

function patStatusText(user) {
  if (!user) return "Пользователь Forgejo не выбран.";
  if (user.has_pat) {
    const checked = user.pat_checked_at ? ` · проверен ${localDateTime(user.pat_checked_at)}` : "";
    return `PAT задан${checked}. Новый PAT заменит сохранённый после проверки.`;
  }
  return "PAT не задан. Запросы к приватным репозиториям используют fallback FEA_FORGEJO_TOKEN, если он настроен.";
}

function storeForgejoUser(updated) {
  const index = state.forgejoUsers.findIndex((user) => Number(user.id) === Number(updated.id));
  if (index >= 0) state.forgejoUsers[index] = updated;
  else state.forgejoUsers.push(updated);
  renderTokens();
}

function updateTokenPatUi() {
  const editor = state.editor;
  const field = $("token-pat-field");
  if (!editor || !field) return;
  const isAction = editor.kind === "action";
  field.hidden = !isAction;
  if (!isAction) return;
  const userId = $("token-forgejo-user").value;
  const user = findForgejoUser(userId);
  $("token-pat-status").textContent = patStatusText(user);
  $("token-pat-clear").hidden = !(user && user.has_pat);
}

function updateForgejoPatUi() {
  const userId = state.forgejoModal?.userId;
  const user = findForgejoUser(userId);
  $("forgejo-pat-status").textContent = patStatusText(user);
  $("forgejo-pat-clear").hidden = !(user && user.has_pat);
}

function openForgejoModal(mode, user = null, focusField = "cookie") {
  state.forgejoModal = { mode, userId: user ? user.id : null, focusField };
  $("forgejo-cookie").value = "";
  $("forgejo-pat").value = "";
  $("forgejo-error").hidden = true;
  $("forgejo-pat-section").hidden = mode !== "update";
  if (mode === "update") {
    $("forgejo-modal-title").textContent = `Пользователь Forgejo — ${user.username}`;
    $("forgejo-modal-subtitle").textContent = "Можно обновить cookie и/или PAT: пустое поле не меняется. Оба секрета проверяются в Forgejo и хранятся только в зашифрованном виде.";
    $("forgejo-cookie-hint").textContent = "Оставьте пустым, если не хотите менять cookie. Вставьте значение заголовка Cookie целиком (можно с префиксом Cookie:).";
    $("forgejo-save").textContent = "Проверить и сохранить";
    updateForgejoPatUi();
  } else {
    $("forgejo-modal-title").textContent = "Добавить пользователя Forgejo";
    $("forgejo-modal-subtitle").textContent = "Cookie проверяется запросом к Forgejo и хранится только в зашифрованном виде. PAT можно будет задать после создания.";
    $("forgejo-save").textContent = "Проверить и сохранить";
  }
  $("forgejo-modal").hidden = false;
  const target = mode === "update" && focusField === "pat" ? $("forgejo-pat") : $("forgejo-cookie");
  setTimeout(() => target.focus(), 0);
}

async function clearForgejoPat(user, after) {
  if (!user) return;
  const ok = await confirmDialog(
    `Очистить PAT пользователя Forgejo «${user.username}»? Все action-токены этого пользователя перестанут использовать PAT и перейдут на fallback FEA_FORGEJO_TOKEN, если он задан.`,
    "Очистить PAT",
    true
  );
  if (!ok) return;
  try {
    const updated = await api(`/forgejo-users/${user.id}/pat`, { method: "DELETE" });
    storeForgejoUser(updated);
    toast("PAT очищен", "success");
    if (after) after(updated);
  } catch (err) {
    toast(err.message, "error");
  }
}

async function submitForgejoCookie(event) {
  event.preventDefault();
  const errorBox = $("forgejo-error");
  errorBox.hidden = true;
  const cookie = $("forgejo-cookie").value.trim();
  const pat = state.forgejoModal.mode === "update" ? $("forgejo-pat").value.trim() : "";
  if (state.forgejoModal.mode === "create" && !cookie) {
    errorBox.textContent = "Вставьте Cookie header";
    errorBox.hidden = false;
    return;
  }
  if (state.forgejoModal.mode === "update" && !cookie && !pat) {
    errorBox.textContent = "Укажите новую cookie и/или новый PAT";
    errorBox.hidden = false;
    return;
  }
  const button = $("forgejo-save");
  button.disabled = true;
  try {
    let result;
    if (state.forgejoModal.mode === "update") {
      const userId = state.forgejoModal.userId;
      if (cookie) {
        result = await api(`/forgejo-users/${userId}/cookie`, {
          method: "POST",
          body: { cookie },
        });
      }
      if (pat) {
        result = await api(`/forgejo-users/${userId}/pat`, {
          method: "POST",
          body: { pat },
        });
      }
      $("forgejo-cookie").value = "";
      $("forgejo-pat").value = "";
      $("forgejo-modal").hidden = true;
      toast(pat ? "PAT проверен и сохранён" : "Cookie обновлена", "success");
    } else {
      result = await api("/forgejo-users", { method: "POST", body: { cookie } });
      $("forgejo-cookie").value = "";
      $("forgejo-modal").hidden = true;
      toast(`Пользователь Forgejo «${result.username}» сохранён, сессия ${userStatusLabel(result.status)}`, "success");
    }
    await loadData();
  } catch (err) {
    errorBox.textContent = err.message;
    errorBox.hidden = false;
  } finally {
    button.disabled = false;
  }
}

// ---- Token editor --------------------------------------------------------

function defaultExpiresAt() {
  const date = new Date(Date.now() + 30 * 24 * 60 * 60 * 1000);
  return date.toISOString().replace(/\.\d{3}Z$/, "Z");
}

function parseScopeList(text) {
  return text
    .split(/[,\n]/)
    .map((item) => item.trim())
    .filter(Boolean);
}

function quoteYaml(value) {
  return JSON.stringify(String(value).trim());
}

function canonicalYaml(fields) {
  const lines = [];
  lines.push(`expiresAt: ${fields.expiresAt.trim()}`);
  lines.push(`forgejoAPIVersion: ${quoteYaml(fields.forgejoAPIVersion)}`);
  const repos = fields.repos.filter((item) => item.trim());
  if (repos.length) lines.push(`repos: [${repos.map(quoteYaml).join(", ")}]`);
  const projects = fields.projects.filter((item) => item.trim());
  if (projects.length) lines.push(`projects: [${projects.map(quoteYaml).join(", ")}]`);
  for (const action of KNOWN_ACTIONS) {
    const value = fields.rights[action];
    if (value && value !== "x") lines.push(`${action}: ${value}`);
  }
  return `${lines.join("\n")}\n`;
}

function fieldsFromClaims(claims) {
  const rights = {};
  for (const action of KNOWN_ACTIONS) {
    const value = normalizeClaimValue(action, claims?.[action]);
    if (value) rights[action] = value;
  }
  return {
    expiresAt: claims?.expiresAt || defaultExpiresAt(),
    forgejoAPIVersion: claims?.forgejoAPIVersion || "17.0.4",
    repos: Array.isArray(claims?.repos) ? [...claims.repos] : [],
    projects: Array.isArray(claims?.projects) ? [...claims.projects] : [],
    rights,
  };
}

function openTokenEditor({ mode, token = null, forgejoUserId = null }) {
  const readOnlyClaims = !isAdmin() && mode === "edit";
  const fields = token ? fieldsFromClaims(token.claims) : fieldsFromClaims({ expiresAt: defaultExpiresAt() });
  const selectedForgejo = token?.forgejo_user_id ?? forgejoUserId;
  state.editor = {
    mode,
    token,
    fields,
    yaml: token?.claims_yaml || canonicalYaml(fields),
    valid: true,
    validating: false,
    validatedCanonical: null,
    validationSeq: 0,
    validationTimer: null,
    selectedClaim: "issue.read",
    readOnlyClaims,
    dirty: false,
    saving: false,
    forgejoUserId: selectedForgejo ?? "",
    kind: token?.kind || "action",
  };
  $("token-modal-title").textContent = mode === "create" ? "Новый токен" : `Редактировать токен «${token.name}»`;
  $("token-modal-subtitle").textContent = readOnlyClaims
    ? "Вам доступно изменение имени и описания; claims и привязку к Forgejo меняет администратор."
    : "Тумблеры прав и YAML синхронизированы в обе стороны. Пока YAML невалиден, сохранение заблокировано.";
  $("token-name").value = token?.name || "";
  $("token-description").value = token?.description || "";
  $("token-forgejo-pat").value = "";
  $("token-kind").value = state.editor.kind;
  populateForgejoSelect();
  renderEditor();
  $("token-modal").hidden = false;
  setTimeout(() => $("token-name").focus(), 0);
}

function populateForgejoSelect() {
  const select = $("token-forgejo-user");
  const editor = state.editor;
  select.replaceChildren();
  const users = [...state.forgejoUsers];
  if (
    editor.forgejoUserId !== "" &&
    editor.forgejoUserId !== null &&
    editor.forgejoUserId !== undefined &&
    !users.some((user) => Number(user.id) === Number(editor.forgejoUserId))
  ) {
    users.unshift({
      id: editor.forgejoUserId,
      username: editor.token?.forgejo_username || "Forgejo user",
    });
  }
  if (!users.length) {
    select.appendChild(make("option", { text: "Нет доступных пользователей Forgejo", attrs: { value: "" } }));
  } else {
    for (const user of users) {
      const option = make("option", {
        text: user.id === editor.forgejoUserId ? `✓ ${user.username} (#${user.id})` : `${user.username} (#${user.id})`,
        attrs: { value: user.id },
      });
      select.appendChild(option);
    }
  }
  if (editor.forgejoUserId !== "" && editor.forgejoUserId !== null && editor.forgejoUserId !== undefined) {
    select.value = String(editor.forgejoUserId);
  }
  const disabled = editor.mode === "edit" && editor.readOnlyClaims;
  select.disabled = disabled;
  $("token-kind").disabled = !isAdmin() || editor.mode === "edit";
  updateTokenPatUi();
}

function renderEditor() {
  const editor = state.editor;
  if (!editor) return;
  const readOnly = editor.readOnlyClaims;
  $("token-kind").disabled = !isAdmin() || editor.mode === "edit";
  $("claims-readonly-note").hidden = !readOnly;
  $("token-name").disabled = false;
  $("token-description").disabled = false;
  syncTokenKindVisibility();
  renderClaimToggles();
  renderSummary();
  renderParams();
  $("token-yaml").value = editor.yaml;
  $("token-yaml").disabled = readOnly;
  updateYamlLines();
  updateEditorMessages();
  updateSaveButton();
}

function syncTokenKindVisibility() {
  const editor = state.editor;
  const isAction = editor.kind === "action";
  $("token-forgejo-field").hidden = !isAction;
  $("token-forgejo-user").disabled = !isAction || (editor.mode === "edit" && editor.readOnlyClaims);
  if (!isAction) {
    $("token-forgejo-user").value = "";
  }
  updateTokenPatUi();
}

function renderClaimToggles() {
  const holder = $("claim-toggles");
  const editor = state.editor;
  holder.replaceChildren();
  for (const action of KNOWN_ACTIONS) {
    const actionKind = claimKind(action);
    const value = normalizeClaimValue(action, editor.fields.rights[action] || "");
    const hasRead = value === "r" || value === "rw";
    const hasWrite = value === "w" || value === "rw";
    const label = ACTION_LABELS[action] || action;
    const kindLabel = claimKindLabel(action);
    const row = make("div", {
      className: `claim-row${editor.selectedClaim === action ? " selected" : ""}`,
      title: `${label} (${kindLabel})`,
      attrs: { "data-claim": action, "data-kind": actionKind },
    });
    row.addEventListener("click", () => {
      editor.selectedClaim = action;
      renderClaimToggles();
      renderSummary();
    });

    const name = make("span", { className: "claim-row-name", text: action });
    const controls = make("div", { className: "claim-row-controls" });
    const toggleGroup = make("div", {
      className: "toggle-group",
      attrs: { role: "group", "aria-label": `Права ${action} (${kindLabel})` },
    });

    if (claimSupports(action, "read")) {
      const readBtn = make("button", {
        className: "toggle-btn read",
        type: "button",
        text: "r",
        title: `Чтение: ${label} (${kindLabel})`,
        attrs: { "aria-pressed": String(hasRead), "aria-label": `Чтение ${action}` },
      });
      readBtn.disabled = editor.readOnlyClaims;
      readBtn.addEventListener("click", (event) => {
        event.stopPropagation();
        toggleRight(action, "read");
      });
      toggleGroup.append(readBtn);
    }

    if (claimSupports(action, "write")) {
      const writeBtn = make("button", {
        className: `toggle-btn write${hasRead && hasWrite ? " rw-on" : ""}`,
        type: "button",
        text: "w",
        title: `Запись: ${label} (${kindLabel})`,
        attrs: { "aria-pressed": String(hasWrite), "aria-label": `Запись ${action}` },
      });
      writeBtn.disabled = editor.readOnlyClaims;
      writeBtn.addEventListener("click", (event) => {
        event.stopPropagation();
        toggleRight(action, "write");
      });
      toggleGroup.append(writeBtn);
    }

    const badge = make("span", {
      className: `row-badge${value ? ` ${value}` : ""}`,
      text: value || "—",
      title: value ? `Режим ${value}` : `Право не выдано (${kindLabel})`,
    });
    controls.append(toggleGroup, badge);
    row.append(name, controls);
    holder.appendChild(row);
  }
}

function toggleRight(action, kind) {
  const editor = state.editor;
  if (!editor || editor.readOnlyClaims) return;
  if (!claimSupports(action, kind)) return;
  const current = normalizeClaimValue(action, editor.fields.rights[action] || "");
  let hasRead = current === "r" || current === "rw";
  let hasWrite = current === "w" || current === "rw";
  if (kind === "read") hasRead = !hasRead;
  else hasWrite = !hasWrite;
  const next = hasRead && hasWrite ? "rw" : hasRead ? "r" : hasWrite ? "w" : "";
  if (next) editor.fields.rights[action] = next;
  else delete editor.fields.rights[action];
  editor.selectedClaim = action;
  markDirty();
  regenerateYamlFromFields("fields");
  renderClaimToggles();
  renderSummary();
}

function renderSummary() {
  const editor = state.editor;
  if (!editor) return;
  const claim = editor.selectedClaim;
  $("claim-summary-title").textContent = `Где ещё выдано: ${claim}`;
  const empty = $("claim-summary-empty");
  const list = $("claim-summary-list");
  list.replaceChildren();
  if (!claim) {
    empty.textContent = "Нажмите на строку права, чтобы увидеть, у каких токенов оно уже есть.";
    empty.hidden = false;
    return;
  }
  const holders = state.tokens.filter((token) => token.status !== "revoked" && token.claims?.[claim]);
  if (!holders.length) {
    empty.textContent = "Пока ни у одного действующего токена нет этого права.";
    empty.hidden = false;
    return;
  }
  empty.hidden = true;
  for (const token of holders) {
    const right = token.claims[claim];
    const isCurrent = editor.token && editor.token.id === token.id;
    const owner = token.owner_username ? ` · владелец ${token.owner_username}` : "";
    const fj = token.forgejo_username ? ` · Forgejo ${token.forgejo_username}` : "";
    const item = make("li", {}, [
      make("div", { className: "badge-row compact" }, [
        make("strong", { text: token.name + (isCurrent ? " (этот токен)" : "") }),
        claimBadge(claim, right, true),
      ]),
      make("span", { className: "muted small", text: `${token.kind}${owner}${fj}${token.status !== "active" ? ` · ${tokenStatusLabel(token.status)}` : ""}` }),
    ]);
    list.appendChild(item);
  }
}

function renderParams() {
  const editor = state.editor;
  const active = document.activeElement;
  const setIfNotActive = (input, value) => {
    if (active !== input) input.value = value;
  };
  setIfNotActive($("token-expires"), editor.fields.expiresAt);
  setIfNotActive($("token-version"), editor.fields.forgejoAPIVersion);
  setIfNotActive($("token-repos"), editor.fields.repos.join(", "));
  setIfNotActive($("token-projects"), editor.fields.projects.join(", "));
  for (const id of ["token-expires", "token-version", "token-repos", "token-projects"]) {
    $(id).disabled = editor.readOnlyClaims;
  }
}

function updateYamlLines() {
  const text = $("token-yaml").value;
  const lines = text.split("\n").length;
  let out = "";
  for (let i = 1; i <= Math.max(lines, 1); i += 1) out += `${i}\n`;
  $("yaml-lines").textContent = out;
  $("yaml-lines").scrollTop = $("token-yaml").scrollTop;
}

function updateEditorMessages() {
  const editor = state.editor;
  if (!editor) return;
  const errorBox = $("yaml-error");
  const status = $("yaml-status");
  if (editor.yamlError) {
    errorBox.textContent = editor.yamlError;
    errorBox.hidden = false;
    status.hidden = true;
  } else {
    errorBox.hidden = true;
    if (editor.readOnlyClaims) {
      status.hidden = true;
    } else if (editor.validating) {
      status.textContent = "Проверка YAML…";
      status.hidden = false;
    } else if (editor.valid) {
      status.textContent = "YAML валиден";
      status.hidden = false;
    } else {
      status.hidden = true;
    }
  }
}

function updateSaveButton() {
  const editor = state.editor;
  if (!editor) return;
  const button = $("token-save");
  button.disabled = editor.saving || (!editor.readOnlyClaims && !editor.valid);
  button.textContent = editor.saving ? "Сохранение…" : "Сохранить";
}

function markDirty() {
  if (state.editor) state.editor.dirty = true;
}

function clearYamlError() {
  if (state.editor) state.editor.yamlError = null;
}

function scheduleValidation(delay = 400) {
  const editor = state.editor;
  if (!editor || editor.readOnlyClaims) return;
  if (editor.validationTimer) clearTimeout(editor.validationTimer);
  editor.validationTimer = setTimeout(() => {
    validateYaml().catch(() => {});
  }, delay);
}

async function validateYaml() {
  const editor = state.editor;
  if (!editor || editor.readOnlyClaims) return true;
  if (editor.validationTimer) {
    clearTimeout(editor.validationTimer);
    editor.validationTimer = null;
  }
  const seq = ++editor.validationSeq;
  editor.validating = true;
  editor.valid = false;
  editor.yamlError = null;
  updateSaveButton();
  updateEditorMessages();
  try {
    const result = await api("/tokens/validate", {
      method: "POST",
      body: { claims_yaml: editor.yaml },
    });
    if (state.editor !== editor || seq !== editor.validationSeq) return false;
    editor.valid = true;
    editor.validating = false;
    editor.validatedCanonical = result.claims_yaml;
    editor.yamlError = null;
    editor.fields = fieldsFromClaims(result.claims);
    // Re-render controls without overwriting the YAML the user is editing.
    renderClaimToggles();
    renderSummary();
    renderParams();
    updateEditorMessages();
    updateSaveButton();
    return true;
  } catch (err) {
    if (state.editor !== editor || seq !== editor.validationSeq) return false;
    editor.valid = false;
    editor.validating = false;
    editor.validatedCanonical = null;
    editor.yamlError = err.message || "YAML не прошёл проверку";
    updateEditorMessages();
    updateSaveButton();
    return false;
  }
}

function regenerateYamlFromFields(source = "fields") {
  const editor = state.editor;
  if (!editor || editor.readOnlyClaims) return;
  editor.yaml = canonicalYaml(editor.fields);
  editor.validatedCanonical = null;
  editor.valid = true;
  editor.validating = true;
  editor.yamlError = null;
  $("token-yaml").value = editor.yaml;
  updateYamlLines();
  updateEditorMessages();
  updateSaveButton();
  editor.validationSource = source;
  scheduleValidation();
}

function onFieldsInput() {
  const editor = state.editor;
  if (!editor || editor.readOnlyClaims) return;
  editor.fields.expiresAt = $("token-expires").value.trim();
  editor.fields.forgejoAPIVersion = $("token-version").value.trim();
  editor.fields.repos = parseScopeList($("token-repos").value);
  editor.fields.projects = parseScopeList($("token-projects").value);
  markDirty();
  regenerateYamlFromFields("fields");
}

function onYamlInput() {
  const editor = state.editor;
  if (!editor || editor.readOnlyClaims) return;
  editor.yaml = $("token-yaml").value;
  editor.valid = false;
  editor.validating = false;
  editor.validatedCanonical = null;
  editor.yamlError = null;
  markDirty();
  updateYamlLines();
  updateEditorMessages();
  updateSaveButton();
  scheduleValidation();
}

async function submitToken(event) {
  event.preventDefault();
  const editor = state.editor;
  if (!editor || editor.saving) return;
  const name = $("token-name").value.trim();
  const description = $("token-description").value;
  if (!name) {
    toast("Укажите имя токена", "error");
    $("token-name").focus();
    return;
  }
  let canonical = editor.validatedCanonical;
  if (!editor.readOnlyClaims) {
    const valid = await validateYaml();
    if (!valid) {
      toast("Исправьте ошибки в YAML перед сохранением", "error");
      return;
    }
    canonical = editor.validatedCanonical || editor.yaml;
  }
  const pat = editor.kind === "action" ? $("token-forgejo-pat").value.trim() : "";
  editor.saving = true;
  updateSaveButton();
  try {
    if (editor.mode === "create") {
      if (!isAdmin() && editor.kind === "control") {
        throw new ApiError("Только администратор может выпускать control-токены", 403, "PERMISSION_DENIED");
      }
      const body = {
        kind: editor.kind,
        name,
        description,
        claims_yaml: canonical,
      };
      if (editor.kind === "action") {
        const forgejoId = Number($("token-forgejo-user").value);
        if (!forgejoId) throw new ApiError("Выберите пользователя Forgejo", 400, "INVALID_REQUEST");
        body.forgejo_user_id = forgejoId;
        if (pat) body.forgejo_pat = pat;
      }
      const result = await api("/tokens", { method: "POST", body });
      editor.dirty = false;
      $("token-modal").hidden = true;
      state.editor = null;
      await loadData();
      showSecretModal(
        editor.kind === "action" ? "Токен действий создан" : "Токен управления создан",
        result.token,
        "Секрет токена показывается один раз. Скопируйте его сейчас — позже посмотреть секрет будет нельзя."
      );
    } else {
      const body = { name, description };
      if (!editor.readOnlyClaims) {
        body.claims_yaml = canonical;
        if (editor.kind === "action") {
          const forgejoId = Number($("token-forgejo-user").value);
          if (!forgejoId) throw new ApiError("Выберите пользователя Forgejo", 400, "INVALID_REQUEST");
          body.forgejo_user_id = forgejoId;
        }
      }
      if (editor.kind === "action" && pat) body.forgejo_pat = pat;
      await api(`/tokens/${editor.token.id}`, { method: "PATCH", body });
      editor.dirty = false;
      $("token-modal").hidden = true;
      state.editor = null;
      toast("Токен сохранён", "success");
      await loadData();
    }
  } catch (err) {
    editor.yamlError = err.message;
    updateEditorMessages();
    toast(err.message, "error");
  } finally {
    if (state.editor === editor) {
      editor.saving = false;
      updateSaveButton();
    }
  }
}

async function requestCloseTokenModal() {
  const editor = state.editor;
  if (editor && editor.dirty && !editor.saving) {
    const ok = await confirmDialog("Закрыть редактор без сохранения? Несохранённые изменения будут потеряны.", "Закрыть без сохранения", true);
    if (!ok) return;
  }
  closeTokenEditor();
}

function closeTokenEditor() {
  if (state.editor?.validationTimer) clearTimeout(state.editor.validationTimer);
  state.editor = null;
  $("token-forgejo-pat").value = "";
  $("token-modal").hidden = true;
}

// ---- FEA users (admin) ---------------------------------------------------

function openFeaUserModal() {
  $("fea-user-username").value = "";
  $("fea-user-role").value = "user";
  $("fea-user-error").hidden = true;
  $("fea-user-modal").hidden = false;
  setTimeout(() => $("fea-user-username").focus(), 0);
}

function renderFeaUsers() {
  const holder = $("fea-users-list");
  holder.replaceChildren();
  if (!state.feaUsers.length) {
    holder.appendChild(make("div", { className: "empty", text: "Пользователей FEA пока нет." }));
    return;
  }
  for (const user of state.feaUsers) {
    const row = make("div", { className: "panel-row" });
    const main = make("div", { className: "panel-row-main" });
    const title = make("div", { className: "token-name-line" }, [
      make("strong", { text: user.username }),
      make("span", { className: "role-badge", text: user.role }),
      make("span", { className: `status-pill ${user.status === "active" ? "active" : "disabled"}`, text: user.status === "active" ? "активен" : "отключён" }),
    ]);
    main.appendChild(title);
    const metaParts = [
      `создан ${dateOnly(user.created_at)}`,
      `токенов: ${user.token_count ?? 0}`,
      user.last_login_at ? `последний вход ${localDateTime(user.last_login_at)}` : "ещё не входил",
    ];
    if (user.must_change_password) metaParts.push("требуется смена пароля");
    main.appendChild(make("div", { className: "token-meta" }, metaParts.map((text) => make("span", { text }))));

    const actions = make("div", { className: "panel-row-actions" });
    const resetBtn = make("button", { className: "btn small", type: "button", text: "Сбросить пароль" });
    resetBtn.addEventListener("click", () => resetFeaUserPassword(user));
    actions.appendChild(resetBtn);

    const isSelf = state.user && state.user.id === user.id;
    if (!isSelf) {
      const toggleBtn = make("button", {
        className: "btn small ghost",
        type: "button",
        text: user.status === "active" ? "Отключить" : "Включить",
      });
      toggleBtn.addEventListener("click", () => toggleFeaUserStatus(user));
      actions.appendChild(toggleBtn);
    }
    row.append(main, actions);
    holder.appendChild(row);
  }
}

async function submitFeaUser(event) {
  event.preventDefault();
  const errorBox = $("fea-user-error");
  errorBox.hidden = true;
  const username = $("fea-user-username").value.trim();
  const role = $("fea-user-role").value;
  if (username.length < 3) {
    errorBox.textContent = "Логин должен быть не короче 3 символов";
    errorBox.hidden = false;
    return;
  }
  const button = $("fea-user-save");
  button.disabled = true;
  try {
    const result = await api("/fea-users", { method: "POST", body: { username, role } });
    $("fea-user-modal").hidden = true;
    await loadFeaUsers();
    showSecretModal(
      "Временный пароль FEA-пользователя",
      result.temporary_password,
      `Пользователь «${result.username}» создан. Пароль показывается один раз; при первом входе его нужно сменить.`
    );
  } catch (err) {
    errorBox.textContent = err.message;
    errorBox.hidden = false;
  } finally {
    button.disabled = false;
  }
}

async function resetFeaUserPassword(user) {
  const ok = await confirmDialog(
    `Сбросить пароль пользователя «${user.username}»? Текущий пароль перестанет действовать, будет выдан новый временный.`,
    "Сбросить пароль",
    true
  );
  if (!ok) return;
  try {
    const result = await api(`/fea-users/${user.id}/reset-password`, { method: "POST" });
    await loadFeaUsers();
    showSecretModal(
      "Новый временный пароль",
      result.temporary_password,
      `Пароль пользователя «${user.username}» сброшен. Он показывается один раз; при следующем входе потребуется смена.`
    );
  } catch (err) {
    toast(err.message, "error");
  }
}

async function toggleFeaUserStatus(user) {
  const nextStatus = user.status === "active" ? "disabled" : "active";
  const verb = nextStatus === "disabled" ? "Отключить" : "Включить";
  const ok = await confirmDialog(
    `${verb} пользователя «${user.username}»?`,
    verb,
    nextStatus === "disabled"
  );
  if (!ok) return;
  try {
    await api(`/fea-users/${user.id}`, { method: "PATCH", body: { status: nextStatus } });
    toast(`Пользователь ${nextStatus === "disabled" ? "отключён" : "включён"}`, "success");
    await loadFeaUsers();
  } catch (err) {
    toast(err.message, "error");
  }
}

function renderAudit(items) {
  const body = $("audit-body");
  body.replaceChildren();
  if (!items.length) {
    const row = make("tr");
    const cell = make("td", { className: "muted", text: "Записей аудита пока нет." });
    cell.colSpan = 8;
    row.appendChild(cell);
    body.appendChild(row);
    return;
  }
  for (const item of items) {
    const row = make("tr", {}, [
      make("td", { text: localDateTime(item.ts) }),
      make("td", { text: item.actor_id || (item.token_id ? `token:${item.token_id}` : "—") }),
      make("td", { text: item.action || "—" }),
      make("td", { text: `${item.method} ${item.status}` }),
      make("td", { text: item.outcome }),
      make("td", { text: item.error_code || "—" }),
      make("td", { text: `${item.latency_ms} ms` }),
      make("td", { className: "path-cell", text: item.path, title: item.path }),
    ]);
    body.appendChild(row);
  }
}

// ---- secret and confirm dialogs -----------------------------------------

function showSecretModal(title, secret, warning) {
  $("secret-modal-title").textContent = title;
  $("secret-warning").textContent = warning;
  $("secret-value").textContent = secret;
  $("secret-copy-status").hidden = true;
  $("secret-modal").hidden = false;
  setTimeout(() => $("secret-copy").focus(), 0);
}

async function copySecret() {
  const value = $("secret-value").textContent;
  let ok = false;
  try {
    await navigator.clipboard.writeText(value);
    ok = true;
  } catch (err) {
    const area = document.createElement("textarea");
    area.value = value;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    try {
      ok = document.execCommand("copy");
    } catch (copyError) {
      ok = false;
    }
    area.remove();
  }
  $("secret-copy-status").textContent = ok ? "Скопировано" : "Не удалось скопировать — выделите текст вручную";
  $("secret-copy-status").hidden = false;
}

function closeSecretModal() {
  $("secret-value").textContent = "";
  $("secret-modal").hidden = true;
}

function confirmDialog(message, confirmLabel = "Подтвердить", danger = true) {
  return new Promise((resolve) => {
    state.confirmResolve = resolve;
    $("confirm-message").textContent = message;
    $("confirm-ok").textContent = confirmLabel;
    $("confirm-ok").className = `btn ${danger ? "danger" : "primary"}`;
    $("confirm-modal").hidden = false;
    setTimeout(() => $("confirm-ok").focus(), 0);
  });
}

function resolveConfirm(value) {
  $("confirm-modal").hidden = true;
  const resolve = state.confirmResolve;
  state.confirmResolve = null;
  if (resolve) resolve(value);
}

function closeAllModals() {
  ["token-modal", "reissue-modal", "forgejo-modal", "fea-user-modal", "secret-modal", "confirm-modal"].forEach((id) => {
    $(id).hidden = true;
  });
  state.editor = null;
  state.reissueTokenId = null;
  if (state.confirmResolve) {
    const resolve = state.confirmResolve;
    state.confirmResolve = null;
    resolve(false);
  }
}

// ---- event wiring --------------------------------------------------------

function bindEvents() {
  $("login-form").addEventListener("submit", login);
  $("password-form").addEventListener("submit", changePassword);
  $("password-logout").addEventListener("click", logoutFromPasswordView);
  $("logout-btn").addEventListener("click", logout);

  document.querySelectorAll(".tab").forEach((button) => {
    button.addEventListener("click", () => switchTab(button.dataset.tab));
  });

  $("add-forgejo-user-btn").addEventListener("click", () => openForgejoModal("add"));
  $("forgejo-form").addEventListener("submit", submitForgejoCookie);

  $("token-form").addEventListener("submit", submitToken);
  $("reissue-form").addEventListener("submit", submitReissue);
  $("reissue-minutes").addEventListener("input", () => {
    $("reissue-error").hidden = true;
  });
  $("token-yaml").addEventListener("input", onYamlInput);
  $("token-yaml").addEventListener("scroll", () => {
    $("yaml-lines").scrollTop = $("token-yaml").scrollTop;
  });
  for (const id of ["token-expires", "token-version", "token-repos", "token-projects"]) {
    $(id).addEventListener("input", onFieldsInput);
  }
  $("token-name").addEventListener("input", markDirty);
  $("token-description").addEventListener("input", markDirty);
  $("token-kind").addEventListener("change", () => {
    const editor = state.editor;
    if (!editor) return;
    editor.kind = $("token-kind").value;
    markDirty();
    syncTokenKindVisibility();
    if (editor.kind === "action") populateForgejoSelect();
  });
  $("token-forgejo-user").addEventListener("change", () => {
    if (state.editor) {
      state.editor.forgejoUserId = $("token-forgejo-user").value;
      $("token-forgejo-pat").value = "";
      markDirty();
      populateForgejoSelect();
      updateTokenPatUi();
    }
  });
  $("token-forgejo-pat").addEventListener("input", markDirty);
  $("token-pat-clear").addEventListener("click", () => {
    const user = findForgejoUser($("token-forgejo-user").value);
    clearForgejoPat(user, () => {
      $("token-forgejo-pat").value = "";
      updateTokenPatUi();
    });
  });
  $("forgejo-pat-clear").addEventListener("click", () => {
    const user = findForgejoUser(state.forgejoModal?.userId);
    clearForgejoPat(user, () => {
      $("forgejo-pat").value = "";
      updateForgejoPatUi();
    });
  });

  $("add-fea-user-btn").addEventListener("click", openFeaUserModal);
  $("fea-user-form").addEventListener("submit", submitFeaUser);
  $("refresh-audit-btn").addEventListener("click", () => loadAudit().catch(handleLoadError));

  $("secret-copy").addEventListener("click", copySecret);
  $("confirm-ok").addEventListener("click", () => resolveConfirm(true));
  $("confirm-cancel").addEventListener("click", () => resolveConfirm(false));

  document.querySelectorAll("[data-close]").forEach((button) => {
    button.addEventListener("click", async () => {
      const id = button.dataset.close;
      if (id === "token-modal") {
        await requestCloseTokenModal();
      } else if (id === "secret-modal") {
        closeSecretModal();
      } else {
        $(id).hidden = true;
      }
    });
  });

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    if (!$("confirm-modal").hidden) {
      resolveConfirm(false);
    } else if (!$("secret-modal").hidden) {
      closeSecretModal();
    } else if (!$("reissue-modal").hidden) {
      $("reissue-modal").hidden = true;
      state.reissueTokenId = null;
    } else if (!$("token-modal").hidden) {
      requestCloseTokenModal();
    } else if (!$("forgejo-modal").hidden) {
      $("forgejo-modal").hidden = true;
    } else if (!$("fea-user-modal").hidden) {
      $("fea-user-modal").hidden = true;
    }
  });

  document.querySelectorAll(".modal-overlay").forEach((overlay) => {
    overlay.addEventListener("mousedown", (event) => {
      if (event.target !== overlay) return;
      if (overlay.id === "confirm-modal") resolveConfirm(false);
      else if (overlay.id === "token-modal") requestCloseTokenModal();
      else if (overlay.id === "secret-modal") closeSecretModal();
      else if (overlay.id === "reissue-modal") {
        overlay.hidden = true;
        state.reissueTokenId = null;
      } else overlay.hidden = true;
    });
  });
}

document.addEventListener("DOMContentLoaded", init);
