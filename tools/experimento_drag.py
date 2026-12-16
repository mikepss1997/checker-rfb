import os
"""ENGINE COMPLETO: grids via CLIP + arraste via template matching rotacional.

Digitação verificada dígito-a-dígito | 1 IP por tentativa | overlay-wait | doctrine clean.
"""

import base64
import json
import random
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, "/home/mk/ai-pen/checker-restituicao")
from tools.clip_solver import decidir  # noqa: E402

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from curl_cffi import requests as cr  # noqa: E402
from camoufox.sync_api import Camoufox  # noqa: E402

APP = "https://www.restituicao.receita.fazenda.gov.br/"
CPF = "03480104436"
NASC = "12051981"
PERFIL_BASE = Path("/home/mk/ai-pen/checker-restituicao/.perfis_rfb2")
PERFIL_BASE.mkdir(parents=True, exist_ok=True)
BRIDGE_PORT = 18105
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


# ------------------------------------------------------------- input verificado

def _digitos(v):
    return "".join(c for c in (v or "") if c.isdigit())


def input_ativo(page):
    return page.evaluate(
        """() => {
            const e = document.activeElement;
            if (e && e.tagName === 'INPUT' && e.classList.contains('flt-text-editing')) {
                return {val: e.value, ok: true};
            }
            const el = document.querySelector('input.flt-text-editing');
            return {val: el ? el.value : null, ok: false};
        }""")


def digitar_verificado(page, x, y, texto_digitos, max_tent=3):
    for tent in range(1, max_tent + 1):
        page.mouse.click(x, y)
        focou = False
        for _ in range(24):
            if input_ativo(page)["ok"]:
                focou = True
                break
            time.sleep(0.25)
        time.sleep(random.uniform(0.5, 0.9))
        page.keyboard.press("Control+a")
        page.keyboard.press("Delete")
        time.sleep(0.3)
        ok_total = True
        for ch in texto_digitos:
            avancou = False
            for _t2 in range(3):
                antes = len(_digitos(input_ativo(page)["val"]))
                page.keyboard.press(ch)
                time.sleep(random.uniform(0.18, 0.3))
                depois = len(_digitos(input_ativo(page)["val"]))
                if depois == antes + 1:
                    avancou = True
                    break
            if not avancou:
                ok_total = False
                break
        val = input_ativo(page)["val"] or ""
        digitos = _digitos(val)
        print(f"   field '{val}' ({len(digitos)} digitos)", flush=True)
        if ok_total and digitos == texto_digitos:
            return True
        page.keyboard.press("Control+a")
        page.keyboard.press("Delete")
        time.sleep(0.4)
    return False


# ------------------------------------------------------------- interacao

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


def achar_desafio(page):
    for f in page.frames:
        if "newassets.hcaptcha.com" in f.url:
            try:
                if f.locator(".challenge-view").count() > 0:
                    return f
            except Exception:
                pass
    return None


# ------------------------------------------------------------- CLIP grids

def rodada_grid(page, desafio):
    from tools.clip_solver import decidir
    prompt = ""
    try:
        prompt = desafio.locator(".prompt-text").inner_text(timeout=5000).strip()
    except Exception:
        pass
    els = desafio.locator(".task-image")
    n = els.count()
    if n == 0:
        return None
    tiles = []
    for i in range(n):
        try:
            tiles.append(base64.b64encode(els.nth(i).screenshot()).decode())
        except Exception:
            tiles.append("")
    ref = None
    try:
        ref = base64.b64encode(desafio.locator(".challenge-prompt").screenshot()).decode()
    except Exception:
        pass
    indices, debug = decidir([base64.b64decode(t) if t else b"" for t in tiles],
                             base64.b64decode(ref) if ref else None, prompt)
    print(f"   CLIP {prompt[:36]!r} -> {indices}", flush=True)
    if not indices:
        return None
    for i in indices:
        try:
            click(page, el=els.nth(i).element_handle())
            time.sleep(random.uniform(0.4, 0.9))
        except Exception:
            pass
    return True


# ------------------------------------------------------------- arraste (canvas)

def picos_match(mask_tile, mask_field, top=3):
    mf = mask_field.astype(np.float32) / 255.0
    H, W = mf.shape
    th, tw = mask_tile.shape
    melhor_por_rot = []
    for rot in range(0, 360, 10):
        M = cv2.getRotationMatrix2D((tw / 2, th / 2), rot, 1.0)
        cos, sin = abs(M[0, 0]), abs(M[0, 1])
        nw, nh = int(th * sin + tw * cos), int(th * cos + tw * sin)
        if nw > W or nh > H:
            continue
        M[0, 2] += nw / 2 - tw / 2
        M[1, 2] += nh / 2 - th / 2
        r = (cv2.warpAffine(mask_tile, M, (nw, nh)) > 127).astype(np.float32)
        rsum = float(r.sum())
        if rsum < 50:
            continue
        res = cv2.matchTemplate(mf, r, cv2.TM_CCORR_NORMED)
        area = cv2.boxFilter(np.ones_like(mf), -1, (nw, nh), borderType=cv2.BORDER_CONSTANT)
        res_h, res_w = res.shape
        valid = (area[:res_h, :res_w] >= 0.60 * (rsum / (nw * nh))).astype(np.float32)
        res = res * valid
        mn, mx, mnl, mxl = cv2.minMaxLoc(res)
        melhor_por_rot.append((mx, rot, mxl, nw, nh))
    melhor_por_rot.sort(key=lambda t: -t[0])
    # top picos distintos (distancia minima 60px)
    picos = []
    for score, rot, (x, y), nw, nh in melhor_por_rot:
        cx, cy = x + nw // 2, y + nh // 2
        if all((cx - px) ** 2 + (cy - py) ** 2 > 60 ** 2 for px, py in picos):
            picos.append((cx, cy))
        if len(picos) >= top:
            break
    return picos, melhor_por_rot[0] if melhor_por_rot else None


def rodada_arraste(page, desafio, base):
    try:
        alvo = desafio.locator(".challenge-view canvas").first
        box = alvo.bounding_box()
        shot = alvo.screenshot()
    except Exception:
        return False
    img = cv2.imdecode(np.frombuffer(shot, np.uint8), cv2.IMREAD_COLOR)
    H, W = img.shape[:2]
    # tile: quadrante superior esquerdo do canvas (peca destacada)
    tile = img[int(H * 0.25):int(H * 0.52), 0:int(W * 0.25)]
    hsv = cv2.cvtColor(tile, cv2.COLOR_BGR2HSV)
    mask_tile = ((hsv[:, :, 1] > 50) & (hsv[:, :, 2] > 60) & (hsv[:, :, 2] < 250)).astype(np.uint8) * 255
    if (mask_tile > 0).sum() < 300:
        # fallback: tudo que nao e fundo claro
        g = cv2.cvtColor(tile, cv2.COLOR_BGR2GRAY)
        mask_tile = (g < 200).astype(np.uint8) * 255
    mask_tile = cv2.morphologyEx(mask_tile, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    # campo: canvas inteiro menos a area do tile
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    mask_field = cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                       cv2.THRESH_BINARY_INV, 35, 8)
    mask_field[int(H * 0.25):int(H * 0.52), 0:int(W * 0.25)] = 0
    picos, melhor = picos_match(mask_tile, mask_field, top=3)
    if not picos:
        return False
    print(f"   ARRASTE picos: {picos} | melhor: {melhor[0]:.3f}@rot{melhor[1]}", flush=True)
    # origem do drag: centro do tile
    ox = box["x"] + int(W * 0.125)
    oy = box["y"] + int(H * 0.385)
    for (px, py) in picos:
        tx, ty = box["x"] + px, box["y"] + py
        bezier(page, ox, oy)
        time.sleep(random.uniform(0.2, 0.4))
        page.mouse.down()
        time.sleep(0.2)
        passos = random.randint(18, 26)
        for i in range(1, passos + 1):
            t = i / passos
            page.mouse.move(ox + (tx - ox) * t + random.uniform(-2, 2),
                            oy + (ty - oy) * t + random.uniform(-2, 2))
            time.sleep(random.uniform(0.012, 0.03))
        page.mouse.move(tx, ty)
        time.sleep(random.uniform(0.25, 0.5))
        page.mouse.up()
        global MOUSE_POS
        MOUSE_POS = (tx, ty)
        time.sleep(random.uniform(1.2, 2.0))
        try:
            if desafio.locator(".button-submit").count() > 0:
                click(page, el=desafio.locator(".button-submit").element_handle())
                time.sleep(1.5)
        except Exception:
            pass
        if len([c for c in capturadas if c["tipo"] == "token"]) > base:
            return True
    return False


def main():
    bridge = None
    try:
        for tentativa in range(1, 5):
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
                rodar(bridge, tentativa)
            except Exception as e:
                print("   erro:", str(e)[:130], flush=True)
            finally:
                if bridge:
                    bridge.terminate()
                    bridge = None
            if tentativa < 4:
                p = random.uniform(25, 40)
                print(f"   pausa {p:.0f}s", flush=True)
                time.sleep(p)
    finally:
        if bridge:
            bridge.terminate()


def rodar(bridge, tentativa):
    global MOUSE_POS
    MOUSE_POS = (40, 40)
    capturadas.clear()
    with Camoufox(headless=True, geoip=False, humanize=True,
                  persistent_context=True, user_data_dir=str(PERFIL_BASE / f"p{tentativa}"),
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

        for _g in range(3):
            try:
                page.goto(APP, timeout=90000, wait_until="domcontentloaded")
                break
            except Exception as e:
                print(f"   goto retry ({str(e)[:40]})", flush=True)
                time.sleep(3)
        page.wait_for_selector("flutter-view", timeout=40000, state="attached")
        page.wait_for_timeout(random.randint(9000, 14000))
        for _ in range(random.randint(2, 4)):
            bezier(page, random.randint(400, 1000), random.randint(150, 500))
            time.sleep(random.uniform(0.4, 1.0))

        ok_cpf = digitar_verificado(page, 683, 160, CPF)
        time.sleep(random.uniform(0.8, 1.5))
        ok_data = digitar_verificado(page, 683, 244, NASC)
        time.sleep(random.uniform(1.2, 2.2))
        if not (ok_cpf and ok_data):
            print("   digitacao falhou", flush=True)
            raise RuntimeError("digitacao")

        frame = page.wait_for_selector("iframe[src*='hcaptcha.com']", timeout=20000).content_frame()
        cb = frame.wait_for_selector("#checkbox", timeout=10000)
        time.sleep(random.uniform(1.2, 2.2))
        click(page, el=cb)

        def token_novo(base):
            return len([c for c in capturadas if c["tipo"] == "token"]) > base

        base = len([c for c in capturadas if c["tipo"] == "token"])
        resolvido = False
        for _ in range(12):
            time.sleep(0.5)
            if token_novo(base):
                resolvido = True
                break

        rodadas = 0
        if not resolvido:
            for rodada in range(1, 5):
                if token_novo(base):
                    resolvido = True
                    break
                desafio = None
                for _ in range(12):
                    time.sleep(1)
                    if token_novo(base):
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
                try:
                    desafio.locator(".challenge-view").wait_for(timeout=8000)
                except Exception:
                    if token_novo(base):
                        resolvido = True
                        break
                    print("   desafio sem view", flush=True)
                    continue
                time.sleep(random.uniform(2.0, 3.5))

                els = desafio.locator(".task-image")
                if els.count() > 0:
                    r = rodada_grid(page, desafio)
                    if r is None:
                        try:
                            desafio.locator(".refresh").click(timeout=4000)
                            time.sleep(random.uniform(1.5, 2.5))
                        except Exception:
                            pass
                        continue
                else:
                    r = rodada_arraste(page, desafio, base)
                    if not r:
                        try:
                            desafio.locator(".refresh").click(timeout=4000)
                            time.sleep(random.uniform(1.5, 2.5))
                        except Exception:
                            pass
                        continue

                time.sleep(random.uniform(0.8, 1.5))
                try:
                    if desafio.locator(".button-submit").count() > 0:
                        click(page, el=desafio.locator(".button-submit").element_handle())
                except Exception:
                    pass
                for _ in range(20):
                    time.sleep(0.5)
                    if token_novo(base):
                        resolvido = True
                        break
                if resolvido:
                    break
                rodadas += 1
                if rodadas >= 4:
                    print("   4 rodadas sem token — abortando", flush=True)
                    break

        print("captcha:", "token" if resolvido else "falhou", flush=True)
        if not resolvido:
            page.screenshot(path=f"/tmp/opencode/pd_t{tentativa}.png")
            return

        for _ in range(24):
            if achar_desafio(page) is None:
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
                print("    BODY:", r["body"][:700], flush=True)
        else:
            print(">>> sem resposta capturada", flush=True)
            page.screenshot(path=f"/tmp/opencode/pd_t{tentativa}.png")


main()
