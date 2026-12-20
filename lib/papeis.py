"""Tabela de modelos por papel: carrega (público + overlay), valida e resolve o papel de cada agent."""
import hashlib
import json
import re
from pathlib import Path

import nucleo

EFFORT_CLAUDE = ("low", "medium", "high", "xhigh", "max")
EFFORT_CODEX = EFFORT_CLAUDE + ("ultra",)
MODELO = re.compile(r"^[A-Za-z0-9._\[\]-]+$")
NOME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
SECOES = ("papeis", "agentes", "variantes_codex")


class Tabela(dict):
    """Dict compatível com papeis.json, com origem interna para precedência explícita de padrões."""
    pass


def _ler(arq, obrigatorio):
    try:
        texto = Path(arq).read_text()
    except FileNotFoundError:
        if obrigatorio:
            raise nucleo.Erro(f"{arq} não existe")
        return {}
    try:
        dados = json.loads(texto)
    except ValueError as e:
        raise nucleo.Erro(f"{arq} inválido: {e}")
    if not isinstance(dados, dict):
        raise nucleo.Erro(f"{arq} inválido: esperava um objeto JSON")
    for k in SECOES:
        if not isinstance(dados.get(k, {}), dict):
            raise nucleo.Erro(f"{arq}: `{k}` deve ser um objeto")
    return dados


def _validar_cliente(nome, cliente, dados, efforts, chave_effort):
    if not isinstance(dados, dict) or not isinstance(dados.get("model"), str) or not MODELO.match(dados["model"]):
        raise nucleo.Erro(f"papel {nome}: {cliente}.model ausente ou inválido (use letras, números, . _ [ ] -)")
    e = dados.get(chave_effort)
    if e is not None and e not in efforts:
        raise nucleo.Erro(f"papel {nome}: {cliente}.{chave_effort} {e!r} inválido; use {'|'.join(efforts)}")


def _validar(t, nomes):
    for nome, p in t["papeis"].items():
        if not isinstance(p, dict):
            raise nucleo.Erro(f"papel {nome} inválido")
        _validar_cliente(nome, "claude", p.get("claude"), EFFORT_CLAUDE, "effort")
        _validar_cliente(nome, "codex", p.get("codex"), EFFORT_CODEX, "model_reasoning_effort")
    if not isinstance(t["padrao"], str) or t["padrao"] not in t["papeis"]:
        raise nucleo.Erro(f"padrao {t['padrao']!r} não é um papel da tabela")
    for agente, papel in t["agentes"].items():
        if not isinstance(papel, str) or papel not in t["papeis"]:
            raise nucleo.Erro(f"agentes.{agente}: papel {papel!r} não existe")
    for nome, v in t["variantes_codex"].items():
        if not NOME.match(nome) or not isinstance(v, dict) or not isinstance(v.get("papel"), str) or v["papel"] not in t["papeis"]:
            raise nucleo.Erro(f"variantes_codex.{nome}: nome ou papel inválido")
        if not isinstance(v.get("de"), str) or not NOME.fullmatch(v["de"]) or v["de"] == nome:
            raise nucleo.Erro(f"variantes_codex.{nome}: origem do agent inválida")
        if nomes is not None and v["de"] not in nomes:
            raise nucleo.Erro(f"variantes_codex.{nome}: o agent {v['de']!r} não existe")
        if nome in nucleo.ECC_AGENTES or (nomes is not None and nome in nomes):
            raise nucleo.Erro(f"variantes_codex.{nome}: o nome já é de um agent")


def carregar(raiz, overlay=None, nomes=None):
    """Tabela fundida e validada: {papeis, padrao, agentes, variantes_codex}. `nomes` são os agents pessoais (valida variantes)."""
    pub = _ler(Path(raiz) / "modelos/papeis.json", True)
    ov = _ler(Path(overlay) / "papeis.json", False) if overlay else {}
    t = Tabela({k: {**pub.get(k, {}), **ov.get(k, {})} for k in SECOES})
    t["padrao"] = ov.get("padrao", pub.get("padrao"))
    agentes, origens = {}, {}
    for nome, papel in ov.get("agentes", {}).items():
        agentes[nome], origens[nome] = papel, "overlay"
    for nome, papel in pub.get("agentes", {}).items():
        if nome not in agentes:
            agentes[nome], origens[nome] = papel, "publico"
    t["agentes"] = agentes
    t.origem_agentes = origens
    _validar(t, None if nomes is None else set(nomes))
    return t


def papel_de(tabela, nome):
    """Papel do agent: exato; depois overlay, público; em cada nível, padrão mais longo e nome alfabético."""
    nome = nome.rpartition(":")[2]
    ag = tabela["agentes"]
    if nome in ag:
        return ag[nome]
    origens = getattr(tabela, "origem_agentes", {})
    achados = [(0 if origens.get(p) == "overlay" else 1, -len(p), p, papel) for p, papel in ag.items()
               if "*" in p and re.fullmatch(".*".join(re.escape(x) for x in p.split("*")), nome)]
    return min(achados)[3] if achados else None


def modelo(tabela, papel, cliente):
    return tabela["papeis"][papel][cliente]


def impressao(tabela):
    dados = {"tabela": dict(tabela), "origens_agentes": sorted(getattr(tabela, "origem_agentes", {}).items())}
    return hashlib.sha256(json.dumps(dados, sort_keys=True).encode()).hexdigest()
