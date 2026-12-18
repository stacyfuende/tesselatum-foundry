import health from "./api/health.js";
import routeIntelligence from "./api/route-intelligence.js";

export default async function handler(req, res) {
  const pathname = new URL(req.url || "/", "http://foundry.internal").pathname;
  if (pathname === "/api/health") return health(req, res);
  if (pathname === "/api/route-intelligence") return routeIntelligence(req, res);
  res.statusCode = 404;
  res.setHeader("Content-Type", "application/json; charset=utf-8");
  res.end(JSON.stringify({ error: "Not found" }));
}
