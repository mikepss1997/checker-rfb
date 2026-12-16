"""Cliente da API BDComp (cpf -> dados cadastrais, incl. data de nascimento)."""

import asyncio
import logging

import httpx

from .config import settings
from .util import normalizar_data

log = logging.getLogger("checker.bdcomp")

_client: httpx.AsyncClient | None = None


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.bdcomp_timeout, connect=8.0),
            follow_redirects=True,
        )
    return _client


async def fechar():
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


class BdcompErro(Exception):
    pass


async def buscar(cpf: str) -> dict:
    """Consulta BDComp.

    Retorna dict:
      status: OK | SEM_REGISTRO | ERRO
      data_nascimento: 'dd/mm/aaaa' | None
      nome: str | None
      bruto: resposta original | None
      detalhe: msg de erro quando aplicavel
    """
    body = {"cpf": cpf}
    headers = {"x-api-key": settings.bdcomp_api_key, "Content-Type": "application/json"}

    tentativa = 0
    while True:
        try:
            resp = await _http().post(settings.bdcomp_url, json=body, headers=headers)
            if resp.status_code in (200, 201):
                dados = resp.json()
                resultados = dados.get("resultados") or []
                if not resultados:
                    return {"status": "SEM_REGISTRO", "data_nascimento": None,
                            "nome": None, "bruto": dados, "detalhe": "BDComp sem registro para o CPF"}
                r0 = resultados[0]
                data_br = normalizar_data(r0.get("DT_NASCIMENTO"))
                if not data_br:
                    return {"status": "SEM_REGISTRO", "data_nascimento": None,
                            "nome": r0.get("NOME"), "bruto": dados,
                            "detalhe": f"DT_NASCIMENTO invalido: {r0.get('DT_NASCIMENTO')!r}"}
                return {"status": "OK", "data_nascimento": data_br,
                        "nome": (r0.get("NOME") or None), "bruto": dados, "detalhe": ""}
            if resp.status_code in (401, 403):
                raise BdcompErro(f"BDComp auth recusada (HTTP {resp.status_code}) — verifique BDCOMP_API_KEY")
            if 500 <= resp.status_code < 600 and tentativa < settings.bdcomp_retries:
                tentativa += 1
                await asyncio.sleep(1.5)
                continue
            raise BdcompErro(f"BDComp HTTP {resp.status_code}: {resp.text[:200]}")
        except (httpx.TimeoutException, httpx.TransportError) as e:
            if tentativa < settings.bdcomp_retries:
                tentativa += 1
                await asyncio.sleep(1.5)
                continue
            raise BdcompErro(f"BDComp falha de rede: {e.__class__.__name__}") from e
