"""Daemon v2: cookie hc_accessibility (hCaptcha a11y) via browser.

O form de signup exige token P1 (passkey cunhado pelo widget passivo da
propria pagina) — so o browser cunha. O endpoint tem rate-limit ~1 req/
10min por IP: o daemon submete com espacamento de 10 min ate aceitar,
then poll do inbox mail.tm -> abre o link no MESMO browser -> cookies ->
salva a11y_cookies.json (o engine injeta em todo run).
"""
import asyncio
import json
import random
import re
import secrets
import sys
import time
from pathlib import Path

import curl_cffi.requests as cr

MAIL_API = "https://api.mail.tm"
OUT = Path("/home/mk/ai-pen/checker-restituicao/a11y_cookies.json")
PERFIL = "/home/mk/ai-pen/checker-restituicao/.perfil_a11y"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def mail_criar():
    nomes = ["carlos.mendes", "ana.oliveira", "rafa.santos", "juliana.costa",
             "pedro.lima", "fernanda.souza", "bruno.almeida", "camila.ribeiro"]
    for _ in range(4):
        try:
            doms = cr.get(MAIL_API + "/domains", timeout=15).json()["hydra:member"]
            if not doms:
                time.sleep(5)
                continue
            dom = doms[0]["domain"]
            login = (random.choice(nomes) +
                     str(random.randint(100, 999))).replace(".", "")
            pw = "S" + secrets.token_hex(8) + "aA1"
            r = cr.post(MAIL_API + "/accounts",
                        json={"address": f"{login}@{dom}", "password": pw},
                        timeout=20)
            if r.status_code not in (200, 201):
                time.sleep(5)
                continue
            addr = r.json().get("address") or f"{login}@{dom}"
            time.sleep(2)
            tok = cr.post(MAIL_API + "/token",
                          json={"address": addr, "password": pw}, timeout=20)
            if tok.status_code == 200:
                print("email:", addr, flush=True)
                return addr, tok.json()["token"]
            time.sleep(5)
        except Exception as e:
            print("mail exc:", str(e)[:80], flush=True)
            time.sleep(5)
    return None, None


def mail_poll(token, max_s=420):
    fim = time.time() + max_s
    vistos = set()
    hdr = {"Authorization": "Bearer " + token}
    while time.time() < fim:
        try:
            r = cr.get(MAIL_API + "/messages", headers=hdr, timeout=15).json()
        except Exception:
            time.sleep(6)
            continue
        for m in r.get("hydra:member", []):
            mid = m.get("id")
            if mid in vistos:
                continue
            vistos.add(mid)
            if "hcaptcha" in str(m.get("from", {}).get("address", "")).lower() \
                    or "hcaptcha" in str(m.get("subject", "")).lower():
                det = cr.get(MAIL_API + "/messages/" + str(mid), headers=hdr,
                             timeout=15).json()
                corpo = det.get("text") or det.get("html") or ""
                links = [l for l in re.findall(r"https?://[^\s\"'<>\\]+", corpo)
                         if "hcaptcha" in l]
                return links
        time.sleep(6)
    return []


async def fluxo_browser(addr, proxy_dict=None, proxies_curl=None):
    """Abre o signup, submete com espacamento 10min ate aceitar, e no 200
    polls o inbox e abre o link (mesmo browser = cookie)."""
    from camoufox.async_api import AsyncCamoufox
    kw = dict(headless=True, geoip=False, humanize=True,
              persistent_context=True, user_data_dir=PERFIL)
    if proxy_dict:
        kw["proxy"] = proxy_dict
    async with AsyncCamoufox(**kw) as ctx:
        page = await ctx.new_page()
        await page.set_viewport_size({"width": 1366, "height": 900})

        res_signup = []
        post_capture = {}

        def _on_resp(r):
            if "accessibility/signup" in r.url:
                res_signup.append(r.status)
                print("  RSP signup:", r.status, flush=True)

        def _on_req(r):
            if "accessibility/signup" in r.url and r.post_data:
                post_capture["body"] = r.post_data
                print("  REQ signup capturado:", str(r.post_data)[:70],
                      flush=True)

        def _on_fail(r):
            if "accessibility/signup" in r.url:
                print("  FAIL signup:", str(r.failure)[:60], flush=True)

        page.on("response", _on_resp)
        page.on("request", _on_req)
        page.on("requestfailed", _on_fail)

        await page.goto("https://dashboard.hcaptcha.com/signup?type=accessibility",
                        timeout=60000, wait_until="domcontentloaded")
        await page.wait_for_timeout(7000)
        inp = page.locator("input[type=email], input[name=email], input#email").first
        await inp.click(timeout=20000)
        await page.keyboard.insert_text(addr)
        await page.wait_for_timeout(900)

        for rodada in range(1, 13):
            res_signup.clear()
            loc = page.locator("button:has-text('Create Account')").first
            if await loc.count() == 0:
                print("botao sumiu — recarregando", flush=True)
                await page.reload(timeout=60000)
                await page.wait_for_timeout(7000)
                inp = page.locator("input[type=email]").first
                await inp.click(timeout=15000)
                await page.keyboard.insert_text(addr)
                await page.wait_for_timeout(800)
                loc = page.locator("button:has-text('Create Account')").first
            await loc.click(timeout=10000)
            print(f"submit {rodada} enviado", flush=True)
            for _ in range(20):
                await asyncio.sleep(1)
                if res_signup:
                    break
            st = res_signup[-1] if res_signup else None
            print(f"  resposta: {st}", flush=True)
            if st in (200, 201):
                break

            # v3.4: o POST vai via curl (o edge aceita o TLS do curl mas
            # resetta o do camoucat) com o body capturado (token P1 incluso)
            if post_capture.get("body"):
                try:
                    corpo = json.loads(post_capture["body"])
                except Exception:
                    corpo = None
                if corpo:
                    try:
                        r = cr.post(
                            "https://accounts.hcaptcha.com/accessibility/signup",
                            proxies=proxies_curl, timeout=30, json=corpo,
                            headers={"Content-Type": "application/json",
                                     "Origin": "https://dashboard.hcaptcha.com",
                                     "Referer": "https://dashboard.hcaptcha.com/signup?type=accessibility",
                                     "User-Agent": UA})
                        print("  CURL signup:", r.status_code, r.text[:130],
                              flush=True)
                        if r.status_code in (200, 201):
                            st = 200
                            break
                        if r.status_code == 429:
                            print("  429 — 10 min", flush=True)
                            await asyncio.sleep(600)
                            continue
                    except Exception as e:
                        print("  CURL exc:", str(e)[:90], flush=True)

            if st is None:
                print("  sem resposta — 90s", flush=True)
                await asyncio.sleep(90)
                continue
            print("  429/erro — proxima tentativa em 10 min", flush=True)
            await asyncio.sleep(600)

        else:
            print("signup nao aceitou em 12 rodadas", flush=True)
            return False

        print("signup aceito — aguardando email", flush=True)
        return True


async def abrir_link_e_salvar(link):
    from camoufox.async_api import AsyncCamoufox
    async with AsyncCamoufox(headless=True, geoip=False, humanize=True,
                             persistent_context=True,
                             user_data_dir=PERFIL) as ctx:
        page = await ctx.new_page()
        await page.set_viewport_size({"width": 1366, "height": 900})
        await page.goto(link, timeout=60000, wait_until="domcontentloaded")
        await page.wait_for_timeout(9000)
        cookies = await ctx.cookies()
        hc = [c for c in cookies if "hcaptcha" in c.get("domain", "")]
        for c in hc:
            print("cookie:", c.get("name"), "=", str(c.get("value"))[:36],
                  flush=True)
        if any(c.get("name") == "hc_accessibility" for c in hc):
            OUT.write_text(json.dumps(hc, indent=1))
            print("SALVO:", OUT, flush=True)
            return True
        await page.screenshot(path="/tmp/a11y_daemon2.png")
        return False


async def principal():
    addr, mtok = mail_criar()
    if not addr:
        print("sem email temporario", flush=True)
        return
    for ciclo in range(10):
        if ciclo % 2 == 0:
            proxy_dict = None
            print(f"== ciclo {ciclo}: IP direto da box", flush=True)
        else:
            s = secrets.token_hex(4)
            p = PROXY_TPL.format(s=s)
            proxy_dict = {"server": f"http://select.gmproxys.com:1000",
                          "username": "mikepss", "password": p}
            proxies_curl = {"http": p, "https": p}
            print(f"== ciclo {ciclo}: GMProxies sessao {s}", flush=True)
        ok = await fluxo_browser(addr, proxy_dict if ciclo % 2 else None,
                                 proxies_curl if ciclo % 2 else None)
        if ok:
            links = mail_poll(mtok)
            print("links:", links[:1], flush=True)
            if links:
                for link in links[:2]:
                    if await abrir_link_e_salvar(link):
                        return
            print("cookie nao obtido — novo ciclo", flush=True)


if __name__ == "__main__":
    asyncio.run(principal())
