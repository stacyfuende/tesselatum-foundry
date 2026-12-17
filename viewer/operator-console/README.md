# Foundry owner operator console

The operator console is served by the same-origin Render gateway at `/operator/`.
It uses the Supabase browser publishable key and Google OAuth; no database URL,
service-role key, worker token, or database password is sent to the browser.

## One-time Supabase Auth redirect setting

Add this exact URL under **Authentication → URL Configuration → Redirect URLs**:

```
https://tessellatum-gazette-reconstruct-smoke.onrender.com/operator/
```

The project must already have Google as an enabled Auth provider. The console
uses this redirect URI for the Supabase OAuth callback. Do not add wildcard
redirects.

## Runtime behavior

- The gateway serves the static console and a small unauthenticated config
  endpoint containing only `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY`.
  Both are public browser configuration values.
- Every jobs and artifact request carries the current Supabase user access
  token. The API verifies it with Supabase Auth and then applies its server-side
  owner allowlist and fixed tenant/project scope.
- Job submission collects the Gazette publication citation, internal
  Foundry route key, origin/destination labels, separate outbound/return text,
  and a 2–50 feature ordered WGS84 Point FeatureCollection with stable IDs.
  Browser and API preflight validation reject incomplete source text and malformed
  stop geometry before creating a durable Job. The API preflight is local and
  does not acquire providers, write Artifacts, or create Runs.
- The documented Notice 16879 / Route 1 transcription can be loaded as a
  starting example. It is explicitly marked for visual verification; loading
  it does not submit a Job and does not invent stop coordinates.
- The current stage order may call OpenRouteService and OpenStreetMap Overpass
  before the road-review pause. The submission confirmation warns that these
  requests may consume provider quota. Human review gates downstream
  reconstruction; they do not prevent the initial candidate-routing call.
- The console does not auto-submit jobs or silently approve routes.
- Job refresh is manual. Job details and event history are rendered as text,
  not trusted HTML. Artifact content is downloaded as JSON.

## Staging URL

`https://tessellatum-gazette-reconstruct-smoke.onrender.com/operator/`


## Human review workflow

When a job is paused at `road_review` or `place_review`, the detail panel loads the exact queue Artifact referenced by the durable Job checkpoint.

- Road review records `select`, `reject`, or `needs_more_evidence` for an exact candidate in an instruction.
- Place review records identity selection separately from `approve_anchor`. Anchor approval requires a prior identity selection and records an explicit maximum snap distance (1–1000 metres).
- Each decision creates a new immutable Artifact. The browser retains only the latest decision Artifact reference in the current tab's session storage so sequential decisions can build on the prior immutable version.
- The resume action submits the original paused queue reference and latest decision Artifact to the authenticated job review endpoint. The server checks owner scope, checksum, role, queue lineage, reviewer assertion and job state.
- Road review can resume only after all road instructions are selected. Place review can resume only after every listed place entry has an identity selected and its anchor explicitly approved. Neither action approves the route.

No automatic decisions are made. Each decision requires a rationale, and resumption requires a separate confirmation.
