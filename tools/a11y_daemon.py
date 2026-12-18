"""Daemon: garante o cookie hc_accessibility (hCaptcha a11y).

Loop: signup via curl (a cada ~8 min, respeitando o rate-limit) -> quando
aceito, poll do inbox mail.tm -> abre o link de login no camoufox
(.perfil_a11y) -> extrai os cookies hcaptcha.com -> salva a11y_cookies.json
(o engine injeta o cookie em todo run e o widget vira pass automatico).
"""
import asyncio
import random
import json
import re
import secrets
import sys
import time
from pathlib import Path

import curl_cffi.requests as cr

MAIL_API = "https://api.mail.tm"
OUT = Path("/home/mk/ai-pen/checker-restituicao/a11y_cookies.json")
PROXY_TPL = ("http://mikepss:yp1ILWWjqnqWGyquaxko_country-BR_hardsession-"
             "{s}@select.gmproxys.com:1000")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def mail_criar():
    nomes = ["carlos.mendes", "ana.oliveira", "rafa.santos", "juliana.costa",
             "pedro.lima", "fernanda.souza", "bruno.almeida", "camila.ribeiro"]
    for _ in range(4):
        doms = cr.get(MAIL_API + "/domains", timeout=15).json()["hydra:member"]
        if not doms:
            time.sleep(5)
            continue
        dom = doms[0]["domain"]
        login = (random.choice(nomes) + str(random.randint(100, 999))).replace(".", "")
        pw = "S" + secrets.token_hex(8) + "aA1"
        r = cr.post(MAIL_API + "/accounts", json={"address": f"{login}@{dom}",
                                                  "password": pw}, timeout=20)
        if r.status_code not in (200, 201):
            time.sleep(5)
            continue
        addr = r.json().get("address") or f"{login}@{dom}"
        time.sleep(2)
        tok = cr.post(MAIL_API + "/token", json={"address": addr, "password": pw},
                      timeout=20)
        if tok.status_code == 200:
            print("email:", addr, flush=True)
            return addr, tok.json()["token"]
        time.sleep(5)
    return None, None


def signup(addr):
    """Tenta o signup: primeiro via IP direto da box, depois via GMProxies.
    Rate-limit e por IP/subnet — dois peixes al mismo tempo.
    Contrato extraido do bundle do dashboard (main.cdc84498.js):
    body {email, country, token, ref, language, gclid, oppref, aws-token,
    azure-token} + header X-CSRF-Token."""
    ultimas = []
    body = {"email": addr, "country": None, "token": None, "ref": None,
            "language": "pt-BR", "gclid": "", "oppref": "",
            "aws-token": None, "azure-token": None}
    for rotulo, proxies in (
            ("direto", None),
            ("proxy", {"http": PROXY_TPL.format(s=secrets.token_hex(4)),
                       "https": PROXY_TPL.format(s=secrets.token_hex(4))})):
        try:
            r = cr.post("https://accounts.hcaptcha.com/accessibility/signup",
                        proxies=proxies, timeout=40, json=body,
                        headers={"Content-Type": "application/json",
                                 "X-CSRF-Token": "",
                                 "Origin": "https://dashboard.hcaptcha.com",
                                 "Referer": "https://dashboard.hcaptcha.com/signup?type=accessibility",
                                 "User-Agent": UA})
            print(f"signup[{rotulo}]:", r.status_code, r.text[:120], flush=True)
            if r.status_code == 429:
                ultimas.append(429)
                continue
            return r.status_code
        except Exception as e:
            print(f"signup[{rotulo}] exc:", str(e)[:90], flush=True)
    return ultimas[-1] if ultimas else 0


def mail_poll(token, max_s=300):
    fim = time.time() + max_s
    vistos = set()
    hdr = {"Authorization": "Bearer " + token}
    while time.time() < fim:
        try:
            r = cr.get(MAIL_API + "/messages", headers=hdr, timeout=15).json()
        except Exception:
            time.sleep(5)
            continue
        for m in r.get("hydra:member", []):
            mid = m.get("id")
            if mid in vistos:
                continue
            vistos.add(mid)
            if "hcaptcha" in str(m.get("from", {}).get("address", "")).lower() or \
                    "hcaptcha" in str(m.get("subject", "")).lower():
                det = cr.get(MAIL_API + "/messages/" + str(mid), headers=hdr,
                             timeout=15).json()
                corpo = det.get("text") or det.get("html") or ""
                links = [l for l in re.findall(r"https?://[^\s\"'<>\\]+", corpo)
                         if "hcaptcha" in l]
                return links
        time.sleep(6)
    return []


async def abrir_link(link):
    from camoufox.async_api import AsyncCamoufox
    perfil = "/home/mk/ai-pen/checker-restituicao/.perfil_a11y"
    async with AsyncCamoufox(headless=True, geoip=False, humanize=True,
                             persistent_context=True,
                             user_data_dir=perfil) as ctx:
        page = await ctx.new_page()
        await page.set_viewport_size({"width": 1366, "height": 900})
        await page.goto(link, timeout=60000, wait_until="domcontentloaded")
        await page.wait_for_timeout(9000)
        cookies = await ctx.cookies()
        hc = [c for c in cookies if "hcaptcha" in c.get("domain", "")]
        print("cookies hcaptcha:", len(hc), flush=True)
        for c in hc:
            print("  ", c.get("name"), "=", str(c.get("value"))[:40], flush=True)
        if any(c.get("name") == "hc_accessibility" for c in hc):
            OUT.write_text(json.dumps(hc, indent=1))
            print("SALVO:", OUT, flush=True)
            return True
        await page.screenshot(path="/tmp/a11y_daemon.png")
        return False


import random  # noqa: E402  (usado em mail_criar)


def main():
    addr, mtok = mail_criar()
    if not addr:
        print("sem email temporario", flush=True)
        sys.exit(1)
    prazo = time.time() + 3600 * 6
    while time.time() < prazo:
        try:
            st = signup(addr)
        except Exception as e:
            print("signup exc:", str(e)[:100], flush=True)
            st = 0
        if st == 429:
            print("429 — aguardando 8 min", flush=True)
            time.sleep(480)
            continue
        if st in (200, 201):
            break
        # 400/outra: pode ser validacao — tenta de novo mesmo assim
        time.sleep(300)
    links = mail_poll(mtok)
    print("links:", links[:1], flush=True)
    if not links:
        print("sem email do hcaptcha", flush=True)
        sys.exit(1)
    for link in links[:2]:
        ok = asyncio.run(abrir_link(link))
        if ok:
            return
    print("cookie nao obtido", flush=True)


if __name__ == "__main__":
    main()
