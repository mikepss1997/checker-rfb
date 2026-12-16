import os
"""DOCTRINA LIMPA: 1 consulta = 1 IP fresco, <=3 rodadas, sem spam, pausas longas.

Cada tentativa: sessao proxy NOVA + perfil persistente (cookies) + dwells longos.
Se o desafio nao resolver em 3 rodadas -> aborta LIMPO (protege o score do IP).
"""

import base64
import json
import random
import re
import secrets
import subprocess
import time
from pathlib import Path

from curl_cffi import requests as cr
from camoufox.sync_api import Camoufox

KEY = os.environ.get("TWOCAPTCHA_API_KEY", "")
APP = "https://www.restituicao.receita.fazenda.gov.br/"
CPF = "03480104436"
NASC = "12051981"

PERFIL = Path("/home/mk/ai-pen/checker-restituicao/.perfil_rfb3")
PERFIL.mkdir(parents=True, exist_ok=True)
BRIDGE_PORT = 18098

MOUSE_POS = (40, 40)
capturadas = []
TENTATIVAS = 4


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


def resolver_imagem(img_b64, comentario, instr_b64=None):
    task = {"type": "CoordinatesTask", "body": img_b64, "comment": comentario}
    if instr_b64:
        task["imgInstructions"] = instr_b64
    for _ in range(2):
        try:
            d = cr.post("https://api.2captcha.com/createTask", json={
                "clientKey": KEY, "task": task}, timeout=30).json()
        except Exception:
            time.sleep(3)
            continue
        if d.get("errorId"):
            time.sleep(3)
            continue
        tid = d["taskId"]
        for _ in range(30):
            time.sleep(4)
            try:
                r = cr.post("https://api.2captcha.com/getTaskResult",
                            json={"clientKey": KEY, "taskId": tid}, timeout=30).json()
            except Exception:
                continue
            if r.get("errorId"):
                break
            if r.get("status") == "ready":
                pts = (r.get("solution") or {}).get("coordinates") or []
                return [[p["x"], p["y"]] if isinstance(p, dict) else list(p) for p in pts]
    return None


def glossar(prompt):
    p = (prompt or "").lower()
    if "mais pequenos" in p or "menores" in p:
        return ("Select ALL images with items SMALLER than the reference at the top right "
                "(reference is about basketball size, 24 cm).")
    if "maiores" in p:
        return ("Select ALL images with items BIGGER than the reference at the top right "
                "(reference is about basketball size, 24 cm). Phones, birds and mugs are NOT larger.")
    if "eletricidade" in p:
        return "Select the item(s) POWERED BY ELECTRICITY (TV, computer, keyboard, lamp, console)."
    if "estima" in p:
        return "Select ALL common HOUSE PETS (dog, cat, bird, fish, rabbit)."
    if "casa" in p:
        return "Click the object or pet commonly found inside a house."
    return "Select the image(s) that match the task text."


def bezier(page, tx, ty):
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
        page.mouse.move(x + random.uniform(-1.5, 1.5), y + random.uniform(-1.5, 1.5))
        time.sleep(random.uniform(0.004, 0.016))
    page.mouse.move(tx, ty)
    MOUSE_POS = (tx, ty)


def click(page, x=None, y=None, el=None):
    if el is not None:
        bb = el.bounding_box()
        x = bb["x"] + bb["width"] / 2 + random.uniform(-3, 3)
        y = bb["y"] + bb["height"] / 2 + random.uniform(-3, 3)
    bezier(page, x, y)
    time.sleep(random.uniform(0.06, 0.18))
    page.mouse.down()
    time.sleep(random.uniform(0.04, 0.12))
    page.mouse.up()


def resolver_uma_rodada(page, desafio):
    """Uma rodada de desafio. Retorna coords clicadas ou None."""
    prompt = ""
    try:
        prompt = desafio.locator(".prompt-text").inner_text(timeout=5000).strip()
    except Exception:
        pass
    els = desafio.locator(".task-image")
    n = els.count()
    if n > 0:
        try:
            head_b64 = base64.b64encode(desafio.locator(".challenge-prompt").screenshot()).decode()
            grid_b64 = base64.b64encode(desafio.locator(".task-grid").screenshot()).decode()
        except Exception:
            return None
        comentario = (f"TASK (Portuguese): {prompt} | English: {glossar(prompt)} "
                      "| First image = instruction. Second = 3x3 grid. "
                      "Reply with CENTER coordinates (relative to the GRID) of EVERY matching tile.")
        coords = resolver_imagem(grid_b64, comentario, head_b64)
        if not coords:
            return None
        try:
            grid_box = desafio.locator(".task-grid").bounding_box()
        except Exception:
            grid_box = desafio.locator(".challenge-view").bounding_box()
        clicadas = []
        for (x, y) in coords:
            melhor, dist = None, 1e18
            for i in range(n):
                try:
                    bb = els.nth(i).bounding_box()
                except Exception:
                    continue
                if not bb:
                    continue
                ccx = bb["x"] - grid_box["x"] + bb["width"] / 2
                ccy = bb["y"] - grid_box["y"] + bb["height"] / 2
                d = (ccx - x) ** 2 + (ccy - y) ** 2
                if d < dist:
                    melhor, dist = i, d
            if melhor is not None:
                bb = els.nth(melhor).bounding_box()
                click(page, x=bb["x"] + bb["width"] / 2, y=bb["y"] + bb["height"] / 2)
                clicadas.append(melhor)
                time.sleep(random.uniform(0.4, 0.9))
        print(f"      grid: clicadas {clicadas}", flush=True)
    else:
        alvo = None
        for sel in (".challenge-interactive", ".image-wrapper",
                    ".challenge-view canvas", ".challenge-view img"):
            try:
                if desafio.locator(sel).count() > 0:
                    alvo = desafio.locator(sel).first
                    break
            except Exception:
                pass
        if alvo is None:
            return None
        try:
            b64 = base64.b64encode(alvo.screenshot()).decode()
            box = alvo.bounding_box()
        except Exception:
            return None
        comentario = (f"TASK (Portuguese): {prompt} | English: {glossar(prompt)} "
                      "| Single image. Reply with CENTER coordinates of EVERY matching object.")
        coords = resolver_imagem(b64, comentario)
        if not coords:
            return None
        for (x, y) in coords:
            click(page, x=box["x"] + x, y=box["y"] + y)
            time.sleep(random.uniform(0.4, 0.9))
        print(f"      img: {len(coords)} cliques", flush=True)
    return True


def achar_desafio(page):
    for f in page.frames:
        if "newassets.hcaptcha.com" in f.url:
            try:
                if f.locator(".challenge-view").count() > 0:
                    return f
            except Exception:
                pass
    return None


def main():
    bridge = None
    try:
        for tentativa in range(1, TENTATIVAS + 1):
            sessao, ip = nova_sessao()
            print(f"===== TENTATIVA {tentativa} | IP {ip} =====", flush=True)
            bridge = subprocess.Popen(
                ["/home/mk/ai-pen/checker-restituicao/.venv/bin/python",
                 "/home/mk/ai-pen/checker-restituicao/tools/bridge_socks.py",
                 str(BRIDGE_PORT), "mikepss",
                 f"yp1ILWWjqnqWGyquaxko_country-BR_hardsession-{sessao}"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(2)
            try:
                rodar_consulta(bridge)
            except Exception as e:
                print("   erro:", str(e)[:120], flush=True)
            finally:
                if bridge:
                    bridge.terminate()
                    bridge = None
            if tentativa < TENTATIVAS:
                pausa = random.uniform(25, 40)
                print(f"   pausa {pausa:.0f}s", flush=True)
                time.sleep(pausa)
    finally:
        if bridge:
            bridge.terminate()


def rodar_consulta(bridge):
    global MOUSE_POS
    MOUSE_POS = (40, 40)
    capturadas.clear()
    with Camoufox(headless=True, geoip=False, humanize=True,
                  persistent_context=True, user_data_dir=str(PERFIL),
                  proxy={"server": f"http://127.0.0.1:{BRIDGE_PORT}"}) as ctx:
        page = ctx.new_page()
        page.set_viewport_size({"width": 1366, "height": 900})

        def route_handler(route):
            u = route.request.url
            if "checkcaptcha" in u:
                try:
                    resp = route.fetch()
                    m = re.search(r'"generated_pass_UUID"\s*:\s*"([^"]+)"', resp.text())
                    if m:
                        capturadas.append({"tipo": "token", "token": m.group(1)})
                    route.fulfill(response=resp)
                    return
                except Exception:
                    pass
            if "consulta-restituicao/" in u:
                try:
                    resp = route.fetch()
                    capturadas.append({"tipo": "consulta", "status": resp.status,
                                       "body": resp.text()})
                    route.fulfill(response=resp)
                    return
                except Exception:
                    pass
            route.continue_()

        ctx.route("**/*", route_handler)

        page.goto(APP, timeout=90000, wait_until="domcontentloaded")
        page.wait_for_selector("flutter-view", timeout=30000, state="attached")
        page.wait_for_timeout(random.randint(9000, 14000))
        for _ in range(random.randint(2, 4)):
            bezier(page, random.randint(400, 1000), random.randint(150, 500))
            time.sleep(random.uniform(0.4, 1.0))
        try:
            page.evaluate("() => { const p = document.querySelector("
                          "'flt-semantics-placeholder'); if (p) p.click(); }")
        except Exception:
            pass

        click(page, x=683, y=160)
        time.sleep(random.uniform(1.0, 1.6))
        page.keyboard.type(CPF, delay=random.randint(130, 190))
        time.sleep(random.uniform(1.0, 1.8))
        click(page, x=683, y=244)
        time.sleep(random.uniform(1.0, 1.6))
        page.keyboard.type(NASC, delay=random.randint(130, 190))
        time.sleep(random.uniform(1.5, 2.5))

        frame = page.wait_for_selector("iframe[src*='hcaptcha.com']", timeout=20000).content_frame()
        cb = frame.wait_for_selector("#checkbox", timeout=10000)
        time.sleep(random.uniform(1.2, 2.2))
        click(page, el=cb)

        base = len([c for c in capturadas if c["tipo"] == "token"])

        def token_novo():
            return len([c for c in capturadas if c["tipo"] == "token"]) > base

        # passkey direto?
        for _ in range(12):
            time.sleep(0.5)
            if token_novo():
                break

        resolvido = token_novo()
        rodadas = 0
        if not resolvido:
            for rodada in range(1, 4):
                desafio = None
                for _ in range(12):
                    time.sleep(1)
                    if token_novo():
                        resolvido = True
                        break
                    desafio = achar_desafio(page)
                    if desafio:
                        break
                if resolvido:
                    break
                if not desafio:
                    print("   sem desafio (taxa limitada?)", flush=True)
                    break
                view = desafio.locator(".challenge-view")
                try:
                    view.wait_for(timeout=8000)
                except Exception:
                    if token_novo():
                        resolvido = True
                        break
                    continue
                time.sleep(random.uniform(2.0, 3.5))  # "lendo" o desafio
                prompt = ""
                try:
                    prompt = desafio.locator(".prompt-text").inner_text(timeout=5000).strip()
                except Exception:
                    pass
                print(f"   r{rodada}: {prompt[:50]!r}", flush=True)
                if any(k in prompt.lower() for k in ("arraste", "drag", "anéis", "aneis", "esfera")):
                    print("      tipo dificil — Pular/refresh", flush=True)
                    try:
                        desafio.locator(".refresh").click(timeout=4000)
                        time.sleep(random.uniform(1.5, 2.5))
                    except Exception:
                        pass
                    continue
                r = resolver_uma_rodada(page, desafio)
                if r is None:
                    continue
                time.sleep(random.uniform(0.8, 1.5))
                try:
                    if desafio.locator(".button-submit").count() > 0:
                        click(page, el=desafio.locator(".button-submit").element_handle())
                except Exception:
                    pass
                for _ in range(20):
                    time.sleep(0.5)
                    if token_novo():
                        resolvido = True
                        break
                if resolvido:
                    break
                rodadas += 1
                if rodadas >= 3:
                    print("   3 falhas — abortando limpo", flush=True)
                    break

        print("captcha:", "token" if resolvido else "falhou", flush=True)
        if not resolvido:
            page.screenshot(path=f"/tmp/opencode/p9_t{tentativa}.png")
            return

        # overlay fechar + pausa humana
        for _ in range(24):
            aberto = achar_desafio(page) is not None
            if not aberto:
                break
            time.sleep(0.5)
        time.sleep(random.uniform(3.0, 5.0))

        antes = len([c for c in capturadas if c["tipo"] == "consulta"])
        click(page, x=683, y=508)
        print("CONSULTAR clicado", flush=True)
        for _ in range(60):
            time.sleep(1)
            if len([c for c in capturadas if c["tipo"] == "consulta"]) > antes:
                break
        novas = [c for c in capturadas if c["tipo"] == "consulta"][antes:]
        if novas:
            for r in novas:
                print(">>> VEREDITO HTTP", r["status"], flush=True)
                print("    BODY:", r["body"][:600], flush=True)
        else:
            print(">>> sem resposta capturada", flush=True)
            page.screenshot(path=f"/tmp/opencode/p9_t{tentativa}.png")


main()
