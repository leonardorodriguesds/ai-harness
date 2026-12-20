"""Planejador do instalador: compara o estado real com o desejado e devolve só as operações que faltam."""
import copy
import json
import os
import re
import shlex
import shutil
from pathlib import Path

import diario
import nucleo
import papeis
from nucleo import Erro, ler, real, run, iguais

MARCA_I = "<!-- harness:inicio -->"
MARCA_F = "<!-- harness:fim -->"
CABECALHO_EXCLUDE = "# skills de projeto ligadas pelo harness\n"
RULES_COMMON = ("agents.md", "security.md", "git-workflow.md")
RULES_PACKS = ("java", "typescript")
VAR_SUBAGENTE = "CLAUDE_CODE_SUBAGENT_MODEL"


class Ctx:
    def __init__(self, raiz, overlay=None, migrar=None, sem_plugins=False):
        self.home = Path(os.environ.get("HOME") or os.path.expanduser("~"))
        self.claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or self.home / ".claude")
        self.codex = Path(os.environ.get("CODEX_HOME") or self.home / ".codex")
        self.estado = Path(os.environ.get("XDG_STATE_HOME") or self.home / ".local/state") / "ai-harness"
        self.raiz = Path(raiz).resolve()
        self.overlay = Path(overlay).expanduser().resolve() if overlay else None
        self.migrar = Path(migrar).expanduser() if migrar else None
        self.sem_plugins = sem_plugins
        self.avisos, self.conflitos, self.pendencias = [], [], []

    def validar_overlay(self):
        if self.overlay and not self.overlay.is_dir():
            raise Erro(f"overlay {self.overlay} não é uma pasta disponível")

    @property
    def python(self):
        return "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else (shutil.which("python3") or "python3")

    @property
    def script_conversa(self):
        return str(self.home / ".harness/bin/ecc-conversa")

    @property
    def comando_hook(self):
        return f"{shlex.quote(self.python)} {shlex.quote(self.script_conversa)} --gancho"

    def dentro(self, caminho):
        """O caminho (ou o destino dele) está dentro da pasta de --migrar-de?"""
        if not self.migrar:
            return False
        bases = {os.path.normpath(str(self.migrar)), real(self.migrar)}
        for p in (os.path.normpath(str(caminho)), real(caminho)):
            if any(p == b or p.startswith(b + os.sep) for b in bases):
                return True
        return False


def eh_conversa(cmd):
    try:
        t = shlex.split(cmd)
    except ValueError:
        t = cmd.split()
    return "--gancho" in t and any(os.path.basename(x) == "ecc-conversa" for x in t), t


def trocar_chaves(antigo, descricao, arquivo):
    """Troca só description e config_file da seção existente; o resto (chaves e comentários do usuário) fica."""
    linhas = antigo.splitlines(keepends=True)
    novas = {"description": f"description = {json.dumps(descricao, ensure_ascii=False)}",
             "config_file": f"config_file = {json.dumps(str(arquivo), ensure_ascii=False)}"}
    for chave, nova in novas.items():
        for i in range(1, len(linhas)):
            if re.match(rf"\s*{chave}\s*=", linhas[i]):
                linhas[i] = nova + ("\n" if linhas[i].endswith("\n") else "")
                break
        else:
            if not linhas[0].endswith("\n"):
                linhas[0] += "\n"
            linhas.insert(1, nova + "\n")
    return "".join(linhas)


class Plano:
    def __init__(self, c, d, profundo=False):
        self.c, self.d, self.profundo = c, d, profundo
        self.ops, self.vistos, self.desejados = [], set(), set()
        self.arquivos, self.pastas_proj = set(), []
        nucleo.checar_build(c.raiz)
        self.tag = nucleo.tag_instalada(c.raiz)
        nucleo.checar_build(c.raiz, [self.tag])
        self.pessoais, self.tabela = nucleo.carregar_modelos(c.raiz, c.overlay)
        self.claude_gerado = nucleo.esperados(nucleo.vendor(c.raiz), self.pessoais, self.tabela)[1]

    # ---- links ----
    def _op_link(self, dst, alvo, antes=None):
        self.ops.append({"tipo": "link", "dst": str(dst), "alvo": alvo})

    def link(self, dst, alvo, fonte):
        dst = Path(dst)
        chave = (real(dst.parent), dst.name)
        if chave in self.vistos:
            return
        self.vistos.add(chave)
        if not Path(fonte).exists():
            self.c.avisos.append(f"{fonte} não existe; link {dst} ignorado")
            return
        self.desejados.add(chave)
        if dst.is_symlink():
            atual = os.readlink(dst)
            if atual == alvo or real(dst) == real(fonte):
                return
            if self.c.dentro(os.path.join(os.path.dirname(dst), atual)):
                self._op_link(dst, alvo)
            else:
                self.c.conflitos.append(f"{dst} já aponta para {atual}; mantido")
        elif dst.exists():
            if real(dst) == real(fonte):
                return
            if iguais(dst, fonte):
                self._op_link(dst, alvo)
            else:
                self.c.conflitos.append(f"{dst} já existe e difere do nosso; mantido")
        else:
            self._op_link(dst, alvo)

    def link_agente(self, dst, alvo, origem):
        """Link de um agent pessoal para o gerado em build/claude-agentes. É nosso o link para o .md de origem
        (instalação anterior) e a cópia idêntica à origem ou ao gerado; o gerado ainda por escrever não é erro."""
        dst = Path(dst)
        chave = (real(dst.parent), dst.name)
        if chave in self.vistos:
            return
        self.vistos.add(chave)
        self.desejados.add(chave)
        gerado = self.c.raiz / "build/claude-agentes" / origem.name
        if dst.is_symlink():
            atual = os.readlink(dst)
            if atual == alvo or real(dst) == real(gerado):
                return
            if real(dst) in self.origens or self.c.dentro(os.path.join(os.path.dirname(dst), atual)):
                self._op_link(dst, alvo)
            else:
                self.c.conflitos.append(f"{dst} já aponta para {atual}; mantido")
        elif dst.exists():
            dados = dst.read_bytes() if dst.is_file() else None
            if dados is not None and dados in (origem.read_bytes(), self.claude_gerado[origem.name]):
                self._op_link(dst, alvo)
            else:
                self.c.conflitos.append(f"{dst} já existe e difere do nosso; mantido")
        else:
            self._op_link(dst, alvo)

    def links(self):
        c, h = self.c, self.c.home
        pub, priv = h / ".harness", h / ".harness-privado"
        self.origens = {real(f) for fonte in (c.raiz, c.overlay) if fonte for f in (fonte / "agents/claude").glob("*.md")}
        for dst, fonte in ((pub, c.raiz), (priv, c.overlay)):
            if fonte:
                self.desejados.add((real(dst.parent), dst.name))
                if real(dst) != real(fonte):
                    self.link(dst, str(fonte), fonte)
        for base, rel, fonte in ((pub, "", c.raiz), (priv, "", c.overlay)):
            if not fonte:
                continue
            for s in sorted((fonte / "skills").glob("*/SKILL.md")):
                n = s.parent.name
                for dest in (c.claude / "skills", h / ".agents/skills"):
                    self.link(dest / n, str(base / "skills" / n), s.parent)
        for _, _, _, md in self.pessoais:
            self.link_agente(c.claude / "agents" / md.name, str(pub / "build/claude-agentes" / md.name), md)
        v = nucleo.vendor(c.raiz)
        for n in RULES_COMMON:
            self.link(c.claude / "rules/ecc/common" / n, str(pub / "build/atual/rules/common" / n), v / "rules/common" / n)
        for p in RULES_PACKS:
            self.link(c.claude / "rules/ecc" / p, str(pub / "build/atual/rules" / p), v / "rules" / p)
        self.projetos()

    def projetos(self):
        c = self.c
        if not c.overlay:
            return
        try:
            conf = json.loads(ler(c.overlay / "harness.json") or "{}")
        except ValueError:
            raise Erro(f"{c.overlay}/harness.json inválido")
        base = c.home / ".harness-privado/project-skills"
        pasta = c.overlay / "project-skills"
        excludes = {}
        for p in conf.get("projetos", []):
            repo = Path(p["checkout"]).expanduser()
            if not (repo / ".git").exists():
                c.avisos.append(f"projeto {p['nome']}: {repo} ausente, ignorado")
                continue
            nomes = [n for n in p.get("skills", []) if (pasta / n / "SKILL.md").is_file()]
            for n in set(p.get("skills", [])) - set(nomes):
                c.avisos.append(f"projeto {p['nome']}: skill {n} sem SKILL.md, ignorada")
            for wt in self.worktrees(repo):
                self.pastas_proj += [wt / ".claude/skills", wt / ".agents/skills"]
                r = run(["git", "-C", str(wt), "rev-parse", "--git-path", "info/exclude"])
                ex = Path(r.stdout.strip())
                ex = ex if ex.is_absolute() else wt / ex
                linhas = excludes.setdefault(real(ex), (ex, []))[1]
                for n in nomes:
                    for b in (".claude/skills", ".agents/skills"):
                        self.link(wt / b / n, str(base / n), pasta / n)
                        linhas.append(f"/{b}/{n}")
        for ex, linhas in excludes.values():
            existentes = {l.strip() for l in ler(ex).splitlines()}
            faltam = [l for l in dict.fromkeys(linhas) if l not in existentes]
            if faltam:
                self.ops.append({"tipo": "trecho", "dst": str(ex), "antigo": "", "novo": CABECALHO_EXCLUDE + "\n".join(faltam) + "\n"})
        if conf.get("skills_de_projeto_globais"):
            for s in sorted(pasta.glob("*/SKILL.md")):
                self.link(c.claude / "skills" / s.parent.name, str(base / s.parent.name), s.parent)

    def worktrees(self, repo):
        """O checkout principal e os worktrees em CODEX_HOME/worktrees; prunable e bare ficam de fora."""
        r = run(["git", "-C", str(repo), "worktree", "list", "--porcelain", "-z"])
        primario, codex = repo.resolve(), (self.c.codex / "worktrees").resolve()
        achados = [repo]
        for entrada in r.stdout.split("\0\0"):
            if not entrada:
                continue
            caminho, *campos = entrada.split("\0")
            wt = Path(caminho.partition(" ")[2])
            if any(f == "bare" or f.startswith("prunable") for f in campos) or not wt.is_dir():
                continue
            wt = wt.resolve()
            if wt != primario and codex in wt.parents:
                achados.append(wt)
        return achados

    def orfaos_links(self):
        """Retira links que o instalador criou (os do diário) e deixaram de ser desejados, e os de --migrar-de sem substituto."""
        c = self.c
        nossos = {}
        for o in self.d.ops:
            if o["tipo"] == "link":
                if o["alvo"] is not None:
                    nossos[o["dst"]] = o["alvo"]
                else:
                    nossos.pop(o["dst"], None)
        def retirar(f, motivo):
            self.desejados.add((real(f.parent), f.name))
            c.avisos.append(f"órfão: {f} {motivo}; retirado (guardado no diário)")
            self.ops.append({"tipo": "link", "dst": str(f), "alvo": None})
        for dst, alvo in nossos.items():
            f = Path(dst)
            if f.is_symlink() and os.readlink(f) == alvo and (real(f.parent), f.name) not in self.desejados:
                retirar(f, "não tem mais origem na raiz nem no overlay")
        pastas = [c.claude / "skills", c.home / ".agents/skills", c.claude / "agents", c.claude / "rules/ecc/common", c.claude / "rules/ecc"]
        for pasta in pastas + self.pastas_proj:
            if not c.migrar or not pasta.is_dir():
                continue
            for f in sorted(pasta.iterdir()):
                if f.is_symlink() and (real(f.parent), f.name) not in self.desejados and c.dentro(os.path.join(pasta, os.readlink(f))):
                    retirar(f, f"aponta para {c.migrar} e não tem substituto")

    # ---- JSON: hooks e settings ----
    def hooks(self, dados):
        c = self.c
        ours = {"type": "command", "command": c.comando_hook, "timeout": 10}
        stop = (dados.get("hooks") or {}).get("Stop") if isinstance(dados.get("hooks"), dict) else None
        stop = stop if isinstance(stop, list) else []
        presente, trocas, colocou = False, [], False
        for g in stop:
            for h in (g.get("hooks") if isinstance(g, dict) else None) or []:
                conv, tok = eh_conversa(h.get("command", "")) if isinstance(h, dict) else (False, [])
                if conv and any(real(t) == real(c.script_conversa) for t in tok):
                    presente = True
        for g in stop:
            if not isinstance(g, dict) or not isinstance(g.get("hooks"), list):
                continue
            novos, mudou = [], False
            for h in g["hooks"]:
                cmd = h.get("command", "") if isinstance(h, dict) else ""
                conv, tok = eh_conversa(cmd)
                dentro = any(c.dentro(t) for t in tok if os.sep in t)
                if conv and not any(real(t) == real(c.script_conversa) for t in tok):
                    if dentro:
                        mudou = True
                        if not presente and not colocou:
                            novos.append(ours)
                            colocou = True
                        continue
                    c.avisos.append(f"hook {cmd} de outro caminho mantido; use --migrar-de para substituí-lo")
                elif dentro and not conv:
                    c.avisos.append(f"órfão de {c.migrar}: hook {cmd} retirado (guardado no diário)")
                    mudou = True
                    continue
                novos.append(h)
            if mudou:
                trocas.append({"caminho": ["hooks", "Stop"], "de": g, "para": dict(g, hooks=novos) if novos else None})
        patch = {} if presente or colocou else {"hooks": {"Stop": [{"hooks": [ours]}]}}
        return patch, trocas

    def json_op(self, dst, base, com_hook=True):
        dst = Path(dst)
        chave = real(dst)
        if chave in self.arquivos:
            return
        self.arquivos.add(chave)
        try:
            dados = json.loads(ler(dst) or "{}")
            assert isinstance(dados, dict)
        except (ValueError, AssertionError):
            self.c.conflitos.append(f"{dst} não é um JSON de objeto; mantido")
            return
        patch, trocas = self.hooks(dados) if com_hook else ({}, [])
        desejado = copy.deepcopy(base)
        diario.mesclar(desejado, patch, [], [])
        teste = copy.deepcopy(dados)
        diario.aplicar_trocas(teste, trocas)
        adicoes = []
        diario.mesclar(teste, desejado, [], adicoes)
        if adicoes or trocas:
            self.ops.append({"tipo": "json", "dst": str(dst), "desejado": desejado, "trocas": trocas})

    def settings(self):
        c = self.c
        padrao = papeis.modelo(self.tabela, self.tabela["padrao"], "claude")["model"]
        base = {"env": {VAR_SUBAGENTE: padrao}}  # a tabela vem primeiro: o que os arquivos dizem do mesmo escalar não a troca
        for f in (c.raiz / "modelos/claude-settings.json", c.overlay / "claude-settings.json" if c.overlay else None):
            if f and f.is_file():
                try:
                    diario.mesclar(base, json.loads(f.read_text()), [], [])
                except ValueError:
                    raise Erro(f"{f} inválido")
        self.json_op(c.claude / "settings.json", base)
        self.escalar_json(c.claude / "settings.json", ["env", VAR_SUBAGENTE], padrao)
        self.json_op(c.codex / "hooks.json", {})

    def nosso_json(self, dst, caminho):
        """Último valor que NÓS pusemos nesse escalar, pelo diário (nunca pela igualdade de valores)."""
        nosso = None
        for o in self.d.ops:
            if o.get("dst") != str(dst) or o.get("estado") == "pendente":
                continue
            if o["tipo"] == "jsonchave" and o["caminho"] == caminho:
                nosso = o["novo"]
            for a in o.get("adicoes", []) if o["tipo"] == "json" else []:
                n = len(a["caminho"])
                if "valor" in a and a["caminho"] == caminho[:n]:
                    v = a["valor"]
                    for k in caminho[n:]:
                        v = v.get(k) if isinstance(v, dict) else None
                    nosso = v if v is not None else nosso
        return nosso

    def escalar_json(self, dst, caminho, valor):
        """Troca o escalar só se ele ainda for o que o instalador pôs; o do usuário fica, com aviso."""
        try:
            atual = diario._ir(json.loads(ler(dst) or "{}"), caminho)
        except (ValueError, AttributeError):
            return
        if atual is None or atual == valor:
            return
        if atual == self.nosso_json(dst, caminho):
            self.ops.append({"tipo": "jsonchave", "dst": str(dst), "caminho": caminho, "anterior": atual, "novo": valor})
        else:
            self.c.avisos.append(f"{'.'.join(caminho)} em {dst} é do usuário ({atual!r}); mantido")

    # ---- instruções ----
    def instrucoes(self):
        c = self.c
        modelo = c.overlay / "instrucoes.md" if c.overlay and (c.overlay / "instrucoes.md").is_file() else c.raiz / "modelos/instrucoes.md"
        if not modelo.is_file():
            c.avisos.append("modelos/instrucoes.md ausente; instruções não instaladas")
            return
        texto = modelo.read_text().strip()
        bloco = f"{MARCA_I}\n{texto}\n{MARCA_F}"
        for dst in (c.claude / "CLAUDE.md", c.codex / "AGENTS.md"):
            if real(dst) in self.arquivos:
                continue
            self.arquivos.add(real(dst))
            atual = ler(dst)
            i, f = atual.find(MARCA_I), atual.find(MARCA_F)
            if 0 <= i < f:
                antigo = atual[i:f + len(MARCA_F)]
                if antigo != bloco:
                    self.ops.append({"tipo": "trecho", "dst": str(dst), "antigo": antigo, "novo": bloco})
            elif texto and texto in atual:
                self.ops.append({"tipo": "trecho", "dst": str(dst), "antigo": texto, "novo": bloco})
            else:
                self.ops.append({"tipo": "trecho", "dst": str(dst), "antigo": "", "novo": bloco + "\n"})
        if (c.codex / "AGENTS.override.md").exists():
            c.avisos.append(f"{c.codex}/AGENTS.override.md existe e tem precedência sobre o AGENTS.md instalado")

    # ---- config.toml do Codex ----
    def nosso_toml(self, cfg, tabela, chave):
        nosso = None
        for o in self.d.ops:
            if o["tipo"] == "tomlchave" and o["dst"] == str(cfg) and o["tabela"] == tabela and o["chave"] == chave \
                    and o.get("estado") != "pendente":
                nosso = o["novo"]
        return nosso

    def chaves_codex(self, cfg, texto):
        """review_model (topo) e default_subagent_* (em [agents]): acrescenta o que falta, troca o que ainda é nosso."""
        pad = papeis.modelo(self.tabela, self.tabela["padrao"], "codex")
        quer = [(["agents"], "default_subagent_model", pad["model"])]
        if pad.get("model_reasoning_effort"):
            quer.append((["agents"], "default_subagent_reasoning_effort", pad["model_reasoning_effort"]))
        if "revisar" in self.tabela["papeis"]:
            quer.insert(0, (None, "review_model", papeis.modelo(self.tabela, "revisar", "codex")["model"]))
        for tabela, chave, valor in quer:
            atual = nucleo.toml_valor(texto, tabela, chave)
            if atual == valor:
                continue
            if atual is not None and (atual is nucleo.OUTRO or atual != self.nosso_toml(cfg, tabela, chave)):
                self.c.avisos.append(f"{chave} em {cfg} é do usuário; mantido")
                continue
            self.ops.append({"tipo": "tomlchave", "dst": str(cfg), "tabela": tabela, "chave": chave, "anterior": atual, "novo": valor})

    def config_codex(self):
        c = self.c
        cfg = c.codex / "config.toml"
        texto = ler(cfg)
        sec = nucleo.secoes(texto)
        pasta = c.raiz.resolve() / "build/codex-agentes"
        queridos = [(n, desc, pasta / f"{n}.toml") for n, desc, _ in nucleo.codex_pessoais(self.pessoais, self.tabela)]
        queridos += [(n, desc, pasta / f"{n.replace('_', '-')}.toml") for n, (_, desc) in nucleo.ECC_AGENTES.items()]
        nomes = {n for n, _, _ in queridos}
        self.chaves_codex(cfg, texto)
        for nome, desc, arq in queridos:
            faixa = sec.get(("agents", nome))
            novo = nucleo.secao_agente(nome, desc, arq)
            if not faixa:
                self.ops.append({"tipo": "trecho", "dst": str(cfg), "antigo": "", "novo": novo})
                continue
            antigo = nucleo.trecho_secao(texto, faixa)
            cf = nucleo.config_file_de(antigo)
            cf = str((c.codex / cf)) if cf and not os.path.isabs(cf) else cf
            if cf and real(cf) == real(arq):
                continue
            ecc = nome in nucleo.ECC_AGENTES
            conhecido = ecc and cf and Path(cf).is_file() and Path(cf).read_text() == nucleo.toml_ecc(nucleo.vendor(c.raiz), nome)
            if (c.migrar and (ecc or (cf and c.dentro(cf)))) or conhecido:
                novo = trocar_chaves(antigo, desc, arq)
                self.ops.append({"tipo": "trecho", "dst": str(cfg), "antigo": antigo, "novo": novo})
            else:
                c.conflitos.append(f"[agents.{nome}] já existe em {cfg} e aponta para {cf}; mantido")
        nossa_pasta = real(pasta) + os.sep
        for chave, faixa in sorted(sec.items()):
            if len(chave) == 2 and chave[0] == "agents" and chave[1] not in nomes:
                antigo = nucleo.trecho_secao(texto, faixa)
                cf = nucleo.config_file_de(antigo)
                if cf:
                    cf = cf if os.path.isabs(cf) else str(c.codex / cf)
                    if real(cf).startswith(nossa_pasta) or c.dentro(cf):
                        c.avisos.append(f"órfão: [agents.{chave[1]}] sem substituto; retirado (guardado no diário)")
                        self.ops.append({"tipo": "trecho", "dst": str(cfg), "antigo": antigo, "novo": ""})

    # ---- plugins ----
    def estado_claude(self, fonte):
        """Lê dos arquivos do próprio Claude a origem do marketplace ecc e se o plugin está instalado."""
        c = self.c
        def js(rel):
            try:
                dados = json.loads(ler(c.claude / rel) or "{}")
            except ValueError:
                return {}
            return dados if isinstance(dados, dict) else {}
        conhecido = js("plugins/known_marketplaces.json").get("ecc")
        ajustes = js("settings.json")
        extra = (ajustes.get("extraKnownMarketplaces") or {}).get("ecc")
        origem = None
        for e in (conhecido, extra):
            if isinstance(e, dict):
                src = e.get("source") if isinstance(e.get("source"), dict) else {}
                origem = origem or src.get("path") or e.get("installLocation")
        existe = bool(conhecido or extra)
        entradas = (js("plugins/installed_plugins.json").get("plugins") or {}).get("ecc@ecc")
        caminhos = [e["installPath"] for e in entradas or [] if isinstance(e, dict) and e.get("installPath")]
        # instalado = registro de instalação com a pasta do plugin presente; enabledPlugins sozinho não basta
        instalado = bool(entradas) and (any(os.path.isdir(p) for p in caminhos) if caminhos else (c.claude / "plugins/cache/ecc").is_dir())
        return bool(origem) and real(origem) == real(fonte), existe, instalado

    def estado_codex(self, fonte):
        cfg = ler(self.c.codex / "config.toml")
        sec = nucleo.secoes(cfg)
        mk = sec.get(("marketplaces", "ecc"))
        m = re.search(r"^\s*source\s*=\s*(\"[^\"]*\"|'[^']*')", nucleo.trecho_secao(cfg, mk), re.M) if mk else None
        origem = m.group(1)[1:-1] if m else None
        cache = self.c.codex / "plugins/cache/ecc"
        instalado = ("plugins", "ecc@ecc") in sec and cache.is_dir() and any(cache.rglob(".codex-plugin/plugin.json"))
        return bool(origem) and real(origem) == real(fonte), bool(mk), instalado

    def plugins(self):
        c, reg = self.c, self.d.m["plugins"]
        if c.sem_plugins:
            return
        tag, raiz = self.tag, str(c.raiz)
        cl_fonte, cx_fonte = f"{raiz}/build/atual", f"{raiz}/build/{tag}"
        if not shutil.which("claude"):
            c.avisos.append("claude ausente no PATH: plugin do Claude não instalado")
        else:
            mk_ok, mk_existe, instalado = self.estado_claude(cl_fonte)
            mudou = (reg.get("claude") or {}).get("tag") != tag
            if not (mk_ok and instalado and not mudou):
                cmds = [["claude", "plugin", "marketplace", "add", cl_fonte]] if not mk_ok else []
                if mk_existe or mudou:
                    cmds.append(["claude", "plugin", "marketplace", "update", "ecc"])
                if instalado:
                    cmds.append(["claude", "plugin", "update", "ecc@ecc"])
                else:
                    cfg = ler(c.claude / "settings.json")
                    extra = []
                    for k, v in (("hooks_enabled", "true"), ("hook_profile", "minimal")):
                        if k not in cfg:  # o que o usuário já escolheu não é trocado
                            extra += ["--config", f"{k}={v}"]
                    cmds.append(["claude", "plugin", "install", "ecc@ecc", *extra])
                self.ops.append({"tipo": "plugin", "cli": "claude", "cmds": cmds, "tag": tag, "fonte": cl_fonte})
        if not shutil.which("codex"):
            c.avisos.append("codex ausente no PATH: plugin do Codex não instalado")
        else:
            mk_ok, mk_existe, instalado = self.estado_codex(cx_fonte)
            if not (mk_ok and instalado):
                cmds = []
                if not mk_ok:
                    cmds += ([["codex", "plugin", "marketplace", "remove", "ecc"]] if mk_existe else [])
                    cmds.append(["codex", "plugin", "marketplace", "add", cx_fonte])
                cmds.append(["codex", "plugin", "add", "ecc@ecc"])
                self.ops.append({"tipo": "plugin", "cli": "codex", "cmds": cmds, "tag": tag, "fonte": cx_fonte})

    # ---- build ----
    def build(self):
        self.c.pendencias += nucleo.pendencias_build(self.c.raiz, self.tag, self.pessoais, self.tabela, self.profundo)

    def avisos_gerais(self):
        c = self.c
        plist = c.home / "Library/LaunchAgents/com.leo.ecc-atualizar.plist"
        if ".ecc-personal" in ler(plist):
            c.avisos.append(f"{plist} ainda aponta para .ecc-personal e escreve através dos links de rules; desative-o")
        abertas = self.d.abertas()
        if self.d.gerados_em_execucao:
            abertas = [o for o in abertas if o.get("tipo") != "gerados"]
        if abertas:
            c.avisos.append(f"diário com {len(abertas)} operação(ões) interrompida(s); a próxima execução que escreve as desfaz")


def planejar(c, d, profundo=False):
    p = Plano(c, d, profundo)
    p.avisos_gerais()
    p.build()
    p.links()
    p.orfaos_links()
    p.settings()
    p.instrucoes()
    p.config_codex()
    p.plugins()
    return p
