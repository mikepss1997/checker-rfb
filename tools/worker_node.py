"""Worker node: consome itens da fila no Mongo e consulta via motor browser.

Roda em cada node Vultr (e localmente). Loop: claim -> consultar -> salvar.
Variaveis: MONGO_URI, MONGO_DB, GEMINI_API_KEY, BD_COMP_KEY (opcional),
           WORKER_ID, MAX_CONSULTAS (0 = infinito)
"""

import asyncio
import logging
import os
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

# .env do repo: o worker pode ser lancado sem export manual (nohup/cron)
from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent / ".env")

from app import multiuser
from app.bdcomp import buscar as bdcomp_buscar
from app.browser_engine import BrowserWorker
from app.util import normalizar_data

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("worker")

GEMINI = os.environ.get("GEMINI_API_KEY", "")
BD_KEY = os.environ.get("BDCOMP_API_KEY", "")
WORKER_ID = os.environ.get("WORKER_ID", f"node-{os.getpid()}")
PACING = float(os.environ.get("PACING_S", "25"))
MAX_ITENS = int(os.environ.get("MAX_CONSULTAS", "0"))


def import_bdcomp_key():
    os.environ.setdefault("BDCOMP_API_KEY", BD_KEY)


async def processar_item(worker: BrowserWorker, item: dict) -> dict:
    cpf = item["cpf"]
    data_br = None
    if item.get("data_nascimento"):
        data_br = normalizar_data(item["data_nascimento"])
    if not data_br:
        try:
            bd = await bdcomp_buscar(cpf)
            if bd["status"] == "OK":
                data_br = bd["data_nascimento"]
        except Exception as e:
            log.warning("bdcomp falhou %s: %s", cpf, str(e)[:80])
    if not data_br:
        return {"status": "SEM_DATA_NASCIMENTO",
                "erro": "sem data (BDComp sem registro)",
                "consulta": None, "bruto": None}
    exercicio = int(item.get("exercicio") or 2026)
    return await worker.consultar(cpf, data_br, exercicio)


async def main():
    multiuser.db()
    import_bdcomp_key()
    worker = BrowserWorker(0, GEMINI, Path(".perfis_worker"),
                           proxy_template=os.environ.get("PROXY_URL_TEMPLATE", ""))
    log.info("worker %s no ar (pacing %.0fs)", WORKER_ID, PACING)
    processadas = 0
    while MAX_ITENS == 0 or processadas < MAX_ITENS:
        # 1 item por vez: itens segurados por horas viram alvo do reset de
        # zumbis de outros workers (ping-pong eterno de "processando")
        itens = multiuser.claim_itens(WORKER_ID, n=1)
        if not itens:
            multiuser.reseta_processando_zumbis()
            multiuser.reseta_erros_para_retry(tentativas_max=5)
            await asyncio.sleep(15)
            continue
        for item in itens:
            t0 = time.time()
            try:
                resultado = await processar_item(worker, item)
            except Exception as e:
                log.exception("falha %s", item["cpf"])
                resultado = {"status": "ERRO_BROWSER", "erro": str(e)[:200],
                             "consulta": None, "bruto": None}
            multiuser.salvar_resultado(item["id"], resultado, WORKER_ID)
            processadas += 1
            log.info("%s -> %s (%.0fs) | total %d", item["cpf"],
                     resultado.get("status"), time.time() - t0, processadas)
            await asyncio.sleep(PACING * random.uniform(0.8, 1.2))
    log.info("worker finalizado (%d consultas)", processadas)


if __name__ == "__main__":
    asyncio.run(main())
