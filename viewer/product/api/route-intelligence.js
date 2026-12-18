import { Sandbox } from "@vercel/sandbox";

const SUPABASE_URL = "https://zcxcjvtbzgywhiacaiey.supabase.co";
const SUPABASE_KEY = "sb_publishable_0pcaDrP9P2_I29XpPl9eIA_aXW8X7er";
const PRIVATE_BUCKET = "tessellatum-private";
const MAX_INPUT_BYTES = 5 * 1024 * 1024;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

function storagePath(path) {
  return path.split("/").map(encodeURIComponent).join("/");
}

async function readJson(response) {
  try {
    return await response.json();
  } catch {
    return null;
  }
}

async function verifyOwner(token) {
  const headers = { apikey: SUPABASE_KEY, Authorization: `Bearer ${token}` };
  const userResponse = await fetch(`${SUPABASE_URL}/auth/v1/user`, { headers, cache: "no-store" });
  if (!userResponse.ok) return { error: "Your sign-in has expired. Sign in again." };
  const user = await readJson(userResponse);
  if (!user?.id) return { error: "The signed-in account could not be verified." };

  const membershipUrl = new URL(`${SUPABASE_URL}/rest/v1/staff_memberships`);
  membershipUrl.searchParams.set("select", "role,is_active");
  membershipUrl.searchParams.set("user_id", `eq.${user.id}`);
  const membershipResponse = await fetch(membershipUrl, { headers, cache: "no-store" });
  if (!membershipResponse.ok) return { error: "Owner access could not be verified." };
  const memberships = await readJson(membershipResponse);
  const membership = Array.isArray(memberships) ? memberships[0] : null;
  if (membership?.role !== "owner" || membership?.is_active !== true) {
    return { error: "Foundry is restricted to the active Tessellatum owner account." };
  }
  return { user, headers };
}

export const config = {
  api: { bodyParser: { sizeLimit: "1mb" } },
  maxDuration: 60
};

export default async function handler(req, res) {
  if (req.method !== "POST") {
    res.setHeader("Allow", "POST");
    return res.status(405).json({ error: "Method not allowed" });
  }

  const token = String(req.headers.authorization || "").replace(/^Bearer\s+/i, "").trim();
  if (!token) return res.status(401).json({ error: "Sign in to run Foundry." });

  const access = await verifyOwner(token);
  if (access.error) return res.status(403).json({ error: access.error });

  const artifactPath = String(req.body?.artifactPath || "");
  const runId = String(req.body?.runId || "");
  const expectedPrefix = `foundry/${access.user.id}/inputs/`;
  if (!UUID.test(runId)) return res.status(400).json({ error: "A valid run identifier is required." });
  if (!artifactPath.startsWith(expectedPrefix) || artifactPath.includes("..") || !/^[A-Za-z0-9._/-]{1,220}$/.test(artifactPath) || !/\.(json|geojson)$/i.test(artifactPath)) {
    return res.status(400).json({ error: "The source Artifact path is invalid." });
  }

  const snapshotId = process.env.FOUNDRY_RUNTIME_SNAPSHOT_ID;
  if (!snapshotId) {
    return res.status(503).json({ error: "The isolated Foundry runtime has not been configured." });
  }

  const inputUrl = `${SUPABASE_URL}/storage/v1/object/authenticated/${PRIVATE_BUCKET}/${storagePath(artifactPath)}`;
  const inputResponse = await fetch(inputUrl, { headers: access.headers, cache: "no-store" });
  if (!inputResponse.ok) {
    return res.status(400).json({ error: "The source Artifact could not be read from private Core storage." });
  }
  const declaredLength = Number(inputResponse.headers.get("content-length") || 0);
  if (declaredLength > MAX_INPUT_BYTES) {
    return res.status(413).json({ error: "The source Artifact exceeds the 5 MB limit." });
  }
  const inputBytes = Buffer.from(await inputResponse.arrayBuffer());
  if (inputBytes.byteLength === 0 || inputBytes.byteLength > MAX_INPUT_BYTES) {
    return res.status(413).json({ error: "The source Artifact must be between 1 byte and 5 MB." });
  }

  const resultPath = `foundry/${access.user.id}/runs/${runId}.json`;
  let sandbox;
  try {
    sandbox = await Sandbox.create({
      source: { type: "snapshot", snapshotId },
      networkPolicy: "deny-all",
      timeout: 45_000,
      persistent: false,
      region: "fra1",
      resources: { vcpus: 1 }
    });

    await sandbox.writeFiles([
      { path: "/tmp/foundry-input.json", content: inputBytes }
    ]);
    const command = await sandbox.runCommand("python", [
      "-m",
      "tessellatum_foundry.route_intelligence",
      "/tmp/foundry-input.json",
      "/tmp/foundry-output.json",
      "--run-id",
      runId
    ]);

    if (command.exitCode !== 0) {
      const stderr = await command.stderr();
      throw new Error(stderr || "The isolated route analysis failed.");
    }

    const outputBuffer = await sandbox.readFileToBuffer({ path: "/tmp/foundry-output.json" });
    if (!outputBuffer) throw new Error("The isolated runtime did not produce a report.");
    const report = JSON.parse(outputBuffer.toString("utf8"));
    report.storage = {
      source_artifact_path: artifactPath,
      result_artifact_path: resultPath,
      bucket: PRIVATE_BUCKET,
      immutable: true
    };

    const outputResponse = await fetch(
      `${SUPABASE_URL}/storage/v1/object/${PRIVATE_BUCKET}/${storagePath(resultPath)}`,
      {
        method: "POST",
        headers: {
          ...access.headers,
          "Content-Type": "application/json",
          "x-upsert": "false"
        },
        body: JSON.stringify(report)
      }
    );
    if (!outputResponse.ok) {
      const detail = await readJson(outputResponse);
      throw new Error(detail?.message || "The validated report could not be saved to private Core storage.");
    }

    return res.status(200).json({ report, resultPath });
  } catch (error) {
    const message = String(error?.message || "Foundry execution failed.");
    return res.status(500).json({ error: message.slice(0, 1200) });
  } finally {
    if (sandbox) {
      try {
        await sandbox.stop();
      } catch {
        // The run result is already persisted or the request is already failing.
      }
    }
  }
}
