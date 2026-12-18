"""Orquestrador: CPF -> BDComp (data de nascimento) -> motor (browser ou HTTP) -> resultado."""

import asyncio
import logging
import re
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path

from . import bdcomp, captcha, receita
from .config import settings
from .receita import CaptchaRejeitado, ReceitaErro, parse_resposta
from .util import (
    data_para_url,
    log_resultado,
    normalizar_cpf,
    normalizar_data,
    validar_exercicio,
)

log = logging.getLogger("checker.checker")

# Pool do motor browser (criado sob demanda, reutilizado entre consultas)
_browser_workers: list = None
_browser_lock = asyncio.Lock()


async def _obter_worker(indice: int):
    """Cria/reusa worker do motor browser. IP direto da box (padrao vencedor)."""
    global _browser_workers
    from .browser_engine import BrowserWorker
    async with _browser_lock:
        if _browser_workers is None:
            _browser_workers = [
                BrowserWorker(
                    worker_id=i,
                    gemini_key=settings.gemini_api_key,
                    perfil_base=Path(".perfis_engine"),
                    proxy_template="",  # direto: IP limpo -> passkey silencioso
                    twocaptcha_key=settings.twocaptcha_api_key,
                )
                for i in range(max(1, settings.browser_workers))
            ]
    return _browser_workers[indice % len(_browser_workers)]


_ultima_consulta_browser = 0.0


async def _pacing_browser():
    """Pausa entre consultas no motor browser (protege o score no hCaptcha)."""
    global _ultima_consulta_browser
    async with _browser_lock:
        agora = time.time()
        espera = max(0.0, 20.0 - (agora - _ultima_consulta_browser))
        if espera > 0:
            await asyncio.sleep(espera)
        _ultima_consulta_browser = time.time()


async def consultar_via_browser(cpf: str, data_br: str, exercicio: int) -> dict:
    """Consulta pelo app real (motor browser). Retorna dict normalizado."""
    worker = await _obter_worker(0)
    r = await worker.consultar(cpf, data_br, exercicio)
    if r.get("status") != "OK":
        detalhe = r.get("erro") or ""
        if r.get("http") and r.get("body"):
            detalhe = f"HTTP {r['http']}: {str(r.get('body'))[:200]}"
        return {"status": r.get("status", "ERRO_BROWSER"), "erro": detalhe or None,
                "consulta": None, "bruto": None}
    import json as _json
    try:
        bruto = _json.loads(r["body"])
    except Exception as e:
        return {"status": "ERRO_PARSE", "erro": str(e)[:120], "consulta": None, "bruto": None}
    consulta = parse_resposta(bruto, cpf, exercicio)
    status_final = "SUCESSO"
    if consulta["classificacao"] == "NAO_ENCONTRADA":
        status_final = "NAO_ENCONTRADA"
    elif consulta["classificacao"] == "BLOQUEADO":
        status_final = "BLOQUEADO"
    return {"status": status_final, "consulta": consulta, "bruto": bruto, "erro": None}


def _base(cpf: str, exercicio: int, status: str, t0: float) -> dict:
    return {
        "cpf": cpf,
        "status": status,
        "exercicio": str(exercicio),
        "nome": None,
        "data_nascimento": None,
        "fonte_data_nascimento": None,
        "consulta": None,
        "etapas": {},
        "erro": None,
        "consultado_em": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "duracao_ms": 0,
        "_t0": t0,
    }


def _finalizar(res: dict) -> dict:
    res["duracao_ms"] = int((time.perf_counter() - res.pop("_t0")) * 1000)
    log_resultado(res["cpf"], res["status"], res.get("erro") or "", res["duracao_ms"])
    return res


async def consultar_cpf(
    cpf_entrada: str,
    exercicio_entrada=None,
    data_nascimento_informada: str | None = None,
) -> dict:
    t0 = time.perf_counter()

    cpf = normalizar_cpf(cpf_entrada)
    exercicio = validar_exercicio(
        exercicio_entrada if exercicio_entrada not in (None, "") else settings.exercicio_padrao,
        settings.exercicio_padrao,
    )
    if cpf is None:
        res = _base(re.sub(r"\D", "", str(cpf_entrada or ""))[:11], exercicio or 0, "CPF_INVALIDO", t0)
        res["erro"] = "CPF invalido (digitos verificadores nao conferem)"
        return _finalizar(res)
    if exercicio is None:
        res = _base(cpf, 0, "ERRO_PARAMETRO", t0)
        res["erro"] = "Exercicio invalido (validos: ano corrente ate 2008)"
        return _finalizar(res)

    res = _base(cpf, exercicio, "ERRO_INESPERADO", t0)

    # ---- 1) data de nascimento: informada > BDComp
    data_br = None
    if data_nascimento_informada:
        data_br = normalizar_data(data_nascimento_informada)
        if data_br is None:
            res["status"] = "ERRO_PARAMETRO"
            res["erro"] = f"data_nascimento invalida: {data_nascimento_informada!r} (use dd/mm/aaaa)"
            return _finalizar(res)
        res["fonte_data_nascimento"] = "informada"
    else:
        try:
            bd = await bdcomp.buscar(cpf)
        except bdcomp.BdcompErro as e:
            res["status"] = "ERRO_BDCOMP"
            res["erro"] = str(e)
            res["etapas"]["bdcomp"] = {"status": "ERRO", "detalhe": str(e)}
            return _finalizar(res)
        res["etapas"]["bdcomp"] = {"status": bd["status"], "detalhe": bd["detalhe"]}
        if bd["status"] != "OK":
            res["status"] = "SEM_DATA_NASCIMENTO"
            res["erro"] = "BDComp nao retornou data de nascimento para o CPF"
            return _finalizar(res)
        data_br = bd["data_nascimento"]
        res["fonte_data_nascimento"] = "bdcomp"

    res["data_nascimento"] = data_br

    # ---- 2) consulta: motor browser (app real) ou HTTP direto
    if settings.browser_workers > 0 and settings.gemini_api_key:
        try:
            await _pacing_browser()
            r = await consultar_via_browser(cpf, data_br, exercicio)
            if r.get("status") in ("SUCESSO", "NAO_ENCONTRADA", "BLOQUEADO") or r.get("consulta"):
                res["consulta"] = r.get("consulta")
                res["bruto"] = r.get("bruto")
                res["status"] = r["status"]
                if r.get("consulta") and r["consulta"].get("nome_contribuinte") and not res["nome"]:
                    res["nome"] = r["consulta"]["nome_contribuinte"]
                res["etapas"]["browser"] = {"status": "OK"}
                return _finalizar(res)
            # falha do browser SEM fallback HTTP (o motor HTTP esta bloqueado
            # pelo gateway; fallback so queimaria captcha e tempo)
            res["status"] = r.get("status", "ERRO_BROWSER")
            res["erro"] = r.get("erro")
            res["etapas"]["browser"] = {"status": r.get("status", "ERRO_BROWSER"),
                                        "detalhe": str(r.get("erro"))[:120]}
            return _finalizar(res)
        except Exception as e:
            log.exception("motor browser falhou")
            res["status"] = "ERRO_BROWSER"
            res["erro"] = str(e)[:160]
            res["etapas"]["browser"] = {"status": "ERRO", "detalhe": str(e)[:120]}
            return _finalizar(res)

    # ---- 2b) captcha + consulta HTTP (par token/IP via proxy; rotaciona sessao a cada retry)
    tentativas_captcha = 0
    max_rodadas = max(1, settings.captcha_max_retries) + 1
    while True:
        proxy_url = None
        if settings.proxy_url_template:
            # sessao nova -> IP residencial novo (hardsession no template)
            proxy_url = settings.proxy_url_template.format(
                session=secrets.token_hex(4)
            )
        try:
            tc0 = time.perf_counter()
            token = await captcha.resolver_hcaptcha(proxy_url)
            res["etapas"]["captcha"] = {
                "status": "OK",
                "tentativa": tentativas_captcha + 1,
                "via_proxy": bool(proxy_url),
                "duracao_ms": int((time.perf_counter() - tc0) * 1000),
            }
        except captcha.CaptchaErro as e:
            res["status"] = "ERRO_CAPTCHA"
            res["erro"] = str(e)
            return _finalizar(res)

        try:
            tr0 = time.perf_counter()
            bruto = await receita.consultar(
                cpf, exercicio, data_para_url(data_br), token, proxy_url=proxy_url
            )
            res["etapas"]["receita"] = {
                "status": "OK",
                "http": 200,
                "via_proxy": bool(proxy_url),
                "duracao_ms": int((time.perf_counter() - tr0) * 1000),
            }
            break
        except CaptchaRejeitado as e:
            tentativas_captcha += 1
            if tentativas_captcha < max_rodadas:
                log.info("cpf mascarado: 403 — nova sessao de proxy + captcha (rodada %d)", tentativas_captcha + 1)
                continue
            res["status"] = "ERRO_CAPTCHA"
            res["erro"] = str(e)
            return _finalizar(res)
        except ReceitaErro as e:
            tentativas_captcha += 1
            if tentativas_captcha < max_rodadas and settings.proxy_url_template:
                log.info("erro de rede via proxy — rotacionando sessao (rodada %d)", tentativas_captcha + 1)
                continue
            res["status"] = "ERRO_RECEITA"
            res["erro"] = str(e)
            res["etapas"]["receita"] = {"status": "ERRO", "detalhe": str(e)}
            return _finalizar(res)

    # ---- 3) parse + classificacao
    consulta = parse_resposta(bruto, cpf, exercicio)
    res["consulta"] = consulta
    res["bruto"] = bruto
    if consulta["nome_contribuinte"] and not res["nome"]:
        res["nome"] = consulta["nome_contribuinte"]

    if consulta["classificacao"] == "NAO_ENCONTRADA":
        res["status"] = "NAO_ENCONTRADA"
    elif consulta["classificacao"] == "BLOQUEADO":
        res["status"] = "BLOQUEADO"
    else:
        res["status"] = "SUCESSO"
    return _finalizar(res)


# ---------------------------------------------------------------- batch


async def consultar_lote(
    entradas: list[dict],
    exercicio_entrada=None,
    concurrency: int | None = None,
) -> dict:
    """Processa lista sincronamente. entradas: [{cpf, data_nascimento?}, ...]."""
    exercicio = validar_exercicio(
        exercicio_entrada if exercicio_entrada not in (None, "") else settings.exercicio_padrao,
        settings.exercicio_padrao,
    )
    conc = min(max(1, concurrency or settings.receita_concurrency), 10)

    iniciado = datetime.now(timezone.utc).isoformat(timespec="seconds")
    t0 = time.perf_counter()

    sem = asyncio.Semaphore(conc)

    async def _um(item: dict, idx: int) -> dict:
        async with sem:
            r = await consultar_cpf(
                item["cpf"],
                exercicio_entrada=exercicio,
                data_nascimento_informada=item.get("data_nascimento"),
            )
            r["ordem"] = idx
            return r

    resultados = await asyncio.gather(*[_um(it, i) for i, it in enumerate(entradas)])
    resultados = sorted(resultados, key=lambda r: r["ordem"])
    for r in resultados:
        r.pop("ordem", None)

    por_status: dict[str, int] = {}
    por_classificacao: dict[str, int] = {}
    for r in resultados:
        por_status[r["status"]] = por_status.get(r["status"], 0) + 1
        c = (r.get("consulta") or {}).get("classificacao")
        if c:
            por_classificacao[c] = por_classificacao.get(c, 0) + 1

    return {
        "exercicio": str(exercicio) if exercicio else None,
        "iniciado_em": iniciado,
        "finalizado_em": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "duracao_segundos": round(time.perf_counter() - t0, 1),
        "resumo": {
            "total": len(resultados),
            "por_status": por_status,
            "por_classificacao": por_classificacao,
        },
        "resultados": resultados,
    }
