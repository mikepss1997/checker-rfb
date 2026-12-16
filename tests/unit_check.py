"""Testes unitarios sem dependencias externas: python3 tests/unit_check.py"""

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.util import (  # noqa: E402
    data_para_url,
    normalizar_cpf,
    normalizar_data,
    validar_exercicio,
)
from app.receita import parse_resposta  # noqa: E402

ok = 0


def check(nome, cond):
    global ok
    assert cond, f"FALHOU: {nome}"
    ok += 1
    print(f"  ok - {nome}")


# ---- CPF
print("CPF:")
check("cpf valido", normalizar_cpf("131.297.434-64") == "13129743464")
check("cpf dv errado", normalizar_cpf("13129743465") is None)
check("cpf sequencia", normalizar_cpf("11111111111") is None)
check("cpf curto", normalizar_cpf("1234") is None)
check("cpf vazio", normalizar_cpf("") is None)

# ---- datas
print("Datas:")
check("dd/mm/aaaa", normalizar_data("06/04/2001") == "06/04/2001")
check("aaaa-mm-dd", normalizar_data("2001-04-06") == "06/04/2001")
check("ddmmaaaa", normalizar_data("06042001") == "06/04/2001")
check("data invalida", normalizar_data("31/02/2000") is None)
check("data url", data_para_url("06/04/2001") == "20010406")
check("data nula", normalizar_data(None) is None)

# ---- exercicio
print("Exercicio:")
ano_atual = __import__("datetime").date.today().year
check("ano corrente", validar_exercicio(str(ano_atual), ano_atual) == ano_atual)
check("2008 ok", validar_exercicio("2008", ano_atual) == 2008)
check("2007 invalido", validar_exercicio("2007", ano_atual) is None)
check("lixo invalido", validar_exercicio("abc", ano_atual) is None)
check("float 2026.0", validar_exercicio("2026.0", ano_atual) == 2026)

# ---- parse/classificacao RFB (shape extraido do app oficial)
print("Classificacao RFB:")
base = {
    "cpf": "13129743464",
    "exercicio": 2026.0,
    "nomeContribuinte": "ALEXANDRA BARROSO CAVALCANTE",
    "resultado": "iar",
    "situacao": "Imposto a restituir",
    "observacoes": None,
    "fila": None,
    "tipoDeclaracao": "ORIGINAL",
    "existeDeclaracao": True,
    "valorRestituicaoOriginal": 1000.0,
    "valorRestituicaoCorrigido": 1123.45,
    "restituicao": {
        "lote": 5,
        "dataDisponibilidade": "16/06/2026",
        "situacaoRestituicao": "Enviada para o Banco do Brasil",
        "mensagemPeres": None,
    },
    "dadosBancarios": {"banco": "001", "agencia": "1234", "conta": "56789-0", "chavePix": None},
    "debAutomatico": None,
}

c = parse_resposta(base, "13129743464", 2026)
check("iar -> A_RESTITUIR", c["classificacao"] == "A_RESTITUIR")
check("exercicio 2026.0 -> 2026", c["exercicio"] == 2026)
check("valor corrigido", c["valor_corrigido"] == 1123.45)
check("lote", c["restituicao"]["lote"] == 5)
check("dados bancarios", c["dados_bancarios"]["conta"] == "56789-0")

b2 = dict(base, resultado="iap", restituicao=None)
check("iap -> A_PAGAR", parse_resposta(b2, "x", 2026)["classificacao"] == "A_PAGAR")

b3 = dict(base, resultado="ssi", restituicao=None)
check("ssi -> SEM_SALDO", parse_resposta(b3, "x", 2026)["classificacao"] == "SEM_SALDO")

b4 = dict(base, resultado="indeterminado", situacao="Declara&ccedil;&atilde;o n&atilde;o encontrada", restituicao=None)
check("indeterminado+n&atilde;o -> NAO_ENCONTRADA", parse_resposta(b4, "x", 2026)["classificacao"] == "NAO_ENCONTRADA")

b5 = dict(base, resultado="indeterminado", situacao="Erro inesperado", restituicao=None)
check("indeterminado sem 'nao' -> OUTRO", parse_resposta(b5, "x", 2026)["classificacao"] == "OUTRO")

b6 = dict(base, resultado="iar", situacao="Contribuinte bloqueado")
check("bloqueado -> BLOQUEADO", parse_resposta(b6, "x", 2026)["classificacao"] == "BLOQUEADO")

print(f"\n{ok} testes OK")
