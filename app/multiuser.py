"""Camada multiusuário no MongoDB (db `checker_rfb`).

Coleções:
  usuarios   — {usuario, senha_hash, papel: admin|user, token, token_exp, criado}
  listas     — {usuario, nome, exercicio, criado, total, processados, status}
  consultas  — {lista_id, usuario, cpf, data_nascimento, exercicio, status
                (pendente|processando|concluido|erro), classificacao, situacao,
                resultado_raw, lote, data_disp, data_disp_iso, valor_corrigido,
                banco, agencia, conta, chave_pix, nome, erro, worker, processado_em}
"""

import hashlib
import os
import secrets
import time
from datetime import datetime, timedelta, timezone

import re

from pymongo import MongoClient, ASCENDING, ReturnDocument  # noqa

from .config import settings

MONGO_URI = os.environ.get("MONGO_URI") or settings.mongo_uri
DB = os.environ.get("MONGO_DB") or settings.mongo_db

_client: MongoClient = None
_db = None


def db():
    global _client, _db
    if _db is None:
        _client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=20000)
        _db = _client[DB]
        _db.usuarios.create_index([("usuario", ASCENDING)], unique=True)
        _db.usuarios.create_index([("token", ASCENDING)])
        _db.consultas.create_index([("lista_id", ASCENDING), ("status", ASCENDING)])
        _db.consultas.create_index([("usuario", ASCENDING), ("classificacao", ASCENDING)])
        _db.consultas.create_index([("cpf", ASCENDING)])
        _db.listas.create_index([("usuario", ASCENDING)])
    return _db


def _hash(senha: str, salt: str = "") -> str:
    return hashlib.sha256(f"{salt}::{senha}".encode()).hexdigest()


def _agora():
    return datetime.now(timezone.utc)


# ------------------------------------------------------------ usuarios

def criar_admin_se_ausente():
    u = os.environ.get("ADMIN_USER", "admin")
    s = os.environ.get("ADMIN_SENHA", secrets.token_hex(6))
    if not db().usuarios.find_one({"usuario": u}):
        db().usuarios.insert_one({"usuario": u, "senha_hash": _hash(s),
                                  "papel": "admin", "criado": _agora(),
                                  "token": None, "token_exp": None})
        return s
    return None


def registrar(usuario: str, senha: str, papel: str = "user") -> dict:
    if db().usuarios.find_one({"usuario": usuario}):
        return {"ok": False, "erro": "usuario ja existe"}
    db().usuarios.insert_one({"usuario": usuario, "senha_hash": _hash(senha),
                              "papel": papel, "criado": _agora(),
                              "token": None, "token_exp": None})
    return login(usuario, senha)


def login(usuario: str, senha: str) -> dict:
    u = db().usuarios.find_one({"usuario": usuario})
    if not u or u["senha_hash"] != _hash(senha):
        return {"ok": False, "erro": "credenciais invalidas"}
    token = secrets.token_hex(24)
    exp = datetime.utcnow() + timedelta(days=30)
    db().usuarios.update_one({"_id": u["_id"]},
                             {"$set": {"token": token, "token_exp": exp}})
    return {"ok": True, "token": token, "papel": u["papel"], "usuario": usuario}


def auth(token: str) -> dict | None:
    if not token:
        return None
    u = db().usuarios.find_one({"token": token})
    if not u:
        return None
    exp = u.get("token_exp")
    if exp:
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp < _agora():
            return None
    return {"usuario": u["usuario"], "papel": u.get("papel", "user")}


def apagar_usuario(usuario: str) -> dict:
    """Remove o usuario e as listas/consultas dele. O admin principal
    (o do env ADMIN_USER) nao pode ser apagado."""
    admin_principal = os.environ.get("ADMIN_USER", "admin")
    if usuario == admin_principal:
        return {"ok": False, "erro": "o admin principal nao pode ser apagado"}
    if not db().usuarios.find_one({"usuario": usuario}):
        return {"ok": False, "erro": "usuario nao existe"}
    listas_ids = [l["_id"] for l in db().listas.find({"usuario": usuario}, {"_id": 1})]
    if listas_ids:
        db().consultas.delete_many({"lista_id": {"$in": listas_ids}})
        db().listas.delete_many({"usuario": usuario})
    db().usuarios.delete_one({"usuario": usuario})
    return {"ok": True}


def listar_usuarios() -> list[dict]:
    out = []
    for x in db().usuarios.find({}, {"senha_hash": 0}).sort("criado", 1):
        out.append({"usuario": x["usuario"], "papel": x.get("papel", "user"),
                    "criado": str(x.get("criado"))[:19],
                    "token_ativo": bool(x.get("token"))})
    return out


# ------------------------------------------------------------ listas

def criar_lista(usuario: str, nome: str, exercicio: int, itens: list[dict]) -> dict:
    """itens: [{cpf, data_nascimento?}]. Cria a lista + consultas pendentes."""
    lid = db().listas.insert_one({
        "usuario": usuario, "nome": nome, "exercicio": exercicio,
        "criado": _agora(), "total": len(itens), "processados": 0,
        "status": "ativa",
    }).inserted_id
    docs = []
    for it in itens:
        docs.append({
            "lista_id": lid, "usuario": usuario, "cpf": it["cpf"],
            "data_nascimento": it.get("data_nascimento"),
            "exercicio": it.get("exercicio") or exercicio, "status": "pendente",
            "classificacao": None, "situacao": None, "resultado_raw": None,
            "lote": None, "data_disp": None, "data_disp_iso": None,
            "valor_corrigido": None, "banco": None, "agencia": None,
            "conta": None, "chave_pix": None, "nome": None, "erro": None,
            "worker": None, "processado_em": None,
        })
    if docs:
        db().consultas.insert_many(docs)
    return {"ok": True, "lista_id": str(lid), "total": len(itens)}


def listar_listas(usuario: str, admin: bool):
    q = {} if admin else {"usuario": usuario}
    out = []
    for l in db().listas.find(q).sort("criado", -1).limit(200):
        out.append({"id": str(l["_id"]), "usuario": l["usuario"], "nome": l["nome"],
                    "exercicio": l.get("exercicio"), "total": l["total"],
                    "processados": l.get("processados", 0), "status": l["status"],
                    "criado": str(l["criado"])[:19]})
    return out


def obter_lista(lid, usuario: str, admin: bool):
    from bson import ObjectId
    l = db().listas.find_one({"_id": ObjectId(lid)})
    if not l:
        return None
    if not admin and l["usuario"] != usuario:
        return None
    return l


def itens_da_lista(lid, usuario: str, admin: bool, filtros: dict, limite: int = 500):
    from bson import ObjectId
    q: dict = {"lista_id": ObjectId(lid)}
    if not admin:
        q["usuario"] = usuario
    f = filtros or {}
    if f.get("status"):
        q["status"] = f["status"]
    if f.get("classificacao"):
        q["classificacao"] = f["classificacao"]
    if f.get("lote"):
        q["lote"] = f["lote"]
    if f.get("exercicio"):
        try:
            q["exercicio"] = int(str(f["exercicio"]).split(".")[0])
        except ValueError:
            pass
    if f.get("banco"):
        q["banco"] = {"$regex": re.escape(f["banco"]), "$options": "i"}
    if f.get("q"):
        rx = {"$regex": re.escape(f["q"]), "$options": "i"}
        q["$or"] = [{"cpf": rx}, {"nome": rx}]
    if f.get("valor_min"):
        try:
            q["valor_corrigido"] = {"$gte": float(f["valor_min"])}
        except ValueError:
            pass
    disp = {}
    if f.get("disp_de"):
        disp["$gte"] = f["disp_de"]
    if f.get("disp_ate"):
        disp["$lte"] = f["disp_ate"]
    if disp:
        q["data_disp_iso"] = disp
    out = []
    for c in db().consultas.find(q).sort("_id", 1).limit(limite):
        out.append({
            "id": str(c["_id"]), "cpf": c["cpf"], "status": c["status"],
            "exercicio": c.get("exercicio"),
            "classificacao": c.get("classificacao"), "nome": c.get("nome"),
            "lote": c.get("lote"), "data_disp": c.get("data_disp"),
            "situacao": (c.get("situacao") or "")[:200],
            "valor_corrigido": c.get("valor_corrigido"),
            "banco": c.get("banco"), "agencia": c.get("agencia"),
            "conta": c.get("conta"), "chave_pix": c.get("chave_pix"),
            "erro": c.get("erro"),
        })
    return out


def resumo_lista(lid, usuario: str, admin: bool):
    from bson import ObjectId
    q = {"lista_id": ObjectId(lid)}
    if not admin:
        q["usuario"] = usuario
    por_status = {}
    por_class = {}
    for c in db().consultas.find(q, {"status": 1, "classificacao": 1}):
        por_status[c["status"]] = por_status.get(c["status"], 0) + 1
        if c.get("classificacao"):
            por_class[c["classificacao"]] = por_class.get(c["classificacao"], 0) + 1
    return {"por_status": por_status, "por_classificacao": por_class}


def concluir_lista_se_pronto(lid):
    pend = db().consultas.count_documents({"lista_id": lid,
                                           "status": {"$in": ["pendente", "processando"]}})
    if pend == 0:
        db().listas.update_one({"_id": lid}, {"$set": {"status": "concluida"}})


def reseta_erros_para_retry(tentativas_max: int = 5):
    """Itens com erro voltam a pendente (ate N tentativas) — auto-recuperacao.
    Exclui os terminais de dados (sem data no BDComp: retentar e perda de
    tempo — o resultado e sempre o mesmo)."""
    db().consultas.update_many(
        {"status": "erro", "tentativas": {"$lt": tentativas_max},
         "erro": {"$not": re.compile("sem data|BDComp|nao retornou data", re.I)}},
        {"$inc": {"tentativas": 1}, "$set": {"status": "pendente", "erro": None}})


def reseta_processando_zumbis(minutos: int = 20):
    limite = _agora() - timedelta(minutes=minutos)
    db().consultas.update_many(
        {"status": "processando", "claimed_at": {"$lt": limite}},
        {"$set": {"status": "pendente"}})


# ------------------------------------------------------------ workers (queue)

def claim_itens(worker: str, n: int = 5) -> list[dict]:
    """Puxa itens pendentes atomicamente (um por um, ate n)."""
    out = []
    for _ in range(n):
        c = db().consultas.find_one_and_update(
            {"status": "pendente"},
            {"$set": {"status": "processando", "worker": worker,
                      "claimed_at": _agora()}},
            sort=[("_id", 1)],
            return_document=ReturnDocument.AFTER,
        )
        if not c:
            break
        out.append({"id": str(c["_id"]), "cpf": c["cpf"],
                    "data_nascimento": c.get("data_nascimento"),
                    "exercicio": c.get("exercicio")})
    return out


def salvar_resultado(item_id: str, resultado: dict, worker: str):
    from bson import ObjectId
    c = db().consultas.find_one({"_id": ObjectId(item_id)})
    if not c:
        return
    consulta = resultado.get("consulta") or {}
    rest = consulta.get("restituicao") or {}
    disp = rest.get("data_disponibilidade")
    disp_iso = None
    if disp:
        p = re.split(r"[./]", disp)
        if len(p) == 3:
            disp_iso = f"{p[2]}-{p[1]}-{p[0]}"
    db().consultas.update_one({"_id": c["_id"]}, {"$set": {
        "status": "concluido" if resultado.get("status") == "SUCESSO" else "erro",
        "classificacao": consulta.get("classificacao"),
        "situacao": consulta.get("situacao"),
        "resultado_raw": consulta.get("resultado"),
        "lote": rest.get("lote"),
        "data_disp": disp,
        "data_disp_iso": disp_iso,
        "valor_corrigido": consulta.get("valor_corrigido"),
        "valor_original": consulta.get("valor_original"),
        "banco": (consulta.get("dados_bancarios") or {}).get("banco"),
        "agencia": (consulta.get("dados_bancarios") or {}).get("agencia"),
        "conta": (consulta.get("dados_bancarios") or {}).get("conta"),
        "chave_pix": (consulta.get("dados_bancarios") or {}).get("chavePix"),
        "nome": consulta.get("nome_contribuinte"),
        "erro": resultado.get("erro"),
        "worker": worker,
        "processado_em": _agora(),
        "bruto": resultado.get("bruto"),
    }}, upsert=False)
    if resultado.get("status") not in ("SUCESSO",):
        db().consultas.update_one({"_id": c["_id"]}, {"$inc": {"tentativas": 1}})
    db().listas.update_one({"_id": c["lista_id"]}, {"$inc": {"processados": 1}})
    concluir_lista_se_pronto(c["lista_id"])


def stats_workers():
    agora = _agora()
    ativos = db().consultas.count_documents({"status": "processando"})
    pend = db().consultas.count_documents({"status": "pendente"})
    return {"pendentes": pend, "processando": ativos}

