import { createClient } from "https://esm.sh/@supabase/supabase-js@2";

const $ = (id) => document.getElementById(id);
const configResponse = await fetch("/operator-config", { cache: "no-store" });
if (!configResponse.ok) {
  show($("login-error"), "Owner sign-in is not configured on this staging service yet.");
  $("sign-in").disabled = true;
  throw new Error("Operator sign-in configuration is unavailable.");
}
const config = await configResponse.json();
const supabase = createClient(config.supabase_url, config.publishable_key, {
  auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: true, flowType: "pkce" },
});

let session = null;
let selectedJobId = null;

function show(element, message) {
  element.textContent = message;
  element.hidden = false;
}
function clear(element) {
  element.textContent = "";
  element.hidden = true;
}
function pretty(value) {
  return JSON.stringify(value, null, 2);
}
function safeText(value) {
  return value === null || value === undefined ? "—" : String(value);
}
function apiError(payload, fallback) {
  return payload?.error?.message || payload?.error?.code || fallback;
}
async function api(path, options = {}) {
  if (!session?.access_token) throw new Error("Your sign-in session has expired. Sign in again.");
  const headers = new Headers(options.headers || {});
  headers.set("Authorization", "Bearer " + session.access_token);
  if (options.body) headers.set("Content-Type", "application/json");
  const response = await fetch(path, { ...options, headers, cache: "no-store" });
  const type = response.headers.get("content-type") || "";
  if (!response.ok) {
    const payload = type.includes("json") ? await response.json() : {};
    throw new Error(apiError(payload, "Request failed (" + response.status + ")."));
  }
  return type.includes("json") ? response.json() : response;
}
function setAuthenticated(value) {
  $("login-panel").hidden = value;
  $("workspace").hidden = !value;
  $("owner-email").textContent = value ? (session?.user?.email || "Owner account") : "";
}
function renderJobs(jobs) {
  const list = $("jobs-list");
  list.replaceChildren();
  if (!jobs.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "No Gazette jobs yet. Submit a route above to begin a controlled test.";
    list.append(empty);
    return;
  }
  for (const job of jobs) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "job-item";
    button.setAttribute("aria-current", String(job.job_id === selectedJobId));
    const name = document.createElement("strong");
    name.textContent = job.request?.route_id || job.job_id;
    const meta = document.createElement("span");
    meta.className = "job-meta";
    const state = document.createElement("span");
    state.textContent = safeText(job.status);
    const date = document.createElement("span");
    date.textContent = safeText(job.updated_at || job.created_at);
    meta.append(state, date);
    button.append(name, meta);
    button.addEventListener("click", () => loadJob(job.job_id));
    list.append(button);
  }
}
async function refreshJobs() {
  const result = await api("/v1/jobs?limit=50");
  renderJobs(result.jobs || []);
  if (selectedJobId && !(result.jobs || []).some((job) => job.job_id === selectedJobId)) {
    selectedJobId = null;
  }
}
function collectArtifactRefs(value, found = new Map(), seen = new Set()) {
  if (!value || typeof value !== "object" || seen.has(value)) return [...found.values()];
  seen.add(value);
  if (typeof value.artifact_id === "string" && typeof value.version === "string") {
    const key = value.artifact_id + "@" + value.version;
    found.set(key, { artifact_id: value.artifact_id, version: value.version });
  }
  if (Array.isArray(value)) value.forEach((item) => collectArtifactRefs(item, found, seen));
  else Object.values(value).forEach((item) => collectArtifactRefs(item, found, seen));
  return [...found.values()];
}
async function loadArtifact(reference, button) {
  button.disabled = true;
  try {
    const response = await fetch("/v1/artifacts/" + encodeURIComponent(reference.artifact_id) + "/" + encodeURIComponent(reference.version) + "/content", {
      headers: { Authorization: "Bearer " + session.access_token },
      cache: "no-store",
    });
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      throw new Error(apiError(payload, "Artifact download failed (" + response.status + ")."));
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = reference.artifact_id.replace(/[^A-Za-z0-9._-]/g, "_") + "-" + reference.version + ".json";
    anchor.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) {
    show($("global-error"), error.message);
  } finally {
    button.disabled = false;
  }
}
function renderEvents(events) {
  const section = document.createElement("section");
  section.className = "events";
  const heading = document.createElement("p");
  heading.className = "eyebrow";
  heading.textContent = "Event history";
  section.append(heading);
  for (const event of events || []) {
    const item = document.createElement("article");
    item.className = "event";
    const title = document.createElement("strong");
    title.textContent = safeText(event.event_type || event.stage || "Job event");
    const time = document.createElement("time");
    time.textContent = safeText(event.created_at || event.occurred_at);
    item.append(title, time);
    const pre = document.createElement("pre");
    pre.textContent = pretty(event);
    item.append(pre);
    section.append(item);
  }
  return section;
}
async function loadJob(jobId) {
  selectedJobId = jobId;
  clear($("global-error"));
  const detail = $("job-detail");
  detail.replaceChildren();
  const loading = document.createElement("p");
  loading.className = "muted";
  loading.textContent = "Loading job and events…";
  detail.append(loading);
  try {
    const [jobResult, eventResult] = await Promise.all([
      api("/v1/jobs/" + encodeURIComponent(jobId)),
      api("/v1/jobs/" + encodeURIComponent(jobId) + "/events"),
    ]);
    const job = jobResult.job || {};
    $("detail-status").textContent = safeText(job.status);
    detail.replaceChildren();
    const summary = document.createElement("pre");
    summary.textContent = pretty(job);
    detail.append(summary, renderEvents(eventResult.events || []));
    const refs = collectArtifactRefs([job, eventResult.events || []]);
    const artifactList = $("artifact-list");
    artifactList.replaceChildren();
    if (refs.length) {
      const heading = document.createElement("p");
      heading.className = "eyebrow";
      heading.textContent = "Immutable artifacts";
      artifactList.append(heading);
      for (const reference of refs) {
        const row = document.createElement("div");
        row.className = "artifact-item";
        const code = document.createElement("code");
        code.textContent = reference.artifact_id + " · " + reference.version;
        const button = document.createElement("button");
        button.type = "button";
        button.className = "quiet";
        button.textContent = "Download JSON";
        button.addEventListener("click", () => loadArtifact(reference, button));
        row.append(code, button);
        artifactList.append(row);
      }
    }
    await refreshJobs();
  } catch (error) {
    detail.replaceChildren();
    show($("global-error"), error.message);
  }
}
$("sign-in").addEventListener("click", async () => {
  clear($("login-error"));
  const { error } = await supabase.auth.signInWithOAuth({
    provider: "google",
    options: { redirectTo: window.location.origin + "/operator/" },
  });
  if (error) show($("login-error"), error.message);
});
$("sign-out").addEventListener("click", async () => {
  await supabase.auth.signOut();
  session = null;
  selectedJobId = null;
  setAuthenticated(false);
});
$("refresh-jobs").addEventListener("click", async () => {
  try { await refreshJobs(); } catch (error) { show($("global-error"), error.message); }
});
$("job-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  clear($("submit-error"));
  clear($("submit-success"));
  const routeId = $("route-id").value.trim();
  const direction = $("direction").value;
  if (!routeId) return show($("submit-error"), "Enter the Gazette route identifier.");
  const confirmed = window.confirm(
    "Create a staging job for " + routeId + " (" + direction + ")? Early stages may contact the OpenStreetMap Overpass service. Reconstruction and routing remain behind human review."
  );
  if (!confirmed) return;
  const button = $("submit-job");
  button.disabled = true;
  try {
    const result = await api("/v1/jobs", {
      method: "POST",
      headers: { "Idempotency-Key": crypto.randomUUID() },
      body: JSON.stringify({
        operation: "gazette.route.reconstruct",
        request: { route_id: routeId, direction },
      }),
    });
    const job = result.job || {};
    show($("submit-success"), (result.created ? "Created " : "Already exists: ") + safeText(job.job_id) + ". Select it below to follow execution.");
    await refreshJobs();
    if (job.job_id) await loadJob(job.job_id);
  } catch (error) {
    show($("submit-error"), error.message);
  } finally {
    button.disabled = false;
  }
});

supabase.auth.onAuthStateChange((_event, nextSession) => {
  session = nextSession;
  setAuthenticated(Boolean(session));
  if (session) {
    refreshJobs().catch((error) => show($("global-error"), error.message));
  }
});
const { data: { session: initialSession }, error: sessionError } = await supabase.auth.getSession();
if (sessionError) show($("login-error"), sessionError.message);
session = initialSession;
setAuthenticated(Boolean(session));
if (session) {
  try { await refreshJobs(); } catch (error) { show($("global-error"), error.message); }
}
