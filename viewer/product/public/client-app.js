async function importWithTimeout(url, milliseconds = 9000) {
  let timer;
  try {
    return await Promise.race([
      import(url),
      new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error("The authentication library took too long to load.")), milliseconds);
      })
    ]);
  } finally {
    clearTimeout(timer);
  }
}

let supabaseModule;
try {
  supabaseModule = await importWithTimeout("https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2.57.4/+esm");
} catch (primaryError) {
  console.error("Supabase primary CDN import failed.", primaryError);
  try {
    supabaseModule = await importWithTimeout("https://esm.sh/@supabase/supabase-js@2.57.4?bundle");
  } catch (fallbackError) {
    console.error("Supabase fallback CDN import failed.", fallbackError);
    const app = document.getElementById("app");
    if (app) app.innerHTML = '<main style="max-width:440px;margin:12vh auto;padding:24px;font:14px/1.6 system-ui;color:#171717"><h1>Foundry could not start</h1><p>The authentication library could not be reached. Check your connection and reload the page.</p><button onclick="location.reload()" style="padding:10px 16px">Retry</button></main>';
    throw fallbackError;
  }
}
const { createClient } = supabaseModule;

const SUPABASE_URL = "https://zcxcjvtbzgywhiacaiey.supabase.co";
const SUPABASE_KEY = "sb_publishable_0pcaDrP9P2_I29XpPl9eIA_aXW8X7er";
const PRIVATE_BUCKET = "tessellatum-private";
const MAX_FILE_BYTES = 5 * 1024 * 1024;
const sb = createClient(SUPABASE_URL, SUPABASE_KEY, {
  auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: true }
});

const app = document.getElementById("app");
let user = null;
let session = null;
let membership = null;
let active = "overview";
let runtime = { configured: false };
let cachedReports = [];
let selectedReport = null;
let toastTimer = null;


let themePreference = (() => {
  try { return localStorage.getItem("foundry-theme") || "system"; }
  catch { return "system"; }
})();
function resolvedTheme() {
  if (themePreference === "light" || themePreference === "dark") return themePreference;
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}
function applyTheme() {
  const theme = resolvedTheme();
  document.documentElement.dataset.theme = theme;
  document.documentElement.dataset.themePreference = themePreference;
  document.documentElement.style.colorScheme = theme;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.content = theme === "dark" ? "#0a0a0a" : "#ffffff";
  document.querySelectorAll("[data-theme-control]").forEach((button) => {
    const label = themePreference[0].toUpperCase() + themePreference.slice(1);
    button.textContent = (themePreference === "dark" ? "☾" : themePreference === "light" ? "☀" : "◐") + " " + label;
    button.setAttribute("aria-label", "Appearance: " + label + ". Activate to change theme.");
    button.title = "Appearance: " + label + " (change)";
  });
}
function bindThemeControl() {
  document.querySelectorAll("[data-theme-control]").forEach((button) => {
    button.onclick = () => {
      themePreference = ({ system: "light", light: "dark", dark: "system" })[themePreference] || "system";
      try { localStorage.setItem("foundry-theme", themePreference); } catch {}
      applyTheme();
    };
  });
  applyTheme();
}
if (window.matchMedia) {
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener?.("change", () => {
    if (themePreference === "system") applyTheme();
  });
}

const nav = [
  ["overview", "⌂", "Overview", "Workspace"],
  ["routes", "⌁", "Routes", "Route Intelligence"],
  ["network", "⌖", "Network map", "Route Intelligence"],
  ["stops", "◎", "Stops", "Route Intelligence"],
  ["corridors", "↔", "Corridors", "Route Intelligence"],
  ["evidence", "▤", "Evidence", "Route Intelligence"],
  ["reconstruction", "⌘", "Reconstruction", "Route Intelligence"],
  ["analyses", "◫", "Analyses", "Route Intelligence"],
  ["scenarios", "◇", "Scenarios", "Route Intelligence"],
  ["artifacts", "▧", "Artifacts", "Foundry Platform"],
  ["capabilities", "◇", "Capabilities", "Foundry Platform"],
  ["computations", "▦", "Computations", "Foundry Platform"],
  ["runs", "↗", "Executions", "Foundry Platform"],
  ["recipes", "≋", "Workflows", "Foundry Platform"]
];

const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
}[char]));
const number = (value, digits = 0) => Number.isFinite(Number(value))
  ? Number(value).toLocaleString(undefined, { maximumFractionDigits: digits })
  : "—";
const date = (value) => value ? new Date(value).toLocaleString() : "—";
const shortId = (value) => String(value || "").slice(0, 8);
function withTimeout(promise, label, milliseconds = 12000) {
  let timer;
  return Promise.race([
    Promise.resolve(promise),
    new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error(`${label} timed out. Check your connection and retry.`)), milliseconds);
    })
  ]).finally(() => clearTimeout(timer));
}

const notify = (message, error = false) => {
  let node = document.querySelector(".toast");
  if (!node) {
    node = document.createElement("div");
    document.body.append(node);
  }
  node.className = "toast" + (error ? " error" : "");
  node.textContent = message;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => node.remove(), 4200);
};

function showLogin(message = "", isError = false) {
  app.innerHTML = `
    <main class="vercel-auth-screen">
      <button type="button" class="theme-control" data-theme-control></button>
      <section class="vercel-auth-card">
        <a class="vercel-auth-brand" href="#" aria-label="Tessellatum Foundry"><span class="brand-mark"></span><span>TESSELLATUM</span></a>
        <h1>Log in to Tessellatum</h1>
        <p>Continue to your workspace.</p>
        <button id="google" type="button" class="vercel-auth-provider"><span class="google-g">G</span>Continue with Google</button>
        <div class="vercel-auth-divider"><span>OR</span></div>
        <form id="login-form">
          <div class="vercel-auth-field"><label for="email">Email</label><input id="email" type="email" autocomplete="username" required placeholder="Email address"></div>
          <div class="vercel-auth-field"><div class="field-label-row"><label for="password">Password</label><button id="forgot" type="button" class="text-link">Forgot password?</button></div><input id="password" type="password" autocomplete="current-password" required placeholder="Password"></div>
          <button class="vercel-auth-submit" type="submit">Continue</button>
        </form>
        <button id="email-link" type="button" class="vercel-auth-magic">Email me a sign-in link</button>
        <div id="login-message" class="notice auth-message ${message ? (isError ? "" : "ok") : "hidden"}">${esc(message)}</div>
      </section>
    </main>`
  bindThemeControl();

  const emailValue = () => document.getElementById("email").value.trim();
  document.getElementById("login-form").onsubmit = async (event) => {
    event.preventDefault();
    const button = event.currentTarget.querySelector('[type="submit"]');
    button.disabled = true;
    button.innerHTML = 'Signing in…';
    const { error } = await sb.auth.signInWithPassword({
      email: emailValue(),
      password: document.getElementById("password").value
    });
    if (error) {
      button.disabled = false;
      button.innerHTML = 'Sign in <span>↗</span>';
      showLogin(error.message, true);
    }
  };
  document.getElementById("forgot").onclick = async () => {
    if (!emailValue()) return showLogin("Enter your email address first.", true);
    const { error } = await sb.auth.resetPasswordForEmail(emailValue(), {
      redirectTo: location.origin + location.pathname
    });
    showLogin(error ? error.message : "If this account exists, a password reset link has been sent.", !!error);
  };
  document.getElementById("email-link").onclick = async () => {
    if (!emailValue()) return showLogin("Enter your email address first.", true);
    const { error } = await sb.auth.signInWithOtp({
      email: emailValue(),
      options: { shouldCreateUser: false, emailRedirectTo: location.origin + location.pathname }
    });
    showLogin(error ? error.message : "A one-time sign-in link has been sent.", !!error);
  };
  document.getElementById("google").onclick = async () => {
    const { error } = await sb.auth.signInWithOAuth({
      provider: "google",
      options: { redirectTo: location.origin + location.pathname }
    });
    if (error) showLogin(error.message, true);
  };
}
function showPasswordRecovery() {
  app.innerHTML = '<main class=login-screen><button type="button" class="theme-control" data-theme-control></button><section class=login-card><div class=brand><span class=brand-mark></span><span>TESSELLATUM<small>FOUNDRY / ACCOUNT SECURITY</small></span></div><p class=eyebrow>ACCOUNT SECURITY</p><h1>Set a new<br>password.</h1><p class=subtitle>Choose a strong password for the Tessellatum owner account.</p><form id=recovery-form><div class=field><label for=new-password>New password</label><input id=new-password type=password minlength=10 autocomplete=new-password required></div><div class=field><label for=confirm-password>Confirm password</label><input id=confirm-password type=password minlength=10 autocomplete=new-password required></div><button class="btn block" type=submit>Update password ↗</button></form><div id=recovery-message></div></section></main>';
  bindThemeControl();
  document.getElementById('recovery-form').onsubmit = async (event) => {
    event.preventDefault();
    const password = document.getElementById('new-password').value;
    const confirmation = document.getElementById('confirm-password').value;
    const message = document.getElementById('recovery-message');
    if (password !== confirmation) { message.innerHTML = '<div class=notice>The passwords do not match.</div>'; return; }
    const button = event.currentTarget.querySelector('button[type=submit]');
    button.disabled = true;
    button.textContent = 'Updating…';
    const { error } = await sb.auth.updateUser({ password });
    if (error) {
      button.disabled = false;
      button.textContent = 'Update password ↗';
      message.innerHTML = '<div class=notice>' + esc(error.message) + '</div>';
      return;
    }
    await sb.auth.signOut();
    showLogin('Password updated. Sign in with your new password.');
  };
}

async function verifyOwner() {
  const { data, error } = await withTimeout(
    sb.from("staff_memberships")
      .select("role,is_active")
      .eq("user_id", user.id)
      .maybeSingle(),
    "Owner verification"
  );
  if (error) throw error;
  if (data?.role !== "owner" || data?.is_active !== true) {
    throw new Error("Foundry is restricted to the active Tessellatum owner account.");
  }
  membership = data;
}

async function checkRuntime() {
  try {
    const response = await withTimeout(
      fetch("/api/health", { cache: "no-store" }),
      "Runtime health check",
      8000
    );
    const result = await response.json();
    runtime.configured = response.ok && result.sandboxRuntimeConfigured === true;
    runtime.details = result;
  } catch {
    runtime.configured = false;
    runtime.details = null;
  }
}

function shell() {
  app.innerHTML = `
    <div class="app-shell">
      <aside class="sidebar">
        <a class="brand" href="#" aria-label="Tessellatum Foundry"><span class="brand-mark"></span><span>TESSELLATUM<small>ROUTE INTELLIGENCE</small></span></a>
        <nav class="nav" id="side-nav"></nav>
        <div class="sidebar-spacer"></div>
      </aside>
      <main class="main">
        <header class="topbar">
          <div class="mobile-brand"><span class="brand-mark"></span><span>TESSELLATUM <small>ROUTE INTELLIGENCE</small></span></div>
          <div class="top-title" id="top-title">Workspace</div>
          <div class="top-actions">
            <button type="button" class="theme-control" data-theme-control></button>
            <button class="btn ghost small" id="signout">Sign out</button>
          </div>
        </header>
        <nav class="mobile-nav" id="mobile-nav"></nav>
        <section class="main-scroll"><div class="content" id="view"></div></section>
      </main>
    </div>`;

  bindThemeControl();
  const side = document.getElementById("side-nav");
  const groups = [...new Set(nav.map((item) => item[3]))];
  side.innerHTML = groups.map((group) => `<div class="nav-group"><div class="nav-label">${group}</div>${nav.filter((item) => item[3] === group).map(([key, icon, label]) => `<button type="button" data-page="${key}" class="${active === key ? "active" : ""}"><span class="nav-icon">${icon}</span><span>${label}</span></button>`).join("")}</div>`).join("");
  side.querySelectorAll("[data-page]").forEach((button) => {
    button.onclick = () => go(button.dataset.page);
  });
   const mobilePages = nav;
  document.getElementById("mobile-nav").innerHTML = mobilePages.map(([key, icon, label]) =>
    `<button type="button" data-page="${key}" class="${active === key ? "active" : ""}"><span>${icon}</span><small>${label}</small></button>`
  ).join("");
  document.getElementById("mobile-nav").querySelectorAll("[data-page]").forEach((button) => {
    button.onclick = () => go(button.dataset.page);
  });
  document.getElementById("signout").onclick = () => sb.auth.signOut();
  document.getElementById("top-title").innerHTML = '<span>Foundry</span><b>/</b>' + esc(nav.find((item) => item[0] === active)?.[2] || "Overview");
}

async function go(page) {
  active = page;
  selectedReport = null;
  await render();
  document.querySelector(".main-scroll")?.scrollTo({ top: 0, behavior: "instant" });
}

function pageHead(kicker, title, description, action = "") {
  return `<div class="page-head"><div><div class="eyebrow">${kicker}</div><h1>${title}</h1><p class="subtitle">${description}</p></div>${action}</div>`;
}

function metric(label, value, note = "") {
  return `<article class="metric"><div class="metric-label">${label}</div><div class="metric-value">${value}</div><div class="metric-note">${note}</div></article>`;
}

async function listStorage(folder) {
  const { data, error } = await withTimeout(
    sb.storage.from(PRIVATE_BUCKET).list(folder, {
      limit: 50,
      sortBy: { column: "created_at", order: "desc" }
    }),
    "Artifact listing"
  );
  if (error) throw error;
  return data || [];
}

async function loadReports() {
  const folder = `foundry/${user.id}/runs`;
  const files = await listStorage(folder);
  const jsonFiles = files.filter((file) => file.name?.endsWith(".json")).slice(0, 30);
  const reports = [];
  for (const file of jsonFiles) {
    const path = `${folder}/${file.name}`;
    const { data, error } = await withTimeout(
      sb.storage.from(PRIVATE_BUCKET).download(path),
      "Run report download"
    );
    if (error || !data) continue;
    try {
      const report = JSON.parse(await data.text());
      reports.push({ ...report, storage: report.storage || { result_artifact_path: path } });
    } catch (error) {
      console.warn("A Foundry run record could not be parsed.", error);
    }
  }
  cachedReports = reports;
  return reports;
}

function renderOverview(view) {
  view.innerHTML = `
    <div class="dashboard-heading"><div><div class="eyebrow">TESSELLATUM FOUNDRY / APPLICATIONS</div><h1>Foundry overview</h1><p class="subtitle">A spatial infrastructure platform for building, running and composing geospatial capabilities. Route Intelligence is the first application.</p></div><span class="status">Private workspace</span></div>
    <div class="metrics route-metrics">
      <article class="metric"><div class="metric-label">Saved analyses</div><div class="metric-value" id="overview-runs">—</div><div class="metric-note">Recorded runs</div></article>
      <article class="metric"><div class="metric-label">Route datasets</div><div class="metric-value">—</div><div class="metric-note">Inventory not yet indexed</div></article>
      <article class="metric"><div class="metric-label">Evidence sources</div><div class="metric-value">—</div><div class="metric-note">Source registry planned</div></article>
      <article class="metric"><div class="metric-label">Network coverage</div><div class="metric-value">—</div><div class="metric-note">Requires validated network data</div></article>
    </div>
    <div class="dashboard-layout route-overview-layout">
      <section class="dashboard-section"><div class="section-heading"><h2>Route Intelligence</h2><span class="status ok">Available</span></div><div class="panel-body"><h3>Bring in a route dataset</h3><p class="panel-copy">Upload GeoJSON or a RouteTool JSON export to run the current route-network baseline. Results are saved with their source report.</p><button class="btn" id="open-route-workspace">Open routes</button></div></section>
      <section class="dashboard-section"><div class="section-heading"><h2>Recent analyses</h2><button class="text-action" id="view-runs">View all</button></div><div class="dashboard-table-wrap"><table class="dashboard-table"><thead><tr><th>WORKFLOW</th><th>RESULT</th><th>CREATED</th></tr></thead><tbody id="recent-activity-body"><tr><td colspan="3" class="table-empty">Loading analyses…</td></tr></tbody></table></div></section>
    </div>
    <section class="panel route-lifecycle"><div class="panel-head"><div><span class="eyebrow">FIRST APPLICATION</span><h2>Route Intelligence</h2></div></div><div class="panel-body"><div class="route-lifecycle-grid"><div><span>01</span><strong>Collect</strong><p>Routes, stops, schedules, maps and source documents.</p></div><div><span>02</span><strong>Reconstruct</strong><p>Turn descriptions and evidence into candidate route geometry.</p></div><div><span>03</span><strong>Validate</strong><p>Check geometry, provenance, completeness and uncertainty.</p></div><div><span>04</span><strong>Analyse</strong><p>Measure network structure, access, coverage and change.</p></div><div><span>05</span><strong>Decide</strong><p>Compare scenarios and produce reviewable outputs.</p></div></div></div></section>
    <section class="panel"><div class="panel-head"><div><span class="eyebrow">PLATFORM STATUS</span><h2>Build the spatial stack</h2></div></div><div class="panel-body module-status-list"><div class="quality-row"><span>Route dataset upload and baseline analysis</span><strong>Available</strong></div><div class="quality-row"><span>Saved analysis reports and source storage</span><strong>Available</strong></div><div class="quality-row"><span>Route reconstruction from documents and external evidence</span><strong>Planned</strong></div><div class="quality-row"><span>Spatial artifact registry and versioning</span><strong>Partial</strong></div><div class="quality-row"><span>Reusable capability catalogue</span><strong>Available</strong></div><div class="quality-row"><span>Computation definitions and scheduling</span><strong>Planned</strong></div><div class="quality-row"><span>Execution engine and lineage</span><strong>Partial</strong></div><div class="quality-row"><span>Composable workflows</span><strong>Partial</strong></div><div class="quality-row"><span>Interactive network map and stop/corridor inventory</span><strong>Planned</strong></div><div class="quality-row"><span>Network coverage and scenario analysis</span><strong>Planned</strong></div></div></section>
  `;
  view.querySelector("#open-route-workspace").onclick = () => go("routes");
  view.querySelector("#view-runs").onclick = () => go("runs");
  withTimeout(loadReports(), "Recent analyses").then((reports) => {
    if (document.getElementById("view") !== view || active !== "overview") return;
    view.querySelector("#overview-runs").textContent = number(reports.length);
    const body = view.querySelector("#recent-activity-body");
    body.innerHTML = reports.slice(0, 6).map((report) => `<tr class="clickable-row" data-run="${esc(report.run_id)}"><td><strong>${esc(report.workflow || "Route network baseline")}</strong><small>${esc(shortId(report.run_id))}</small></td><td><span class="status ok">Completed</span></td><td>${date(report.created_at)}</td></tr>`).join("") || '<tr><td colspan="3" class="table-empty">No analyses yet.</td></tr>';
    body.querySelectorAll("[data-run]").forEach((row) => row.onclick = async () => { await go("runs"); const report = cachedReports.find((item) => item.run_id === row.dataset.run); if (report) showReport(report, document.getElementById("run-detail")); });
  }).catch((error) => {
    if (document.getElementById("view") !== view || active !== "overview") return;
    const body = view.querySelector("#recent-activity-body");
    body.innerHTML = `<tr><td colspan="3"><span class="table-empty">${esc(error.message || "Recent analyses unavailable.")}</span> <button type="button" class="text-action" id="retry-activity">Retry</button></td></tr>`;
    body.querySelector("#retry-activity")?.addEventListener("click", () => renderOverview(view));
  });
}
function renderRouteWorkspace(view) {
  view.innerHTML = `
    <div class="project-heading"><div class="project-breadcrumb"><span class="project-avatar">◈</span><span>Network</span><b>/</b><strong>Routes</strong></div><div class="project-heading-actions"><span class="status">Private</span></div></div>
    <nav class="project-tabs" aria-label="Route navigation"><button class="selected" type="button">Routes</button><button type="button" id="project-runs">Runs</button><button type="button" id="project-artifacts">Data</button><button type="button" id="project-settings">Settings</button></nav>
    <div class="project-page-title"><div><h1>Routes</h1><p class="subtitle">Import, inspect and analyse route geometries.</p></div><span class="status ${runtime.configured ? "ok" : "pending"}">${runtime.configured ? "Ready" : "Unavailable"}</span></div>
    <section class="project-overview-grid"><article class="project-overview-card"><span class="eyebrow">TYPE</span><strong>Spatial analysis</strong></article><article class="project-overview-card"><span class="eyebrow">RUNTIME</span><strong>Isolated sandbox</strong></article><article class="project-overview-card"><span class="eyebrow">INPUT</span><strong>GeoJSON / RouteTool JSON</strong></article></section>
    <section class="project-workflow-panel"><div><div class="eyebrow">ROUTE DATASET</div><h2>Analyse a route network</h2><p>Upload a route dataset to run the current geometry and network baseline.</p></div><button class="btn" id="scroll-to-upload">Add route data</button></section>
    <div class="project-subsection"><div class="section-heading"><div><h2>Source</h2></div></div><div class="panel project-source-panel"><div class="panel-body">
      <div class="upload-zone" id="upload-zone"><div class="upload-mark">↥</div><strong>Select a dataset</strong><p>GeoJSON or RouteTool JSON · Up to 5 MB</p><input type="file" id="route-file" accept=".json,.geojson,application/json,application/geo+json"><label class="btn secondary" for="route-file">Choose file</label><div id="file-summary" class="file-summary">No file selected</div></div>
      <div class="run-actions"><div><span class="mono">EXECUTION</span><p>Isolated run · Network access disabled</p></div><button class="btn" id="run-analysis" disabled>Run analysis</button></div>
      ${runtime.configured ? "" : '<div class="notice">Runtime unavailable. Analysis is disabled.</div>'}
    </div></div></div><div id="report-host"></div>`;
  view.querySelector("#project-runs").onclick = () => go("runs");
  view.querySelector("#project-artifacts").onclick = () => go("artifacts");
  view.querySelector("#project-settings").onclick = () => { const host = document.getElementById("report-host"); host.innerHTML = '<section class="panel"><div class="panel-head"><h2>Project settings</h2></div><div class="panel-body"><div class="quality-row"><span>Access</span><strong>Private · Owner only</strong></div><div class="quality-row"><span>Project identifier</span><strong>route-intelligence</strong></div><div class="quality-row"><span>Data retention</span><strong>Private Core Storage</strong></div><div class="quality-row"><span>Runtime boundary</span><strong>Isolated sandbox · deny-all network</strong></div></div></section>'; host.scrollIntoView({behavior:"smooth",block:"start"}); };
  view.querySelector("#scroll-to-upload").onclick = () => document.getElementById("upload-zone").scrollIntoView({behavior:"smooth",block:"center"});
  const input = document.getElementById("route-file"), runButton = document.getElementById("run-analysis");
  input.onchange = () => { const file = input.files?.[0]; document.getElementById("file-summary").textContent = file ? `${file.name} · ${number(file.size)} bytes` : "No source selected."; runButton.disabled = !file || !runtime.configured; };
  runButton.onclick = () => runAnalysis(input.files?.[0], runButton);
}
async function runAnalysis(file, button) {
  if (!file) return;
  if (file.size < 1 || file.size > MAX_FILE_BYTES) return notify("Choose a file between 1 byte and 5 MB.", true);
  button.disabled = true;
  button.textContent = "Preparing source…";
  const runId = crypto.randomUUID();
  const safeName = file.name.replace(/[^a-zA-Z0-9._-]/g, "-").slice(0, 120) || "routes.geojson";
  const inputPath = `foundry/${user.id}/inputs/${runId}-${safeName}`;
  try {
    const { error: uploadError } = await sb.storage.from(PRIVATE_BUCKET).upload(inputPath, file, {
      upsert: false,
      contentType: file.type || "application/geo+json"
    });
    if (uploadError) throw uploadError;
    button.textContent = "Executing in sandbox…";
    const { data: sessionData, error: sessionError } = await sb.auth.getSession();
    if (sessionError || !sessionData.session?.access_token) throw new Error("Your session expired. Sign in again.");
    const response = await fetch("/api/route-intelligence", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${sessionData.session.access_token}`
      },
      body: JSON.stringify({ artifactPath: inputPath, runId })
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "Foundry could not complete the run.");
    selectedReport = payload.report;
    notify("Route Intelligence run completed and saved.");
    render();
    setTimeout(() => {
      const host = document.getElementById("report-host");
      if (host && selectedReport) showReport(selectedReport, host);
    }, 0);
  } catch (error) {
    notify(error.message || "Route analysis failed.", true);
    button.disabled = false;
    button.textContent = "Run network analysis ↗";
  }
}

function showReport(report, host = document.getElementById("report-host")) {
  if (!host || !report) return;
  selectedReport = report;
  const summary = report.summary || {};
  host.innerHTML = `
    <section class="report-section">
      <div class="report-heading"><div><span class="eyebrow">VALIDATED RUN / ${esc(report.workflow || "ROUTE INTELLIGENCE")}</span><h2>Network baseline</h2><p class="subtitle">Run ${esc(report.run_id)} · ${date(report.created_at)}</p></div><span class="status ok">${esc(report.validation?.status || "completed")}</span></div>
      <div class="metrics report-metrics">
        ${metric("Routes", number(summary.route_count), "Distinct route identifiers")}
        ${metric("Stop observations", number(summary.stop_observation_count), "Coordinate-bearing records")}
        ${metric("Combined route length", number(summary.total_route_length_m, 0) + " m", "WGS84 geodesic sum")}
        ${metric("Near-corridor pairs", number(summary.nearby_route_pairs_at_25m), "25 m screening tolerance")}
      </div>
      <div class="panel">
        <div class="panel-head"><div><span class="eyebrow">ROUTE INVENTORY</span><h3>Geometry and stop alignment</h3></div></div>
        <div class="table-wrap"><table><thead><tr><th>Route</th><th>Length</th><th>Stops</th><th>Within 30 m</th><th>Max offset</th></tr></thead><tbody>
          ${(report.routes || []).map((route) => `<tr><td><strong>${esc(route.name)}</strong><small>${esc(route.route_id)}</small></td><td>${number(route.length_m)} m</td><td>${number(route.stop_count)}</td><td>${number(route.stops_within_30m_of_geometry)}</td><td>${route.maximum_stop_offset_m == null ? "—" : number(route.maximum_stop_offset_m, 1) + " m"}</td></tr>`).join("")}
        </tbody></table></div>
      </div>
      <div class="panel">
        <div class="panel-head"><div><span class="eyebrow">SPATIAL RELATIONSHIPS</span><h3>Route corridor proximity</h3></div></div>
        <div class="table-wrap"><table><thead><tr><th>Route pair</th><th>Separation</th><th>Exact shared geometry</th><th>Shorter route within 25 m</th></tr></thead><tbody>
          ${(report.route_relationships || []).map((pair) => `<tr><td>${esc(pair.route_a_name)} <span class="mono">↔</span> ${esc(pair.route_b_name)}<small>${esc(pair.route_a_id)} / ${esc(pair.route_b_id)}</small></td><td>${number(pair.minimum_separation_m, 1)} m</td><td>${number(pair.exact_shared_geometry_m, 1)} m</td><td>${number(pair.shorter_route_share_within_25m_pct, 1)}%</td></tr>`).join("") || '<tr><td colspan="4">No route pairs to compare.</td></tr>'}
        </tbody></table></div>
      </div>
      <div class="section-grid">
        <section class="panel">
          <div class="panel-head"><div><span class="eyebrow">POTENTIAL CONNECTIONS</span><h3>Stop proximity candidates</h3></div><span class="status">${number(summary.transfer_proximity_candidates_at_50m)}</span></div>
          <div class="panel-body">
            ${(report.transfer_proximity_candidates || []).slice(0, 12).map((candidate) => `<div class="candidate-row"><strong>${esc(candidate.stop_a_name)} ↔ ${esc(candidate.stop_b_name)}</strong><small>${esc(candidate.route_a_name)} / ${esc(candidate.route_b_name)} · ${number(candidate.separation_m, 1)} m</small></div>`).join("") || '<p class="panel-copy">No cross-route stop pairs were found within 50 m.</p>'}
            <p class="micro-note">These are spatial proximity candidates, not verified transfers or passenger interchanges.</p>
          </div>
        </section>
        <section class="panel">
          <div class="panel-head"><div><span class="eyebrow">DATA QUALITY</span><h3>What the input contains</h3></div></div>
          <div class="panel-body">
            <div class="quality-row"><span>Timed stop observations</span><strong>${number(summary.timed_stop_observations)}</strong></div>
            <div class="quality-row"><span>Untimed stop observations</span><strong>${number(summary.untimed_stop_observations)}</strong></div>
            <div class="quality-row"><span>Duplicate route names</span><strong>${number((summary.duplicate_route_names || []).length)}</strong></div>
            <div class="quality-row"><span>Pairwise comparisons</span><strong>${number(summary.pairwise_route_comparisons)}</strong></div>
            <p class="micro-note">${(summary.duplicate_route_names || []).length ? "Duplicate labels: " + summary.duplicate_route_names.map(esc).join(", ") + ". " : ""}Names are not treated as unique route identifiers.</p>
          </div>
        </section>
      </div>
      <div class="panel">
        <div class="panel-head"><div><span class="eyebrow">METHOD / PROVENANCE</span><h3>Reproducibility record</h3></div></div>
        <div class="panel-body">
          <div class="quality-row"><span>Input SHA-256</span><code class="hash">${esc(report.input?.sha256 || "Not supplied")}</code></div>
          <div class="quality-row"><span>Execution boundary</span><strong>Vercel Sandbox / deny-all</strong></div>
          <div class="quality-row"><span>Validator</span><strong>${esc(report.validation?.validator || "Foundry route critic")}</strong></div>
          <div class="quality-row"><span>Result Artifact</span><code class="hash">${esc(report.storage?.result_artifact_path || "Not persisted")}</code></div>
          <p class="micro-note">The route lengths are WGS84 geodesic measurements. Corridor proximity is estimated from evenly spaced samples on the shorter route. Every assumption and unassessed dimension remains visible in the report.</p>
        </div>
      </div>
      <div class="panel limitations">
        <div class="panel-head"><div><span class="eyebrow">UNASSESSED / DO NOT INFER</span><h3>Evidence still required</h3></div></div>
        <div class="panel-body"><ul>${(report.validation?.unassessed || []).map((item) => `<li>${esc(item)}</li>`).join("")}</ul><p class="micro-note">${(report.method?.limitations || []).map(esc).join(" ")}</p></div>
      </div>
    </section>`;
}

async function renderRuns(view) {
  const reports = await loadReports();
  view.innerHTML = pageHead("OPERATIONS", "Runs", "Previous route analysis executions and their reports.") + `
    <div class="panel"><div class="panel-head"><div><span class="eyebrow">ANALYSIS HISTORY</span><h2>${number(reports.length)} runs</h2></div></div>
    ${reports.length ? `<div class="run-list">${reports.map((report) => `<button type="button" class="run-row" data-run="${esc(report.run_id)}"><span><strong>${esc(report.workflow || "Route Intelligence")}</strong><small>${esc(report.run_id)} · ${date(report.created_at)}</small></span><span class="run-meta">${number(report.summary?.route_count)} routes · ${number(report.summary?.stop_observation_count)} stops</span><span class="status ok">Persisted</span></button>`).join("")}</div>` : '<div class="empty"><h3>No analyses yet.</h3><p>Import route data to create the first run.</p><button class="btn" id="start-run">Open routes</button></div>'}
    </div><div id="run-detail"></div>`;
  view.querySelector("#start-run")?.addEventListener("click", () => go("routes"));
  view.querySelectorAll("[data-run]").forEach((button) => {
    button.onclick = () => {
      const report = reports.find((item) => item.run_id === button.dataset.run);
      showReport(report, document.getElementById("run-detail"));
    };
  });
}

async function renderArtifacts(view) {
  const inputFolder = `foundry/${user.id}/inputs`;
  const [inputs, reports] = await Promise.all([listStorage(inputFolder), loadReports()]);
  const artifacts = [
    ...inputs.map((item) => ({
      type: "Source",
      name: item.name,
      created: item.created_at,
      detail: `${number(item.metadata?.size || 0)} bytes`,
      status: "Stored"
    })),
    ...reports.map((report) => ({
      type: "Result",
      name: report.workflow || "Route Intelligence report",
      created: report.created_at,
      detail: `${number(report.summary?.route_count)} routes · ${shortId(report.run_id)}`,
      status: "Generated"
    }))
  ].sort((a, b) => new Date(b.created || 0) - new Date(a.created || 0));

  view.innerHTML = pageHead("DATA", "Data", "Route source files and generated analysis reports.") + `
    <section class="panel artifact-register">
      <div class="panel-head">
        <div><span class="eyebrow">PRIVATE DATA</span><h2>${number(artifacts.length)} items</h2></div>
        <button type="button" class="btn secondary small" id="artifact-upload">Add source data</button>
      </div>
      ${artifacts.length ? `
        <div class="table-wrap">
          <table>
            <thead><tr><th>TYPE</th><th>ITEM</th><th>ADDED</th><th>DETAILS</th><th>STATE</th></tr></thead>
            <tbody>${artifacts.map((item) => `<tr>
              <td><span class="status">${esc(item.type)}</span></td>
              <td><strong>${esc(item.name)}</strong></td>
              <td>${esc(date(item.created))}</td>
              <td>${esc(item.detail)}</td>
              <td><span class="status ok">${esc(item.status)}</span></td>
            </tr>`).join("")}</tbody>
          </table>
        </div>` : `
        <div class="empty artifact-empty">
          <h3>No route data yet</h3>
          <p>Upload a route dataset to begin the network inventory.</p>
          <button type="button" class="btn" id="artifact-start">Open routes</button>
        </div>`}
    </section>`;
  view.querySelector("#artifact-upload")?.addEventListener("click", () => go("routes"));
  view.querySelector("#artifact-start")?.addEventListener("click", () => go("routes"));
}

function renderCapabilities(view) {
  const capabilities = [
    ["vector.buffer", "1.0.0", "Shapely / PostGIS", "Projected vector buffering with shared contract validation and independent geometry checks.", "Conformance-gated"],
    ["vector.reproject", "1.0.0", "Shapely / pyproj", "CRS-aware vector reprojection with explicit source and target coordinate reference systems.", "Conformance-gated"]
  ];
  view.innerHTML = pageHead("COMPUTE", "Capabilities", "Available spatial operations.") + `
    <div class="capability-list">${capabilities.map((item) => `<article class="capability-card"><div class="capability-top"><span class="eyebrow">CAPABILITY / ${esc(item[1])}</span><span class="status ok">${esc(item[4])}</span></div><h2>${esc(item[0])}</h2><p>${esc(item[3])}</p><div class="capability-foot"><span class="mono">IMPLEMENTATIONS</span><strong>${esc(item[2])}</strong></div></article>`).join("")}</div>
    `;
}

function renderRecipes(view) {
  view.innerHTML = pageHead("WORKFLOWS", "Workflows", "Reusable spatial analysis workflows.") + `
    <div class="panel">
      <div class="panel-head"><div><span class="eyebrow">DOMAIN WORKFLOW / 01</span><h2>Route Intelligence network baseline</h2></div><span class="status ok">Available</span></div>
      <div class="panel-body">
        <p class="panel-copy">A reproducible workflow for route geometry, stop alignment, corridor proximity, possible interchange locations, evidence limitations and a persisted validation report.</p>
        <div class="workflow-chain"><span>Route Artifact</span><b>→</b><span>Validate</span><b>→</b><span>Analyse</span><b>→</b><span>Critique</span><b>→</b><span>Report Artifact</span></div>
        <div class="quality-row"><span>Workflow version</span><strong>route-intelligence.network-baseline@1.0.0</strong></div>
        <div class="quality-row"><span>Execution boundary</span><strong>Vercel Sandbox / network denied</strong></div>
      </div>
    </div>
    <div class="panel">
      <div class="panel-head"><div><span class="eyebrow">CANONICAL RECIPE RUNNER</span><h2>Sequential composition</h2></div><span class="status">Engine capability</span></div>
      <div class="panel-body"><p class="panel-copy">The existing Foundry runner resolves exact Cell and Capability versions, carries upstream Artifacts into downstream inputs, and preserves Run lineage. The verified vector path includes mixed reprojection and buffer execution; broader parallel scheduling remains deferred.</p></div>
    </div>`;
}

function renderPlannedModule(view, key) {
  const modules = {
    computations: { title: "Computations", kicker: "FOUNDRY PLATFORM", desc: "Define reusable, versioned spatial jobs independently of any one application.", purpose: "A computation packages parameters, input contracts, runtime requirements, resource limits and outputs so capabilities can be executed consistently across applications.", inputs: "Versioned capabilities, typed artifacts, parameters, runtime and resource policies.", outputs: "Validated computation definitions, execution plans, resource estimates and reproducible outputs.", depends: "Computation schema, runtime adapters, validation, scheduling, caching and execution policy." },
    network: { title: "Network map", kicker: "NETWORK", desc: "Explore route geometry, stops, corridors and service coverage in one spatial view.", purpose: "Provide a map-first view of the current network with selectable layers, route details, filters and evidence links.", inputs: "Validated route and stop inventories, corridor network, boundaries and supporting layers.", outputs: "Interactive network map, selected feature details, spatial filters and exportable map views.", depends: "Map rendering, spatial API, layer registry, feature selection and network versioning." },
    stops: { title: "Stops", kicker: "ROUTE INTELLIGENCE", desc: "A canonical inventory of stop locations, names, identifiers and the routes that serve them.", purpose: "Bring stop observations from route datasets, field surveys and authoritative registers into one reviewable inventory.", inputs: "Route geometries, stop observations, GTFS or operator data, field survey records.", outputs: "Deduplicated stop register, route-stop relationships, location confidence and unresolved matches.", depends: "Stop extraction, matching, snapping, duplicate resolution and provenance tracking." },
    corridors: { title: "Corridors", kicker: "ROUTE INTELLIGENCE", desc: "Understand the streets and shared paths used by public transport routes.", purpose: "Group route segments into corridors and compare overlap, service concentration and network gaps.", inputs: "Validated route lines, street network, corridor definitions and service attributes.", outputs: "Corridor inventory, route overlap, segment coverage and interchange candidates.", depends: "Network matching, segmentation, corridor aggregation and topology checks." },
    evidence: { title: "Evidence", kicker: "ROUTE INTELLIGENCE", desc: "Trace every route claim to the source that supports it.", purpose: "Collect and assess gazettes, operator documents, maps, open data, field observations and dated web sources.", inputs: "Documents, URLs, map extracts, datasets, field notes and source metadata.", outputs: "Source register, evidence links, dates, authority, confidence and conflicts.", depends: "Source ingestion, document extraction, georeferencing and evidence review." },
    reconstruction: { title: "Route reconstruction", kicker: "ROUTE INTELLIGENCE", desc: "Convert written route descriptions and fragmented evidence into candidate route geometry.", purpose: "Extract route sequences from gazetted descriptions, resolve place names, match them to current street networks and present candidate alignments for human review.", inputs: "Gazette text, route descriptions, place names, OSM and other permitted network evidence.", outputs: "Candidate route geometry, waypoint sequence, matched street segments, alternatives and unresolved sections.", depends: "Document parsing, geocoding, network matching, evidence ranking and reviewer approval." },
    analyses: { title: "Network analysis", kicker: "ROUTE INTELLIGENCE", desc: "Measure how the route network is structured and where it serves or fails to serve people and places.", purpose: "Run repeatable spatial analyses with explicit methods, parameters and validation evidence.", inputs: "Validated routes, stops, street network, boundaries, population and service attributes.", outputs: "Coverage, accessibility, connectivity, overlap, gaps, interchange and network performance measures.", depends: "Analysis catalogue, spatial datasets, method specifications and independent validation." },
    scenarios: { title: "Scenarios", kicker: "ROUTE INTELLIGENCE", desc: "Compare proposed route and network changes before decisions are made.", purpose: "Model route additions, removals, extensions, stop changes and service adjustments against a common baseline.", inputs: "A validated baseline, proposed edits, demand or population data and scenario assumptions.", outputs: "Comparable scenario maps, measures, trade-offs and decision records.", depends: "Editable network versions, scenario engine, impact measures and comparison reports." }
  };
  const item = modules[key]; if (!item) return;
  view.innerHTML = `<div class="page-head"><div><div class="eyebrow">${item.kicker}</div><h1>${item.title}</h1><p class="subtitle">${item.desc}</p></div><span class="status pending">Planned</span></div>
    <section class="panel planned-module"><div class="panel-head"><div><span class="eyebrow">MODULE DEFINITION</span><h2>What this module will do</h2></div><span class="status pending">Not implemented</span></div><div class="panel-body"><p class="panel-copy">${item.purpose}</p><div class="quality-row"><span>Inputs</span><strong>${item.inputs}</strong></div><div class="quality-row"><span>Outputs</span><strong>${item.outputs}</strong></div><div class="quality-row"><span>Required work</span><strong>${item.depends}</strong></div></div></section>
    <section class="panel"><div class="panel-head"><div><span class="eyebrow">CURRENT STATE</span><h2>Not connected yet</h2></div></div><div class="panel-body"><p class="panel-copy">This area is a product placeholder. It does not currently ingest, calculate or publish the outputs described above. No sample records or simulated results are shown as live data.</p><button class="btn secondary" id="back-to-overview">Back to overview</button></div></section>`;
  view.querySelector("#back-to-overview").onclick = () => go("overview");
}
async function render() {
  shell();
  const view = document.getElementById("view");
  view.innerHTML = '<div class="content-loading" aria-label="Loading"></div>';
  try {
    if (active === "overview") await renderOverview(view);
    else if (active === "routes") renderRouteWorkspace(view);
    else if (active === "runs") await renderRuns(view);
    else if (active === "artifacts") await renderArtifacts(view);
    else if (active === "capabilities") renderCapabilities(view);
    else if (active === "computations") renderPlannedModule(view, "computations");
    else if (active === "recipes") renderRecipes(view);
    else if (["network", "stops", "corridors", "evidence", "reconstruction", "analyses", "scenarios"].includes(active)) renderPlannedModule(view, active);
  } catch (error) {
    view.innerHTML = `<div class="notice">${esc(error.message || error)}</div><button class="btn secondary" id="retry">Retry</button>`;
    view.querySelector("#retry").onclick = render;
  }
}

let initializationPromise = null;
let initializationUserId = null;
let initializedUserId = null;

function showStartupError(error) {
  app.innerHTML = `
    <main class="vercel-auth-screen"><button type="button" class="theme-control" data-theme-control></button><section class="vercel-auth-card">
      <a class="vercel-auth-brand" href="#" aria-label="Tessellatum Foundry"><span class="brand-mark"></span><span>TESSELLATUM</span></a>
      <h1>Workspace unavailable</h1>
      <p>${esc(error?.message || "Foundry could not initialize.")}</p>
      <button id="retry-startup" type="button" class="vercel-auth-submit">Retry</button>
    </section></main>`;
  bindThemeControl();
  document.getElementById("retry-startup").onclick = () => {
    initializationPromise = null;
    initializeSession(session);
  };
}

function initializeSession(nextSession) {
  if (!nextSession?.user) {
    session = null;
    user = null;
    membership = null;
    initializedUserId = null;
    initializationPromise = null;
    initializationUserId = null;
    showLogin();
    return Promise.resolve();
  }

  const nextUserId = nextSession.user.id;
  if (initializationPromise && initializationUserId === nextUserId) return initializationPromise;
  initializationUserId = nextUserId;
  session = nextSession;
  user = nextSession.user;

  initializationPromise = (async () => {
    try {
      await verifyOwner();
      await checkRuntime();
      await render();
      initializedUserId = nextUserId;
    } catch (error) {
      if (String(error?.message || "").includes("restricted to the active Tessellatum owner")) {
        await sb.auth.signOut();
        return;
      }
      showStartupError(error);
    } finally {
      initializationPromise = null;
    }
  })();
  return initializationPromise;
}

async function start() {
  try {
    const { data, error } = await withTimeout(sb.auth.getSession(), "Session check");
    if (error) throw error;
    if (!data.session) return showLogin();
    await initializeSession(data.session);
  } catch (error) {
    showStartupError(error);
  }
}

// Keep the Supabase auth callback synchronous. Awaiting Supabase queries inside
// this callback can hold the auth lock and deadlock the very queries needed to
// initialize the workspace. INITIAL_SESSION is handled by start() instead.
sb.auth.onAuthStateChange((event, nextSession) => {
  if (event === "PASSWORD_RECOVERY") {
    queueMicrotask(() => showPasswordRecovery());
    return;
  }
  if (event === "INITIAL_SESSION") return;
  if (event === "SIGNED_OUT") {
    queueMicrotask(() => initializeSession(null));
    return;
  }
  if (event !== "SIGNED_IN") return;
  if (nextSession?.user) queueMicrotask(() => initializeSession(nextSession));
});

start();
