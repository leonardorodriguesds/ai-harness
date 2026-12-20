"""Diário de operações: cada operação entra no manifesto antes de executar e se desfaz de forma estrutural."""
import copy
import fcntl
import json
import os
import re
import shutil
import signal
import tempfile
import time
from pathlib import Path

import nucleo
from nucleo import Erro, gravar, ler, real, run, sha_arquivo, mkdirs, _chave


class Diario:
    def __init__(self, estado, escreve=False, proibidas=()):
        self.estado = Path(estado)
        if nucleo.dentro_de(self.estado, proibidas):
            raise Erro(f"a pasta de estado {self.estado} fica dentro de {', '.join(str(p) for p in proibidas if p)}; "
                       "ela guarda cópias de configuração e não pode ser versionada (use XDG_STATE_HOME)")
        self.arq = self.estado / "manifesto.json"
        self.trava = None
        if escreve:
            self._pasta_estado()
            self.trava = open(self.estado / ".trava", "a")
            fcntl.flock(self.trava, fcntl.LOCK_EX)  # uma execução que escreve por vez; a outra espera
        try:
            self.m = json.loads(self.arq.read_text())
        except FileNotFoundError:
            self.m = {"versao": 1, "overlay": None, "ops": [], "plugins": {}}
        except (OSError, ValueError) as e:
            raise Erro(f"manifesto ilegível em {self.arq} ({e}); corrija-o ou remova-o à mão antes de seguir")
        self.backup = None
        self.n = 0
        self.gerados_em_execucao = False

    def _pasta_estado(self):
        self.estado.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.estado, 0o700)

    @property
    def ops(self):
        return self.m["ops"]

    def salvar(self):
        self._pasta_estado()
        gravar(self.arq, json.dumps(self.m, indent=1, ensure_ascii=False) + "\n", modo=0o600)

    def pasta_backup(self):
        if not self.backup:
            self.backup = self.estado / "backup" / f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"
            self._pasta_estado()
            (self.estado / "backup").mkdir(exist_ok=True, mode=0o700)
            self.backup.mkdir(exist_ok=True, mode=0o700)
        return self.backup

    def _destino(self, origem):
        self.n += 1
        return self.pasta_backup() / f"{self.n}-{Path(origem).name}"

    def guardar(self, origem):
        """Copia um arquivo ou pasta (sem seguir links) para o backup e devolve o novo caminho."""
        origem = Path(real(origem))  # um config que é link: guarda os bytes do destino real
        dest = self._destino(origem)
        if origem.is_dir():
            shutil.copytree(origem, dest, symlinks=True)
        else:
            shutil.copy2(origem, dest)
        return str(dest)

    def guardar_bytes(self, nome, dados):
        dest = self._destino(nome)
        dest.write_bytes(dados)
        os.chmod(dest, 0o600)
        return str(dest)

    def mover(self, origem, dest):
        shutil.move(str(origem), str(dest))

    def abertas(self):
        return [o for o in self.ops if o.get("estado") == "pendente"]


# ---- merge de JSON -----------------------------------------------------------------------

def mesclar(atual, desejado, caminho, adicoes):
    """Listas por união, dicionários recursivos, escalar só se a chave faltar. Registra só o que acrescentou."""
    for k, v in desejado.items():
        if k not in atual:
            atual[k] = copy.deepcopy(v)
            adicoes.append({"caminho": caminho + [k], "valor": v})
        elif isinstance(v, dict) and isinstance(atual[k], dict):
            mesclar(atual[k], v, caminho + [k], adicoes)
        elif isinstance(v, list) and isinstance(atual[k], list):
            for item in v:
                if item not in atual[k]:
                    atual[k].append(copy.deepcopy(item))
                    adicoes.append({"caminho": caminho + [k], "item": item})


def _ir(dados, caminho):
    for k in caminho:
        if not isinstance(dados, dict) or k not in dados:
            return None
        dados = dados[k]
    return dados


def _remover(dados, chave, valor):
    """Tira de `dados[chave]` o que é nosso, sem apagar o que o usuário acrescentou depois."""
    if chave not in dados:
        return
    atual = dados[chave]
    if atual == valor:
        del dados[chave]
    elif isinstance(atual, list) and isinstance(valor, list):
        for item in valor:
            if item in atual:
                atual.remove(item)
    elif isinstance(atual, dict) and isinstance(valor, dict):
        for k, v in valor.items():
            _remover(atual, k, v)


def desfazer_json(dados, op):
    for a in reversed(op["adicoes"]):
        if "item" in a:
            lista = _ir(dados, a["caminho"])
            if isinstance(lista, list) and a["item"] in lista:
                lista.remove(a["item"])
        else:
            pai = _ir(dados, a["caminho"][:-1])
            if isinstance(pai, dict):
                _remover(pai, a["caminho"][-1], a["valor"])
    for t in reversed(op["trocas"]):
        lista = _ir(dados, t["caminho"])
        if not isinstance(lista, list):
            continue
        if t["para"] is None:
            if t["de"] not in lista:
                lista.append(t["de"])
        elif t["para"] in lista:
            lista[lista.index(t["para"])] = t["de"]


def aplicar_trocas(dados, trocas):
    for t in trocas:
        lista = _ir(dados, t["caminho"])
        if not isinstance(lista, list) or t["de"] not in lista:
            continue
        i = lista.index(t["de"])
        if t["para"] is None:
            del lista[i]
        else:
            lista[i] = t["para"]


def serializar(dados):
    return json.dumps(dados, indent=2, ensure_ascii=False) + "\n"


# ---- Codex: marketplaces restaurados por arquivo ------------------------------------------

def _nossas(texto):
    """Faixas das seções do ECC, sem os comentários e brancos finais (que são do usuário ou da seção seguinte)."""
    s = nucleo.secoes(texto)
    return {k: (f[0], f[0] + len(nucleo.trecho_secao(texto, f).splitlines(keepends=True)))
            for k, f in s.items() if k in (("marketplaces", "ecc"), ("plugins", "ecc@ecc"))}


def _pastas_codex(codex):
    return {"cache": Path(codex) / "plugins/cache/ecc", "tmp": Path(codex) / ".tmp/marketplaces/ecc"}


def _sem_secoes(texto, faixas):
    """Tira as faixas de linhas (e a linha em branco que as separava do que vem antes), pelos índices originais."""
    linhas = texto.splitlines(keepends=True)
    fora = set()
    for ini, fim in faixas:
        fora.update(range(ini - 1 if ini > 0 and not linhas[ini - 1].strip() else ini, fim))
    return "".join(l for i, l in enumerate(linhas) if i not in fora)


def _sem_nossas(texto):
    return _sem_secoes(texto, _nossas(texto).values())


def _pais_codex(codex):
    c = Path(codex)
    return [c / ".tmp", c / ".tmp/marketplaces", c / "plugins", c / "plugins/cache"]


def _snap_pastas(d, pastas, pais):
    return {"pastas": {n: d.guardar(p) for n, p in pastas.items() if p.is_dir()},
            "pais": [str(p) for p in pais if not p.exists()]}


def _rest_pastas(snap, pastas):
    for nome, p in pastas.items():
        shutil.rmtree(p, ignore_errors=True)
        if snap["pastas"].get(nome):
            p.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(snap["pastas"][nome], p, symlinks=True)
    _rmdirs(snap["pais"])


def snapshot_codex(d, codex):
    cfg = Path(codex) / "config.toml"
    texto = ler(cfg)
    snap = {"secoes": {".".join(k): nucleo.trecho_secao(texto, f) for k, f in _nossas(texto).items()},
            "config": d.guardar(cfg) if cfg.exists() else None}
    snap.update(_snap_pastas(d, _pastas_codex(codex), _pais_codex(codex)))
    return snap


def _texto_secoes(texto):
    return {".".join(k): nucleo.trecho_secao(texto, f) for k, f in _nossas(texto).items()}


def restaurar_codex(snap, codex):
    """Devolve a config e as pastas do ECC ao que eram, por arquivo e sem rede.

    Só volta o que ainda é como o CLI deixou; seção que o usuário mudou depois fica como está.
    """
    cfg = Path(codex) / "config.toml"
    texto = ler(cfg)
    atuais, pos = _texto_secoes(texto), snap.get("pos")
    mantidas = {n for n, t in atuais.items()
                if pos is not None and n in pos and t != pos[n] and t != snap["secoes"].get(n)}
    for n in sorted(mantidas):
        print(f"aviso: [{n}] em {cfg} foi mudada depois da instalação; mantida")
    resto = _sem_secoes(texto, [f for k, f in _nossas(texto).items() if ".".join(k) not in mantidas])
    original = ler(snap["config"]) if snap["config"] else None
    apagadas = {n for n in snap["secoes"] if pos is not None and n in pos and n not in atuais}  # o usuário as apagou
    if original is not None and not mantidas and not apagadas and _sem_nossas(original) == resto:
        novo = original  # o resto não mudou, byte a byte: devolve o original
    elif original is None and not resto.strip():
        novo = None
    else:
        novo = resto
        for nome, trecho in snap["secoes"].items():
            if nome not in mantidas and nome not in apagadas:
                novo += ("" if not novo or novo.endswith("\n") else "\n") + ("\n" if novo else "") + trecho
    if novo is None:
        if cfg.exists():
            cfg.unlink()
    elif novo != texto:
        gravar(cfg, novo)
    _rest_pastas(snap, _pastas_codex(codex))


# ---- Claude: entradas do ECC nos JSONs do CLI, restauradas por arquivo ---------------------

CLAUDE_JSONS = (("settings.json", (("enabledPlugins", "ecc@ecc"), ("extraKnownMarketplaces", "ecc"), ("pluginConfigs", "ecc@ecc"))),
                ("plugins/known_marketplaces.json", (("ecc",),)),
                ("plugins/installed_plugins.json", (("plugins", "ecc@ecc"),)))


def _pastas_claude(claude):
    return {"cache": Path(claude) / "plugins/cache/ecc", "mkt": Path(claude) / "plugins/marketplaces/ecc"}


def _pais_claude(claude):
    c = Path(claude) / "plugins"
    return [c, c / "cache", c / "marketplaces"]


def _json_ou_vazio(f):
    try:
        dados = json.loads(ler(f) or "{}")
    except ValueError as e:
        raise Erro(f"{f} ilegível: {e}")
    return dados if isinstance(dados, dict) else {}


VOLATEIS = ("lastUpdated", "installedAt")  # o CLI reescreve a cada `update`; não é escolha do usuário


def _limpo(v):
    if isinstance(v, dict):
        return {k: _limpo(x) for k, x in v.items() if k not in VOLATEIS}
    return [_limpo(x) for x in v] if isinstance(v, list) else v


def _valor(dados, cam):
    pai = _ir(dados, cam[:-1])
    ex = isinstance(pai, dict) and cam[-1] in pai
    return [ex, _limpo(pai[cam[-1]]) if ex else None]


def _marketplace(rel, cam):
    return cam == ["extraKnownMarketplaces", "ecc"] or (rel.endswith("known_marketplaces.json") and cam == ["ecc"])


def pos_claude(snap, claude):
    """Como as entradas do ECC ficaram depois do CLI: a volta só mexe no que ainda está assim."""
    return {e["rel"]: [_valor(_json_ou_vazio(Path(claude) / e["rel"]), it["caminho"]) for it in e["itens"]] for e in snap["json"]}


def snapshot_claude(d, claude):
    snap = {"json": []}
    for rel, caminhos in CLAUDE_JSONS:
        f = Path(claude) / rel
        dados = _json_ou_vazio(f)
        e = {"rel": rel, "existia": f.exists(), "backup": d.guardar(f) if f.exists() else None, "itens": []}
        for cam in caminhos:
            pais, atual = [], dados
            for k in cam[:-1]:
                ex = isinstance(atual, dict) and k in atual
                pais.append(ex)
                atual = atual[k] if ex else None
            ex = isinstance(atual, dict) and cam[-1] in atual
            e["itens"].append({"caminho": list(cam), "pais": pais, "existia": ex, "valor": atual[cam[-1]] if ex else None})
        snap["json"].append(e)
    snap.update(_snap_pastas(d, _pastas_claude(claude), _pais_claude(claude)))
    return snap


def restaurar_claude(snap, claude):
    """Devolve só as entradas do ECC; o que outros plugins ou o usuário mudaram nos mesmos arquivos fica."""
    mudou = set()
    for e in snap["json"]:  # primeiro decide o conjunto: marketplace nos dois arquivos volta junto ou fica junto
        pos = (snap.get("pos") or {}).get(e["rel"])
        dados = _json_ou_vazio(Path(claude) / e["rel"])
        for i, it in enumerate(e["itens"]):
            v = _valor(dados, it["caminho"])
            # mudado = diferente do pós-instalação E do original (já voltado por uma volta interrompida)
            if pos and v != pos[i] and v != [it["existia"], _limpo(it["valor"])]:
                mudou.add((e["rel"], i))
    mk_mudou = any(_marketplace(e["rel"], e["itens"][i]["caminho"]) for e in snap["json"] for i in range(len(e["itens"]))
                   if (e["rel"], i) in mudou)
    for e in snap["json"]:
        f = Path(claude) / e["rel"]
        if not f.exists() and not e["existia"]:
            continue
        dados = _json_ou_vazio(f)
        for i, it in enumerate(e["itens"]):
            cam = it["caminho"]
            if (e["rel"], i) in mudou or (mk_mudou and _marketplace(e["rel"], cam)):
                print(f"aviso: {'.'.join(cam)} em {f} foi mudado depois da instalação; mantido")
                continue
            if it["existia"]:
                atual = dados
                for k in cam[:-1]:
                    atual = atual.setdefault(k, {})
                atual[cam[-1]] = copy.deepcopy(it["valor"])
            else:
                pai = _ir(dados, cam[:-1])
                if isinstance(pai, dict):
                    pai.pop(cam[-1], None)
            for j in range(len(it["pais"]) - 1, -1, -1):
                if not it["pais"][j] and _ir(dados, cam[:j + 1]) == {}:
                    _ir(dados, cam[:j]).pop(cam[j])
        if not e["existia"]:
            if not dados and f.exists():
                f.unlink()
            elif dados:
                gravar(f, serializar(dados))
        elif dados == json.loads(Path(e["backup"]).read_text() or "{}"):
            if f.read_bytes() != Path(e["backup"]).read_bytes():
                gravar(f, Path(e["backup"]).read_bytes())
        else:
            gravar(f, serializar(dados))
    _rest_pastas(snap, _pastas_claude(claude))


# ---- execução ----------------------------------------------------------------------------

def _preparar(op, d):
    """Guarda o arquivo original e registra as pastas criadas, antes de escrever."""
    r = Path(real(op["dst"]))
    bruto = r.read_bytes() if r.exists() else None  # os mesmos bytes servem de backup e de base da edição
    op["criado"] = bruto is None
    op["backup"] = None if op["criado"] else d.guardar_bytes(r.name, bruto)
    op["pastas"] = mkdirs(r.parent) if op["criado"] else []
    return r, bruto


def _escrever(op, d, r, novo, bruto):
    """Grava no diário o que vai ser escrito (e o hash do resultado) antes de escrever, para o SIGKILL ser desfeito."""
    op["depois_hash"] = nucleo.sha(novo.encode())
    d.salvar()
    try:
        gravar(r, novo, bruto)
    except Erro:
        op["nao_aplicada"] = True  # a revalidação abortou: nada foi escrito, o rollback não deve inverter o que não houve
        d.salvar()
        raise


def _aviso_valor_mudou(op, ctx):
    op["pulada"] = True
    msg = f"{op['chave'] if op['tipo'] == 'tomlchave' else '.'.join(op['caminho'])} em {op['dst']} mudou antes da aplicação; valor do usuário mantido"
    avisos = getattr(ctx, "avisos", None)
    avisos.append(msg) if avisos is not None else print(f"aviso: {msg}")


def executar(op, ctx, d):
    t = op["tipo"]
    if t == "link":
        dst = Path(op["dst"])
        op["antes"] = None
        if os.path.lexists(dst):
            if dst.is_symlink():
                op["antes"] = {"link": os.readlink(dst)}
            else:
                op["antes"] = {"backup": str(d._destino(dst))}
            d.salvar()  # o estado anterior entra no diário antes de qualquer mudança
            if "link" in op["antes"]:
                dst.unlink()
            else:
                d.mover(dst, op["antes"]["backup"])
        op["pastas"] = []
        if op["alvo"] is not None:
            op["pastas"] = mkdirs(dst.parent)
            os.symlink(op["alvo"], dst)
    elif t == "trecho":
        r, bruto = _preparar(op, d)
        texto = bruto.decode() if bruto else ""
        crlf = "\r\n" in texto
        eol = (lambda t: t.replace("\r\n", "\n").replace("\n", "\r\n")) if crlf else (lambda t: t)
        if op["antigo"] and op["novo"]:
            if op["antigo"] not in texto:
                raise Erro(f"{op['dst']} mudou: o trecho a trocar não está mais lá")
            op["inserido"] = eol(op["novo"])
            novo = texto.replace(op["antigo"], op["inserido"], 1)
        elif op["antigo"]:
            novo = texto.replace(op["antigo"], "", 1)
        else:
            sep = "" if not texto else (eol("\n") if texto.endswith("\n") else eol("\n\n"))
            op["inserido"] = sep + eol(op["novo"])
            novo = texto + op["inserido"]
        _escrever(op, d, r, novo, bruto)
    elif t == "json":
        r, bruto = _preparar(op, d)
        dados = json.loads(bruto.decode()) if bruto and bruto.strip() else {}
        aplicar_trocas(dados, op["trocas"])
        op["adicoes"] = []
        mesclar(dados, op["desejado"], [], op["adicoes"])
        _escrever(op, d, r, serializar(dados), bruto)
    elif t == "tomlchave":
        r, bruto = _preparar(op, d)
        atual = nucleo.toml_valor(bruto.decode() if bruto else "", op["tabela"], op["chave"])
        if atual != op["anterior"]:
            _aviso_valor_mudou(op, ctx)
            return
        novo, info = nucleo.toml_definir(bruto.decode() if bruto else "", op["tabela"], op["chave"], op["novo"])
        op.update(info)
        _escrever(op, d, r, novo, bruto)
    elif t == "jsonchave":
        r, bruto = _preparar(op, d)
        try:
            atual = json.loads(bruto.decode()) if bruto and bruto.strip() else {}
        except ValueError as e:
            raise Erro(f"{op['dst']} ilegível: {e}")
        pai = _ir(atual, op["caminho"][:-1])
        existe = isinstance(pai, dict) and op["caminho"][-1] in pai
        valor = pai[op["caminho"][-1]] if existe else None
        if valor != op["anterior"] or (op["anterior"] is None and existe):
            _aviso_valor_mudou(op, ctx)
            return
        dados = json.loads(bruto.decode()) if bruto and bruto.strip() else {}
        pai = _ir(dados, op["caminho"][:-1])
        if not isinstance(pai, dict):
            raise Erro(f"{op['dst']} mudou: {'.'.join(op['caminho'][:-1])} não existe mais")
        pai[op["caminho"][-1]] = op["novo"]
        _escrever(op, d, r, serializar(dados), bruto)
    elif t == "plugin":
        executar_plugin(op, ctx, d)
    else:
        raise Erro(f"operação desconhecida: {t}")


def executar_plugin(op, ctx, d):
    op["antes_registro"] = d.m["plugins"].get(op["cli"])
    codex = op["cli"] == "codex"
    op["snap"] = snapshot_codex(d, ctx.codex) if codex else snapshot_claude(d, ctx.claude)
    d.salvar()  # o estado do CLI entra no diário antes do primeiro comando
    for cmd in op["cmds"]:
        r = run(cmd)
        if r.returncode:
            (restaurar_codex(op["snap"], ctx.codex) if codex else restaurar_claude(op["snap"], ctx.claude))
            raise Erro(f"`{' '.join(cmd)}` falhou: {(r.stderr or r.stdout).strip()[:300]}")
    op["snap"]["pos"] = _texto_secoes(ler(Path(ctx.codex) / "config.toml")) if codex else pos_claude(op["snap"], ctx.claude)
    d.m["plugins"][op["cli"]] = {"tag": op["tag"], "fonte": op["fonte"]}


def _rmdirs(pastas):
    for p in reversed(pastas or []):
        try:
            os.rmdir(p)
        except OSError:
            pass


def _variante(texto, s):
    """O trecho como está no arquivo: com o fim de linha que ele tem (um CLI pode ter convertido o arquivo)."""
    for v in (s, s.replace("\r\n", "\n"), s.replace("\r\n", "\n").replace("\n", "\r\n")):
        if v and v in texto:
            return v
    return None


def _desfazer_arquivo(op):
    if op.get("pulada"):
        return
    r = Path(real(op["dst"]))
    if op.get("nao_aplicada"):
        return _rmdirs(op.get("pastas"))
    if not r.exists():  # apagado depois (worktree removido, por exemplo): nada a restaurar
        return
    if sha_arquivo(r) == op.get("depois_hash"):
        if op["criado"]:
            r.unlink()
        else:
            gravar(r, Path(op["backup"]).read_bytes())
        return _rmdirs(op.get("pastas"))
    texto = ler(r)
    if op["tipo"] == "json":
        dados = json.loads(texto or "{}")
        desfazer_json(dados, op)
        if op["criado"] and not dados:
            return r.unlink()
        return gravar(r, serializar(dados))
    if op["tipo"] == "jsonchave":
        dados = json.loads(texto or "{}")
        pai = _ir(dados, op["caminho"][:-1])
        if isinstance(pai, dict) and pai.get(op["caminho"][-1]) == op["novo"]:
            pai[op["caminho"][-1]] = op["anterior"]
            gravar(r, serializar(dados))
        return
    if op["tipo"] == "tomlchave":
        novo = nucleo.toml_tirar(texto, op["tabela"], op["chave"], op["novo"], op["anterior"], op.get("criou_tabela", False), op.get("sep", ""))
        if novo == texto:
            return
        return r.unlink() if op["criado"] and not novo.strip() else gravar(r, novo)
    if op["antigo"] and op["novo"]:
        nosso = _variante(texto, op.get("inserido", op["novo"]))
        if nosso:
            gravar(r, texto.replace(nosso, op["antigo"], 1))
    elif op["antigo"]:
        cab = _chave(op["antigo"].strip().splitlines()[0])
        if cab and cab[0] in nucleo.secoes(texto):
            print(f"aviso: {'.'.join(cab[0])} já existe em {r}; a do usuário foi mantida")
        elif op["antigo"] not in texto:
            gravar(r, texto + ("" if texto.endswith("\n") else "\n") + op["antigo"])
    elif op.get("inserido") and not _variante(texto, op["inserido"]):
        print(f"aviso: o trecho que o instalador pôs em {r} não está mais lá (ou foi editado); nada removido")
    elif op.get("inserido"):
        ins = _variante(texto, op["inserido"])
        i = texto.rfind(ins)
        resto = texto[:i] + texto[i + len(ins):]
        if op["criado"] and not resto.strip():
            return r.unlink()
        gravar(r, resto)


def desfazer(op, ctx, d):
    """Desfaz uma operação sem tocar no que o usuário mudou depois. Devolve a lista de falhas."""
    t = op["tipo"]
    if t == "link":
        dst = Path(op["dst"])
        if op["alvo"] is not None:
            if dst.is_symlink() and os.readlink(dst) == op["alvo"]:
                dst.unlink()
            elif os.path.lexists(dst):
                return []  # o usuário trocou: fica como está
        elif os.path.lexists(dst):
            return []
        antes = op.get("antes")
        if antes and dst.parent.is_dir() and not os.path.lexists(dst):
            if "link" in antes:
                os.symlink(antes["link"], dst)
            elif os.path.lexists(antes["backup"]):
                shutil.move(antes["backup"], str(dst))
        _rmdirs(op.get("pastas"))
        return []
    if t in ("trecho", "json", "tomlchave", "jsonchave"):
        if op.get("backup") is None and not op.get("criado"):
            return []  # o diário parou antes de preparar a operação
        _desfazer_arquivo(op)
        return []
    if t == "atualizacao":
        return desfazer_atualizacao(op, ctx)
    if t == "gerados":
        restaurar_gerados(op["snap"], ctx.raiz, ctx.codex)
        return []
    return desfazer_plugin(op, ctx, d)


def _itens_gerados(raiz, tags):
    cod, cla = nucleo.pastas_geradas(raiz)
    itens = {"codex-agentes": cod, "claude-agentes": cla}
    for t in tags:
        itens[f"{t}/agents"] = Path(raiz) / "build" / t / "agents"
        itens[f"{t}/.pronto"] = Path(raiz) / "build" / t / ".pronto"
    return itens


def _arquivos_gerados(nome, pasta):
    if nome.endswith("/.pronto"):
        return {pasta.name: pasta} if os.path.lexists(pasta) else {}
    if nome.endswith("/agents"):
        sufixos = (".md",)
    else:
        sufixos = (".toml", ".md")
    return {p.name: p for p in pasta.glob("*") if p.is_file() or p.is_symlink() if p.suffix in sufixos} \
        if pasta.is_dir() and not pasta.is_symlink() else {}


def _arquivo_gerado(nome, pasta, arquivo):
    return pasta if nome.endswith("/.pronto") else pasta / arquivo


def _estado_gerado(p):
    if p.is_symlink():
        return {"link": os.readlink(p)}
    if p.is_file():
        return {"hash": sha_arquivo(p)}
    return None


def snapshot_gerados(d, raiz, tags):
    """Guarda estado por arquivo dos gerados, sem seguir symlinks de diretórios ou arquivos."""
    itens, pastas = _itens_gerados(raiz, tags), {}
    for nome, pasta in itens.items():
        if pasta.is_symlink():
            raise Erro(f"{pasta} é um link simbólico; diretório intermediário simbólico não permitido")
        if nome.endswith("/.pronto"):
            antes = {}
            if pasta.is_file():
                antes[pasta.name] = {"backup": d.guardar_bytes(pasta.name, pasta.read_bytes()),
                                     "modo": pasta.stat().st_mode & 0o777}
        else:
            antes = {}
            for n, f in _arquivos_gerados(nome, pasta).items():
                if f.is_symlink():
                    antes[n] = {"link": os.readlink(f)}
                else:
                    antes[n] = {"backup": d.guardar_bytes(n, f.read_bytes()), "modo": f.stat().st_mode & 0o777}
        pastas[nome] = {"existia": pasta.is_dir(), "antes": antes}
    return {"tags": list(tags), "atual": nucleo.atual(raiz), "pastas": pastas, "depois": None}


def marcar_escritas_gerados(snap, raiz, pessoais, tabela, tags_escritos=None):
    """Registra os nomes que uma geração poderá escrever antes de iniciar as gravações."""
    cod, claude = nucleo.esperados(nucleo.vendor(raiz), pessoais, tabela)
    nomes = {"codex-agentes": set(cod), "claude-agentes": set(claude)}
    for tag in tags_escritos if tags_escritos is not None else snap["tags"]:
        agentes = Path(nucleo.vendor(raiz)) / "agents"
        nomes[f"{tag}/agents"] = {p.name for p in agentes.glob("*.md")}
        nomes[f"{tag}/.pronto"] = {".pronto"}
    for chave, arquivos in nomes.items():
        if chave in snap["pastas"]:
            snap["pastas"][chave]["escrever"] = sorted(arquivos)


def finalizar_gerados(snap, raiz):
    """Registra por arquivo os bytes gerados pela instalação concluída."""
    snap["depois"] = {}
    for nome, pasta in _itens_gerados(raiz, snap["tags"]).items():
        pre = snap["pastas"].get(nome, {}).get("antes", {})
        atuais = _arquivos_gerados(nome, pasta)
        snap["depois"][nome] = {n: _estado_gerado(atuais[n]) if n in atuais else None for n in set(pre) | set(atuais)}


def _restaurar_arquivo_gerado(p, antes):
    p.parent.mkdir(parents=True, exist_ok=True)
    if antes is None:
        if p.is_symlink() or p.is_file():
            p.unlink()
        return
    if "link" in antes:
        if p.is_symlink() or p.exists():
            p.unlink()
        os.symlink(antes["link"], p)
        return
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".harness-")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(Path(antes["backup"]).read_bytes())
        os.chmod(tmp, antes.get("modo", 0o644))
        os.replace(tmp, p)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def restaurar_gerados(snap, raiz, codex=None):
    """Recupera geração incompleta; concluída, só restaura arquivos ainda iguais ao que escrevemos."""
    interrompida = snap.get("depois") is None
    referencias = nucleo.referencias_config(codex) if codex else set()
    for nome, pasta in _itens_gerados(raiz, snap["tags"]).items():
        entry = snap["pastas"].get(nome)
        if entry is None:
            continue
        antes, depois = entry["antes"], (snap.get("depois") or {}).get(nome)
        candidatos = set(antes) | set(depois or {})
        if interrompida:
            candidatos |= set(entry.get("escrever", []))
        for arquivo in sorted(candidatos):
            alvo = _arquivo_gerado(nome, pasta, arquivo)
            atual = _estado_gerado(alvo)
            esperado = None if depois is None else depois.get(arquivo)
            if not interrompida and atual != esperado:
                print(f"aviso: gerado {alvo} foi mudado depois; mantido")
                continue
            estado_antes = antes.get(arquivo)
            if estado_antes is None and real(alvo) in referencias:
                print(f"aviso: gerado {alvo} continua referenciado no config.toml; mantido")
                continue
            if atual != estado_antes:
                _restaurar_arquivo_gerado(alvo, estado_antes)
        if not entry["existia"] and pasta.is_dir() and not pasta.is_symlink():
            try:
                pasta.rmdir()
            except OSError:
                pass
    atual = Path(raiz) / "build/atual"
    if snap.get("atual") and (Path(raiz) / "build" / snap["atual"]).is_dir():
        nucleo.trocar_atual(raiz, snap["atual"])
    elif not snap.get("atual") and atual.is_symlink():
        atual.unlink()


def desfazer_atualizacao(op, ctx):
    """Devolve submódulo, build/atual e TOMLs ao que eram antes da troca de versão, sem rede."""
    falhas, raiz = [], ctx.raiz
    r = run(["git", "-C", str(nucleo.vendor(raiz)), "checkout", "-q", op["origem"]])
    if r.returncode:
        falhas.append(f"rode: git -C {nucleo.vendor(raiz)} checkout -q {op['origem']}")
    atual = raiz / "build/atual"
    if op.get("atual") and (raiz / "build" / op["atual"]).is_dir():
        nucleo.trocar_atual(raiz, op["atual"])
    elif not op.get("atual") and atual.is_symlink():
        atual.unlink()  # a troca criou o link: não havia um anterior
    if op.get("gerados"):
        restaurar_gerados(op["gerados"], raiz, ctx.codex)
    return falhas


def desfazer_plugin(op, ctx, d):
    falhas = []
    if op.get("snap"):
        try:
            if op["cli"] == "codex":
                restaurar_codex(op["snap"], ctx.codex)
            else:
                restaurar_claude(op["snap"], ctx.claude)
        except (OSError, Erro) as e:
            falhas.append(f"restaure à mão as entradas do ECC de {op['cli']} a partir de {d.estado}/backup ({e})")
    antes = op.get("antes_registro")
    if antes is None:
        d.m["plugins"].pop(op["cli"], None)
    else:
        d.m["plugins"][op["cli"]] = antes
    return falhas


def desfazer_ops(ops, ctx, d, restantes=None):
    """Desfaz em ordem inversa e PARA na primeira falha; devolve as falhas.

    A operação que falhou e todas as anteriores a ela entram em `restantes` (voltam a "pendente"), para o diário
    mantê-las e a nova tentativa não repor estado intermediário.
    """
    falhas = []
    for i in range(len(ops) - 1, -1, -1):
        op = ops[i]
        try:
            falhas = desfazer(op, ctx, d)
        except Exception as e:
            falhas = [f"{op['tipo']} {op.get('dst') or op.get('cli')}: {type(e).__name__}: {e}"]
        if falhas:
            for o in ops[:i + 1]:
                o["estado"] = "pendente"
                if restantes is not None:
                    restantes.append(o)
            break
    return falhas


def manter(ops, restantes):
    ids = {id(o) for o in restantes}
    return [o for o in ops if id(o) in ids]


def rodar(ops, ctx, d):
    """Executa gravando antes no diário. As variáveis HARNESS_* só provocam falha, nunca afrouxam nada."""
    contagem = {}
    for op in ops:
        op["estado"] = "pendente"
        d.ops.append(op)
        d.salvar()
        executar(op, ctx, d)
        n = contagem[op["tipo"]] = contagem.get(op["tipo"], 0) + 1
        for var in ("HARNESS_MORRER_EM", "HARNESS_FALHAR_EM"):
            alvo, _, k = os.environ.get(var, "").partition(":")
            if alvo == op["tipo"] and n == int(k or 1):
                if var == "HARNESS_MORRER_EM":
                    os.kill(os.getpid(), signal.SIGKILL)
                raise Erro(f"falha injetada em {alvo} #{n}")
        op["estado"] = "feito"
        d.salvar()
