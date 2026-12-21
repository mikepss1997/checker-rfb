// Proxy serverless: browser (HTTPS na Vercel) -> API head (Vultr)
// BACKEND_URL e opcional (default: head de Sao Paulo)
const BACKEND = process.env.BACKEND_URL || "http://216.128.172.120:8000";

export const maxDuration = 30; // margem para cold-start do Mongo no head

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
    res.status(r.status)
       .setHeader("content-type", r.headers.get("content-type") || "application/json")
       .send(text);
  } catch (e) {
    res.status(502).json({ erro: "backend inacessivel", detalhe: String(e).slice(0, 120) });
  }
}
