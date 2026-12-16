import os
import warnings, asyncio, json, logging, sys
warnings.filterwarnings("ignore")
logging.basicConfig(level=logging.INFO)
sys.path.insert(0, "/home/mk/ai-pen/checker-restituicao")
from app.browser_engine import BrowserWorker
from pathlib import Path
GEMINI = os.environ.get("GEMINI_API_KEY", "")

async def main():
    w = BrowserWorker(9, GEMINI, Path("/home/mk/ai-pen/checker-restituicao/.perfis_engine_teste"))
    r = await w.consultar("03480104436", "12051981", 2026)
    print("RESULTADO:", r.get("status"), r.get("erro") or "", "| http:", r.get("http"), flush=True)
    if r.get("body"):
        print("BODY:", r["body"][:400], flush=True)

asyncio.run(main())
