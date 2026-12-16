"""Utilitarios: CPF, datas, throttle e logging."""

import asyncio
import html
import logging
import random
import re
import time
from datetime import date

log = logging.getLogger("checker")

# ---------------------------------------------------------------- CPF


def normalizar_cpf(valor: str | None) -> str | None:
    """Normaliza e valida CPF (digitos verificadores). Retorna 11 digitos ou None."""
    if not valor:
        return None
    digitos = re.sub(r"\D", "", str(valor))
    if len(digitos) != 11 or len(set(digitos)) == 1:
        return None

    def dv(base: str) -> int:
        soma = sum(int(d) * p for d, p in zip(base, range(len(base) + 1, 1, -1)))
        r = (soma * 10) % 11
        return 0 if r >= 10 else r

    d1 = dv(digitos[:9])
    d2 = dv(digitos[:9] + str(d1))
    if digitos[9:] == f"{d1}{d2}":
        return digitos
    return None


def mascarar_cpf(cpf: str) -> str:
    """131.***.***-09 — para logs, sem expor o CPF completo."""
    if len(cpf) != 11:
        return "***"
    return f"{cpf[:3]}.***.***-{cpf[-2:]}"


# ---------------------------------------------------------------- datas

_RE_DATA = re.compile(r"^\d{8}$")


def normalizar_data(valor: str | None) -> str | None:
    """Aceita dd/mm/aaaa, dd-mm-aaaa, aaaa-mm-dd, ddmmaaaa -> 'dd/mm/aaaa' ou None.

    Separadores têm PRIORIDADE (dd/mm/aaaa é o formato canônico); o heuristic
    de 8 dígitos só vale quando não há separador (datas iniciadas com 19/20
    seriam ambíguas).
    """
    if not valor:
        return None
    v = re.sub(r"[\s.]", "", str(valor))
    try:
        if "/" in v or "-" in v:
            p = re.split(r"[/-]", v)
            if len(p) == 3:
                a, b, c = p
                if len(a) == 4:  # aaaa-mm-dd
                    d = date(int(a), int(b), int(c))
                else:  # dd/mm/aaaa
                    d = date(int(c), int(b), int(a))
            else:
                return None
        elif _RE_DATA.match(v):
            if v[:2] in ("19", "20"):
                d = date(int(v[:4]), int(v[4:6]), int(v[6:8]))
            else:
                d = date(int(v[4:]), int(v[2:4]), int(v[:2]))
        else:
            return None
    except ValueError:
        return None
    return d.strftime("%d/%m/%Y")


def data_para_url(data_br: str) -> str:
    """'dd/mm/aaaa' -> 'aaaammdd' (formato do path da consulta RFB)."""
    dd, mm, aaaa = data_br.split("/")
    return f"{aaaa}{mm}{dd}"


# ---------------------------------------------------------------- exercicios


def exercicios_validos() -> list[int]:
    ano_atual = date.today().year
    return list(range(ano_atual, 2007, -1))  # app gera ano corrente .. 2008


def validar_exercicio(valor, padrao: int) -> int | None:
    try:
        e = int(str(valor).strip().split(".")[0])
    except (TypeError, ValueError):
        return None
    validos = exercicios_validos()
    if e in validos:
        return e
    return None


# ---------------------------------------------------------------- throttle


class Throttle:
    """Limite global de concorrencia + intervalo minimo entre chamadas (com jitter)."""

    def __init__(self, concurrency: int, min_interval_s: float, jitter_s: float = 0.3):
        self._sem = asyncio.Semaphore(max(1, concurrency))
        self._lock = asyncio.Lock()
        self._interval = max(0.0, min_interval_s)
        self._jitter = jitter_s
        self._next_ok = 0.0

    async def __aenter__(self):
        await self._sem.acquire()
        delay = 0.0
        async with self._lock:
            now = time.monotonic()
            delay = max(0.0, self._next_ok - now)
            self._next_ok = (
                now + delay + self._interval + random.uniform(0, self._jitter)
            )
        if delay > 0:
            await asyncio.sleep(delay)
        return self

    async def __aexit__(self, *exc):
        self._sem.release()
        return False


# ---------------------------------------------------------------- textos


def unescape(texto) -> str | None:
    """A RFB devolve textos com entidades HTML (ex.: 'n&atilde;o'). Normaliza."""
    if texto is None:
        return None
    return html.unescape(str(texto)).strip()


def limpar_texto(texto) -> str | None:
    if texto is None:
        return None
    return str(texto).strip()


def log_resultado(cpf: str, status: str, detalhe: str = "", duracao_ms: int = 0):
    log.info("cpf=%s status=%s %s (%d ms)", mascarar_cpf(cpf), status, detalhe, duracao_ms)
