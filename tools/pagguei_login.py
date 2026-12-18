"""Login na conta hCaptcha a11y existente (contato@pagguei.com) — se a conta
estiver verificada, o login estabelece a sessao e o cookie hc_accessibility."""
import asyncio
import json
import re
import sys
from pathlib import Path

OUT = Path("/home/mk/ai-pen/checker-restituicao/a11y_cookies.json")
EMAIL = "contato@pagguei.com"
SENHA = "Pagguei@2026!Brasil"        # 19 chars (minimo do hCaptcha: 15)
SENHA_NOVA = "Pagguei@2026!Brasil"


async def main():
    # modo: --reset  => dispara o email de reset de senha
    if len(sys.argv) > 1 and sys.argv[1] == "--reset":
        from camoufox.async_api import AsyncCamoufox
        perfil = "/home/mk/ai-pen/checker-restituicao/.perfil_a11y"
        async with AsyncCamoufox(headless=True, geoip=False, humanize=True,
                                 persistent_context=True,
                                 user_data_dir=perfil) as ctx:
            page = await ctx.new_page()
            await page.set_viewport_size({"width": 1366, "height": 900})
            await page.goto("https://dashboard.hcaptcha.com/login",
                            timeout=60000, wait_until="domcontentloaded")
            await page.wait_for_timeout(6000)
            inp = page.locator("input[type=email], input[name=email], input#email").first
            await inp.click(timeout=15000)
            await page.keyboard.insert_text(EMAIL)
            await page.wait_for_timeout(800)
            # botao de avancar: linguagem-agnostico
            avancou = False
            for sel in ["button[type=submit]",
                        "button:has-text('Próximo')", "button:has-text('Next')",
                        "button:has-text('Continue')", "button:has-text('Log In')",
                        "button:has-text('Entrar')", "button:has-text('Sign In')"]:
                loc = page.locator(sel).first
                if await loc.count() > 0:
                    await loc.click(timeout=8000)
                    avancou = True
                    break
            print("avancou:", avancou, flush=True)
            await page.wait_for_timeout(5000)
            # link 'esqueceu a senha' por regex no texto
            href = await page.evaluate(
                "() => { const el = [...document.querySelectorAll('a,button')]"
                ".find(e => /forgot|esqueceu/i.test(e.textContent || ''));"
                " return el ? (el.href || el.getAttribute('href') || '') : ''; }")
            print("href forgot:", href[:60], flush=True)
            if href:
                alvo = href if href.startswith("http") else \
                    "https://dashboard.hcaptcha.com" + href
                await page.goto(alvo, timeout=60000, wait_until="domcontentloaded")
            else:
                try:
                    loc = page.locator("a,button").filter(
                        has_text=re.compile("forgot|esqueceu", re.I)).first
                    await loc.click(timeout=8000)
                except Exception as e:
                    print("forgot exc:", str(e)[:80], flush=True)
            await page.wait_for_timeout(5000)
            print("URL reset page:", page.url[:80], flush=True)
            await page.screenshot(path="/tmp/pag_reset1.png")
            inp = page.locator("input[type=email]").first
            await inp.click(timeout=15000)
            await page.keyboard.insert_text(EMAIL)
            await page.wait_for_timeout(700)
            enviado = False
            for sel in ["button[type=submit]", "button:has-text('Submit')",
                        "button:has-text('Enviar')", "button:has-text('Enviar')"]:
                loc = page.locator(sel).first
                if await loc.count() > 0:
                    await loc.click(timeout=8000)
                    enviado = True
                    break
            print("reset enviado:", enviado, flush=True)
            await page.wait_for_timeout(6000)
            await page.screenshot(path="/tmp/pag_reset2.png")
            txt = await page.evaluate("() => document.body.innerText.slice(0, 300)")
            print("POS-RESET:", " ".join(txt.split())[:200], flush=True)
        return

    # modo: --link <url>  => abre o link de login/verificacao no perfil
    # (e onde o cookie hc_accessibility nasce) e salva os cookies
    if len(sys.argv) > 2 and sys.argv[1] == "--link":
        from camoufox.async_api import AsyncCamoufox
        perfil = "/home/mk/ai-pen/checker-restituicao/.perfil_a11y"
        link = sys.argv[2]
        async with AsyncCamoufox(headless=True, geoip=False, humanize=True,
                                 persistent_context=True,
                                 user_data_dir=perfil) as ctx:
            page = await ctx.new_page()
            await page.set_viewport_size({"width": 1366, "height": 900})
            await page.goto(link, timeout=60000, wait_until="domcontentloaded")
            await page.wait_for_timeout(7000)
            # link de RESET: definir a nova senha e logar
            pw_loc = page.locator("input[type=password]")
            if await pw_loc.count() > 0:
                print("link de reset — definindo nova senha", flush=True)
                await pw_loc.first.click(timeout=15000)
                await page.keyboard.insert_text(SENHA_NOVA)
                await page.wait_for_timeout(700)
                # pode ter campo de confirmacao
                campos = await pw_loc.count()
                if campos > 1:
                    await pw_loc.nth(1).click(timeout=10000)
                    await page.keyboard.insert_text(SENHA_NOVA)
                    await page.wait_for_timeout(500)
                for sel in ["button:has-text('Enviar')", "button:has-text('Submit')",
                            "button:has-text('Reset')", "button:has-text('Save')",
                            "button[type=submit]"]:
                    loc = page.locator(sel).first
                    if await loc.count() > 0:
                        print("clicando:", sel, flush=True)
                        await loc.click(timeout=8000)
                        break
                await page.wait_for_timeout(8000)
            await page.screenshot(path="/tmp/pag_link.png")
            txt = await page.evaluate("() => document.body.innerText.slice(0, 300)")
            print("POS-LINK:", " ".join(txt.split())[:200], flush=True)
            print("URL:", page.url[:90], flush=True)
            cookies = await ctx.cookies()
            hc = [c for c in cookies if "hcaptcha" in c.get("domain", "")]
            a11y = [c for c in hc if c.get("name") == "hc_accessibility"]
            print(f"cookies: {len(hc)} | a11y: {len(a11y)}", flush=True)
            if a11y:
                OUT.write_text(json.dumps(hc, indent=1))
                print("SALVO:", OUT, flush=True)
            else:
                print("nomes:", [c.get("name") for c in hc], flush=True)
                # logado? visita o dashboard e a pagina a11y para emitir o cookie
                if "dashboard" in page.url and "email_confirmation" not in page.url:
                    await page.goto("https://dashboard.hcaptcha.com/signup?type=accessibility",
                                    timeout=60000, wait_until="domcontentloaded")
                    await page.wait_for_timeout(7000)
                    cookies = await ctx.cookies()
                    hc = [c for c in cookies if "hcaptcha" in c.get("domain", "")]
                    a11y = [c for c in hc if c.get("name") == "hc_accessibility"]
                    print(f"a11y apos visita: {len(a11y)}", flush=True)
                    if a11y:
                        OUT.write_text(json.dumps(hc, indent=1))
                        print("SALVO:", OUT, flush=True)
        return

    from camoufox.async_api import AsyncCamoufox
    perfil = "/home/mk/ai-pen/checker-restituicao/.perfil_a11y"
    async with AsyncCamoufox(headless=True, geoip=False, humanize=True,
                             persistent_context=True,
                             user_data_dir=perfil) as ctx:
        page = await ctx.new_page()
        await page.set_viewport_size({"width": 1366, "height": 900})
        await page.goto("https://dashboard.hcaptcha.com/login",
                        timeout=60000, wait_until="domcontentloaded")
        await page.wait_for_timeout(6000)
        await page.screenshot(path="/tmp/pag_1_login.png")
        print("pagina login aberta", flush=True)

        # email
        inp = page.locator("input[type=email], input[name=email], input#email").first
        await inp.click(timeout=15000)
        await page.keyboard.insert_text(EMAIL)
        await page.wait_for_timeout(800)
        for sel in ["button:has-text('Continue')", "button:has-text('Next')",
                    "button[type=submit]", "button:has-text('Log In')"]:
            loc = page.locator(sel).first
            if await loc.count() > 0:
                await loc.click(timeout=8000)
                break
        await page.wait_for_timeout(5000)
        await page.screenshot(path="/tmp/pag_2_metodo.png")
        txt = await page.evaluate("() => document.body.innerText.slice(0, 400)")
        print("apos email:", " ".join(txt.split())[:180], flush=True)

        # Sign in with a password (get_by_text exato — as linhas sao DIVs)
        try:
            loc = page.get_by_text("Sign in with a password", exact=True).first
            await loc.click(timeout=8000)
            print("clicou password", flush=True)
        except Exception as e:
            print("click password exc:", str(e)[:80], flush=True)
        await page.wait_for_timeout(5000)
        await page.screenshot(path="/tmp/pag_3_senha.png")

        # senha
        inp = page.locator("input[type=password]").first
        await inp.click(timeout=20000)
        await page.keyboard.insert_text(SENHA)
        await page.wait_for_timeout(700)
        for sel in ["button:has-text('Sign In')", "button:has-text('Sign in')",
                    "button:has-text('Log In')", "button[type=submit]"]:
            loc = page.locator(sel).first
            if await loc.count() > 0:
                await loc.click(timeout=8000)
                break
        await page.wait_for_timeout(8000)
        await page.screenshot(path="/tmp/pag_4_pos_login.png")
        txt = await page.evaluate("() => document.body.innerText.slice(0, 400)")
        print("apos senha:", " ".join(txt.split())[:220], flush=True)
        print("URL:", page.url, flush=True)

        cookies = await ctx.cookies()
        hc = [c for c in cookies if "hcaptcha" in c.get("domain", "")]
        a11y = [c for c in hc if c.get("name") == "hc_accessibility"]
        print(f"cookies hcaptcha: {len(hc)} | a11y: {len(a11y)}", flush=True)
        if a11y:
            OUT.write_text(json.dumps(hc, indent=1))
            print("SALVO:", OUT, flush=True)
        else:
            print("cookies:", [c.get("name") for c in hc], flush=True)
            # se o dashboard carregou, procura o botao de accessibility
            if "dashboard" in page.url:
                await page.goto("https://dashboard.hcaptcha.com/signup?type=accessibility",
                                timeout=60000, wait_until="domcontentloaded")
                await page.wait_for_timeout(6000)
                await page.screenshot(path="/tmp/pag_5_a11y.png")
                txt = await page.evaluate("() => document.body.innerText.slice(0, 500)")
                print("a11y page:", " ".join(txt.split())[:300], flush=True)
                cookies = await ctx.cookies()
                hc = [c for c in cookies if "hcaptcha" in c.get("domain", "")]
                a11y = [c for c in hc if c.get("name") == "hc_accessibility"]
                print(f"a11y apos visita: {len(a11y)}", flush=True)
                if a11y:
                    OUT.write_text(json.dumps(hc, indent=1))
                    print("SALVO:", OUT, flush=True)


asyncio.run(main())
