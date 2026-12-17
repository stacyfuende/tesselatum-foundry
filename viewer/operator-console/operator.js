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

function reviewStorageKey(jobId, queueRef) {
  return "foundry-review:" + jobId + ":" + queueRef.artifact_id + ":" + queueRef.version;
}
async function fetchArtifactJson(reference) {
  const response = await fetch("/v1/artifacts/" + encodeURIComponent(reference.artifact_id) + "/" + encodeURIComponent(reference.version) + "/content", {
    headers: { Authorization: "Bearer " + session.access_token },
    cache: "no-store",
  });
  if (!response.ok) throw new Error("Could not read review queue artifact (" + response.status + ").");
  return response.json();
}
function reviewReadiness(queue, reviewType) {
  if (reviewType === "road") {
    const unresolved = (queue.instructions || []).filter((item) => item.status !== "selected");
    return { ready: unresolved.length === 0, unresolved: unresolved.map((item) => item.instruction_id) };
  }
  const entries = queue.entries || [];
  const unresolved = entries.filter((entry) => {
    const selected = entry.candidates?.find((candidate) => candidate.source_id === entry.selected_source_id);
    return entry.status !== "selected" || !selected || selected.anchor_approved !== true;
  });
  return { ready: entries.length > 0 && unresolved.length === 0, unresolved: unresolved.map((item) => item.entry_id) };
}
function reviewElement(tag, textValue, className) {
  const element = document.createElement(tag);
  if (textValue !== undefined) element.textContent = textValue;
  if (className) element.className = className;
  return element;
}
async function renderReviewWorkspace(job) {
  const root = $("review-workspace");
  root.replaceChildren();
  root.hidden = true;
  const checkpoint = job.checkpoint || {};
  const waitingStage = checkpoint.waiting_at_stage;
  const reviewType = waitingStage === "road_review" ? "road" : waitingStage === "place_review" ? "place" : null;
  const queueRef = reviewType === "road" ? checkpoint.road_review_queue : reviewType === "place" ? checkpoint.place_review_queue : null;
  if (!reviewType || !queueRef || !queueRef.artifact_id || !queueRef.version || !queueRef.checksum) return;
  root.hidden = false;
  root.append(reviewElement("p", "04 / Human review", "eyebrow"));
  root.append(reviewElement("h3", reviewType === "road" ? "Road identity review" : "Place identity and anchor review"));
  root.append(reviewElement("p", "Decisions are immutable, attributable artifacts. Selecting a candidate does not approve the route.", "muted"));
  const storageKey = reviewStorageKey(job.job_id, queueRef);
  let latestDecision = null;
  try { latestDecision = JSON.parse(sessionStorage.getItem(storageKey) || "null"); } catch {}
  let queue;
  try {
    queue = await fetchArtifactJson(latestDecision || queueRef);
  } catch (error) {
    root.append(reviewElement("p", error.message, "error"));
    return;
  }
  const list = reviewType === "road" ? queue.instructions || [] : queue.entries || [];
  for (const entry of list) {
    const item = reviewElement("article", undefined, "review-entry");
    const id = reviewType === "road" ? entry.instruction_id : entry.entry_id;
    const label = reviewType === "road" ? entry.source_text : entry.gazette_text;
    item.append(reviewElement("strong", id + " · " + (label || "Unlabelled instruction")));
    item.append(reviewElement("p", "Status: " + safeText(entry.status) + (entry.selected_source_id ? " · Selected: " + entry.selected_source_id : ""), "muted"));
    const candidates = entry.candidates || [];
    if (!candidates.length) item.append(reviewElement("p", "No source candidates. This entry remains unresolved; do not infer a feature.", "error"));
    for (const candidate of candidates) {
      const card = reviewElement("div", undefined, "review-candidate");
      card.append(reviewElement("strong", candidate.name || candidate.source_id));
      if (candidate.coordinates) card.append(reviewElement("p", "Coordinates (WGS84): " + candidate.coordinates.join(", "), "muted"));
      if (candidate.matched_aliases?.length) card.append(reviewElement("p", "Matched aliases: " + JSON.stringify(candidate.matched_aliases), "muted"));
      if (candidate.source_record) card.append(reviewElement("p", "Source: " + JSON.stringify(candidate.source_record), "muted"));
      if (candidate.review) card.append(reviewElement("p", "Latest decision: " + candidate.review.decision + " · " + candidate.review.rationale, "muted"));
      const actions = reviewElement("div", undefined, "review-actions");
      const decisions = reviewType === "road"
        ? [{value:"select",label:"Select road"},{value:"reject",label:"Reject candidate"},{value:"needs_more_evidence",label:"Needs evidence"}]
        : [{value:"select",label:"Select place identity"},{value:"approve_anchor",label:"Approve geometry anchor"},{value:"reject",label:"Reject candidate"},{value:"needs_more_evidence",label:"Needs evidence"}];
      for (const option of decisions) {
        const button = reviewElement("button", option.label, "quiet");
        button.type = "button";
        const candidateIsSelected = entry.selected_source_id === candidate.source_id;
        if (option.value === "approve_anchor" && !candidateIsSelected) {
          button.disabled = true;
          button.title = "Select this place identity before approving its geometry anchor.";
        }
        button.addEventListener("click", async () => {
          const rationale = window.prompt("Record the evidence-based rationale for this decision:");
          if (!rationale || !rationale.trim()) return;
          const payload = {
            queue_artifact: queueRef,
            decision_artifact_id: "review-" + crypto.randomUUID(),
            decision_artifact_version: "1.0.0",
            review_type: reviewType,
            entry_id: id,
            source_id: candidate.source_id,
            decision: option.value,
            rationale: rationale.trim(),
          };
          if (latestDecision) payload.previous_decision_artifact = latestDecision;
          if (reviewType === "place" && option.value === "approve_anchor") {
            const distance = window.prompt("Maximum anchor snap distance in metres (1–1000):", "50");
            if (distance === null) return;
            const parsed = Number(distance);
            if (!Number.isFinite(parsed) || parsed <= 0 || parsed > 1000) {
              show($("global-error"), "Snap distance must be greater than 0 and no more than 1000 metres.");
              return;
            }
            payload.max_snap_distance_m = parsed;
          }
          button.disabled = true;
          try {
            const result = await api("/v1/reviews/decisions", { method:"POST", body:JSON.stringify(payload) });
            latestDecision = result.decision_artifact;
            sessionStorage.setItem(storageKey, JSON.stringify(latestDecision));
            await renderReviewWorkspace(job);
          } catch (error) {
            show($("global-error"), error.message);
          } finally {
            button.disabled = false;
          }
        });
        actions.append(button);
      }
      card.append(actions);
      item.append(card);
    }
    root.append(item);
  }
  const readiness = reviewReadiness(queue, reviewType);
  root.append(reviewElement("p", readiness.ready ? "All entries meet this review gate's recorded requirements." : "Still unresolved: " + readiness.unresolved.join(", "), readiness.ready ? "success" : "muted"));
  if (latestDecision && readiness.ready) {
    const resume = reviewElement("button", "Submit review and resume job ↗", "primary");
    resume.type = "button";
    resume.addEventListener("click", async () => {
      if (!window.confirm("Resume this job using the original queue snapshot and the latest immutable decision artifact? Route approval remains separate.")) return;
      resume.disabled = true;
      try {
        await api("/v1/jobs/" + encodeURIComponent(job.job_id) + "/review", {
          method:"POST",
          body:JSON.stringify({ queue_artifact:queueRef, decision_artifact:latestDecision }),
        });
        sessionStorage.removeItem(storageKey);
        show($("global-error"), "Review evidence accepted. Job resumption requested.");
        await loadJob(job.job_id);
      } catch (error) {
        show($("global-error"), error.message);
      } finally {
        resume.disabled = false;
      }
    });
    root.append(resume);
  }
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
    await renderReviewWorkspace(job);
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
function parseStopsGeoJSON(raw) {
  let document;
  try { document = JSON.parse(raw); }
  catch { throw new Error("Stops GeoJSON is not valid JSON."); }
  if (!document || document.type !== "FeatureCollection" || !Array.isArray(document.features)) {
    throw new Error("Stops input must be a GeoJSON FeatureCollection.");
  }
  if (document.features.length < 2 || document.features.length > 50) {
    throw new Error("Provide between 2 and 50 ordered stop or terminal points.");
  }
  const ids = new Set();
  for (let index = 0; index < document.features.length; index += 1) {
    const feature = document.features[index];
    const coordinates = feature?.geometry?.coordinates;
    if (feature?.type !== "Feature" || typeof feature.id !== "string" || !feature.id.trim()) {
      throw new Error("Stop " + (index + 1) + " needs a stable string feature id.");
    }
    if (ids.has(feature.id)) throw new Error("Stop feature IDs must be unique.");
    ids.add(feature.id);
    if (feature.geometry?.type !== "Point" || !Array.isArray(coordinates) || coordinates.length !== 2 ||
        !coordinates.every((value) => typeof value === "number" && Number.isFinite(value)) ||
        coordinates[0] < -180 || coordinates[0] > 180 ||
        coordinates[1] < -90 || coordinates[1] > 90) {
      throw new Error("Stop " + (index + 1) + " must be a WGS84 Point with [longitude, latitude] numeric coordinates.");
    }
    if (feature.properties !== undefined &&
        (!feature.properties || typeof feature.properties !== "object" || Array.isArray(feature.properties))) {
      throw new Error("Stop " + (index + 1) + " properties must be an object when supplied.");
    }
  }
  return document;
}

$("stops-file").addEventListener("change", async () => {
  const file = $("stops-file").files?.[0];
  if (!file) return;
  if (file.size > 200 * 1024) {
    show($("submit-error"), "GeoJSON file is too large. The operator gateway accepts requests up to 256 KiB.");
    $("stops-file").value = "";
    return;
  }
  try {
    $("stops-geojson").value = await file.text();
    clear($("submit-error"));
  } catch {
    show($("submit-error"), "Could not read the selected GeoJSON file.");
  }
});

$("load-pilot").addEventListener("click", () => {
  $("route-id").value = "NAIROBI-BUS-PILOT-001";
  $("direction").value = "outbound";
  $("gazette-publication").value = "Kenya Gazette Vol. CXXVI—No. 226";
  $("gazette-notice").value = "16879";
  $("gazette-date").value = "2024-12-20";
  $("gazette-route-number").value = "1";
  $("gazette-page").value = "6279";
  $("route-origin").value = "Kikuyu Town";
  $("route-destination").value = "Eastleigh Section 3";
  $("outbound-text").value = "Kikuyu Road–Waithaka, Naivasha Road–Kawangware, Ngong Road, Race Course, St. Peters, Junction Mall, Adams Arcade, Prestige Mall, KMTC, Community, Serena, Clavers Church, Uyoma Street, Kenyatta Avenue, GPO, ICEA, Ambassadeur, Ronald Ngala Street, Kariokor, Tusker, Kencom.";
  $("return-text").value = "Race Course, St. Peters, Clavers Church, Uyoma Street, Tusker, Kencom, General Waruingi Street, 1st Avenue, 19th Street.";
  $("stops-geojson").value = "";
  $("pilot-note").textContent = "Gazette Notice 16879, Route 1 transcription loaded. The source text is a working transcription marked for visual analyst verification. Stop/terminal coordinates are deliberately not invented; supply a source-backed GeoJSON FeatureCollection before creating a job.";
  clear($("submit-error"));
  clear($("submit-success"));
});

$("job-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  clear($("submit-error"));
  clear($("submit-success"));
  const routeId = $("route-id").value.trim();
  const direction = $("direction").value;
  const publication = $("gazette-publication").value.trim();
  const noticeNumber = $("gazette-notice").value.trim();
  const publicationDate = $("gazette-date").value;
  const page = $("gazette-page").value.trim();
  const gazetteRouteNumber = $("gazette-route-number").value.trim();
  const origin = $("route-origin").value.trim();
  const destination = $("route-destination").value.trim();
  const outboundText = $("outbound-text").value.trim();
  const returnText = $("return-text").value.trim();
  if (!routeId || !publication || !noticeNumber || !publicationDate || !origin || !destination || !outboundText) {
    return show($("submit-error"), "Complete the internal route key, Gazette citation, origin, destination and outbound wording.");
  }
  if (direction === "return" && !returnText) {
    return show($("submit-error"), "Return processing requires the separately published return wording. Do not infer it by reversing outbound.");
  }
  let stops;
  try { stops = parseStopsGeoJSON($("stops-geojson").value.trim()); }
  catch (error) { return show($("submit-error"), error.message); }

  const request = {
    route_id: routeId,
    direction,
    source: {
      publication,
      notice_number: noticeNumber,
      publication_date: publicationDate,
      ...(gazetteRouteNumber ? { route_number: gazetteRouteNumber } : {}),
      ...(page ? { page } : {}),
    },
    route: { route_id: routeId, origin, destination },
    outbound_text: outboundText,
    ...(returnText ? { return_text: returnText } : {}),
    stops,
  };
  const body = JSON.stringify({ operation: "gazette.route.reconstruct", request });
  if (new TextEncoder().encode(body).length > 240 * 1024) {
    return show($("submit-error"), "The complete job input is too large for the operator gateway. Reduce the GeoJSON or split the input.");
  }
  const confirmed = window.confirm(
    "Create a staging job for " + routeId + " (" + direction + ")? The current workflow may call OpenRouteService and OpenStreetMap Overpass before the road-review pause. These calls may consume provider quota. Continue only if the Gazette transcription and stop coordinates are source-backed and ready for review."
  );
  if (!confirmed) return;
  const button = $("submit-job");
  button.disabled = true;
  try {
    const result = await api("/v1/jobs", {
      method: "POST",
      headers: { "Idempotency-Key": crypto.randomUUID() },
      body,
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
