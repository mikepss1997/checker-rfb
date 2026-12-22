"""Motor de consulta via app real da RFB (camoufox + hcaptcha-challenger + Gemini).

Arquitetura vencedora (validada E2E com HTTP 200):
1. camoufox (anti-detect Firefox) — IP DIRETO da box (limpo -> passkey silencioso)
2. CPF digitado com verificação (read-back do input nativo `flt-text-editing`);
   DATA selecionada pelo date picker do Flutter (grade determinística de ciclos
   de anos + seta de mês + dia por weekday — ver `_data_picker`; digitar a data
   gera máscara embaralhada e NÃO é confiável)
3. hsw.js injetado na página (proof-of-work correto no getcaptcha/checkcaptcha)
4. Checkbox clicado via RoboticArm do agente; se não vier passkey, o agente
   resolve os desafios (grids/select/drag) com Gemini
5. Token detectado pela textarea `h-captcha-response` (Firefox não expõe o
   global hcaptcha)
6. CONSULTAR clicado após o overlay fechar; resposta oficial capturada via
   route interception (`await resp.text()`)

Proxy opcional via PROXY_URL_TEMPLATE (para escala com IPs residenciais).
"""

import asyncio
import base64
import calendar
import json
import logging
import os
import random
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

from curl_cffi import requests as cr

log = logging.getLogger("checker.browser")

APP = "https://www.restituicao.receita.fazenda.gov.br/"
BRIDGE_PORT_BASE = 18200
MOUSE_POS = (40, 40)

# -------------------------------------------------- date picker (Flutter)
# Mapeado por screenshots (viewport 1366x900, CSS px). O dialog abre em
# 23/12/2006 (fixo no app). Grade de anos: 3 colunas, linhas de 3 anos
# (cada linha ±3 anos); reabrir o modo ano RE-CENTRA no ano selecionado.
DP_ICONE = (1047, 234)      # ícone do calendário no campo Data de Nascimento
DP_HEADER = (692, 302)      # cabeçalho "mês ano" -> modo ano
DP_ANO_M6 = (757, 370)      # 2 linhas acima do centro = -6 anos
DP_MES_PREV = (862, 302)    # seta '<' mês anterior ('>' fica em 907)
DP_MES_NEXT = (907, 302)
DP_OK = (895, 597)
DP_CANCELAR = (819, 597)
REM_CELL = {1: (652, 475), 2: (862, 422), 3: (757, 422),
            4: (652, 422), 5: (862, 370)}   # offsets -1..-5 do centro
DIA_COLS = (619, 663, 707, 751, 798, 842, 886)   # D S T Q Q S S
DIA_ROWS = (380, 414, 448, 482, 517, 551)
ANO_INICIAL = 2006


def _hsw_js_url_template(base_assets: str) -> str:
    return f"{base_assets}static/hsw.js"


class BrowserWorker:
    """Um worker = um perfil persistente + fluxo completo no app real."""

    def __init__(self, worker_id: int, gemini_key: str, perfil_base: Path,
                 proxy_template: str = "", twocaptcha_key: str = ""):
        self.worker_id = worker_id
        self.gemini_key = gemini_key
        self.twocaptcha_key = twocaptcha_key
        self.perfil_base = perfil_base
        self.perfil_base.mkdir(parents=True, exist_ok=True)
        self.proxy_template = proxy_template
        self.port = BRIDGE_PORT_BASE + worker_id
        self.bridge = None
        self._run_counter = 0

    def _perfil_para_run(self) -> Path:
        """Perfil FRESCO por consulta: hCaptcha confia em sessao nova + IP limpo
        (passkey silencioso). Perfis antigos acumulam estado que puxa desafios."""
        self._run_counter += 1
        # unico por worker+run+random: varios workers rodam em paralelo no
        # mesmo perfil_base — nome compartilhado colide e o cleanup rmtree
        # chega a deletar perfil EM USO por outro worker (launch falha)
        p = (self.perfil_base /
             f"run{self.worker_id}_{self._run_counter}_{secrets.token_hex(3)}")
        runs = sorted(self.perfil_base.glob("run*"), key=lambda x: x.stat().st_mtime)
        for old in runs[:-9]:
            import shutil
            shutil.rmtree(old, ignore_errors=True)
        return p

    # -------------------------------------------------- proxy (opcional)
    def _gateway_ip(self, user: str, pw: str) -> str:
        """O host do gateway tem N A-records e varios falham (DNS rotativo) —
        valida e fixa um IP que responda como proxy."""
        import socket
        import subprocess as sp
        try:
            ips = sorted({i[4][0] for i in
                          socket.getaddrinfo(self._host, self._port, socket.AF_INET)})
        except Exception:
            return self._host
        random.shuffle(ips)
        for ip in ips[:3]:
            try:
                r = sp.run(["curl", "-s", "-m", "12", "-x",
                            f"http://{user}:{pw}@{ip}:{self._port}",
                            "https://api.ipify.org"], capture_output=True, text=True, timeout=20)
                if r.returncode == 0 and r.stdout.strip():
                    return ip
            except Exception:
                continue
        return self._host

    def _proxy_config(self):
        """Camoufox (Firefox): HTTP proxy com auth nativo + IP do gateway fixado."""
        if not self.proxy_template:
            return None
        u = urlparse(self.proxy_template)
        pw = u.password or ""
        if "{session}" not in pw:
            pw = re.sub(r"hardsession-[A-Za-z0-9_\-]*$", "hardsession-{session}", pw)
        sessao = secrets.token_hex(4)
        self._user = u.username
        self._host = u.hostname
        self._port = u.port or 80
        pw_sessao = pw.format(session=sessao)
        ip = self._gateway_ip(self._user, pw_sessao)
        self._pass_sessao = pw_sessao
        esquema = "http" if (u.scheme or "http").startswith("socks") else (u.scheme or "http")
        return {"server": f"{esquema}://{ip}:{self._port}",
                "username": self._user, "password": self._pass_sessao}

    def _subir_bridge(self):
        self._derrubar_bridge()
        self.bridge = subprocess.Popen(
            [sys.executable, str(Path(__file__).parent.parent / "tools" / "bridge_socks.py"),
             str(self.port), self._user, self._pass_sessao],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(2)

    def _derrubar_bridge(self):
        if self.bridge:
            self.bridge.terminate()
            self.bridge = None

    # -------------------------------------------------- helpers async
    @staticmethod
    def _digitos(v):
        return "".join(c for c in (v or "") if c.isdigit())

    async def _input_ativo(self, page):
        try:
                async def _input_ativo_eval(page):
                    return await page.evaluate("""() => {
                        const e = document.activeElement;
                        if (e && e.tagName === 'INPUT' && e.classList.contains('flt-text-editing'))
                            return {val: e.value, ok: true};
                        const el = document.querySelector('input.flt-text-editing');
                        return {val: el ? el.value : null, ok: false};
                    }""")

                try:
                    return await asyncio.wait_for(_input_ativo_eval(page), timeout=10)
                except Exception:
                    return {"val": None, "ok": False}
        except Exception:
            return {"val": None, "ok": False}

    async def _digitar_verificado(self, page, x, y, texto_digitos, max_tent=5):
        """Digita o campo inteiro, verifica, e em caso de erro limpa com
        Backspaces (o Ctrl+A corrompe o flutter) e repete o campo inteiro."""
        for tent in range(1, max_tent + 1):
            await page.mouse.click(x, y)
            focou = False
            for _ in range(24):
                if (await self._input_ativo(page))["ok"]:
                    focou = True
                    break
                await asyncio.sleep(0.25)
            await asyncio.sleep(random.uniform(0.4, 0.7))
            if tent > 1:
                # limpa com backspaces (o cursor esta no fim apos o clique)
                for _ in range(14):
                    await page.keyboard.press("Backspace")
                    await asyncio.sleep(0.07)
            # insert_text e atomico (colar) — keyboard.type derruba/reordena
            # teclas no Flutter web do server (5/5 correto nas calibracoes)
            await page.keyboard.insert_text(texto_digitos)
            await asyncio.sleep(random.uniform(0.7, 1.0))
            val = (await self._input_ativo(page))["val"] or ""
            log.info("campo tent %d: '%s'", tent, val[:20])
            if self._digitos(val) == texto_digitos:
                return True
        return False

    async def _bezier(self, page, tx, ty):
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

    async def _click(self, page, x=None, y=None, el=None):
        if el is not None:
            bb = await el.bounding_box()
            x = bb["x"] + bb["width"] / 2 + random.uniform(-3, 3)
            y = bb["y"] + bb["height"] / 2 + random.uniform(-3, 3)
        await self._bezier(page, x, y)
        await asyncio.sleep(random.uniform(0.06, 0.18))
        await page.mouse.down()
        await asyncio.sleep(random.uniform(0.04, 0.12))
        await page.mouse.up()

    async def _injetar_hsw(self, page):
        url = None
        for f in page.frames:
            try:
                u = await f.evaluate(
                    "performance.getEntriesByType('resource')"
                    ".map(e=>e.name).filter(n=>n.includes('hsw.js')).pop() || ''")
                if u:
                    url = u
                    break
            except Exception:
                pass
        if not url:
            return
        try:
            await page.evaluate(
                "u => fetch(u).then(r => r.text()).then(t => (0, eval)(t))", url)
            ok = await page.evaluate("typeof hsw === 'function'")
            log.info("hsw injetado: %s", ok)
        except Exception as e:
            log.warning("hsw falhou: %s", str(e)[:120])

    async def _token_widget(self, page):
        try:
            return await asyncio.wait_for(page.evaluate(
                """() => {
                    const t = document.querySelector('textarea[id^="h-captcha-response"]');
                    if (t && t.value) return t.value;
                    const g = document.querySelector('textarea[name="g-recaptcha-response"]');
                    return g && g.value ? g.value : '';
                }"""), timeout=10)
        except Exception:
            return ""

    async def _overlay_fechado(self, page):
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

    async def _desafio_aberto(self, page):
        """True se o desafio está aberto — mesmo seletor do ocultador CSS
        (iframe frame=challenge com dimensões; display:none = 0px = falso)."""
        try:
            return await page.evaluate("""() => {
                for (const f of
                        document.querySelectorAll('iframe[src*="frame=challenge"]')) {
                    const r = f.getBoundingClientRect();
                    if (r.width > 300 && r.height > 300) return true;
                }
                return false;
            }""")
        except Exception:
            return False

    async def _data_picker(self, page, data_ddmmaaaa: str, guard=None) -> str:
        """Seleciona a data pelo date picker do Flutter (grade determinística).

        Caminho validado por screenshots no Vultr:
          ícone -> modo ano (header) -> ciclos de -6 anos (2 linhas acima do
          centro) -> resto via célula da grade -> modo dia volta em DEZEMBRO
          do ano escolhido -> seta '<' até o mês -> dia por weekday -> OK.
        Cliques diretos (sem bezier) para ser rápido.

        `guard`: callable async -> bool; avaliado ANTES de cada clique. Se o
        desafio do hCaptcha abrir no meio (auto ~30s após o load), retorna
        "desafio" para o chamador resolvê-lo e refazer o picker — cliques
        vazados no overlay corrompem o dialog E o desafio.
        Retorna "ok" | "desafio" | "falhou".
        """
        try:
            dd, mm, aa = (int(p) for p in data_ddmmaaaa.split("/"))
        except Exception:
            return False
        try:
            if guard is not None and await guard():
                return "desafio"
            await page.mouse.click(*DP_ICONE)
            await asyncio.sleep(1.3)
            if aa <= ANO_INICIAL:
                diff = ANO_INICIAL - aa
                ciclos, resto = diff // 6, diff % 6
                for _ in range(ciclos):
                    if guard is not None and await guard():
                        return "desafio"
                    await page.mouse.click(*DP_HEADER)
                    await asyncio.sleep(0.5)
                    await page.mouse.click(*DP_ANO_M6)
                    await asyncio.sleep(0.3)
                if resto:
                    if guard is not None and await guard():
                        return "desafio"
                    await page.mouse.click(*DP_HEADER)
                    await asyncio.sleep(0.5)
                    cx, cy = REM_CELL[resto]
                    await page.mouse.click(cx, cy)
                    await asyncio.sleep(0.3)
                passos = (12 - mm) % 12
                seta = DP_MES_PREV
            else:
                # futuro: navega meses para frente a partir de dez/2006
                passos = 12 * (aa - ANO_INICIAL - 1) + ((mm - 12) % 12)
                seta = DP_MES_NEXT
            for _ in range(passos):
                if guard is not None and await guard():
                    return "desafio"
                await page.mouse.click(*seta)
                await asyncio.sleep(0.22)
            if guard is not None and await guard():
                return "desafio"
            wd = calendar.weekday(aa, mm, 1)          # 0 = segunda
            pos = ((wd + 1) % 7) + (dd - 1)           # col 0 = domingo
            await page.mouse.click(DIA_COLS[pos % 7], DIA_ROWS[pos // 7])
            await asyncio.sleep(0.4)
            await page.mouse.click(*DP_OK)
            await asyncio.sleep(0.9)
            log.info("data_picker: %s aplicada", data_ddmmaaaa)
            return "ok"
        except Exception as e:
            log.warning("data_picker falhou: %s", str(e)[:140])
            return "falhou"

    def _cookie_a11y(self) -> str:
        """Cookie hc_accessibility (login de acessibilidade hCaptcha): o widget
        passa automaticamente ou cai no desafio de TEXTO — token de alta
        confianca, que a RFB aceita (o token de desafio resolvido por agente
        recebe 400 'acesso automatizado')."""
        try:
            p = Path(__file__).parent.parent / "a11y_cookies.json"
            if p.exists():
                for c in json.loads(p.read_text()):
                    if c.get("name") == "hc_accessibility":
                        return c.get("value", "")
        except Exception:
            pass
        return os.getenv("HC_ACCESSIBILITY", "")

    async def _esconder_desafio(self, page):
        """Esconde o overlay do desafio: display:none no iframe grande E na
        cadeia de pais fixed/absolute (o wrapper do widget tb bloqueacliq)."""
        try:
            n = await page.evaluate("""() => {
                let n = 0;
                for (const f of document.querySelectorAll('iframe')) {
                    const src = f.src || '';
                    if (!src.includes('hcaptcha')) continue;
                    const r = f.getBoundingClientRect();
                    if (r.width > 300 && r.height > 300) {
                        let el = f.parentElement;
                        for (let up = 0; up < 6 && el && el !== document.body;
                             up++) {
                            const cs = getComputedStyle(el);
                            if (cs.position === 'fixed'
                                    || cs.position === 'absolute') {
                                el.style.display = 'none';
                                n++;
                                break;
                            }
                            el = el.parentElement;
                        }
                        n++;
                    }
                }
                return n;
            }""")
            if n:
                log.info("desafio escondido (%d elem(s))", n)
            return n
        except Exception:
            return 0

    async def _injetar_ocultador(self, page):
        """JS: esconde SOMENTE iframes hCaptcha Grandes (>300px = o desafio
        expandido) a cada 120ms — o checkbox (76px) continua visivel e
        clicavel. Guarda o id em window.__ocultador_id para parar depois."""
        try:
            await page.evaluate("""() => {
                if (window.__ocultador_id) return;
                const ciclo = () => {
                    try {
                        for (const f of document.querySelectorAll('iframe')) {
                            const s = f.src || '';
                            if (!s.includes('hcaptcha')) continue;
                            const r = f.getBoundingClientRect();
                            if (r.height > 300 && r.width > 300) {
                                f.style.display = 'none';
                                let el = f.parentElement;
                                for (let i = 0; i < 6 && el
                                        && el !== document.body; i++) {
                                    const cs = getComputedStyle(el);
                                    if (cs.position === 'fixed'
                                            || cs.position === 'absolute') {
                                        el.style.display = 'none';
                                        break;
                                    }
                                    el = el.parentElement;
                                }
                            }
                        }
                    } catch (e) {}
                };
                ciclo();
                window.__ocultador_id = setInterval(ciclo, 120);
            }""")
        except Exception:
            pass

    async def _parar_ocultador(self, page):
        """Para o ocultador e RE-EXIBE os iframes escondidos (o solver
        precisa do desafio visivel para screencapt + cliques)."""
        try:
            await page.evaluate("""() => {
                if (window.__ocultador_id) {
                    clearInterval(window.__ocultador_id);
                    window.__ocultador_id = null;
                }
                for (const f of document.querySelectorAll('iframe')) {
                    const s = f.src || '';
                    if (s.includes('hcaptcha') && f.style.display === 'none') {
                        f.style.display = '';
                    }
                }
            }""")
        except Exception:
            pass

    async def _resolver_desafio_proprio(self, page, max_rodadas: int = 6,
                                        prazo_s: int = 420) -> bool:
        """Resolve o desafio hCaptcha com o MEU mouse (bezier, assinatura
        comportamental humana) e o cerebro do Gemini. O token do proprio
        widget carrega a assinatura dos MEUS cliques — a RFB aceita (provado
        no run acidental); o token do agente robotico recebe 400 WAF."""
        from google import genai as ggen
        from google.genai import types as gtypes
        log.info("solver: inicio (prazo %ds)", prazo_s)

        if not getattr(self, "_gclient", None):
            self._gclient = await asyncio.wait_for(
                asyncio.get_running_loop().run_in_executor(
                    None, lambda: ggen.Client(api_key=self.gemini_key)),
                timeout=25)
        client = self._gclient
        prazo = time.time() + prazo_s
        prompt = ("Analise a imagem: um painel com uma instrucao escrita no "
                  "topo. PASSO 1: transcreva a instrucao. PASSO 2: descreva "
                  "cada objeto visivel e diga se atende EXATAMENTE a "
                  "instrucao (leia o singular/plural literalmente; nao "
                  "inclua extras). PASSO 3: devolva SOMENTE JSON final: "
                  '{"cliques": [{"x": <pixel_x>, "y": <pixel_y>}], '
                  '"botao": "proximo"|"verificar"|"nenhum"} — o centro exato '
                  "de cada objeto aprovado, em pixels da imagem; se nenhum "
                  "atende, cliques vazio. O botao = o da base do painel a "
                  "apertar depois dos cliques.")

        async def _rect_desafio():
            return await asyncio.wait_for(page.evaluate("""() => {
                for (const f of document.querySelectorAll('iframe')) {
                    const s = f.src || '';
                    if (!s.includes('hcaptcha')) continue;
                    const r = f.getBoundingClientRect();
                    if (r.height > 300 && r.width > 300 && r.y > 0
                            && r.x >= 0 && r.y < 900)
                        return {x: r.x, y: r.y, w: r.width, h: r.height};
                }
                return null;
            }"""), timeout=12)

        itera = 0
        while time.time() < prazo:
            itera += 1
            if itera <= 3 or itera % 5 == 0:
                log.info("solver: itera %d", itera)
            if await self._token_widget(page):
                return True
            try:
                rect = await _rect_desafio()
            except Exception:
                rect = None
            if not rect:
                if itera % 4 == 1:
                    try:
                        ifs = await asyncio.wait_for(page.evaluate("""() => {
                            const out = [];
                            for (const f of document.querySelectorAll('iframe')) {
                                const r = f.getBoundingClientRect();
                                out.push([(f.src || '').slice(-40),
                                          Math.round(r.width), Math.round(r.height),
                                          Math.round(r.x), Math.round(r.y)]);
                            }
                            return out;
                        }"""), timeout=10)
                        log.info("iframes: %s", ifs)
                    except Exception as e:
                        log.info("iframes dump falhou: %s", str(e)[:60])
                # widget mudo (o getcaptcha passivo falhou no load): re-click
                # o checkbox a cada ~16s ate o desafio abrir ou o token sair
                if itera % 8 == 0:
                    await self._click(page, x=560, y=409)
                    log.info("solver: re-click checkbox (widget mudo)")
                await asyncio.sleep(2)
                continue
            x, y = int(rect["x"]), int(rect["y"])
            w, h = int(rect["w"]), int(rect["h"])
            clip = {"x": max(0, x), "y": max(0, y),
                    "width": min(w, 1366 - x), "height": min(h, 900 - y)}
            try:
                img_bytes = await asyncio.wait_for(
                    page.screenshot(clip=clip), timeout=20)
                try:
                    Path(f"/tmp/opencode/desafio_clip_{self.worker_id}.png") \
                        .write_bytes(img_bytes)
                except Exception:
                    pass
                txt = ""
                for modelo in ("gemini-3.5-flash", "gemini-3.5-flash-lite",
                               "gemini-2.5-flash"):
                    try:
                        resp = await asyncio.wait_for(
                            client.aio.models.generate_content(
                                model=modelo,
                                contents=[prompt, gtypes.Part.from_bytes(
                                    data=img_bytes, mime_type="image/png")],
                            config=gtypes.GenerateContentConfig(
                                temperature=0)),
                            timeout=45)
                        txt = resp.text or ""
                        if txt.strip():
                            log.info("gemini[%s]: %s", modelo, txt[:220])
                            break
                        log.warning("gemini %s: resposta vazia", modelo)
                    except Exception as e:
                        log.warning("gemini %s: %s", modelo,
                                    str(e)[:70] or type(e).__name__)
                        await asyncio.sleep(4)
                m = re.search(r"\{.*\}", txt, re.S)
                plano = None
                if m:
                    try:
                        plano = json.loads(m.group(0))
                    except Exception:
                        plano = None
                if not plano:
                    m2 = re.search(r"\[.*\]", txt, re.S)
                    if m2:
                        try:
                            plano = {"cliques": json.loads(m2.group(0))}
                        except Exception:
                            plano = None
                if not plano:
                    log.info("gemini raw: %s", txt[:160])
                    await asyncio.sleep(2)
                    continue
                cliques = (plano.get("cliques") or plano.get("clicks")
                           or plano.get("pontos") or [])
                log.info("desafio rect=(%s,%s %sx%s) -> %d clique(s)",
                         int(x), int(y), int(w), int(h), len(cliques))
                for i, c in enumerate(cliques):
                    log.info("  clique %d: pagina=(%d,%d)", i,
                             x + int(c.get("x", 0)), y + int(c.get("y", 0)))
                for c in cliques:
                    cx, cy = x + int(c.get("x", 0)), y + int(c.get("y", 0))
                    if 0 < cx < 1366 and 0 < cy < 900:
                        await self._click(page, x=cx, y=cy)
                        await asyncio.sleep(random.uniform(0.4, 0.9))
                botao = (plano.get("botao") or plano.get("button")
                         or "verificar")
                if botao in ("verificar", "proximo", "next"):
                    await self._click(page, x=x + w - 55, y=y + h - 28)
                    await asyncio.sleep(1.5)
                try:
                    await asyncio.wait_for(page.screenshot(
                        clip=clip,
                        path=f"/tmp/opencode/desafio_pos_{self.worker_id}.png"),
                        timeout=20)
                except Exception:
                    pass
                # apos 2 rodadas de imagem sem conclusao: o menu (tres pontos)
                # -> o desafio de ACESSIBILIDADE (texto) — o Gemini le a
                # pergunta e digita a resposta (precisao ~100%)
                if rodada >= 2:
                    try:
                        await self._click(page, x=x + 28, y=y + h - 28)
                        await asyncio.sleep(2)
                        img2 = await asyncio.wait_for(
                            page.screenshot(clip=clip), timeout=20)
                        resp2 = await asyncio.wait_for(
                            client.aio.models.generate_content(
                                model="gemini-3.5-flash-lite",
                                contents=["Imagem do rodape de um painel com "
                                          "um menu aberto (lista de opcoes). "
                                          "Localize a opcao de DESAFIO DE "
                                          "ACESSIBILIDADE. Devolva SOMENTE "
                                          'JSON: {"item": {"x": <px>, "y": '
                                          "<py>}} com o centro do item; se "
                                          'nao houver, {"item": null}.',
                                          gtypes.Part.from_bytes(
                                              data=img2,
                                              mime_type="image/png")],
                                config=gtypes.GenerateContentConfig(
                                    temperature=0)), timeout=45)
                        m2 = re.search(r"\{.*\}", resp2.text or "", re.S)
                        item = (json.loads(m2.group(0)).get("item")
                                if m2 else None)
                        if item and item.get("x") is not None:
                            await self._click(page, x=x + int(item["x"]),
                                              y=y + int(item["y"]))
                            await asyncio.sleep(2.5)
                            img3 = await asyncio.wait_for(
                                page.screenshot(clip=clip), timeout=20)
                            resp3 = await asyncio.wait_for(
                                client.aio.models.generate_content(
                                    model="gemini-3.5-flash-lite",
                                    contents=["Painel de desafio por TEXTO: "
                                              "uma pergunta e um campo de "
                                              "digitacao. LEIA a pergunta, "
                                              "determine a resposta curta e "
                                              "devolva SOMENTE JSON: "
                                              '{"resposta": "<texto>", '
                                              '"campo": {"x": <px>, "y": '
                                              "<py>}} — campo = o centro da "
                                              "caixa de digitacao.",
                                              gtypes.Part.from_bytes(
                                                  data=img3,
                                                  mime_type="image/png")],
                                    config=gtypes.GenerateContentConfig(
                                        temperature=0)), timeout=45)
                            m3 = re.search(r"\{.*\}", resp3.text or "", re.S)
                            if m3:
                                plano3 = json.loads(m3.group(0))
                                campo = plano3.get("campo") or {}
                                if campo.get("x") is not None:
                                    await self._click(
                                        page, x=x + int(campo["x"]),
                                        y=y + int(campo["y"]))
                                    await asyncio.sleep(0.5)
                                    await page.keyboard.insert_text(
                                        str(plano3.get("resposta", ""))[:60])
                                    await asyncio.sleep(0.8)
                                    await self._click(page, x=x + w - 55,
                                                      y=y + h - 28)
                                    await asyncio.sleep(3)
                                    log.info("a11y texto: resposta enviada")
                    except Exception as e:
                        log.warning("a11y menu: %s",
                                    str(e)[:90] or type(e).__name__)
            except Exception as e:
                log.warning("solver desafio: %s",
                            str(e)[:90] or type(e).__name__)
                await asyncio.sleep(3)
            # aguarda o resultado da rodada (novo desafio / pagina nova / fim)
            re_clicou = False
            for _ in range(10):
                if await self._token_widget(page):
                    return True
                rect2 = await _rect_desafio()
                if rect2:
                    break
                if not re_clicou and _ >= 6:
                    # frame estacionado sem conclusao: re-click o checkbox
                    # para o widget seguir (re-servir ou concluir)
                    await self._click(page, x=560, y=409)
                    re_clicou = True
                    log.info("solver: re-click checkbox pos-rodada")
                await asyncio.sleep(2)
        return bool(await self._token_widget(page))

    async def _guard_fecha(self, page):
        """Guarda do modo 2captcha: esconde o overlay do desafio e deixa o
        picker continuar (o dialog fica intacto embaixo)."""
        await self._esconder_desafio(page)
        return False

    # -------------------------------------------------- consulta
    async def consultar(self, cpf: str, data_nasc_ddmmaaaa: str, exercicio: int,
                        timeout_consulta_s: int = 90) -> dict:
        try:
            from camoucore.camoucat.async_api import AsyncCamoufox as Camoufox
        except ImportError:
            from camoufox.async_api import AsyncCamoufox as Camoufox
        from hcaptcha_challenger import AgentV, AgentConfig

        perfil_run = self._perfil_para_run()
        log.info("engine: inicio perfil=%s", perfil_run.name)
        try:
            # proxy RESIDENCIAL por run: o IP datacenter (Vultr) e bloqueado
            # pelo WAF da RFB na API ("atributos que o caracteriza como um
            # acesso automatizado"). Sessao stick.y (hardsession) por run.
            proxy_cfg = self._proxy_config() if self.proxy_template else None
            log.info("engine: launch (proxy=%s)", bool(proxy_cfg))
            async with Camoufox(headless=True, geoip=False, humanize=True,
                                persistent_context=True,
                                user_data_dir=str(perfil_run),
                                proxy=proxy_cfg) as ctx:
                log.info("engine: browser no ar")
                page = await ctx.new_page()
                await page.set_viewport_size({"width": 1366, "height": 900})
                log.info("engine: page ok")

                val_a11y = self._cookie_a11y()
                if val_a11y:
                    try:
                        await ctx.add_cookies([{"name": "hc_accessibility",
                                                "value": val_a11y,
                                                "domain": ".hcaptcha.com",
                                                "path": "/", "secure": True,
                                                "sameSite": "None"}])
                        log.info("cookie a11y injetado")
                    except Exception as e:
                        log.warning("a11y cookie falhou: %s", str(e)[:80])

                # captura NATIVA da resposta da API: o fetch e feito pelo
                # PROPRIO app (TLS/headers/Sec-Fetch-* do browser). O route
                # interception antigo reenviava a requisicao fora do browser
                # (TLS do Node, sem fetch-metadata) e o WAF da RFB classificava
                # o pedido como "acesso automatizado" (HTTP 400).
                respostas_api = []

                def _on_response(r):
                    if "consulta-restituicao/" in r.url:
                        respostas_api.append(r)

                def _on_request(r):
                    u = r.url
                    if "consulta-restituicao/" in u:
                        hs = r.headers or {}
                        chaves = ("token", "h-captcha-response", "origem",
                                  "aplicativo", "servico", "so", "content-type",
                                  "referer", "x-requested-with")
                        info = {k: (str(hs.get(k, ""))[:20] + ("…" if
                                len(str(hs.get(k, ""))) > 20 else ""))
                                for k in chaves}
                        log.info("REQ API %s hdr=%s", u[-70:], info)
                    elif "apprfb-restituicao/" in u:
                        log.info("REQ APP %s", u[-80:])

                def _on_appresp(r):
                    if ("apprfb-restituicao/" in r.url
                            and "consulta-restituicao/" not in r.url):
                        log.info("RSP APP %s -> %s", r.url[-70:], r.status)

                page.on("response", _on_response)
                page.on("request", _on_request)
                page.on("response", _on_appresp)

                flutter_ok = False
                for _g in range(3):
                    log.info("engine: goto tent %d", _g)
                    try:
                        await page.goto(APP, timeout=90000, wait_until="domcontentloaded")
                    except Exception as e:
                        log.warning('goto falhou: %s', str(e)[:140])
                        await asyncio.sleep(3)
                        continue
                    try:
                        await page.wait_for_selector("flutter-view", timeout=60000, state="attached")
                        flutter_ok = True
                        log.info("engine: app carregado")
                        break
                    except Exception:
                        continue  # WAF/challenge lento — recarrega
                if not flutter_ok:
                    try:
                        await page.screenshot(path=f"/tmp/opencode/eng_flutter_w{self.worker_id}.png")
                        n_fl = await page.evaluate("document.querySelectorAll('flutter-view').length")
                        titulo = await page.title()
                        corpo = await page.evaluate(
                            "document.body ? document.body.innerText.slice(0,120) : ''")
                        log.warning("flutter falha: n=%s titulo='%s' corpo='%s'",
                                    n_fl, titulo[:40], corpo[:100])
                    except Exception:
                        pass
                    return {"status": "ERRO_BROWSER", "erro": "app nao carregou (flutter-view)"}
                await page.wait_for_timeout(random.randint(8000, 10000))
                try:
                    st = await page.evaluate(
                        "() => ({ls: Object.keys(localStorage).map(k => k + '=' +"
                        " String(localStorage.getItem(k)).slice(0, 36)).join('|')"
                        ".slice(0, 380), ss: Object.keys(sessionStorage).map(k =>"
                        " k + '=' + String(sessionStorage.getItem(k)).slice(0, 36))"
                        ".join('|').slice(0, 380)})")
                    log.info("STORAGE %s", st)
                except Exception:
                    pass
                await self._bezier(page, random.randint(400, 900), random.randint(200, 450))

                if not await self._digitar_verificado(page, 683, 160, cpf):
                    return {"status": "ERRO_BROWSER", "erro": "cpf nao digitado"}
                await asyncio.sleep(random.uniform(0.6, 1.2))
                # o ocultador (so iframes >300px = o desafio) protege o picker
                # do desafio auto-aberto; o checkbox (76px) fica visivel.
                # O solver precisa do desafio VISIVEL: para antes dele.
                await self._injetar_ocultador(page)

                # ---- modo 2captcha: token humano remoto, injetado fresco no
                # browser. As tentativas antigas falhavam por TTL (pipeline
                # lento deixava o token expirar) — hoje o fluxo inteiro roda
                # em <2min e o token chega ao CONSULTAR com <60s de vida.
                if os.getenv("CAPTCHA_MODO", "agente") == "2captcha":
                    from . import captcha as mod_2c
                    t0c = time.time()
                    try:
                        token2c = await mod_2c.resolver_hcaptcha(None)
                    except Exception as e:
                        return {"status": "ERRO_CAPTCHA",
                                "erro": f"2captcha: {str(e)[:90]}"}
                    log.info("2captcha token em %.0fs (%s...)", time.time() - t0c,
                             str(token2c)[:14])

                    # RELOAD: a pagina fresca zera o ciclo do desafio
                    # auto-aberto; o token 2captcha sobrevive (validacao por
                    # sitekey, TTL ~2min). Janela pos-reload: CPF+picker+
                    # CONSULTAR em ~25s, antes do desafio re-abrir.
                    await page.goto(APP, timeout=90000, wait_until="domcontentloaded")
                    await page.wait_for_selector("flutter-view", timeout=60000,
                                                 state="attached")
                    await page.wait_for_timeout(random.randint(7000, 9000))
                    await self._injetar_ocultador(page)
                    if not await self._digitar_verificado(page, 683, 160, cpf):
                        return {"status": "ERRO_BROWSER", "erro": "cpf nao digitado (pos-reload)"}
                    await asyncio.sleep(random.uniform(0.5, 1.0))
                    estado = await self._data_picker(page, data_nasc_ddmmaaaa)
                    if estado != "ok":
                        return {"status": "ERRO_BROWSER",
                                "erro": f"date picker: {estado}"}
                    inj = await page.evaluate(
                        """(t) => { let n = 0;
                            document.querySelectorAll(
                                'textarea[id^="h-captcha-response"],'
                                + ' textarea[name="g-recaptcha-response"]')
                              .forEach(e => { e.value = t; n++; });
                            return n; }""", token2c)
                    log.info("token 2captcha injetado em %d textarea(s)", inj)
                    await asyncio.sleep(random.uniform(1.5, 2.5))
                    # o desafio pode ter re-aberto pos-reload: esconde o
                    # overlay (iframe + wrapper) e clica imediatamente na
                    # parte visivel do CONSULTAR
                    await self._esconder_desafio(page)
                    await self._click(page, x=440, y=508)
                    for _ in range(timeout_consulta_s):
                        await asyncio.sleep(1)
                        if respostas_api:
                            break
                    if not respostas_api:
                        await page.screenshot(
                            path=f"/tmp/opencode/engine_w{self.worker_id}.png")
                        return {"status": "ERRO_BROWSER",
                                "erro": "consulta nao capturada (2captcha)"}
                    r0 = respostas_api[-1]
                    st_http = r0.status
                    try:
                        body_txt = await r0.text()
                    except Exception:
                        body_txt = ""
                    if st_http != 200:
                        log.info("consulta http=%s body=%s", st_http,
                                 str(body_txt)[:250])
                    return {"status": "OK" if st_http == 200
                            else f"HTTP_{st_http}",
                            "http": st_http, "body": body_txt}

                # ---- modo proprio: o desafio do widget resolvido com o MEU
                # mouse (bezier humano) + o cerebro do Gemini. O token do
                # widget carrega a assinatura dos meus cliques — a RFB aceita;
                # o token do agente robotico recebe 400 WAF.
                if os.getenv("CAPTCHA_MODO", "proprio") == "proprio":
                    estado = await self._data_picker(page, data_nasc_ddmmaaaa)
                    if estado != "ok":
                        return {"status": "ERRO_BROWSER",
                                "erro": f"date picker: {estado}"}
                    await asyncio.sleep(random.uniform(0.8, 1.5))
                    await self._parar_ocultador(page)   # o solver exige o desafio visivel
                    await self._click(page, x=560, y=409)   # checkbox
                    await asyncio.sleep(4)
                    log.info("pos-checkbox: desafio=%s", await self._desafio_aberto(page))
                    ok_d = None
                    try:
                        ok_d = await self._resolver_desafio_proprio(page)
                    except Exception as e:
                        log.warning("resolver exc: %s",
                                    str(e)[:120] or type(e).__name__)
                        ok_d = False
                    if not ok_d:
                        await page.screenshot(
                            path=f"/tmp/opencode/engine_w{self.worker_id}.png")
                        return {"status": "ERRO_CAPTCHA",
                                "erro": "desafio proprio nao resolvido"}
                    log.info("desafio proprio resolvido — token do widget")
                    await asyncio.sleep(random.uniform(2.0, 3.5))
                    await self._click(page, x=683, y=508)
                    for _ in range(timeout_consulta_s):
                        await asyncio.sleep(1)
                        if respostas_api:
                            break
                    if not respostas_api:
                        await page.screenshot(
                            path=f"/tmp/opencode/engine_w{self.worker_id}.png")
                        return {"status": "ERRO_BROWSER",
                                "erro": "consulta nao capturada (proprio)"}
                    r0 = respostas_api[-1]
                    st_http = r0.status
                    try:
                        body_txt = await r0.text()
                    except Exception:
                        body_txt = ""
                    if st_http != 200:
                        log.info("consulta http=%s body=%s", st_http,
                                 str(body_txt)[:250])
                    return {"status": "OK" if st_http == 200
                            else f"HTTP_{st_http}",
                            "http": st_http, "body": body_txt}

                # agente construido ANTES do picker: o desafio do hCaptcha abre
                # sozinho ~30s apos o load (sem clique no checkbox) e pode
                # interromper o picker no meio — nesse caso resolvemos AGORA
                # (o overlay fica sobre o dialog; os cliques do agente acertam)
                # e refazemos o picker depois, com o timer ja gasto.
                config = AgentConfig(
                    GEMINI_API_KEY=self.gemini_key,
                    CHALLENGE_CLASSIFIER_MODEL="gemini-3.5-flash-lite",
                    IMAGE_CLASSIFIER_MODEL="gemini-3.5-flash-lite",
                    SPATIAL_POINT_REASONER_MODEL="gemini-3.5-flash",
                    SPATIAL_PATH_REASONER_MODEL="gemini-3.5-flash",
                    EXECUTION_TIMEOUT=120,
                    RESPONSE_TIMEOUT=90,
                )
                agent = AgentV(page=page, agent_config=config)

                orig_capture = agent.robotic_arm._capture_spatial_mapping

                async def capture_resiliente(frame_challenge, cache_key, crumb_id):
                    deadline = time.time() + 180
                    ultimo = None
                    while time.time() < deadline:
                        try:
                            return await orig_capture(frame_challenge, cache_key, crumb_id)
                        except Exception as e:
                            ultimo = e
                            if await self._token_widget(page):
                                raise
                            try:
                                novo = await agent.robotic_arm.get_challenge_frame_locator()
                                if novo is not None:
                                    frame_challenge = novo
                            except Exception:
                                pass
                            await asyncio.sleep(2)
                    raise ultimo

                agent.robotic_arm._capture_spatial_mapping = capture_resiliente

                async def get_token():
                    return await self._token_widget(page)

                if os.getenv("HCB_DEBUG"):
                    logging.getLogger("hcaptcha_challenger").setLevel(logging.DEBUG)
                    logging.getLogger("hcaptcha_challenger.agent").setLevel(logging.DEBUG)

                # ---- 1) CAPTCHA ANTES DO FORM: o ciclo click_checkbox ->
                # desafio (payload completo, solve ~45s) e o caminho provado.
                # Feito logo apos o CPF (~15s pos-load), ganha do timer auto
                # (~30s) e o date picker roda depois sem interrupcao.
                token = None
                if await self._desafio_aberto(page):
                    log.info("desafio auto-aberto antes do checkbox")
                else:
                    await agent.robotic_arm.click_checkbox()
                    await asyncio.sleep(2)
                    for _ in range(8):
                        token = await get_token()
                        if token:
                            log.info("passkey silencioso")
                            break
                        await asyncio.sleep(1)
                if not token:
                    # o hCaptcha deste app serve CADEIA de desafios (drag,
                    # multi-select, single-select...) — o token so vem no fim;
                    # cada wait_for_challenge resolve um elo
                    for rodada in range(1, 7):
                        try:
                            await agent.wait_for_challenge()
                        except Exception as e:
                            log.warning("agente excecao: %s", str(e)[:100])
                        for _ in range(20):
                            token = await get_token()
                            if token:
                                break
                            await asyncio.sleep(1)
                        if token:
                            break
                        # re-click apenas se sem token E desafio nao aberto
                        if not await self._desafio_aberto(page):
                            try:
                                await agent.robotic_arm.click_checkbox()
                                await asyncio.sleep(2)
                            except Exception:
                                pass
                if not token:
                    await page.screenshot(path=f"/tmp/opencode/engine_w{self.worker_id}.png")
                    return {"status": "ERRO_CAPTCHA", "erro": "sem token"}

                # ---- 2) date picker (desafio ja encerrado, formulario limpo)
                estado = await self._data_picker(page, data_nasc_ddmmaaaa,
                                                 guard=lambda: self._desafio_aberto(page))
                if estado == "desafio":
                    # raro: timer auto disparou tarde — resolve e refaz
                    log.info("desafio no meio do picker (tarde) — resolvendo")
                    try:
                        await agent.wait_for_challenge()
                    except Exception as e:
                        log.warning("agente excecao: %s", str(e)[:100])
                    tok2 = None
                    for _ in range(12):
                        tok2 = await get_token()
                        if tok2:
                            break
                        await asyncio.sleep(1)
                    if not tok2:
                        await page.screenshot(path=f"/tmp/opencode/engine_w{self.worker_id}.png")
                        return {"status": "ERRO_CAPTCHA", "erro": "desafio tardio sem token"}
                    try:
                        await page.mouse.click(*DP_CANCELAR)
                        await asyncio.sleep(1.2)
                    except Exception:
                        pass
                    estado = await self._data_picker(page, data_nasc_ddmmaaaa,
                                                     guard=lambda: self._desafio_aberto(page))
                if estado != "ok":
                    return {"status": "ERRO_BROWSER", "erro": f"date picker: {estado}"}
                await asyncio.sleep(random.uniform(0.8, 1.4))

                if not await self._overlay_fechado(page):
                    log.warning("overlay nao fechou")
                await asyncio.sleep(random.uniform(2.5, 4.5))

                await self._click(page, x=683, y=508)
                for _ in range(timeout_consulta_s):
                    await asyncio.sleep(1)
                    if respostas_api:
                        break

                if not respostas_api:
                    await page.screenshot(path=f"/tmp/opencode/engine_w{self.worker_id}.png")
                    return {"status": "ERRO_BROWSER", "erro": "consulta nao capturada"}

                r0 = respostas_api[-1]
                status_http = r0.status
                try:
                    body_txt = await r0.text()
                except Exception as e:
                    body_txt = ""
                    log.warning("body indisponivel: %s", str(e)[:80])
                if status_http != 200:
                    log.info("consulta http=%s body=%s", status_http,
                             str(body_txt)[:250])
                return {"status": "OK" if status_http == 200 else f"HTTP_{status_http}",
                        "http": status_http, "body": body_txt}
        finally:
            self._derrubar_bridge()

    def consultar_sync(self, cpf: str, data_nasc_ddmmaaaa: str, exercicio: int) -> dict:
        return asyncio.run(self.consultar(cpf, data_nasc_ddmmaaaa, exercicio))

    async def consultar_async(self, cpf: str, data_nasc_ddmmaaaa: str, exercicio: int) -> dict:
        return await self.consultar(cpf, data_nasc_ddmmaaaa, exercicio)
