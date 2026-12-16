import os
"""ENGINE GEMINI: hcaptcha-challenger AgentV resolve TUDO (grids, select, drag)
dentro do app real. Doctrine-clean + digitacao verificada + captura via route.
"""

import asyncio
import json
import random
import re
import secrets
import subprocess
import time
from pathlib import Path

from curl_cffi import requests as cr
from camoucore.camoucat.async_api import AsyncCamoufox as Camoufox
from hcaptcha_challenger import AgentV, AgentConfig
from hcaptcha_challenger.models import ChallengeSignal

APP = "https://www.restituicao.receita.fazenda.gov.br/"
CPF = "03480104436"
NASC = "12051981"
GEMINI = os.environ.get("GEMINI_API_KEY", "")

PERFIL_BASE = Path("/home/mk/ai-pen/checker-restituicao/.perfis_gem")
PERFIL_BASE.mkdir(parents=True, exist_ok=True)
BRIDGE_PORT = 18110
MOUSE_POS = (40, 40)
capturadas = []


def nova_sessao():
    for _ in range(8):
        s = secrets.token_hex(4)
        url = (f"socks5://mikepss:yp1ILWWjqnqWGyquaxko_country-BR_hardsession-{s}"
               "@select.gmproxys.com:1002")
        try:
            r = cr.get("https://api.ipify.org", proxy=url, timeout=25, impersonate="chrome131")
            if r.status_code == 200 and len(r.text.strip()) > 6:
                return s, r.text.strip()
        except Exception:
            continue
    raise RuntimeError("sem proxy vivo")


async def bezier(page, tx, ty):
    global MOUSE_POS
    sx, sy = MOUSE_POS
    dist = ((tx - sx) ** 2 + (ty - sy) ** 2) ** 0.5
    if dist < 2:
        return
    passos = max(10, min(50, int(dist / 9)))
    cx1 = sx + (tx - sx) * random.uniform(0.2, 0.5) + random.uniform(-30, 30)
    cy1 = sy + (ty - sy) * random.uniform(0.0, 0.3) + random.uniform(-30, 30)
    cx2 = sx + (tx - sx) * random.uniform(0.6, 0.9) + random.uniform(-20, 20)
    cy2 = sy + (ty - sy) * random.uniform(0.6, 0.95) + random.uniform(-20, 20)
    for i in range(1, passos + 1):
        t = i / passos
        te = t * t * (3 - 2 * t)
        x = (1 - te) ** 3 * sx + 3 * (1 - te) ** 2 * te * cx1 + 3 * (1 - te) * te ** 2 * cx2 + te ** 3 * tx
        y = (1 - te) ** 3 * sy + 3 * (1 - te) ** 2 * te * cy1 + 3 * (1 - te) * te ** 2 * cy2 + te ** 3 * ty
        await page.mouse.move(x + random.uniform(-1.5, 1.5), y + random.uniform(-1.5, 1.5))
        await asyncio.sleep(random.uniform(0.004, 0.016))
    await page.mouse.move(tx, ty)
    MOUSE_POS = (tx, ty)


async def click(page, x=None, y=None, el=None):
    if el is not None:
        bb = await el.bounding_box()
        x = bb["x"] + bb["width"] / 2 + random.uniform(-3, 3)
        y = bb["y"] + bb["height"] / 2 + random.uniform(-3, 3)
    await bezier(page, x, y)
    await asyncio.sleep(random.uniform(0.06, 0.18))
    await page.mouse.down()
    await asyncio.sleep(random.uniform(0.04, 0.12))
    await page.mouse.up()


async def input_ativo(page):
    try:
        return await asyncio.wait_for(_input_ativo_eval(page), timeout=10)
    except Exception:
        return {"val": None, "ok": False}


async def _input_ativo_eval(page):
    return await page.evaluate(
        """() => {
            const e = document.activeElement;
            if (e && e.tagName === 'INPUT' && e.classList.contains('flt-text-editing')) {
                return {val: e.value, ok: true};
            }
            const el = document.querySelector('input.flt-text-editing');
            return {val: el ? el.value : null, ok: false};
        }""")


def _digitos(v):
    return "".join(c for c in (v or "") if c.isdigit())


async def digitar_verificado(page, x, y, texto_digitos, max_tent=3):
    for tent in range(1, max_tent + 1):
        await page.mouse.click(x, y)
        focou = False
        for _ in range(24):
            if (await input_ativo(page))["ok"]:
                focou = True
                break
            await asyncio.sleep(0.25)
        await asyncio.sleep(random.uniform(0.5, 0.9))
        await page.keyboard.press("Control+a")
        await page.keyboard.press("Delete")
        await asyncio.sleep(0.3)
        ok_total = True
        for ch in texto_digitos:
            avancou = False
            for _t2 in range(3):
                antes = len(_digitos((await input_ativo(page))["val"]))
                await page.keyboard.press(ch)
                await asyncio.sleep(random.uniform(0.18, 0.3))
                depois = len(_digitos((await input_ativo(page))["val"]))
                if depois == antes + 1:
                    avancou = True
                    break
            if not avancou:
                ok_total = False
                break
        val = (await input_ativo(page))["val"] or ""
        digitos = _digitos(val)
        print(f"   field '{val}' ({len(digitos)} digitos)", flush=True)
        if ok_total and digitos == texto_digitos:
            return True
        await page.keyboard.press("Control+a")
        await page.keyboard.press("Delete")
        await asyncio.sleep(0.4)
    return False


async def overlay_fechado(page):
    for _ in range(24):
        aberto = False
        for f in page.frames:
            if "newassets.hcaptcha.com" in f.url:
                try:
                    if await f.locator(".challenge-view").count() > 0:
                        aberto = True
                        break
                except Exception:
                    pass
        if not aberto:
            return True
        await asyncio.sleep(0.5)
    return False


async def rodar(tentativa):
    global MOUSE_POS
    MOUSE_POS = (40, 40)
    capturadas.clear()
    sessao, ip = nova_sessao()
    print(f"===== TENTATIVA {tentativa} | IP {ip} =====", flush=True)

    bridge = subprocess.Popen(
        ["/home/mk/ai-pen/checker-restituicao/.venv/bin/python",
         "/home/mk/ai-pen/checker-restituicao/tools/bridge_socks.py",
         str(BRIDGE_PORT), "mikepss",
         f"yp1ILWWjqnqWGyquaxko_country-BR_hardsession-{sessao}"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    await asyncio.sleep(2)
    try:
        async with Camoufox(headless=True, geoip=False, humanize=True,
                            persistent_context=True,
                            user_data_dir=str(PERFIL_BASE / f"p{tentativa}"),
                            proxy={"server": f"http://127.0.0.1:{BRIDGE_PORT}"}) as ctx:
            page = await ctx.new_page()
            await page.set_viewport_size({"width": 1366, "height": 900})

            async def route_handler(route):
                u = route.request.url
                if "checkcaptcha" in u:
                    try:
                        resp = await route.fetch()
                        m = re.search(r'"generated_pass_UUID"\s*:\s*"([^"]+)"', resp.text())
                        if m:
                            capturadas.append({"tipo": "token", "token": m.group(1)})
                            print("   TOKEN capturado da rede!", flush=True)
                        await route.fulfill(response=resp)
                        return
                    except Exception:
                        pass
                if "consulta-restituicao/" in u:
                    try:
                        resp = await route.fetch()
                        capturadas.append({"tipo": "consulta", "status": resp.status,
                                           "body": resp.text()})
                        await route.fulfill(response=resp)
                        return
                    except Exception:
                        pass
                await route.continue_()

            await ctx.route("**/*", route_handler)

            for _g in range(3):
                try:
                    await page.goto(APP, timeout=90000, wait_until="domcontentloaded")
                    break
                except Exception as e:
                    print(f"   goto retry ({str(e)[:40]})", flush=True)
                    await asyncio.sleep(3)
            await page.wait_for_selector("flutter-view", timeout=40000, state="attached")
            await page.wait_for_timeout(random.randint(9000, 14000))
            for _ in range(random.randint(2, 4)):
                await bezier(page, random.randint(400, 1000), random.randint(150, 500))
                await asyncio.sleep(random.uniform(0.4, 1.0))

            ok_cpf = await digitar_verificado(page, 683, 160, CPF)
            await asyncio.sleep(random.uniform(0.8, 1.5))
            ok_data = await digitar_verificado(page, 683, 244, NASC)
            await asyncio.sleep(random.uniform(1.2, 2.2))
            if not (ok_cpf and ok_data):
                print("   digitacao falhou", flush=True)
                return

            config = AgentConfig(
                GEMINI_API_KEY=GEMINI,
                CHALLENGE_CLASSIFIER_MODEL="gemini-3.5-flash-lite",
                IMAGE_CLASSIFIER_MODEL="gemini-3.5-flash-lite",
                SPATIAL_POINT_REASONER_MODEL="gemini-3.5-flash-lite",
                SPATIAL_PATH_REASONER_MODEL="gemini-3.5-flash-lite",
                EXECUTION_TIMEOUT=300,
                RESPONSE_TIMEOUT=120,
            )
            agent = AgentV(page=page, agent_config=config)

            # monkey-patch: captura resiliente a transicao de pagina do desafio
            orig_capture = agent.robotic_arm._capture_spatial_mapping

            async def capture_resiliente(frame_challenge, cache_key, crumb_id):
                deadline = time.time() + 180
                ultimo = None
                while time.time() < deadline:
                    try:
                        return await orig_capture(frame_challenge, cache_key, crumb_id)
                    except Exception as e:
                        ultimo = e
                        if any(c["tipo"] == "token" for c in capturadas):
                            raise
                        # frame pode ter sido recriado (nova pagina/novo desafio)
                        try:
                            novo = await agent.robotic_arm.get_challenge_frame_locator()
                            if novo is not None:
                                frame_challenge = novo
                        except Exception:
                            pass
                        await asyncio.sleep(2)
                raise ultimo

            agent.robotic_arm._capture_spatial_mapping = capture_resiliente

            await agent.robotic_arm.click_checkbox()
            print("   checkbox via agent", flush=True)

            signal = await agent.wait_for_challenge()
            print("   signal:", signal, flush=True)

            token_rede = [c for c in capturadas if c["tipo"] == "token"]
            if signal != ChallengeSignal.SUCCESS and not token_rede:
                await page.screenshot(path=f"/tmp/opencode/pg_t{tentativa}.png")
                return

            await overlay_fechado(page)
            await asyncio.sleep(random.uniform(3.0, 5.0))

            antes = len([c for c in capturadas if c["tipo"] == "consulta"])
            await click(page, x=683, y=508)
            print("CONSULTAR clicado", flush=True)
            for _ in range(60):
                await asyncio.sleep(1)
                if len([c for c in capturadas if c["tipo"] == "consulta"]) > antes:
                    break
            novas = [c for c in capturadas if c["tipo"] == "consulta"][antes:]
            if novas:
                for r in novas:
                    print(">>> VEREDITO HTTP", r["status"], flush=True)
                    print("    BODY:", r["body"][:700], flush=True)
            else:
                print(">>> sem resposta capturada", flush=True)
                await page.screenshot(path=f"/tmp/opencode/pg_t{tentativa}.png")
    finally:
        bridge.terminate()


async def main():
    for t in range(1, 4):
        try:
            await rodar(t)
        except Exception as e:
            print("   erro:", str(e)[:160], flush=True)
        if t < 3:
            await asyncio.sleep(random.uniform(25, 40))


asyncio.run(main())
