"""API Checker Restituicao IRPF — Receita Federal.

POST /v1/check       -> consulta 1 CPF (BDComp resolve a data de nascimento)
POST /v1/check/lote  -> processa lista de CPFs sincronamente
GET  /health         -> status/config
GET  /v1/exercicios  -> exercicios aceitos (ano corrente .. 2008)
"""

import asyncio
import logging
import secrets

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import bdcomp, captcha, receita
from .checker import consultar_cpf, consultar_lote
from .config import settings
from .schemas import BatchRequest, CheckRequest
from .util import exercicios_validos
from . import multiuser
from . import multiuser
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import random
import re

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("checker.api")

app = FastAPI(
    title="Checker Restituicao IRPF",
    version="1.0.0",
    description="Consulta automatica de restituicao (RFB) com data de nascimento via BDComp e captcha via 2captcha.",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)



@app.on_event("startup")
async def _startup():
    try:
        multiuser.db()
        admin_senha = multiuser.criar_admin_se_ausente()
        if admin_senha:
            log.warning("ADMIN criado: %s / %s (troque a senha!)",
                        settings.admin_user, admin_senha)
    except Exception as e:
        log.error("mongo indisponivel: %s", e)

    # consumidor local da fila (o head tambem processa)
    async def _consumidor_local():
        await asyncio.sleep(5)
        while True:
            try:
                itens = multiuser.claim_itens("head-local", n=3)
                if not itens:
                    multiuser.reseta_processando_zumbis()
                    await asyncio.sleep(15)
                    continue
                for item in itens:
                    from .checker import consultar_cpf
                    r = await consultar_cpf(item["cpf"],
                                            data_nascimento_informada=item.get("data_nascimento"),
                                            exercicio_entrada=str(item.get("exercicio") or 2026))
                    multiuser.salvar_resultado(item["id"], r, "head-local")
                    await asyncio.sleep(random.uniform(18, 32))
            except Exception:
                log.exception("consumidor local")
                await asyncio.sleep(10)

    if settings.local_worker:
        asyncio.create_task(_consumidor_local())

    if not settings.bdcomp_api_key:
        log.warning("BDCOMP_API_KEY vazia — consultas sem data_nascimento informada falharao")
    if not settings.twocaptcha_api_key:
        log.warning("TWOCAPTCHA_API_KEY vazia — consultas falharao em ERRO_CAPTCHA")
    log.info(
        "checker pronto | exercicio_padrao=%s | concorrencia_rfb=%s | intervalo_min=%sms",
        settings.exercicio_padrao,
        settings.receita_concurrency,
        settings.receita_min_interval_ms,
    )


# O dashboard vive EXCLUSIVAMENTE na Vercel (checker-rfb.vercel.app).
# O :8000 deste head e somente o backend para o proxy serverless.

# ============================ MULTIUSUARIO ============================

class AuthIn(BaseModel):
    usuario: str
    senha: str


class UsuarioIn(BaseModel):
    usuario: str
    senha: str
    papel: str = "user"


def _user_from_req(request: Request):
    return multiuser.auth(request.headers.get("x-token", ""))


@app.post("/api/auth/registrar")
def auth_registrar(body: AuthIn, request: Request):
    u = _user_from_req(request)
    if not u or u["papel"] != "admin":
        raise HTTPException(status_code=403,
                            detail="registro somente pelo admin (painel)")
    return multiuser.registrar(body.usuario.strip(), body.senha)


@app.post("/api/auth/login")
def auth_login(body: AuthIn):
    return multiuser.login(body.usuario.strip(), body.senha)


@app.get("/api/me")
def api_me(request: Request):
    u = _user_from_req(request)
    if not u:
        raise HTTPException(status_code=401, detail="token invalido")
    return u


class ListaIn(BaseModel):
    nome: str = "lista"
    exercicio: str | None = None
    itens: list[dict] = Field(default_factory=list)


@app.post("/api/listas")
def criar_lista(body: ListaIn, request: Request):
    u = _user_from_req(request)
    if not u:
        raise HTTPException(status_code=401, detail="token invalido")
    itens = []
    for it in body.itens[: settings.max_batch]:
        cpf = re.sub(r"\D", "", str(it.get("cpf", "")))
        if len(cpf) == 11:
            d = it.get("data_nascimento")
            e = it.get("exercicio")
            itens.append({"cpf": cpf,
                          **({"data_nascimento": d} if d else {}),
                          **({"exercicio": e} if e else {})})
    if not itens:
        raise HTTPException(status_code=422, detail="nenhum cpf valido")
    r = multiuser.criar_lista(u["usuario"], body.nome,
                              int(body.exercicio or settings.exercicio_padrao), itens)
    return r


@app.get("/api/listas")
def listar_listas(request: Request):
    u = _user_from_req(request)
    if not u:
        raise HTTPException(status_code=401, detail="token invalido")
    return multiuser.listar_listas(u["usuario"], u["papel"] == "admin")


@app.get("/api/listas/{lid}")
def detalhe_lista(lid: str, request: Request):
    u = _user_from_req(request)
    if not u:
        raise HTTPException(status_code=401, detail="token invalido")
    l = multiuser.obter_lista(lid, u["usuario"], u["papel"] == "admin")
    if not l:
        raise HTTPException(status_code=404, detail="lista nao encontrada")
    return {"id": str(l["_id"]), "nome": l["nome"], "usuario": l["usuario"],
            "total": l["total"], "processados": l.get("processados", 0),
            "status": l["status"],
            "resumo": multiuser.resumo_lista(l["_id"], u["usuario"], u["papel"] == "admin")}


@app.get("/api/listas/{lid}/itens")
def itens_lista(lid: str, request: Request, status: str = "", classificacao: str = "",
                lote: str = "", banco: str = "", valor_min: str = "",
                disp_de: str = "", disp_ate: str = "", q: str = "",
                limite: int = 500):
    u = _user_from_req(request)
    if not u:
        raise HTTPException(status_code=401, detail="token invalido")
    l = multiuser.obter_lista(lid, u["usuario"], u["papel"] == "admin")
    if not l:
        raise HTTPException(status_code=404, detail="lista nao encontrada")
    return multiuser.itens_da_lista(l["_id"], u["usuario"], u["papel"] == "admin",
                                    {k: v for k, v in locals().items()
                                     if k in ("status", "classificacao", "lote",
                                              "banco", "valor_min", "disp_de",
                                              "disp_ate", "q") and v},
                                    limite=min(limite, 2000))


@app.get("/api/stats")
def stats_gerais():
    return multiuser.stats_workers()


@app.get("/api/admin/usuarios")
def admin_usuarios(request: Request):
    u = _user_from_req(request)
    if not u or u["papel"] != "admin":
        raise HTTPException(status_code=403, detail="somente admin")
    return multiuser.listar_usuarios()


@app.post("/api/admin/usuarios")
def admin_criar_usuario(body: UsuarioIn, request: Request):
    u = _user_from_req(request)
    if not u or u["papel"] != "admin":
        raise HTTPException(status_code=403, detail="somente admin")
    return multiuser.registrar(body.usuario.strip(), body.senha, body.papel)


@app.delete("/api/admin/usuarios/{usuario}")
def admin_apagar_usuario(usuario: str, request: Request):
    u = _user_from_req(request)
    if not u or u["papel"] != "admin":
        raise HTTPException(status_code=403, detail="somente admin")
    return multiuser.apagar_usuario(usuario)


@app.get("/worker/stats")
def worker_stats():
    return multiuser.stats_workers()


@app.on_event("shutdown")
async def _shutdown():
    await bdcomp.fechar()
    await captcha.fechar()
    await receita.fechar()


async def _auth(request: Request):
    if not settings.api_key:
        return
    key = request.headers.get("x-api-key", "")
    if not secrets.compare_digest(key, settings.api_key):
        raise HTTPException(status_code=401, detail="x-api-key invalida")


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "exercicio_padrao": settings.exercicio_padrao,
        "bdcomp_configurado": bool(settings.bdcomp_api_key),
        "twocaptcha_configurado": bool(settings.twocaptcha_api_key),
        "limite_batch": settings.max_batch,
        "concorrencia_rfb": settings.receita_concurrency,
    }


@app.get("/v1/exercicios")
async def exercicios(_: None = Depends(_auth)):
    return {"exercicios": exercicios_validos()}


@app.post("/v1/check")
async def check(body: CheckRequest, _: None = Depends(_auth)):
    try:
        return await consultar_cpf(
            body.cpf,
            exercicio_entrada=body.exercicio,
            data_nascimento_informada=body.data_nascimento,
        )
    except Exception as e:  # rede fora, bug etc — nunca 500 cru
        log.exception("erro inesperado em /v1/check")
        return JSONResponse(
            status_code=200,
            content={
                "cpf": body.cpf,
                "status": "ERRO_INTERNO",
                "erro": f"{e.__class__.__name__}: {e}",
                "consulta": None,
            },
        )


@app.post("/v1/check/lote")
async def check_lote(body: BatchRequest, _: None = Depends(_auth)):
    entradas: list[dict] = [{"cpf": c} for c in body.cpfs]
    entradas += [it.model_dump() for it in body.itens]

    if not entradas:
        raise HTTPException(status_code=422, detail="Envie 'cpfs' (lista) e/ou 'itens'")
    if len(entradas) > settings.max_batch:
        raise HTTPException(
            status_code=422,
            detail=f"Lista com {len(entradas)} CPFs excede o limite ({settings.max_batch}). Divida em varias chamadas.",
        )
    try:
        return await consultar_lote(entradas, body.exercicio, body.concurrency)
    except asyncio.CancelledError:
        raise
    except httpx.HTTPError as e:
        log.exception("erro de rede em lote")
        raise HTTPException(status_code=502, detail=f"Falha de rede: {e.__class__.__name__}") from e
