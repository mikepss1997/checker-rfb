"""Cliente da consulta de restituicao da Receita Federal (app Flutter Web -> API REST).

Contrato extraido do bundle oficial (main.dart.js) — ATTENCAO: os parametros
vao em HEADERS (nao em query string):

  GET {base}consulta-restituicao/{cpf11}/{exercicio}/{aaaammdd}
  headers: token=<jwt-ou-vazio> | token_fcm | aplicativo=RESTITUICAO
           servico=consultar_restituicao | so=WE | origem=web
           h-captcha-response=<token_hcaptcha>

403 sem body = captcha ausente/invalido/expirado (validacao server-side).
Suporta saida via proxy SOCKS5/HTTP por chamada (par token/IP).
"""

import asyncio
import logging
import random

import httpx

from .config import settings
from .util import Throttle, limpar_texto, unescape

log = logging.getLogger("checker.receita")

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_client: httpx.AsyncClient | None = None
throttle = Throttle(settings.receita_concurrency, settings.receita_min_interval_ms / 1000.0)


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.receita_timeout, connect=8.0),
            follow_redirects=True,
            headers={
                "User-Agent": UA,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "pt-BR,pt;q=0.9",
                "Origin": "https://www.restituicao.receita.fazenda.gov.br",
                "Referer": "https://www.restituicao.receita.fazenda.gov.br/",
            },
        )
    return _client


def _headers_consulta(token_hcaptcha: str, token_jwt: str = "") -> dict:
    """Headers exatos do fluxo web do app (YD no bundle)."""
    h = {"token": token_jwt or "", "origem": "web", "h-captcha-response": token_hcaptcha}
    # parametros fixos do app (sempre nao-vazios no fluxo real)
    h["aplicativo"] = "RESTITUICAO"
    h["servico"] = "consultar_restituicao"
    h["so"] = "WE"
    return h


async def fechar():
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


class CaptchaRejeitado(Exception):
    """HTTP 403 — token de captcha ausente, invalido ou expirado."""


class ReceitaErro(Exception):
    """Erro HTTP/parse na consulta."""


def _montar_url(cpf: str, exercicio: int, data_yyyymmdd: str) -> str:
    return (
        f"{settings.receita_base_url}consulta-restituicao/"
        f"{cpf}/{exercicio}/{data_yyyymmdd}"
    )


async def _get(cpf: str, exercicio: int, data_yyyymmdd: str, token_hcaptcha: str,
               proxy_url: str | None):
    url = _montar_url(cpf, exercicio, data_yyyymmdd)
    headers = _headers_consulta(token_hcaptcha)
    async with throttle:
        if proxy_url:
            # cliente dedicado por chamada (sessao/IP exclusivo desta consulta)
            async with httpx.AsyncClient(
                proxy=proxy_url,
                timeout=httpx.Timeout(settings.receita_timeout, connect=12.0),
                follow_redirects=True,
                headers={
                    "User-Agent": UA,
                    "Accept": "application/json, text/plain, */*",
                    "Accept-Language": "pt-BR,pt;q=0.9",
                    "Origin": "https://www.restituicao.receita.fazenda.gov.br",
                    "Referer": "https://www.restituicao.receita.fazenda.gov.br/",
                },
            ) as cli:
                return await cli.get(url, headers=headers)
        return await _http().get(url, headers=headers)


async def consultar(cpf: str, exercicio: int, data_yyyymmdd: str, token_hcaptcha: str,
                    proxy_url: str | None = None) -> dict:
    """Executa a consulta. Levanta CaptchaRejeitado (403) ou ReceitaErro. Retorna JSON."""
    tentativa = 0
    while True:
        try:
            resp = await _get(cpf, exercicio, data_yyyymmdd, token_hcaptcha, proxy_url)
        except (httpx.TimeoutException, httpx.TransportError) as e:
            if tentativa < settings.receita_retries:
                tentativa += 1
                await asyncio.sleep(2.0 + random.uniform(0, 1.0))
                continue
            raise ReceitaErro(f"falha de rede: {e.__class__.__name__}") from e

        if resp.status_code == 403:
            raise CaptchaRejeitado("HTTP 403 — captcha ausente, invalido ou expirado")

        if resp.status_code in (429,) or 500 <= resp.status_code < 600:
            if tentativa < settings.receita_retries:
                tentativa += 1
                retry_after = resp.headers.get("retry-after")
                espera = float(retry_after) if (retry_after or "").isdigit() else 2.5
                await asyncio.sleep(espera + random.uniform(0, 1.0))
                continue
            raise ReceitaErro(f"HTTP {resp.status_code} apos retries: {resp.text[:200]}")

        if resp.status_code != 200:
            raise ReceitaErro(f"HTTP {resp.status_code}: {resp.text[:200]}")

        try:
            dados = resp.json()
        except ValueError as e:
            raise ReceitaErro(f"resposta nao-JSON: {resp.text[:200]}") from e
        if not isinstance(dados, dict):
            raise ReceitaErro(f"JSON inesperado: {resp.text[:200]}")
        return dados


# ------------------------------------------------------------ parse/classificacao

_DESC_RESULTADO = {
    "ssi": "Saldo inexistente de imposto a pagar ou a restituir",
    "iar": "Imposto a restituir",
    "iap": "Imposto a pagar",
}


def _norm_exercicio(valor) -> int | None:
    try:
        return int(str(valor).split(".")[0])
    except (TypeError, ValueError, AttributeError):
        return None


def _norm_float(valor):
    try:
        return float(str(valor).replace(",", "."))
    except (TypeError, ValueError):
        return None


def parse_resposta(bruto: dict, cpf: str, exercicio_solicitado: int) -> dict:
    """Normaliza o JSON da RFB + classifica."""
    restituicao = bruto.get("restituicao") or {}
    resultado_raw = limpar_texto(bruto.get("resultado"))
    situacao = unescape(bruto.get("situacao")) or ""
    observacoes = unescape(bruto.get("observacoes"))
    mensagem_peres = unescape((restituicao or {}).get("mensagemPeres"))

    consulta = {
        "cpf": limpar_texto(bruto.get("cpf")) or cpf,
        "exercicio": _norm_exercicio(bruto.get("exercicio")) or exercicio_solicitado,
        "nome_contribuinte": limpar_texto(bruto.get("nomeContribuinte")),
        "situacao": situacao or None,
        "resultado": resultado_raw,
        "resultado_descricao": _DESC_RESULTADO.get(resultado_raw or "", situacao or None),
        "tipo_declaracao": limpar_texto(bruto.get("tipoDeclaracao")),
        "existe_declaracao": bool(bruto.get("existeDeclaracao")),
        "observacoes": observacoes,
        "fila": bruto.get("fila"),
        "restituicao": {
            "lote": (restituicao or {}).get("lote"),
            "data_disponibilidade": limpar_texto((restituicao or {}).get("dataDisponibilidade")),
            "situacao": limpar_texto((restituicao or {}).get("situacaoRestituicao")),
            "mensagem_peres": mensagem_peres,
        } if restituicao else None,
        "valor_original": _norm_float(bruto.get("valorRestituicaoOriginal")),
        "valor_corrigido": _norm_float(bruto.get("valorRestituicaoCorrigido")),
        "dados_bancarios": bruto.get("dadosBancarios") or None,
        "deb_automatico": bruto.get("debAutomatico") or None,
    }

    texto_tudo = str(bruto).lower()
    classificacao = None
    if resultado_raw == "indeterminado" and any(
        marcador in situacao.lower() for marcador in ("não", "nao")
    ):
        classificacao = "NAO_ENCONTRADA"
    elif "bloqueado" in texto_tudo:
        classificacao = "BLOQUEADO"
    elif resultado_raw == "iar":
        classificacao = "A_RESTITUIR"
    elif resultado_raw == "iap":
        classificacao = "A_PAGAR"
    elif resultado_raw == "ssi":
        classificacao = "SEM_SALDO"
    else:
        classificacao = "OUTRO"

    consulta["classificacao"] = classificacao
    return consulta
