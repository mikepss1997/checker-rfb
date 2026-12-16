from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """Configuracao via .env / variaveis de ambiente."""

    # API
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    api_key: str = ""  # se definido, exige header x-api-key nesta checker

    # BDComp (cpf -> data de nascimento)
    bdcomp_url: str = "https://bdcomp-api-production.up.railway.app/pessoas/consulta/"
    bdcomp_api_key: str = ""
    bdcomp_timeout: float = 20.0
    bdcomp_retries: int = 1

    # 2captcha (hCaptcha)
    twocaptcha_api_key: str = ""
    captcha_sitekey: str = "1e7b8462-5e38-4418-9998-74210d909134"
    captcha_website_url: str = "https://www.restituicao.receita.fazenda.gov.br/"
    captcha_timeout_s: int = 180
    captcha_poll_interval_s: float = 5.0
    captcha_max_retries: int = 1  # re-resolver quando a Receita devolver 403

    # Receita Federal
    receita_base_url: str = (
        "https://www.restituicao.receita.fazenda.gov.br/"
        "servicos-rfb-apprfb-restituicao/apprfb-restituicao/"
    )
    receita_timeout: float = 25.0
    receita_retries: int = 1  # retry interno em 429/5xx/timeout
    exercicio_padrao: int = 2026

    # Proxy residencial (par token/IP): o hCaptcha e resolvido ATRAVES do proxy
    # e a consulta sai pelo MESMO IP (hardsession nova por consulta).
    # Template com {session}. Vazio = direto, sem proxy.
    proxy_url_template: str = ""

    # Motor browser (camoufox): 0 = desligado; N workers com perfil persistente
    browser_workers: int = 1
    gemini_api_key: str = ""
    admin_user: str = "admin"
    admin_senha: str = "muda-esta-senha"
    local_worker: bool = True
    mongo_uri: str = "mongodb://localhost:27017"
    mongo_db: str = "checker_rfb"
    browser_timeout_consulta_s: int = 90

    # Controle de carga sobre o servico da RFB
    receita_concurrency: int = 3  # consultas simultaneas
    receita_min_interval_ms: int = 800  # intervalo minimo entre GETs (+ jitter)

    # Batch
    max_batch: int = 1000

    log_level: str = "INFO"

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}


settings = Settings()
