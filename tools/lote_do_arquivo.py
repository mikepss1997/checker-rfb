#!/usr/bin/env python3
"""Lote a partir de arquivo: CPFs -> BDComp (datas, paralelo) -> checker API -> CSV.

Uso:
  python3 tools/lote_do_arquivo.py --arquivo cpfs.txt
  python3 tools/lote_do_arquivo.py --arquivo cpfs.csv --com-data --chunk 25
  python3 tools/lote_do_arquivo.csv (colunas: cpf[;data_nascimento])

Entrada aceita:
  - TXT: um CPF por linha
  - CSV/TXT com "cpf;data" ou "cpf,data" por linha (data opcional, dd/mm/aaaa)

O modo --com-data pre-resolve as datas no BDComp em paralelo (rapido) e envia
os itens completos para o lote (o motor browser nao espera BDComp serial).
CPFs sem registro no BDComp vao sem data (o checker tenta o BDComp na hora).
"""

import argparse
import csv
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

BDCOMP_URL = "https://bdcomp-api-production.up.railway.app/pessoas/consulta/"
BDCOMP_KEY = ""  # ou --bdcomp-key / env BDCOMP_API_KEY


def ler_entradas(path: str):
    """Retorna [(cpf, data_ou_None)] normalizados e sem duplicatas."""
    vistos = set()
    entradas = []
    for linha in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        linha = linha.strip()
        if not linha or linha.lower().startswith(("cpf", "documento")):
            continue
        partes = re.split(r"[;,|\t]", linha)
        cpf = re.sub(r"\D", "", partes[0]) if partes else ""
        data = partes[1].strip() if len(partes) > 1 and partes[1].strip() else None
        if len(cpf) == 11 and cpf not in vistos:
            vistos.add(cpf)
            entradas.append((cpf, data))
    return entradas


def pre_buscar_datas(cpfs: list[str], api_key: str, conc: int = 10):
    """BDComp em paralelo: {cpf: data_ddmmaaaa} (ausente = sem registro)."""
    datas = {}
    headers = {"x-api-key": api_key, "Content-Type": "application/json"}

    def um(cpf):
        try:
            r = httpx.post(BDCOMP_URL, json={"cpf": cpf}, headers=headers, timeout=20)
            res = (r.json().get("resultados") or [{}])[0]
            dt = res.get("DT_NASCIMENTO")
            if dt:
                p = re.split(r"[./]", dt.strip())
                if len(p) == 3:
                    datas[cpf] = f"{p[0]}/{p[1]}/{p[2]}"
        except Exception:
            pass

    with ThreadPoolExecutor(max_workers=conc) as ex:
        list(ex.map(um, cpfs))
    return datas


def main():
    ap = argparse.ArgumentParser(description="Lote de CPFs -> checker restituicao")
    ap.add_argument("--arquivo", required=True, help="TXT/CSV com os CPFs")
    ap.add_argument("--api", default="http://127.0.0.1:8737")
    ap.add_argument("--chunk", type=int, default=25, help="CPFs por chamada")
    ap.add_argument("--concurrency", type=int, default=1)
    ap.add_argument("--exercicio", default="2026")
    ap.add_argument("--com-data", action="store_true",
                    help="pre-resolver datas no BDComp (recomendado)")
    ap.add_argument("--bdcomp-key", default=BDCOMP_KEY)
    ap.add_argument("--pausa-chunk", type=float, default=120.0,
                    help="segundos entre chunks (protege o score no hCaptcha)")
    ap.add_argument("--saida", default="resultado_lote")
    args = ap.parse_args()

    key = args.bdcomp_key or __import__("os").environ.get("BDCOMP_API_KEY", "")
    entradas = ler_entradas(args.arquivo)
    if not entradas:
        print("nenhum CPF valido no arquivo")
        sys.exit(1)
    print(f"{len(entradas)} CPFs carregados")

    itens = []
    if args.com_data:
        if not key:
            print("--com-data exige --bdcomp-key ou env BDCOMP_API_KEY")
            sys.exit(1)
        t0 = time.time()
        datas = pre_buscar_datas([c for c, _ in entradas], key)
        print(f"BDComp: {len(datas)}/{len(entradas)} datas em {time.time()-t0:.0f}s")
        for cpf, data_arq in entradas:
            data = data_arq or datas.get(cpf)
            itens.append({"cpf": cpf, **({"data_nascimento": data} if data else {})})
    else:
        itens = [{"cpf": c} for c, _ in entradas]

    todos = []
    for i in range(0, len(itens), args.chunk):
        chunk = itens[i:i + args.chunk]
        print(f"== chunk {i // args.chunk + 1} ({len(chunk)} CPFs) ==", flush=True)
        try:
            r = httpx.post(
                f"{args.api}/v1/check/lote",
                json={"itens": chunk, "exercicio": args.exercicio,
                      "concurrency": args.concurrency},
                timeout=1800.0,
            )
            d = r.json()
            todos.extend(d.get("resultados", []))
            print("   resumo:", json.dumps(d.get("resumo"), ensure_ascii=False))
        except Exception as e:
            print("   falha no chunk:", str(e)[:120])
        if i + args.chunk < len(itens):
            print(f"   pausa {args.pausa_chunk:.0f}s", flush=True)
            time.sleep(args.pausa_chunk)

    # CSV
    saida_csv = f"{args.saida}.csv"
    with open(saida_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["cpf", "status", "classificacao", "nome", "exercicio",
                    "lote", "data_disponibilidade", "situacao", "valor_corrigido",
                    "banco", "agencia", "conta", "chave_pix", "erro"])
        for r in todos:
            c = r.get("consulta") or {}
            rest = c.get("restituicao") or {}
            db = c.get("dados_bancarios") or {}
            w.writerow([r.get("cpf"), r.get("status"), c.get("classificacao"),
                        c.get("nome_contribuinte"), c.get("exercicio"),
                        rest.get("lote"), rest.get("data_disponibilidade"),
                        (rest.get("situacao") or "").replace("\n", " ")[:120],
                        c.get("valor_corrigido"), db.get("banco"), db.get("agencia"),
                        db.get("conta"), db.get("chavePix"), r.get("erro") or ""])
    json.dump({"resultados": todos}, open(f"{args.saida}.json", "w"),
              ensure_ascii=False, default=str)
    print(f"OK: {len(todos)} resultados -> {saida_csv} + {args.saida}.json")


if __name__ == "__main__":
    main()
