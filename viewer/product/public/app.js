let supabaseModule;
try {
  supabaseModule = await import("https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2.57.4/+esm");
} catch (primaryError) {
  console.error("Supabase primary CDN import failed.", primaryError);
  supabaseModule = await import("https://esm.sh/@supabase/supabase-js@2.57.4?bundle");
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

const nav = [
  ["overview", "⌂", "Overview"],
  ["routes", "▦", "Projects"],
  ["runs", "◷", "Runs"],
  ["artifacts", "◫", "Storage"],
  ["capabilities", "◇", "Compute"],
  ["recipes", "▤", "Workflows"]
];

const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
}[char]));
const number = (value, digits = 0) => Number.isFinite(Number(value))
  ? Number(value).toLocaleString(undefined, { maximumFractionDigits: digits })
  : "—";
const date = (value) => value ? new Date(value).toLocaleString() : "—";
const shortId = (value) => String(value || "").slice(0, 8);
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
    <main class="auth-screen">
      <section class="auth-panel">
        <a class="auth-brand" href="#" aria-label="Tessellatum Foundry"><span class="brand-mark"></span><span>TESSELLATUM<small>FOUNDRY</small></span></a>
        <div class="auth-main">
          <div class="eyebrow">SPATIAL DEVELOPER PLATFORM</div>
          <h1>Welcome back.</h1>
          <p class="auth-subtitle">Sign in to your Tessellatum workspace.</p>
          <button id="google" type="button" class="auth-google"><span class="google-g">G</span>Continue with Google</button>
          <div class="auth-or"><span>OR CONTINUE WITH EMAIL</span></div>
          <form id="login-form">
            <div class="field"><label for="email">Email</label><input id="email" type="email" autocomplete="username" required placeholder="name@company.com"></div>
            <div class="field"><div class="field-label-row"><label for="password">Password</label><button id="forgot" type="button" class="text-link">Forgot password?</button></div><input id="password" type="password" autocomplete="current-password" required placeholder="Enter your password"></div>
            <button class="btn block auth-submit" type="submit">Sign in <span>↗</span></button>
          </form>
          <button id="email-link" type="button" class="auth-magic">Email me a sign-in link instead</button>
          <div id="login-message" class="notice auth-message ${message ? (isError ? "" : "ok") : "hidden"}">${esc(message)}</div>
          <p class="auth-access-note">Access is restricted to the authorised Tessellatum owner account. New account registration and team invitations are disabled.</p>
        </div>
        <footer class="auth-footer"><span>© TESSELLATUM</span><span>CORE IDENTITY · PRIVATE WORKSPACE</span></footer>
      </section>
      <aside class="auth-aside">
        <div class="auth-aside-top"><span class="auth-aside-mark">◈</span><span>TESSELLATUM / FOUNDRY</span></div>
        <div class="auth-aside-content">
          <div class="auth-aside-kicker">UNIFIED INFRASTRUCTURE FOR SPATIAL DATA</div>
          <h2>Build with spatial data.<br><span>Ship what matters.</span></h2>
          <p>One environment for spatial artifacts, computation, workflows and operational intelligence.</p>
          <div class="auth-product-preview">
            <div class="preview-topline"><span>FOUNDRY / WORKSPACE</span><span class="preview-status"><i></i> PRIVATE</span></div>
            <div class="preview-project"><span class="preview-project-icon">◈</span><span><b>Route Intelligence</b><small>Spatial project · Network analysis</small></span><span class="preview-arrow">↗</span></div>
            <div class="preview-grid"><div><small>ARTIFACTS</small><b>Source → Result</b></div><div><small>COMPUTE</small><b>Spatial engines</b></div><div><small>WORKFLOWS</small><b>Reusable recipes</b></div></div>
          </div>
        </div>
        <div class="auth-aside-bottom"><span>01 / SPATIAL COMPUTATION</span><span>02 / REPRODUCIBLE WORKFLOWS</span><span>03 / PRIVATE BY DESIGN</span></div>
      </aside>
    </main>`;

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
  app.innerHTML = '<main class=login-screen><section class=login-card><div class=brand><span class=brand-mark></span><span>TESSELLATUM<small>FOUNDRY / ACCOUNT SECURITY</small></span></div><p class=eyebrow>ACCOUNT SECURITY</p><h1>Set a new<br>password.</h1><p class=subtitle>Choose a strong password for the Tessellatum owner account.</p><form id=recovery-form><div class=field><label for=new-password>New password</label><input id=new-password type=password minlength=10 autocomplete=new-password required></div><div class=field><label for=confirm-password>Confirm password</label><input id=confirm-password type=password minlength=10 autocomplete=new-password required></div><button class="btn block" type=submit>Update password ↗</button></form><div id=recovery-message></div></section></main>';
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
  const { data, error } = await sb.from("staff_memberships")
    .select("role,is_active")
    .eq("user_id", user.id)
    .maybeSingle();
  if (error) throw error;
  if (data?.role !== "owner" || data?.is_active !== true) {
    throw new Error("Foundry is restricted to the active Tessellatum owner account.");
  }
  membership = data;
}

async function checkRuntime() {
  try {
    const response = await fetch("/api/health", { cache: "no-store" });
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
        <a class="brand" href="#" aria-label="Tessellatum Foundry"><span class="brand-mark"></span><span>TESSELLATUM<small>FOUNDRY</small></span></a>
        <button class="workspace-switcher" type="button" aria-label="Current workspace">
          <span class="workspace-avatar">T</span>
          <span class="workspace-name"><strong>Tessellatum</strong><small>Owner workspace</small></span>
          <span class="workspace-chevron">⌄</span>
        </button>
        <div class="nav-label">WORKSPACE</div>
        <nav class="nav" id="side-nav"></nav>
        <div class="nav-label project-nav-label">PROJECTS <span>01</span></div>
        <button class="project-shortcut ${active === "routes" ? "selected" : ""}" id="project-shortcut" type="button">
          <span class="project-dot"></span><span>Route Intelligence</span><span class="project-state">●</span>
        </button>
        <div class="sidebar-spacer"></div>
        <a class="sidebar-docs" href="https://github.com/stacyfuende/tesselatum-foundry/tree/foundry-route-intelligence-app/docs/FOUNDRY_PLATFORM_PACKAGE.md" target="_blank" rel="noreferrer"><span>▤</span> Documentation <span>↗</span></a>
        <div class="sidebar-foot"><span class="sidebar-foot-mark">●</span> PRIVATE OWNER WORKSPACE<br>TESSELLATUM FOUNDRY</div>
      </aside>
      <main class="main">
        <header class="topbar">
          <div class="mobile-brand"><span class="brand-mark"></span><span>TESSELLATUM <small>FOUNDRY</small></span></div>
          <div class="top-title" id="top-title">SPATIAL INTELLIGENCE / WORKSPACE</div>
          <div class="top-actions">
            <span class="connection ${runtime.configured ? "online" : "offline"}"><i></i>${runtime.configured ? "RUNTIME CONFIGURED" : "RUNTIME NOT CONFIGURED"}</span>
            <span class="user-email">${esc(user.email)}</span>
            <button class="btn ghost small" id="signout">Sign out ↗</button>
          </div>
        </header>
        <nav class="mobile-nav" id="mobile-nav"></nav>
        <section class="main-scroll"><div class="content" id="view"></div></section>
      </main>
    </div>`;

  const side = document.getElementById("side-nav");
  side.innerHTML = nav.map(([key, icon, label]) =>
    `<button type="button" data-page="${key}" class="${active === key ? "active" : ""}"><span class="nav-icon">${icon}</span><span>${label}</span></button>`
  ).join("");
  side.querySelectorAll("[data-page]").forEach((button) => {
    button.onclick = () => go(button.dataset.page);
  });
  document.getElementById("project-shortcut").onclick = () => go("routes");

  const mobilePages = nav;
  document.getElementById("mobile-nav").innerHTML = mobilePages.map(([key, icon, label]) =>
    `<button type="button" data-page="${key}" class="${active === key ? "active" : ""}"><span>${icon}</span><small>${label === "Route Intelligence" ? "Routes" : label}</small></button>`
  ).join("");
  document.getElementById("mobile-nav").querySelectorAll("[data-page]").forEach((button) => {
    button.onclick = () => go(button.dataset.page);
  });
  document.getElementById("signout").onclick = () => sb.auth.signOut();
  document.getElementById("top-title").innerHTML = '<span>Workspace</span><b>/</b>' + esc(nav.find((item) => item[0] === active)?.[2] || "Overview");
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
  const { data, error } = await sb.storage.from(PRIVATE_BUCKET).list(folder, {
    limit: 50,
    sortBy: { column: "created_at", order: "desc" }
  });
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
    const { data, error } = await sb.storage.from(PRIVATE_BUCKET).download(path);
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

async function renderOverview(view) {
  const reports = await loadReports();
  view.innerHTML = `
    <div class="dashboard-heading"><div><div class="eyebrow">WORKSPACE / OVERVIEW</div><h1>Overview</h1><p class="subtitle">Your spatial projects, recent execution activity and platform resources.</p></div><a class="btn secondary" href="https://github.com/stacyfuende/tesselatum-foundry/tree/foundry-route-intelligence-app/docs/FOUNDRY_PLATFORM_PACKAGE.md" target="_blank" rel="noreferrer">Documentation ↗</a></div>
    <section class="dashboard-section"><div class="section-heading"><div><h2>Projects</h2><p>Spatial applications and workspaces</p></div><span class="section-count">1 PROJECT</span></div>
      <button class="project-card" id="open-routes"><span class="project-card-icon">◈</span><span class="project-card-main"><strong>Route Intelligence</strong><small>Spatial network analysis · Latest run: ${reports[0] ? date(reports[0].created_at) : "Not yet run"}</small><span class="project-card-tags"><i>Python</i><i>GeoJSON</i><i>Spatial analysis</i></span></span><span class="project-card-meta"><b class="project-live-dot"></b> Owner project</span><span class="project-card-arrow">↗</span></button>
    </section>
    <section class="dashboard-section"><div class="section-heading"><div><h2>Activity</h2><p>Recent work across this workspace</p></div><button class="text-action" id="view-runs">View all runs ↗</button></div>
      <div class="dashboard-table-wrap"><table class="dashboard-table"><thead><tr><th>WORKFLOW / RUN</th><th>STATUS</th><th>ROUTES</th><th>STOP OBSERVATIONS</th><th>CREATED</th></tr></thead><tbody>
      ${reports.slice(0,6).map(report => `<tr class="clickable-row" data-run="${esc(report.run_id)}"><td><strong>${esc(report.workflow || "Route Intelligence")}</strong><small>${esc(shortId(report.run_id))}</small></td><td><span class="status ok">Completed</span></td><td>${number(report.summary?.route_count)}</td><td>${number(report.summary?.stop_observation_count)}</td><td>${date(report.created_at)}</td></tr>`).join("") || '<tr><td colspan="5" class="table-empty">No runs yet. Open Route Intelligence to upload a dataset and start your first analysis.</td></tr>'}
      </tbody></table></div></section>
    <section class="dashboard-section"><div class="section-heading"><div><h2>Workspace resources</h2><p>Explore the components available in this workspace</p></div></div><div class="resource-grid">
      <button class="resource-card" id="resource-artifacts"><span class="resource-icon">◫</span><span><strong>Artifacts</strong><small>Private source files and result reports</small></span><b>↗</b></button>
      <button class="resource-card" id="resource-compute"><span class="resource-icon">◇</span><span><strong>Compute</strong><small>Versioned spatial operation contracts</small></span><b>↗</b></button>
      <button class="resource-card" id="resource-workflows"><span class="resource-icon">▤</span><span><strong>Workflows</strong><small>Reusable spatial analysis recipes</small></span><b>↗</b></button>
    </div></section><p class="micro-note">Workspace activity is derived from persisted reports. Deployment management, hosted endpoints, team workspaces and billing are not yet implemented.</p>`;
  view.querySelector("#open-routes").onclick = () => go("routes");
  view.querySelector("#view-runs").onclick = () => go("runs");
  view.querySelector("#resource-artifacts").onclick = () => go("artifacts");
  view.querySelector("#resource-compute").onclick = () => go("capabilities");
  view.querySelector("#resource-workflows").onclick = () => go("recipes");
  view.querySelectorAll("[data-run]").forEach(row => row.onclick = async () => { const id = row.dataset.run; await go("runs"); const report = cachedReports.find(item => item.run_id === id); if (report) showReport(report, document.getElementById("run-detail")); });
}
function renderRouteWorkspace(view) {
  view.innerHTML = `
    <div class="project-heading"><div class="project-breadcrumb"><span class="project-avatar">◈</span><span>Projects</span><b>/</b><strong>Route Intelligence</strong></div><div class="project-heading-actions"><span class="status">Private project</span><a class="btn secondary small" href="https://github.com/stacyfuende/tesselatum-foundry/tree/foundry-route-intelligence-app/docs/FOUNDRY_PLATFORM_PACKAGE.md" target="_blank" rel="noreferrer">Docs ↗</a></div></div>
    <nav class="project-tabs" aria-label="Project navigation"><button class="selected" type="button">Overview</button><button type="button" id="project-runs">Runs</button><button type="button" id="project-artifacts">Artifacts</button><button type="button" id="project-settings">Settings</button></nav>
    <div class="project-page-title"><div><div class="eyebrow">SPATIAL NETWORK ANALYSIS</div><h1>Route Intelligence</h1><p class="subtitle">Inspect route geometry, stop alignment, corridor proximity and evidence quality.</p></div><span class="status ok">Analysis workflow available</span></div>
    <section class="project-overview-grid"><article class="project-overview-card"><span class="eyebrow">PROJECT TYPE</span><strong>Spatial analysis</strong><small>Route network baseline</small></article><article class="project-overview-card"><span class="eyebrow">EXECUTION</span><strong>Isolated sandbox</strong><small>Outbound network denied</small></article><article class="project-overview-card"><span class="eyebrow">DATA</span><strong>GeoJSON / RouteTool JSON</strong><small>Private Core storage</small></article><article class="project-overview-card"><span class="eyebrow">RUNTIME</span><strong>${runtime.configured ? "Configured" : "Not configured"}</strong><small>${runtime.configured ? "Ready for analysis" : "Analysis is currently disabled"}</small></article></section>
    <section class="project-workflow-panel"><div><div class="eyebrow">WORKFLOW / NETWORK BASELINE</div><h2>Run a spatial analysis</h2><p>Upload a route export or GeoJSON dataset. Foundry validates the input, executes the analysis and saves an immutable report with its source Artifact.</p></div><button class="btn" id="scroll-to-upload">New run ↗</button></section>
    <div class="project-subsection"><div class="section-heading"><div><h2>Source</h2><p>Choose a dataset to start a new run</p></div></div><div class="panel project-source-panel"><div class="panel-body">
      <div class="upload-zone" id="upload-zone"><div class="upload-mark">↥</div><strong>Choose a route dataset</strong><p>RouteTool JSON export or GeoJSON FeatureCollection · Maximum 5 MB</p><input type="file" id="route-file" accept=".json,.geojson,application/json,application/geo+json"><label class="btn secondary" for="route-file">Choose file</label><div id="file-summary" class="file-summary">No source selected.</div></div>
      <div class="run-actions"><div><span class="mono">EXECUTION</span><p>New sandbox per run · outbound network denied · immutable result path</p></div><button class="btn" id="run-analysis" disabled>Run analysis ↗</button></div>
      ${runtime.configured ? "" : '<div class="notice">The runtime snapshot is not connected to this deployment. Analysis remains disabled until the isolated Foundry runtime is configured.</div>'}
    </div></div></div><div id="report-host"></div>`;
  view.querySelector("#project-runs").onclick = () => go("runs");
  view.querySelector("#project-artifacts").onclick = () => go("artifacts");
  view.querySelector("#project-settings").onclick = () => { const host = document.getElementById("report-host"); host.innerHTML = '<section class="panel"><div class="panel-head"><h2>Project settings</h2></div><div class="panel-body"><div class="quality-row"><span>Access</span><strong>Private · Owner only</strong></div><div class="quality-row"><span>Project identifier</span><strong>route-intelligence</strong></div><div class="quality-row"><span>Data retention</span><strong>Private Core Storage</strong></div><div class="quality-row"><span>Runtime boundary</span><strong>Isolated sandbox · deny-all network</strong></div><p class="micro-note">Environment variables, domains, deployments and member management are not implemented in this preview.</p></div></section>'; host.scrollIntoView({behavior:"smooth",block:"start"}); };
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
  view.innerHTML = pageHead("EXECUTION / RUN HISTORY", "Runs", "Every completed analysis is stored as a separate result Artifact. Earlier runs are not overwritten.") + `
    <div class="panel"><div class="panel-head"><div><span class="eyebrow">IMMUTABLE REPORTS</span><h2>${number(reports.length)} recent runs</h2></div></div>
    ${reports.length ? `<div class="run-list">${reports.map((report) => `<button type="button" class="run-row" data-run="${esc(report.run_id)}"><span><strong>${esc(report.workflow || "Route Intelligence")}</strong><small>${esc(report.run_id)} · ${date(report.created_at)}</small></span><span class="run-meta">${number(report.summary?.route_count)} routes · ${number(report.summary?.stop_observation_count)} stops</span><span class="status ok">Persisted</span></button>`).join("")}</div>` : '<div class="empty"><h3>No saved runs.</h3><p>Run the Route Intelligence workflow to create the first report.</p><button class="btn" id="start-run">Open Route Intelligence ↗</button></div>'}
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
  const runFolder = `foundry/${user.id}/runs`;
  const [inputs, reports] = await Promise.all([listStorage(inputFolder), loadReports()]);
  view.innerHTML = pageHead("DATA / ARTIFACT REGISTER", "Artifacts", "Private source datasets and result reports are stored in Core. Source files are preserved separately from generated interpretation.") + `
    <div class="section-grid">
      <section class="panel"><div class="panel-head"><div><span class="eyebrow">SOURCE ARTIFACTS</span><h2>${number(inputs.length)} inputs</h2></div></div>
        ${inputs.length ? `<div class="artifact-list">${inputs.map((item) => `<div class="artifact-row"><span class="artifact-icon">↧</span><div><strong>${esc(item.name)}</strong><small>${date(item.created_at)} · ${number(item.metadata?.size || 0)} bytes</small></div><span class="status">Source</span></div>`).join("")}</div>` : '<div class="empty">No source Artifacts have been uploaded.</div>'}
      </section>
      <section class="panel"><div class="panel-head"><div><span class="eyebrow">RESULT ARTIFACTS</span><h2>${number(reports.length)} reports</h2></div></div>
        ${reports.length ? `<div class="artifact-list">${reports.map((report) => `<div class="artifact-row"><span class="artifact-icon">◈</span><div><strong>${esc(report.run_id)}</strong><small>${date(report.created_at)} · ${number(report.summary?.route_count)} routes</small></div><span class="status ok">Result</span></div>`).join("")}</div>` : '<div class="empty">No result Artifacts have been created.</div>'}
      </section>
    </div>
    <p class="micro-note">Storage namespace: ${esc(runFolder)} and ${esc(inputFolder)}. All objects remain private in Core; this application does not publish route datasets.</p>`;
}

function renderCapabilities(view) {
  const capabilities = [
    ["vector.buffer", "1.0.0", "Shapely / PostGIS", "Projected vector buffering with shared contract validation and independent geometry checks.", "Conformance-gated"],
    ["vector.reproject", "1.0.0", "Shapely / pyproj", "CRS-aware vector reprojection with explicit source and target coordinate reference systems.", "Conformance-gated"]
  ];
  view.innerHTML = pageHead("ENGINE / CANONICAL REGISTRY", "Capabilities", "Versioned operation contracts are independent of the engines that implement them. A capability is available only through a conformance-checked implementation.") + `
    <div class="capability-list">${capabilities.map((item) => `<article class="capability-card"><div class="capability-top"><span class="eyebrow">CAPABILITY / ${esc(item[1])}</span><span class="status ok">${esc(item[4])}</span></div><h2>${esc(item[0])}</h2><p>${esc(item[3])}</p><div class="capability-foot"><span class="mono">IMPLEMENTATIONS</span><strong>${esc(item[2])}</strong></div></article>`).join("")}</div>
    <div class="notice">The Route Intelligence baseline is a domain workflow that uses geodesic and local metric analysis. It does not claim to be a new canonical capability contract or a replacement for the existing execution registry.</div>`;
}

function renderRecipes(view) {
  view.innerHTML = pageHead("COMPOSITION / WORKFLOWS", "Recipes", "Recipes compose exact, versioned Geo-Cells into reproducible computation graphs. Domain workflows sit above those reusable execution contracts.") + `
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

async function render() {
  shell();
  const view = document.getElementById("view");
  view.innerHTML = '<div class="boot">FOUNDRY <span>LOADING WORKSPACE</span></div>';
  try {
    if (active === "overview") await renderOverview(view);
    else if (active === "routes") renderRouteWorkspace(view);
    else if (active === "runs") await renderRuns(view);
    else if (active === "artifacts") await renderArtifacts(view);
    else if (active === "capabilities") renderCapabilities(view);
    else if (active === "recipes") renderRecipes(view);
  } catch (error) {
    view.innerHTML = `<div class="notice">${esc(error.message || error)}</div><button class="btn secondary" id="retry">Retry</button>`;
    view.querySelector("#retry").onclick = render;
  }
}

async function start() {
  const { data, error } = await sb.auth.getSession();
  if (error || !data.session) return showLogin();
  session = data.session;
  user = session.user;
  try {
    await verifyOwner();
    await checkRuntime();
    await render();
  } catch (error) {
    await sb.auth.signOut();
    showLogin(error.message || "Owner access could not be verified.", true);
  }
}

sb.auth.onAuthStateChange(async (event, nextSession) => {
  if (event === "PASSWORD_RECOVERY") {
    showPasswordRecovery();
    return;
  }
  if (nextSession?.user) {
    session = nextSession;
    user = nextSession.user;
    try {
      await verifyOwner();
      await checkRuntime();
      await render();
    } catch (error) {
      await sb.auth.signOut();
      showLogin(error.message || "Owner access could not be verified.", true);
    }
  } else {
    session = null;
    user = null;
    membership = null;
    showLogin();
  }
});

start();
