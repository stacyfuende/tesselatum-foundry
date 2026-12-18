import health from "./api/health.js";

function responseAdapter(res) {
  return {
    status(code) {
      res.statusCode = code;
      return this;
    },
    setHeader(name, value) {
      res.setHeader(name, value);
      return this;
    },
    json(payload) {
      if (!res.headersSent) res.setHeader("Content-Type", "application/json; charset=utf-8");
      res.end(JSON.stringify(payload));
      return this;
    },
    end(payload) {
      res.end(payload);
      return this;
    }
  };
}

export default async function handler(req, res) {
  const pathname = new URL(req.url || "/", "http://foundry.internal").pathname;
  if (pathname === "/") {
    res.statusCode = 307;
    res.setHeader("Location", "/index.html");
    res.setHeader("Cache-Control", "no-store");
    return res.end();
  }
  const apiResponse = responseAdapter(res);
  if (pathname === "/api/health") return health(req, apiResponse);
  if (pathname === "/api/route-intelligence") {
    const { default: routeIntelligence } = await import("./api/route-intelligence.js");
    return routeIntelligence(req, apiResponse);
  }
  res.statusCode = 404;
  res.setHeader("Content-Type", "application/json; charset=utf-8");
  res.end(JSON.stringify({ error: "Not found" }));
}
