# Checker Restituição IRPF — API

Consulta automática de restituição do IRPF na Receita Federal
(https://www.restituicao.receita.fazenda.gov.br/), resolvendo a data de
nascimento via **BDComp** e o **hCaptcha** via **2captcha**.

## Como o site funciona (recon do app oficial)

O site é um app Flutter Web que chama uma API REST própria:

```
GET https://www.restituicao.receita.fazenda.gov.br/servicos-rfb-apprfb-restituicao/apprfb-restituicao/
        consulta-restituicao/{cpf11}/{exercicio}/{aaaammdd}

h-captcha-response: {token_hcaptcha}     ← HEADERS, não query string
origem: web
token: {vazio na web / JWT no fluxo app}
aplicativo: RESTITUICAO
servico: consultar_restituicao
so: WE
```

- **hCaptcha** sitekey `1e7b8462-5e38-4418-9998-74210d909134` (validação server-side; sem token → `403` sem body)
- **Binding de IP observado:** token proxyless (cunhado no IP do worker do solver) rejeitado com 403;
  token cunhado via proxy residencial + consulta saindo do **mesmo IP** (socks5 hardsession) → 200.
  Por isso o default é **par token/IP**: sessão nova por consulta.
- Exercícios aceitos: ano corrente → 2008
- Token de captcha é **single-use** (1 resolve por consulta)
- Resposta (JSON): `situacao`, `resultado` (`iar`=a restituir, `iap`=a pagar, `ssi`=sem saldo,
  `indeterminado`=sem declaração), `nomeContribuinte`, `restituicao{lote, dataDisponibilidade,
  situacaoRestituicao}`, `valorRestituicaoOriginal/Corrigido`, `dadosBancarios`, `debAutomatico`, etc.

## Fluxo da checker

```
CPF ──> valida DV ──> BDComp (DT_NASCIMENTO) ──> 2captcha resolve hCaptcha ──> GET RFB ──> JSON normalizado
                        │ (ou data informada na request)
                        └─ SEM registro → status SEM_DATA_NASCIMENTO
```

## Instalação e execução

```bash
cd checker-restituicao
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # já existe .env com a key BDComp; preencha TWOCAPTCHA_API_KEY
./run.sh                # uvicorn em 0.0.0.0:8000 — docs em http://localhost:8000/docs
```

## Endpoints

### `GET /health`
```json
{"status":"ok","exercicio_padrao":2026,"bdcomp_configurado":true,"twocaptcha_configurado":true}
```

### `POST /v1/check` — CPF único
```bash
curl -s localhost:8000/v1/check -H 'Content-Type: application/json' -d '{"cpf":"131.297.434-64"}'
# opcional: {"cpf":"...","exercicio":"2025","data_nascimento":"06/04/2001"}
```
Resposta:
```json
{
  "cpf": "13129743464",
  "status": "SUCESSO",
  "exercicio": "2026",
  "nome": "...",
  "data_nascimento": "06/04/2001",
  "fonte_data_nascimento": "bdcomp",
  "consulta": {
    "classificacao": "A_RESTITUIR",
    "situacao": "Imposto a restituir",
    "restituicao": {"lote": 5, "data_disponibilidade": "16/06/2026", "situacao": "..."},
    "valor_original": 1000.0, "valor_corrigido": 1123.45,
    "dados_bancarios": {...}
  },
  "bruto": { ...JSON original da RFB... },
  "etapas": {"bdcomp": {...}, "captcha": {...}, "receita": {...}},
  "duracao_ms": 32000
}
```

### `POST /v1/check/lote` — lista (síncrono)
```bash
curl -s localhost:8000/v1/check/lote -H 'Content-Type: application/json' -d '{
  "cpfs": ["131.297.434-64", "123.456.789-09"],
  "exercicio": "2026",
  "concurrency": 3
}'
# também aceita "itens":[{"cpf":"...","data_nascimento":"01/02/1990"}] (override por item)
```
Retorna `resumo` (por status/classificação) + `resultados[]` na mesma chamada.
Limite padrão: 1000 CPFs por chamada (`MAX_BATCH`). **Importante:** modo síncrono —
cada consulta custa ~15–40 s (captcha 2captcha); estime tempo ≈ `N / concurrency × 30 s`.

### `GET /v1/exercicios`
Lista de exercícios válidos (ano corrente → 2008).

## Status de retorno (por CPF)

| status | significado |
|---|---|
| `SUCESSO` | consultado — ver `consulta.classificacao` (`A_RESTITUIR`, `A_PAGAR`, `SEM_SALDO`, `OUTRO`) |
| `NAO_ENCONTRADA` | RFB: nenhuma declaração para o CPF/exercício |
| `BLOQUEADO` | RFB respondeu bloqueio |
| `CPF_INVALIDO` | DV não confere (não gasta captcha) |
| `SEM_DATA_NASCIMENTO` | BDComp não tem o CPF |
| `ERRO_BDCOMP` | falha/auth na BDComp |
| `ERRO_CAPTCHA` | 2captcha falhou ou RFB recusou o token (403) |
| `ERRO_RECEITA` | erro HTTP/parse na RFB |
| `ERRO_PARAMETRO` | exercício/data inválidos |

## Configuração (`.env`)

| var | default | função |
|---|---|---|
| `API_KEY` | vazio | se setada, exige `x-api-key` nesta API |
| `BDCOMP_API_KEY` | — | key da BDComp |
| `TWOCAPTCHA_API_KEY` | — | key 2captcha |
| `EXERCICIO_PADRAO` | 2026 | exercício quando não informado |
| `PROXY_URL_TEMPLATE` | — | proxy http/socks; se setado, captcha é resolvido VIA proxy e a consulta sai do mesmo IP (binding token/IP). Ex: `http://user:pass_country-BR@select.gmproxys.com:1000` (porta 1000 = HTTP, 1002 = SOCKS5) |
| `RECEITA_CONCURRENCY` | 3 | consultas simultâneas à RFB |
| `RECEITA_MIN_INTERVAL_MS` | 800 | intervalo mínimo entre GETs (+ jitter) |
| `CAPTCHA_MAX_RETRIES` | 1 | re-resolves quando RFB devolve 403 |
| `MAX_BATCH` | 1000 | limite por chamada de lote |

## Notas operacionais

- **Custo:** 1 resolve hCaptcha por consulta (~US$ 2,99/1000 no 2captcha ≈ R$ 0,02/CPF).
- **Rate:** defaults conservadores contra o serviço da RFB (≤ ~4 req/s por instância).
  Para volumes altos, suba `RECEITA_CONCURRENCY` com moderação e monitore 403/429.
- **Token single-use:** cada consulta resolve um captcha novo; não reaproveitar tokens.
- A RFB pode alterar a API (app Flutter é recompilado); o contrato aqui reflete o bundle
  de dez/2026 (`main.dart.js`).
- Uso responsável: consultar apenas CPFs com base legítima (clientes/própria base).

---

## Estado da integração (dez/2026) — leia antes de produzir

### O que está 100% funcional
- API (single + lote), BDComp, validação de CPF, throttle, contrato RFB (headers).
- Automação do app real em camoufox: campos com **digitação verificada dígito-a-dígito**
  (read-back em `input.flt-text-editing`), checkbox humanizado, token hCaptcha capturado
  da rede (`checkcaptcha → generated_pass_UUID`) via `ctx.route`.
- Consulta disparada pelo próprio app e resposta capturada (route interception).

### O gargalo restante (único)
O gateway SERPRO responde **"acesso automatizado"** quando o *score de confiança* da
sessão hCaptcha está baixo. O hCaptcha ainda serve, para sessões não-confiáveis, o
desafio de arrastar letra em canvas (difícil para solvers por coordenadas).

### Caminhos para fechar (em ordem)
1. **`tools/experimento_gemini.py`** — integração `hcaptcha-challenger AgentV` +
   Gemini (`gemini-3.5-flash-lite`), com capture resiliente e re-hunt de frame.
   Resolve grids/select/drag; o debug restante é visual (acompanhar 1 tentativa
   com `headless=False` para ver o que o hCaptcha faz com as respostas).
2. **BrightData Web Unlocker** com Captcha Solver (zona criada no painel).
3. **Volume alto**: contratar a API SERPRO (exige autorização do contribuinte —
   Compartilha Receita; não serve para massa sem consentimento).

### Variáveis de ambiente novas
```
GEMINI_API_KEY=...        # para hcaptcha-challenger (gemini-3.5-flash-lite)
BROWSER_WORKERS=0         # >0 ativa o motor browser no futuro
PROXY_URL_TEMPLATE=socks5://user:pass_hardsession-{session}@host:1002
```
