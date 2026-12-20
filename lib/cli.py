"""Orquestração compartilhada pelo instalar e pelo ecc-atualizar."""
import os
import sys
from pathlib import Path

import diario
import nucleo
import plano
from nucleo import Erro


def descrever(op):
    t = op["tipo"]
    if t == "link":
        return f"retirar link {op['dst']}" if op["alvo"] is None else f"ligar {op['dst']} -> {op['alvo']}"
    if t == "trecho":
        acao = "retirar trecho de" if not op["novo"] else ("trocar trecho em" if op["antigo"] else "acrescentar a")
        return f"{acao} {op['dst']}"
    if t == "json":
        return f"mesclar JSON em {op['dst']}"
    return f"plugin {op['cli']}: " + "; ".join(" ".join(c) for c in op["cmds"])


def abertas_desfeitas(c, d):
    """Desfaz o que um SIGKILL deixou aberto: da primeira operação pendente até o fim do diário."""
    idx = next((i for i, o in enumerate(d.ops) if o.get("estado") == "pendente"), None)
    if idx is None:
        return []
    alvo, restantes = d.ops[idx:], []
    falhas = diario.desfazer_ops(alvo, c, d, restantes)
    d.m["ops"] = d.ops[:idx] + diario.manter(alvo, restantes)
    d.salvar()
    print(f"diário: {len(alvo)} operação(ões) interrompida(s) desfeita(s)")
    return falhas


def preparar(c, d):
    """build/<tag>, build/atual e TOMLs do Codex. Devolve o que mudou, para a volta."""
    raiz, tag = c.raiz, nucleo.tag_instalada(c.raiz)
    pessoais = nucleo.agentes_pessoais(raiz / "agents/claude", c.overlay / "agents/claude" if c.overlay else None)
    anterior = nucleo.atual(raiz)
    if nucleo.preparar_build(raiz, tag, pessoais, c.avisos):
        print(f"build/{tag} preparado")
    if anterior != tag:
        nucleo.trocar_atual(raiz, tag)
    nucleo.gerar_tomls(raiz, pessoais)
    return anterior


def voltar_atual(c, anterior):
    if anterior and (c.raiz / "build" / anterior).is_dir():
        nucleo.trocar_atual(c.raiz, anterior)


def aplicar(c, d, completo=True, passo=None):
    """Prepara o build, executa as operações que faltam e valida. Qualquer falha desfaz o que esta execução fez."""
    falhas = abertas_desfeitas(c, d)
    if falhas:  # um lote anterior não voltou: nada novo é escrito por cima
        return None, [], falhas, Erro("a recuperação de um lote anterior falhou; nada novo foi escrito")
    inicio = len(d.ops)
    anterior = None
    try:
        if completo:
            anterior = preparar(c, d)
            if passo:
                passo("build")
        p = plano.planejar(c, d)
        ops = p.ops
        d.m["overlay"] = str(c.overlay) if c.overlay else None
        d.m["sem_plugins"] = c.sem_plugins
        d.salvar()
        diario.rodar(ops, c, d)
        cfg = c.codex / "config.toml"
        if any(o.get("dst", "").endswith("config.toml") for o in ops):
            ok, erro = nucleo.toml_ok(cfg)
            if not ok:
                raise Erro(f"{cfg} ficaria inválido: {erro}")
        return p, ops, falhas, None
    except BaseException as e:  # inclui Ctrl-C: a instalação nunca fica pela metade
        voltar_atual(c, anterior)
        feitas, restantes = d.ops[inicio:], []
        falhas += diario.desfazer_ops(feitas, c, d, restantes)
        d.m["ops"] = d.ops[:inicio] + diario.manter(feitas, restantes)  # o que não voltou fica no diário
        d.salvar()
        return None, [], falhas, e


def relatar_conflitos(c):
    for l in c.conflitos:
        print(f"conflito: {l}")
    for l in c.avisos:
        print(f"aviso: {l}")


def principal_erro(e):
    print(f"ERRO: {e}", file=sys.stderr)
    return 1
