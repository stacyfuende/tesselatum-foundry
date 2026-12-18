export default function handler(_req, res) {
  res.statusCode = 307;
  res.setHeader("Location", "/index.html");
  res.setHeader("Cache-Control", "no-store");
  res.end();
}
