import health from "./api/health.js";

export default async function handler(req, res) {
  const pathname = new URL(req.url || "/", "http://foundry.internal").pathname;
  if (pathname === "/") {
    res.statusCode = 307;
    res.setHeader("Location", "/index.html");
    res.setHeader("Cache-Control", "no-store");
    return res.end();
  }
  if (pathname === "/api/health") return health(req, res);
  if (pathname === "/api/route-intelligence") {
    const { default: routeIntelligence } = await import("./api/route-intelligence.js");
    return routeIntelligence(req, res);
  }
  res.statusCode = 404;
  res.setHeader("Content-Type", "application/json; charset=utf-8");
  res.end(JSON.stringify({ error: "Not found" }));
}
