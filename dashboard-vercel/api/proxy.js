// Proxy serverless: browser (HTTPS) -> API head (HTTP/Vultr)
const BACKEND = process.env.BACKEND_URL || "http://216.238.120.245:8000";

export default async function handler(req, res) {
  const alvo = BACKEND + req.url;
  const headers = { "content-type": req.headers["content-type"] || "application/json" };
  for (const h of ["x-token", "authorization"]) {
    if (req.headers[h]) headers[h] = req.headers[h];
  }
  const opt = { method: req.method, headers };
  if (!["GET", "HEAD"].includes(req.method)) opt.body = JSON.stringify(req.body ?? {});
  try {
    const r = await fetch(alvo, opt);
    const text = await r.text();
    res.status(r.status).setHeader("content-type", r.headers.get("content-type") || "application/json").send(text);
  } catch (e) {
    res.status(502).json({ erro: "backend inacessivel", detalhe: String(e).slice(0, 120) });
  }
}
