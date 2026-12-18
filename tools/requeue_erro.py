"""Reenfileira itens 'erro' da fila (as falhas eram sistemicas: digitação,
date picker, 400 do WAF — todas corrigidas). Uso: python tools/requeue_erro.py
[filtro_cpf_prefixo]"""
import re
import sys
from datetime import datetime, timezone

from pymongo import MongoClient

env = open("/opt/checker-rfb/.env" if len(sys.argv) < 2 else sys.argv[1]).read()
uri = re.search(r"MONGO_URI=(.*)", env).group(1).strip().strip('"')
db = MongoClient(uri, serverSelectionTimeoutMS=8000)["checker_rfb"]

q = {"status": "erro",
     "erro": {"$in": [
         "cpf nao digitado",
         "date picker falhou",
         "sem token",
         "consulta nao capturada",
         "consulta nao capturada (2captcha)",
     ]}}
# 400 do WAF antigo + variantes do desafio: prefixo
q["$or"] = [
    {"erro": {"$regex": "^HTTP 400: Prezado"}},
    {"erro": {"$regex": "^HTTP_400"}},
    {"erro": {"$regex": "^data nao digitada"}},
    {"erro": {"$regex": "^date picker"}},
    {"erro": {"$regex": "^desafio"}},
]
if len(sys.argv) > 2:
    q["cpf"] = {"$regex": f"^{sys.argv[2]}"}

r = db.consultas.update_many(
    q,
    {"$set": {"status": "pendente", "tentativas": 0, "erro": None,
              "worker": None, "requeue_em": datetime.now(timezone.utc)}})
print(f"requeued: {r.modified_count}")
