"""Solver de hCaptcha via 2captcha.

- Sem proxy: HCaptchaTaskProxyless (token cunhado no IP do worker)
- Com proxy: HCaptchaTask via SOCKS5/HTTP do proxy -> token cunhado no IP do
  proxy (usar o MESMO proxy na consulta para satisfazer binding de IP).

Nota: o 2captcha usa "Proxyless" com L minusculo ("ProxyLess" da erro 23).
"""

import asyncio
import logging
from urllib.parse import urlparse

import httpx

from .config import settings

log = logging.getLogger("checker.captcha")

CREATE_URL = "https://api.2captcha.com/createTask"
RESULT_URL = "https://api.2captcha.com/getTaskResult"

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_client: httpx.AsyncClient | None = None


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0))
    return _client


async def fechar():
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


class CaptchaErro(Exception):
    pass


class CaptchaNaoConfigurado(CaptchaErro):
    pass


def _montar_task(proxy_url: str | None) -> dict:
    task = {
        "websiteURL": settings.captcha_website_url,
        "websiteKey": settings.captcha_sitekey,
        "userAgent": UA,
    }
    if proxy_url:
        p = urlparse(proxy_url)
        task.update({
            "type": "HCaptchaTask",
            "proxyType": "socks5" if p.scheme.startswith("socks5") else (p.scheme or "http"),
            "proxyAddress": p.hostname,
            "proxyPort": p.port or 1080,
            "proxyLogin": p.username or "",
            "proxyPassword": p.password or "",
        })
    else:
        task["type"] = "HCaptchaTaskProxyless"
    return task


async def _criar_tarefa(proxy_url: str | None) -> str:
    payload = {
        "clientKey": settings.twocaptcha_api_key,
        "task": _montar_task(proxy_url),
    }
    resp = await _http().post(CREATE_URL, json=payload)
    dados = resp.json()
    if dados.get("errorId"):
        raise CaptchaErro(
            f"2captcha createTask: {dados.get('errorCode')}: {dados.get('errorDescription')}"
        )
    task_id = dados.get("taskId")
    if not task_id:
        raise CaptchaErro("2captcha createTask sem taskId")
    return str(task_id)


async def _aguardarResultado(task_id: str) -> str:
    payload = {"clientKey": settings.twocaptcha_api_key, "taskId": task_id}
    decorrido = 0.0
    intervalo = max(2.0, settings.captcha_poll_interval_s)
    while decorrido < settings.captcha_timeout_s:
        await asyncio.sleep(intervalo)
        decorrido += intervalo
        resp = await _http().post(RESULT_URL, json=payload)
        dados = resp.json()
        if dados.get("errorId"):
            raise CaptchaErro(
                f"2captcha getTaskResult: {dados.get('errorCode')}: {dados.get('errorDescription')}"
            )
        if dados.get("status") == "ready":
            solution = dados.get("solution") or {}
            token = solution.get("token") or solution.get("gRecaptchaResponse")
            if not token:
                raise CaptchaErro("2captcha retornou ready sem token")
            return token
    raise CaptchaErro(f"2captcha timeout apos {settings.captcha_timeout_s}s (taskId={task_id})")


async def _resolver_uma(proxy_url: str | None) -> str:
    task_id = await _criar_tarefa(proxy_url)
    try:
        return await _aguardarResultado(task_id)
    except CaptchaErro as e:
        # UNSOLVABLE: tarefa nova (workers nao conseguiram), sem esperar o timeout total
        if "UNSOLVABLE" in str(e):
            task_id2 = await _criar_tarefa(proxy_url)
            return await _aguardarResultado(task_id2)
        raise


async def resolver_hcaptcha(proxy_url: str | None = None) -> str:
    """Resolve 1 hCaptcha e devolve o token (single-use, usar logo apos obter)."""
    if not settings.twocaptcha_api_key:
        raise CaptchaNaoConfigurado("TWOCAPTCHA_API_KEY nao configurada no .env")
    modo = "proxy" if proxy_url else "proxyless"
    log.info("solucionando hCaptcha (%s)...", modo)
    try:
        return await _resolver_uma(proxy_url)
    except CaptchaErro as e:
        # segunda rodada completa (ex.: sessao de proxy morta ou Workers instaveis)
        log.info("1a rodada falhou (%s) — nova tentativa", str(e)[:80])
        return await _resolver_uma(proxy_url)
