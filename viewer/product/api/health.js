export default function handler(req, res) {
  if (req.method !== "GET") {
    res.setHeader("Allow", "GET");
    return res.status(405).json({ error: "Method not allowed" });
  }
  return res.status(200).json({
    ok: true,
    service: "tessellatum-foundry",
    workflow: "route-intelligence.network-baseline@1.0.0",
    sandboxRuntimeConfigured: Boolean(process.env.FOUNDRY_RUNTIME_SNAPSHOT_ID),
    executionBoundary: "vercel-sandbox",
    networkPolicy: "deny-all"
  });
}
