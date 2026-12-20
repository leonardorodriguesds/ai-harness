"""Testes do bin/instalar. Rode: /usr/bin/python3 -m unittest discover -s ~/.harness/tests

Cada teste monta HOME, CODEX_HOME, CLAUDE_CONFIG_DIR e XDG_STATE_HOME temporários, num caminho com espaço,
uma raiz falsa (git + submódulo com tags locais) e claude/codex/npm falsos no PATH. Sem rede, sem o HOME real.
"""
import io
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
AQUI = Path(__file__).resolve().parent
LIB = AQUI.parent / "lib"
sys.path.insert(0, str(LIB))
import nucleo  # noqa: E402
import diario  # noqa: E402

BIN = AQUI.parent / "bin"
PY = "/usr/bin/python3"
GIT = shutil.which("git")

FAKE_CLI = r'''#!/usr/bin/python3
import json, os, re, shutil, sys
from pathlib import Path
sys.path.insert(0, '@LIB@')
import nucleo
nome = os.path.basename(sys.argv[0])
args = sys.argv[1:]
with open(os.environ["LOG_CHAMADAS"], "a") as f:
    f.write(nome + " " + " ".join(args) + "\n")
falha = os.environ.get("FALHA_" + nome.upper(), "")
if falha and falha in " ".join(args):
    sys.stderr.write("falha simulada\n")
    sys.exit(1)
if os.environ.get("DORME_" + nome.upper()):
    import time
    time.sleep(float(os.environ["DORME_" + nome.upper()]))


def secao_fora(texto, chave):
    sec = nucleo.secoes(texto)
    if chave in sec:
        linhas = texto.splitlines(keepends=True)
        linhas[sec[chave][0]:sec[chave][1]] = []
        texto = "".join(linhas)
    return texto


def acrescentar(texto, trecho):
    sep = "" if not texto or texto.endswith("\n\n") else ("\n" if texto.endswith("\n") else "\n\n")
    return texto + sep + trecho


if nome == "codex":
    cfg = Path(os.environ["CODEX_HOME"]) / "config.toml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    texto = cfg.read_text() if cfg.exists() else ""
    cache = Path(os.environ["CODEX_HOME"]) / "plugins/cache/ecc"
    tmp = Path(os.environ["CODEX_HOME"]) / ".tmp/marketplaces/ecc"
    if args[:3] == ["plugin", "marketplace", "remove"]:
        texto = secao_fora(texto, ("marketplaces", "ecc"))
        shutil.rmtree(cache, ignore_errors=True); shutil.rmtree(tmp, ignore_errors=True)
    elif args[:3] == ["plugin", "marketplace", "add"]:
        texto = acrescentar(secao_fora(texto, ("marketplaces", "ecc")), '[marketplaces.ecc]\nsource_type = "local"\nsource = "%s"\n' % os.path.realpath(args[3]))
        tmp.mkdir(parents=True, exist_ok=True); (tmp / "m").write_text(args[3])
    elif args[:2] == ["plugin", "add"]:
        texto = acrescentar(secao_fora(texto, ("plugins", "ecc@ecc")), '[plugins."ecc@ecc"]\nenabled = true\n')
        cache.mkdir(parents=True, exist_ok=True); (cache / "v").write_text("x"); (cache / "x/.codex-plugin").mkdir(parents=True, exist_ok=True); (cache / "x/.codex-plugin/plugin.json").write_text("{}")
    if cfg.exists() or texto:
        cfg.write_text(texto)
else:
    C = Path(os.environ["CLAUDE_CONFIG_DIR"])
    def rj(p):
        return json.loads(p.read_text()) if p.exists() else {}
    def wj(p, d):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(d, indent=2) + "\n")
    st, km, ip = rj(C / "settings.json"), rj(C / "plugins/known_marketplaces.json"), rj(C / "plugins/installed_plugins.json")
    mod = set()
    if args[:3] == ["plugin", "marketplace", "add"]:
        origem = {"source": {"source": "directory", "path": args[3]}}
        km["ecc"] = origem; st.setdefault("extraKnownMarketplaces", {})["ecc"] = origem
        mod |= {"st", "km"}
    elif args[:3] == ["plugin", "marketplace", "remove"]:
        km.pop("ecc", None); st.get("extraKnownMarketplaces", {}).pop("ecc", None); mod |= {"st", "km"}
    elif args[:2] == ["plugin", "install"]:
        st.setdefault("enabledPlugins", {})["ecc@ecc"] = True
        op = st.setdefault("pluginConfigs", {}).setdefault("ecc@ecc", {}).setdefault("options", {})
        for i, x in enumerate(args):
            if x == "--config":
                k, v = args[i + 1].split("=")
                op[k] = True if v == "true" else v
        ip.setdefault("plugins", {})["ecc@ecc"] = [{"version": "x", "installPath": str(C / "plugins/cache/ecc/ecc/x")}]
        (C / "plugins/cache/ecc/ecc/x").mkdir(parents=True, exist_ok=True); (C / "plugins/cache/ecc/ecc/x/f").write_text("c")
        mod |= {"st", "ip"}
    elif args[:2] == ["plugin", "uninstall"]:
        st.get("enabledPlugins", {}).pop("ecc@ecc", None); st.get("pluginConfigs", {}).pop("ecc@ecc", None)
        ip.get("plugins", {}).pop("ecc@ecc", None); mod |= {"st", "ip"}
    elif args[:2] == ["plugin", "update"]:
        (C / "plugins/cache/ecc/ecc/x").mkdir(parents=True, exist_ok=True); (C / "plugins/cache/ecc/ecc/x/.orphaned_at").write_text("1")
    for chave, caminho, dados in (("st", C / "settings.json", st), ("km", C / "plugins/known_marketplaces.json", km), ("ip", C / "plugins/installed_plugins.json", ip)):
        if chave in mod:
            wj(caminho, dados)
sys.exit(0)
'''.replace('@LIB@', str(LIB))
FAKE_GIT = '#!/bin/sh\necho "git $*" >> "$LOG_CHAMADAS"\nif [ "$HARNESS_PROIBIR_REDE" = 1 ]; then case " $* " in *\ fetch\ *|*\ ls-remote\ *) exit 88;; esac; fi\nexec %s "$@"\n' % GIT
FAKE_NPM = '#!/bin/sh\necho "npm $*" >> "$LOG_CHAMADAS"\n[ "$HARNESS_PROIBIR_NPM" = 1 ] && exit 89\nmkdir -p node_modules\necho ok > node_modules/dep\nexit 0\n'

def papel(cl, cx, e):
    return {"claude": {"model": cl, "effort": e}, "codex": {"model": cx, "model_reasoning_effort": e}}


PAPEIS = {"papeis": {"pensar": papel("opus", "gpt-p", "high"), "revisar": papel("opus", "gpt-r", "xhigh"),
                     "implementar": papel("sonnet", "gpt-i", "medium")},
          "padrao": "implementar",
          "agentes": {"ag": "pensar", "a1": "revisar", "ecc_reviewer": "revisar"},
          "variantes_codex": {"ag-forte": {"de": "ag", "papel": "pensar"}}}
AGENTE = "---\nname: {n}\ndescription: Agente {n} de teste\ntools: Read, Grep\nmodel: sonnet\n---\n\nCorpo do {n}.\n"
SKILL = "---\nname: {n}\ndescription: Skill {n}\n---\n\nTexto.\n"


def git(cwd, *args):
    subprocess.run([GIT, "-c", "user.email=t@t", "-c", "user.name=t", "-C", str(cwd), *args],
                   check=True, capture_output=True, text=True)


def escrever(path, texto):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(texto)
    return path


def fotografia(*pastas, ignorar=()):
    """Mapa caminho -> (tipo, conteúdo ou destino, modo) de tudo sob as pastas."""
    foto = {}
    for base in pastas:
        base = Path(base)
        for p in [base, *sorted(base.rglob("*"))]:
            if any(i in p.parts for i in ignorar):
                continue
            if p.is_symlink():
                foto[str(p)] = ("link", os.readlink(p))
            elif p.is_dir():
                foto[str(p)] = ("dir", None)
            else:
                foto[str(p)] = ("arq", p.read_bytes(), p.stat().st_mode)
    return foto


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.t = Path(tmp.name).resolve() / "pasta com espaço"
        t = self.t
        self.home, self.codex, self.claude = t / "home", t / "codex", t / "claude"
        self.xdg, self.raiz = t / "xdg", t / "raiz pública"
        self.log = t / "chamadas.log"
        for p in (self.home, self.codex, self.claude, self.xdg):
            p.mkdir(parents=True)
        self.log.write_text("")
        fakes = t / "fakes"
        fakes.mkdir()
        for nome, corpo in (("claude", FAKE_CLI), ("codex", FAKE_CLI), ("npm", FAKE_NPM), ("git", FAKE_GIT)):
            escrever(fakes / nome, corpo).chmod(0o755)
        self.fakes = fakes
        self.env = {"HOME": str(self.home), "CODEX_HOME": str(self.codex), "CLAUDE_CONFIG_DIR": str(self.claude),
                    "XDG_STATE_HOME": str(self.xdg), "PYTHONDONTWRITEBYTECODE": "1", "PATH": f"{fakes}:/usr/bin:/bin", "LOG_CHAMADAS": str(self.log)}
        self.montar_raiz()

    # ---- fixture ----
    def montar_raiz(self):
        t, r = self.t, self.raiz
        up = t / "upstream"
        up.mkdir()
        git(up, "init", "-q")
        for n in ("explorer", "reviewer", "docs-researcher"):
            escrever(up / f".codex/agents/{n}.toml", f'model = "gpt"\nname = "{n}"\n')
        for n in ("agents", "security", "git-workflow"):
            escrever(up / f"rules/common/{n}.md", f"regra {n}\n")
        escrever(up / "rules/java/j.md", "java\n")
        escrever(up / "rules/typescript/t.md", "ts\n")
        escrever(up / "agents/a1.md", AGENTE.format(n="a1"))
        escrever(up / "package.json", "{}\n")
        escrever(up / "package-lock.json", "{}\n")
        escrever(up / "VERSAO", "2.2.3\n")
        git(up, "add", "-A")
        git(up, "commit", "-q", "-m", "v2.2.3")
        git(up, "tag", "v2.2.3")
        for v, extra in (("2.2.4", "x"), ("2.3.0", "y"), ("3.0.0", "z")):
            escrever(up / "VERSAO", v + "\n")
            git(up, "commit", "-q", "-am", v)
            git(up, "tag", f"v{v}")
        self.up = up
        r.mkdir()
        git(r, "init", "-q")
        escrever(r / "skills/s1/SKILL.md", SKILL.format(n="s1"))
        escrever(r / "agents/claude/ag.md", AGENTE.format(n="ag"))
        escrever(r / "modelos/instrucoes.md", "Regra pública\n")
        escrever(r / "modelos/claude-settings.json", json.dumps({"permissions": {"allow": ["Read"]}, "efforts": "alto"}))
        escrever(r / "modelos/papeis.json", json.dumps(PAPEIS))
        escrever(r / "bin/ecc-conversa", "#!/bin/sh\n")
        escrever(r / ".gitignore", "build/\n")
        subprocess.run([GIT, "clone", "-q", "--depth", "1", "--branch", "v2.2.3", f"file://{up}", str(r / "vendor/ecc")],
                       check=True, capture_output=True)

    def montar_overlay(self):
        o = self.t / "overlay privado"
        escrever(o / "skills/priv/SKILL.md", SKILL.format(n="priv"))
        escrever(o / "agents/claude/pg.md", AGENTE.format(n="pg"))
        escrever(o / "instrucoes.md", "Regra privada\n")
        escrever(o / "claude-settings.json", json.dumps({"permissions": {"allow": ["Grep"]}}))
        escrever(o / "project-skills/ps/SKILL.md", SKILL.format(n="ps"))
        proj = self.t / "projeto"
        proj.mkdir()
        git(proj, "init", "-q")
        git(proj, "commit", "-q", "--allow-empty", "-m", "i")
        wt = self.codex / "worktrees/abc/projeto"
        git(proj, "worktree", "add", "-q", "-b", "w", str(wt))
        fora = self.t / "wt-fora"
        git(proj, "worktree", "add", "-q", "-b", "f", str(fora))
        escrever(o / "harness.json", json.dumps({"skills_de_projeto_globais": True, "projetos": [
            {"nome": "P", "checkout": str(proj), "skills": ["ps"]},
            {"nome": "Ausente", "checkout": str(self.t / "nao-existe"), "skills": ["ps"]}]}))
        self.overlay, self.proj, self.wt, self.fora = o, proj, wt, fora
        return o

    # ---- execução ----
    def rodar(self, *args, script="instalar", env=None):
        e = dict(self.env, **(env or {}))
        return subprocess.run([PY, str(BIN / script), "--raiz", str(self.raiz), *args], env=e, capture_output=True, text=True)

    def apply(self, *args, **kw):
        r = self.rodar("--apply", *args, **kw)
        return r

    def roda_patch(self, patch, args, script="instalar", env=None):
        """Roda o script com um trecho de código antes (monkeypatch) e devolve o processo; sem nenhum salvar() extra."""
        cod = f"""
import sys,os,signal,runpy,shutil
sys.path.insert(0,{str(LIB)!r}); sys.dont_write_bytecode=True
import diario, nucleo
{patch}
sys.argv=[{script!r},'--raiz',{str(self.raiz)!r},*{list(args)!r}]
runpy.run_path({str(BIN / script)!r},run_name='__main__')
"""
        return subprocess.run([PY, "-c", cod], env=dict(self.env, **(env or {})), capture_output=True, text=True)

    def foto(self, extra=()):
        return fotografia(self.home, self.codex, self.claude, *extra)

    def chamadas(self):
        return self.log.read_text().splitlines()

    def manifesto(self):
        return json.loads((self.xdg / "ai-harness/manifesto.json").read_text())

    def tag_vendor(self):
        return subprocess.run([GIT, "-C", str(self.raiz / "vendor/ecc"), "describe", "--tags", "--exact-match"],
                              capture_output=True, text=True).stdout.strip()


class Instalar(Base):
    def test_simulacao_nao_muda_um_byte(self):
        self.montar_overlay()
        escrever(self.claude / "CLAUDE.md", "meu texto\n")
        escrever(self.codex / "config.toml", 'model = "x"\n')
        antes = fotografia(self.t, ignorar=("chamadas.log",))
        r = self.rodar("--overlay", str(self.overlay))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("SIMULAÇÃO", r.stdout)
        self.assertIn("falta: ligar", r.stdout)
        self.assertEqual(antes, fotografia(self.t, ignorar=("chamadas.log",)))

    def test_apply_instala_e_repetir_nao_faz_nada(self):
        r = self.apply()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        h = self.home
        self.assertEqual(os.readlink(h / ".harness"), str(self.raiz))
        self.assertEqual(os.readlink(self.claude / "skills/s1"), f"{h}/.harness/skills/s1")
        self.assertEqual(os.readlink(h / ".agents/skills/s1"), f"{h}/.harness/skills/s1")
        self.assertEqual(os.readlink(self.claude / "agents/ag.md"), f"{h}/.harness/build/claude-agentes/ag.md")
        self.assertEqual(os.readlink(self.claude / "rules/ecc/common/security.md"), f"{h}/.harness/build/atual/rules/common/security.md")
        self.assertTrue((self.claude / "rules/ecc/java/j.md").is_file())
        self.assertEqual(nucleo.atual(self.raiz), "v2.2.3")
        self.assertIn("SendMessage", (self.raiz / "build/v2.2.3/agents/a1.md").read_text())
        cfg = (self.codex / "config.toml").read_text()
        for n in ("ag", "ecc_explorer", "ecc_reviewer", "ecc_docs_researcher"):
            self.assertIn(f"[agents.{n}]", cfg)
        toml = self.raiz / "build/codex-agentes/ecc-explorer.toml"
        self.assertIn(f'config_file = "{toml}"', cfg)
        self.assertIn('model = "gpt-i"', toml.read_text())
        self.assertFalse(toml.is_symlink())
        for f in (self.claude / "settings.json", self.codex / "hooks.json"):
            self.assertIn("ecc-conversa", f.read_text())
        self.assertEqual(json.loads((self.claude / "settings.json").read_text())["permissions"]["allow"], ["Read"])
        self.assertIn("<!-- harness:inicio -->", (self.claude / "CLAUDE.md").read_text())
        self.assertIn("Regra pública", (self.codex / "AGENTS.md").read_text())
        log = self.chamadas()
        self.assertTrue(any(l.startswith("claude plugin marketplace add") and l.endswith("build/atual") for l in log))
        self.assertTrue(any("claude plugin install ecc@ecc --config hooks_enabled=true --config hook_profile=minimal" in l for l in log))
        self.assertTrue(any(l.startswith("codex plugin marketplace add") and l.endswith("build/v2.2.3") for l in log))
        self.assertIn("codex plugin add ecc@ecc", log)
        self.assertEqual(self.tag_vendor(), "v2.2.3")
        git_status = subprocess.run([GIT, "-C", str(self.raiz / "vendor/ecc"), "status", "--porcelain"], capture_output=True, text=True)
        self.assertEqual(git_status.stdout, "")
        # segunda vez: zero operações, nenhum CLI, nenhum byte
        foto, n_ops, n_log = self.foto([self.raiz]), len(self.manifesto()["ops"]), len(self.chamadas())
        r2 = self.apply()
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("nada a fazer", r2.stdout)
        self.assertEqual(len(self.manifesto()["ops"]), n_ops)
        self.assertEqual([l for l in self.chamadas()[n_log:] if not l.startswith("git ")], [])
        self.assertEqual(foto, self.foto([self.raiz]))
        self.assertEqual(self.rodar("--check").returncode, 0)

    def test_desfazer_devolve_os_arquivos_gerados_ao_estado_anterior(self):
        self.assertFalse((self.raiz / "build/codex-agentes").exists())
        self.apply("--sem-plugins")
        self.assertTrue((self.raiz / "build/codex-agentes/ag.toml").exists())
        self.assertEqual(self.rodar("--desfazer").returncode, 0)
        self.assertFalse((self.raiz / "build/codex-agentes").exists())
        self.assertFalse((self.raiz / "build/claude-agentes").exists())

    def test_apply_nao_avisa_interrupcao_da_operacao_gerados_corrente(self):
        r = self.apply("--sem-plugins")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("diário com 1 operação(ões) interrompida(s)", r.stdout)

    def test_desfazer_gerados_preserva_edicoes_e_arquivos_acrescentados(self):
        self.assertEqual(self.apply("--sem-plugins").returncode, 0)
        claude = self.raiz / "build/claude-agentes"
        codex = self.raiz / "build/codex-agentes"
        agents = self.raiz / "build/v2.2.3/agents"
        (claude / "ag.md").write_text("edicao do usuario\n")
        (claude / "meu.md").write_text("arquivo acrescentado\n")
        (codex / "ag.toml").write_text("edicao toml do usuario\n")
        (agents / "a1.md").write_text("edicao agent ecc\n")
        (agents / "meu.md").write_text("novo agent\n")
        (self.raiz / "build/v2.2.3/.pronto").write_text("marcador editado pelo usuario\n")
        r = self.rodar("--desfazer")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((claude / "ag.md").read_text(), "edicao do usuario\n")
        self.assertEqual((claude / "meu.md").read_text(), "arquivo acrescentado\n")
        self.assertEqual((codex / "ag.toml").read_text(), "edicao toml do usuario\n")
        self.assertFalse((codex / "ecc-explorer.toml").exists())
        self.assertEqual((agents / "a1.md").read_text(), "edicao agent ecc\n")
        self.assertEqual((agents / "meu.md").read_text(), "novo agent\n")
        self.assertEqual((self.raiz / "build/v2.2.3/.pronto").read_text(), "marcador editado pelo usuario\n")
        self.assertIn("mudado", r.stdout)

    def test_mudanca_da_tabela_repara_build_antigo_e_atualiza_ambos_clientes(self):
        self.assertEqual(self.apply("--sem-plugins").returncode, 0)
        base = self.raiz / "build/v2.2.3"
        escrever(base / "agents/stale.md", "agent removido do submodulo\n")
        resto = nucleo.hash_arvore(base, sem_agents=True)
        pronto = base / ".pronto"
        pronto.write_text(json.dumps({"tag": "v2.2.3", "hash": nucleo.hash_arvore(base)}))  # formato antigo
        tabela = json.loads((self.raiz / "modelos/papeis.json").read_text())
        tabela["papeis"]["implementar"]["claude"]["model"] = "sonnet-next"
        tabela["papeis"]["implementar"]["codex"]["model"] = "gpt-next"
        tabela["papeis"]["pensar"]["codex"]["model"] = "gpt-think-next"
        tabela["papeis"]["revisar"]["claude"]["model"] = "sonnet-next"
        tabela["papeis"]["revisar"]["codex"]["model"] = "gpt-review-next"
        escrever(self.raiz / "modelos/papeis.json", json.dumps(tabela))
        self.assertEqual(self.rodar("--check", "--sem-plugins").returncode, 1)
        self.assertEqual(self.apply("--sem-plugins").returncode, 0)
        self.assertEqual(nucleo.hash_arvore(base, sem_agents=True), resto)
        self.assertFalse((base / "agents/stale.md").exists())
        self.assertIn("model: sonnet-next", (base / "agents/a1.md").read_text())
        self.assertIn('model = "gpt-think-next"', (self.raiz / "build/codex-agentes/ag.toml").read_text())
        self.assertIn('model = "gpt-think-next"', (self.raiz / "build/codex-agentes/ag-forte.toml").read_text())
        self.assertIn('review_model = "gpt-review-next"', (self.codex / "config.toml").read_text())
        self.assertIn('default_subagent_model = "gpt-next"', (self.codex / "config.toml").read_text())
        self.assertEqual(json.loads((self.claude / "settings.json").read_text())["env"]["CLAUDE_CODE_SUBAGENT_MODEL"], "sonnet-next")
        self.assertEqual(self.rodar("--check", "--sem-plugins").returncode, 0)

    def test_regenerar_agent_retorna_symlink_sem_escrever_na_origem(self):
        self.assertEqual(self.apply("--sem-plugins").returncode, 0)
        pessoal = self.raiz / "agents/claude/ag.md"
        antes = pessoal.read_bytes()
        gerado = self.raiz / "build/v2.2.3/agents/a1.md"
        gerado.unlink()
        gerado.symlink_to(pessoal)
        tabela = json.loads((self.raiz / "modelos/papeis.json").read_text())
        tabela["papeis"]["revisar"]["claude"]["model"] = "opus-next"
        escrever(self.raiz / "modelos/papeis.json", json.dumps(tabela))
        r = self.apply("--sem-plugins")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(gerado.is_symlink())
        self.assertEqual(pessoal.read_bytes(), antes)

    def test_regenerar_recusa_diretorio_agents_simbolico_antes_de_editar(self):
        self.assertEqual(self.apply("--sem-plugins").returncode, 0)
        pasta = self.raiz / "build/v2.2.3/agents"
        fora = self.t / "agents-external"
        shutil.copytree(pasta, fora)
        shutil.rmtree(pasta)
        pasta.symlink_to(fora, target_is_directory=True)
        tabela = json.loads((self.raiz / "modelos/papeis.json").read_text())
        tabela["papeis"]["revisar"]["claude"]["model"] = "opus-next"
        escrever(self.raiz / "modelos/papeis.json", json.dumps(tabela))
        r = self.apply("--sem-plugins")
        self.assertEqual(r.returncode, 1, r.stderr + r.stdout)
        self.assertIn("diretório intermediário simbólico", r.stderr)
        self.assertTrue(pasta.is_symlink())

    def test_jsonchave_e_tomlchave_preservam_valor_alterado_antes_da_execucao(self):
        ctx = type("C", (), {"avisos": []})()
        d = diario.Diario(self.xdg / "ai-harness", escreve=True)
        j = escrever(self.t / "settings.json", '{"env":{"MODEL":"usuario"}}\n')
        t = escrever(self.t / "config.toml", 'model = "usuario"\n')
        ops = [
            {"tipo": "jsonchave", "dst": str(j), "caminho": ["env", "MODEL"], "anterior": "antigo", "novo": "novo"},
            {"tipo": "tomlchave", "dst": str(t), "tabela": None, "chave": "model", "anterior": "antigo", "novo": "novo"},
        ]
        for op in ops:
            diario.executar(op, ctx, d)
        self.assertEqual(json.loads(j.read_text())["env"]["MODEL"], "usuario")
        self.assertEqual(t.read_text(), 'model = "usuario"\n')
        self.assertTrue(all(op.get("pulada") for op in ops))
        self.assertEqual(len(ctx.avisos), 2)

    def test_valor_mudado_dentro_de_preparar_nao_e_sobrescrito_e_nao_e_desfeito(self):
        ctx = type("C", (), {"avisos": []})()
        d = diario.Diario(self.xdg / "ai-harness", escreve=True)
        arquivos = {
            "jsonchave": escrever(self.t / "corrida.json", '{"env":{"MODEL":"antigo"}}\n'),
            "tomlchave": escrever(self.t / "corrida.toml", 'model = "antigo"\n'),
        }
        ops = [
            {"tipo": "jsonchave", "dst": str(arquivos["jsonchave"]), "caminho": ["env", "MODEL"], "anterior": "antigo", "novo": "novo"},
            {"tipo": "tomlchave", "dst": str(arquivos["tomlchave"]), "tabela": None, "chave": "model", "anterior": "antigo", "novo": "novo"},
        ]
        original = diario._preparar
        def corrida(op, diario_):
            p = Path(op["dst"])
            texto = p.read_text()
            p.write_text(texto.replace("antigo", "usuario"))
            return original(op, diario_)
        try:
            with mock.patch.object(diario, "_preparar", side_effect=corrida):
                for op in ops:
                    diario.executar(op, ctx, d)
                    diario.desfazer(op, ctx, d)
        finally:
            if d.trava:
                d.trava.close()
        self.assertEqual(json.loads(arquivos["jsonchave"].read_text())["env"]["MODEL"], "usuario")
        self.assertEqual(arquivos["tomlchave"].read_text(), 'model = "usuario"\n')
        self.assertTrue(all(op.get("pulada") for op in ops))

    def test_config_file_entre_aspas_e_retirado_antes_do_gerado(self):
        self.assertEqual(self.apply("--sem-plugins").returncode, 0)
        gerado = self.raiz / "build/codex-agentes/ag-forte.toml"
        self.assertTrue(gerado.is_file())
        escrever(self.codex / "config.toml", f'[agents.antigo]\n"config_file" = "{gerado}"\n')
        tabela = json.loads((self.raiz / "modelos/papeis.json").read_text())
        tabela["variantes_codex"].pop("ag-forte")
        escrever(self.raiz / "modelos/papeis.json", json.dumps(tabela))
        r = self.apply("--sem-plugins")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("[agents.antigo]", (self.codex / "config.toml").read_text())
        self.assertFalse(gerado.exists())

    def test_desfazer_mantem_toml_referenciado_por_secao_com_comentario(self):
        self.assertEqual(self.apply("--sem-plugins").returncode, 0)
        gerado = self.raiz / "build/codex-agentes/ag-forte.toml"
        cfg = self.codex / "config.toml"
        with cfg.open("a") as f:
            f.write("\n# comentário do usuário\n[agents.usuario]\nconfig_file = \"" + str(gerado) + "\"\n")
        r = self.rodar("--desfazer")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("[agents.usuario]", cfg.read_text())
        self.assertTrue(gerado.is_file())

    def test_limpeza_mantem_gerado_ainda_referenciado(self):
        self.assertEqual(self.apply("--sem-plugins").returncode, 0)
        gerado = self.raiz / "build/codex-agentes/ag-forte.toml"
        pessoais, tabela = nucleo.carregar_modelos(self.raiz, None)
        tabela["variantes_codex"].pop("ag-forte")
        escrever(self.codex / "config.toml", f'[agents.usuario]\n"config_file" = "{gerado}"\n')
        nucleo.limpar_gerados(self.raiz, pessoais, tabela, self.codex)
        self.assertTrue(gerado.is_file())

    def test_colisao_casefold_em_destino_codex_e_rejeitada(self):
        escrever(self.raiz / "agents/claude/ECC-Reviewer.md", AGENTE.format(n="ECC-Reviewer"))
        pessoais, tabela = nucleo.carregar_modelos(self.raiz, None)
        with self.assertRaisesRegex(nucleo.Erro, "ECC-Reviewer.*ecc_reviewer"):
            nucleo.esperados(nucleo.vendor(self.raiz), pessoais, tabela)

    def test_colisao_de_variante_codex_com_ecc_e_rejeitada(self):
        tabela = json.loads((self.raiz / "modelos/papeis.json").read_text())
        tabela["variantes_codex"]["ecc-reviewer"] = {"de": "ag", "papel": "pensar"}
        escrever(self.raiz / "modelos/papeis.json", json.dumps(tabela))
        r = self.apply("--sem-plugins")
        self.assertEqual(r.returncode, 1)
        self.assertIn("colisão", r.stderr)

    def test_colisao_de_arquivo_publico_overlay_com_names_diversos_e_rejeitada(self):
        overlay = self.montar_overlay()
        escrever(overlay / "agents/claude/ag.md", AGENTE.format(n="outro"))
        r = self.apply("--sem-plugins", "--overlay", str(overlay))
        self.assertEqual(r.returncode, 1)
        self.assertIn("colisão de destino gerado build/claude-agentes/ag.md", r.stderr)

    def test_sigkill_depois_do_primeiro_replace_recupera_todos_gerados_sem_npm(self):
        self.assertEqual(self.apply("--sem-plugins").returncode, 0)
        gerados = (self.raiz / "build/v2.2.3/agents", self.raiz / "build/codex-agentes",
                   self.raiz / "build/claude-agentes", self.raiz / "build/v2.2.3/.pronto")
        antes = fotografia(*gerados)
        cfg = self.raiz / "modelos/papeis.json"
        tabela = json.loads(cfg.read_text())
        tabela["papeis"]["revisar"]["claude"]["model"] = "haiku"
        cfg.write_text(json.dumps(tabela))
        patch = ("_o = os.replace\n"
                 "def f(src, dst):\n"
                 "    r = _o(src, dst)\n"
                 "    if str(dst).endswith('/build/v2.2.3/agents/a1.md'):\n"
                 "        with open(os.path.join(os.path.dirname(str(dst)), 'meu.md'), 'w') as f: f.write('meu\\n')\n"
                 "        os.kill(os.getpid(), signal.SIGKILL)\n"
                 "    return r\n"
                 "os.replace = f\n")
        r = self.roda_patch(patch, ["--apply", "--sem-plugins"])
        self.assertEqual(r.returncode, -9, r.stderr)
        pendente = next(o for o in self.manifesto()["ops"] if o["tipo"] == "gerados" and o["estado"] == "pendente")
        self.assertIsNone(pendente["snap"]["depois"])
        self.assertIn("a1.md", pendente["snap"]["pastas"]["v2.2.3/agents"]["escrever"])
        chamadas_antes_recuperacao = len(self.chamadas())
        codigo = f"""import sys
sys.path.insert(0, {str(LIB)!r})
import cli, diario, plano
c = plano.Ctx({str(self.raiz)!r})
d = diario.Diario(c.estado, escreve=True, proibidas=(c.raiz,))
try:
    cli.abertas_desfeitas(c, d)
finally:
    d.trava.close()
"""
        recuperacao = subprocess.run([PY, "-c", codigo], env=dict(self.env, HARNESS_PROIBIR_NPM="1"),
                                     capture_output=True, text=True)
        self.assertEqual(recuperacao.returncode, 0, recuperacao.stderr)
        self.assertEqual(antes, fotografia(*gerados, ignorar=("meu.md",)))
        self.assertEqual((self.raiz / "build/v2.2.3/agents/meu.md").read_text(), "meu\n")
        self.assertFalse(any(x.startswith("npm ") for x in self.chamadas()[chamadas_antes_recuperacao:]))

    def test_migra_instalacao_do_commit_antigo_e_desfaz_byte_a_byte(self):
        tmp = Path(tempfile.mkdtemp(prefix="harness antigo ", dir=self.t))
        self.addCleanup(shutil.rmtree, tmp)
        pacote = subprocess.run([GIT, "-C", str(AQUI.parent), "archive", "a9603cf"], check=True, capture_output=True).stdout
        with tarfile.open(fileobj=io.BytesIO(pacote)) as tar:
            tar.extractall(tmp)
        (tmp / "vendor/ecc").rmdir()
        shutil.copytree(self.up, tmp / "vendor/ecc")
        subprocess.run([GIT, "-C", str(tmp / "vendor/ecc"), "checkout", "-q", "v2.2.3"], check=True)
        original = fotografia(self.home, self.codex, self.claude)

        def instalar(script, *args):
            return subprocess.run([PY, str(tmp / "bin" / script), "--raiz", str(tmp), *args],
                                  env=self.env, capture_output=True, text=True)

        velho = instalar("instalar", "--apply", "--sem-plugins")
        self.assertEqual(velho.returncode, 0, velho.stderr + velho.stdout)
        build_original = fotografia(tmp / "build")
        for nome in ("lib", "bin", "agents", "skills", "modelos"):
            shutil.copytree(AQUI.parent / nome, tmp / nome, dirs_exist_ok=True)
        novo = instalar("instalar", "--apply", "--sem-plugins")
        self.assertEqual(novo.returncode, 0, novo.stderr + novo.stdout)
        volta = instalar("instalar", "--desfazer")
        self.assertEqual(volta.returncode, 0, volta.stderr + volta.stdout)
        self.assertEqual(original, fotografia(self.home, self.codex, self.claude))
        self.assertEqual(build_original, fotografia(tmp / "build"))

    def test_repetir_desfazer_preserva_edicao_e_arquivo_novo_apos_falha_plugin(self):
        self.assertEqual(self.apply().returncode, 0)
        gerado = self.raiz / "build/claude-agentes/ag.md"
        editar = gerado.read_text() + "\n# edição do usuário\n"
        escrever(gerado, editar)
        meu = escrever(gerado.parent / "meu.md", "arquivo do usuário\n")
        patch = "def falha(*a, **k): raise OSError('restauração simulada')\ndiario.restaurar_claude = falha\n"
        primeira = self.roda_patch(patch, ["--desfazer"])
        self.assertEqual(primeira.returncode, 1, primeira.stderr + primeira.stdout)
        segunda = self.rodar("--desfazer")
        self.assertEqual(segunda.returncode, 0, segunda.stderr + segunda.stdout)
        self.assertEqual(gerado.read_text(), editar)
        self.assertEqual(meu.read_text(), "arquivo do usuário\n")

    def test_sigkill_ao_gravar_gerado_restaura_o_snapshot_antes_de_repetir(self):
        patch = ("_o = nucleo.gravar_gerados\n"
                 "def f(*a, **k):\n"
                 "    r = _o(*a, **k)\n"
                 "    os.kill(os.getpid(), signal.SIGKILL)\n"
                 "    return r\n"
                 "nucleo.gravar_gerados = f\n")
        r = self.roda_patch(patch, ["--apply", "--sem-plugins"])
        self.assertEqual(r.returncode, -9)
        manifesto = self.manifesto()
        self.assertTrue(any(o["tipo"] == "gerados" and o["estado"] == "pendente" for o in manifesto["ops"]))
        r = self.apply("--sem-plugins")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.rodar("--check", "--sem-plugins").returncode, 0)

    def test_check_falha_quando_falta_e_passa_depois(self):
        r = self.rodar("--check")
        self.assertEqual(r.returncode, 1)
        self.apply()
        r = self.rodar("--check")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("hook do Codex", r.stdout)

    def test_sem_config_toml_cria_o_arquivo(self):
        self.assertFalse((self.codex / "config.toml").exists())
        self.apply("--sem-plugins")
        self.assertIn("[agents.ecc_reviewer]", (self.codex / "config.toml").read_text())
        self.assertEqual([l for l in self.chamadas() if l.startswith(("claude", "codex"))], [])

    def test_config_com_cabecalho_dentro_de_string_multilinha(self):
        original = 'model = "x"\ninstrucoes = """\n[agents.ag]\ntexto\n"""\n\n[outra]\nk = \'\'\'\n[agents.ecc_reviewer]\n\'\'\'\n'
        escrever(self.codex / "config.toml", original)
        r = self.apply("--sem-plugins")
        self.assertEqual(r.returncode, 0, r.stderr)
        cfg = (self.codex / "config.toml").read_text()
        self.assertIn('model = "x"\ninstrucoes = """\n[agents.ag]\ntexto\n"""\nreview_model = "gpt-r"\n\n[outra]\nk = \'\'\'\n[agents.ecc_reviewer]\n\'\'\'\n', cfg)
        sec = nucleo.secoes(cfg)
        for n in ("ag", "ecc_reviewer", "ecc_explorer"):
            self.assertIn(("agents", n), sec)
        self.assertEqual(cfg.count("\n[agents.ag]\n"), 2)  # um na string, um nosso
        self.assertEqual(cfg.count("[agents.ecc_reviewer]\n"), 2)  # um na string, um nosso
        self.assertEqual(self.apply("--sem-plugins").stdout.count("nada a fazer"), 1)

    def test_configuracoes_do_usuario_preservadas_e_desfazer_devolve_o_original(self):
        settings = '{\n  "model": "opus",\n  "permissions": {"allow": ["Bash"]},\n  "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo oi"}]}]}\n}\n'
        escrever(self.claude / "settings.json", settings)
        escrever(self.claude / "CLAUDE.md", "minhas regras\n")
        escrever(self.codex / "config.toml", 'model = "x"\n')
        escrever(self.codex / "AGENTS.md", "regras codex")
        os.chmod(self.claude / "settings.json", 0o600)
        original = fotografia(self.home, self.codex, self.claude)
        self.apply()
        dados = json.loads((self.claude / "settings.json").read_text())
        self.assertEqual(dados["model"], "opus")
        self.assertEqual(dados["permissions"]["allow"], ["Bash", "Read"])
        self.assertEqual(len(dados["hooks"]["Stop"]), 2)
        self.assertEqual(dados["efforts"], "alto")
        self.assertEqual(os.stat(self.claude / "settings.json").st_mode & 0o777, 0o600)
        self.assertTrue((self.claude / "CLAUDE.md").read_text().startswith("minhas regras\n"))
        r = self.rodar("--desfazer")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(original, fotografia(self.home, self.codex, self.claude))

    def test_conflito_mantido_e_avisado(self):
        (self.claude / "skills").mkdir()
        escrever(self.claude / "skills/s1/SKILL.md", "outra coisa\n")
        os.symlink("/tmp", self.claude / "agents-x") if False else None
        (self.claude / "agents").mkdir()
        os.symlink("/usr/bin", self.claude / "agents/ag.md")
        r = self.apply()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("conflito", r.stdout)
        self.assertEqual((self.claude / "skills/s1/SKILL.md").read_text(), "outra coisa\n")
        self.assertEqual(os.readlink(self.claude / "agents/ag.md"), "/usr/bin")
        self.assertEqual(self.rodar("--check").returncode, 0)

    def test_pasta_identica_e_assumida_com_backup(self):
        shutil.copytree(self.raiz / "skills/s1", self.claude / "skills/s1")
        r = self.apply("--sem-plugins")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.claude / "skills/s1").is_symlink())
        backup = list((self.xdg / "ai-harness/backup").rglob("SKILL.md"))
        self.assertEqual(len(backup), 1)
        self.rodar("--desfazer")
        self.assertFalse((self.claude / "skills/s1").is_symlink())
        self.assertTrue((self.claude / "skills/s1/SKILL.md").is_file())

    def test_migrar_de_assume_links_agents_hook_e_desfazer_restaura(self):
        antigo = self.t / "antigo"
        escrever(antigo / "skills/s1/SKILL.md", "velha\n")
        escrever(antigo / "skills/velha/SKILL.md", "orfa\n")
        escrever(antigo / "agents/ag.md", "velho\n")
        escrever(antigo / "bin/ecc-conversa", "#!/bin/sh\n")
        (self.claude / "skills").mkdir()
        (self.claude / "agents").mkdir()
        os.symlink(antigo / "skills/s1", self.claude / "skills/s1")
        os.symlink(antigo / "skills/velha", self.claude / "skills/velha")
        os.symlink(antigo / "agents/ag.md", self.claude / "agents/ag.md")
        hook = f"/usr/bin/python3 {shlex.quote(str(antigo / 'bin/ecc-conversa'))} --gancho"
        escrever(self.claude / "settings.json", json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": hook}, {"type": "command", "command": "echo fica"}]}]}}))
        escrever(self.codex / "hooks.json", json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": hook, "timeout": 10}]}]}}))
        escrever(self.codex / "config.toml", f'[agents.ag]\ndescription = "d"\nconfig_file = "{antigo}/agents/ag.toml"\n\n[agents.velho]\ndescription = "d"\nconfig_file = "{antigo}/agents/velho.toml"\n\n[agents.meu]\ndescription = "d"\nconfig_file = "/meu/meu.toml"\n')
        # sem --migrar-de nada é tocado
        r = self.apply("--sem-plugins")
        self.assertIn("conflito", r.stdout)
        self.assertEqual(os.readlink(self.claude / "skills/s1"), str(antigo / "skills/s1"))
        self.assertIn(str(antigo), (self.claude / "settings.json").read_text())
        self.assertIn("outro caminho", r.stdout)
        self.rodar("--desfazer")
        original = fotografia(self.home, self.codex, self.claude)
        r = self.apply("--sem-plugins", "--migrar-de", str(antigo))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(os.readlink(self.claude / "skills/s1"), f"{self.home}/.harness/skills/s1")
        self.assertFalse((self.claude / "skills/velha").is_symlink())
        self.assertIn("órfão", r.stdout)
        self.assertEqual(os.readlink(self.claude / "agents/ag.md"), f"{self.home}/.harness/build/claude-agentes/ag.md")
        for f in (self.claude / "settings.json", self.codex / "hooks.json"):
            texto = f.read_text()
            self.assertNotIn(str(antigo), texto)
            self.assertEqual(texto.count("--gancho"), 1)
        self.assertIn("echo fica", (self.claude / "settings.json").read_text())
        cfg = (self.codex / "config.toml").read_text()
        self.assertNotIn(str(antigo), cfg)
        self.assertNotIn("[agents.velho]", cfg)
        self.assertIn('config_file = "/meu/meu.toml"', cfg)
        self.assertEqual(self.rodar("--check", "--migrar-de", str(antigo), "--sem-plugins").returncode, 0)
        self.rodar("--desfazer")
        self.assertEqual(original, fotografia(self.home, self.codex, self.claude))

    def test_falha_injetada_em_cada_tipo_volta_tudo(self):
        self.montar_overlay()
        escrever(self.claude / "CLAUDE.md", "meu\n")
        escrever(self.codex / "config.toml", 'model = "x"\n')
        escrever(self.claude / "settings.json", '{"a": 1}\n')
        proj_antes = fotografia(self.proj, self.wt, ignorar=(".git",))
        for tipo in ("link:3", "trecho:2", "json", "plugin:2"):
            with self.subTest(tipo=tipo):
                antes = self.foto()
                r = self.apply("--overlay", str(self.overlay), env={"HARNESS_FALHAR_EM": tipo})
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn("desfeito", r.stderr)
                self.assertEqual(antes, self.foto())
                self.assertEqual(proj_antes, fotografia(self.proj, self.wt, ignorar=(".git",)))
                self.assertEqual(self.manifesto()["ops"], [])
                self.assertEqual((self.proj / ".git/info/exclude").read_text().count("harness"), 0)
        r = self.apply("--overlay", str(self.overlay))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_falha_real_do_cli_do_codex_restaura_config_e_pastas(self):
        escrever(self.codex / "config.toml", 'model = "x"\n\n[marketplaces.ecc]\nsource_type = "git"\nsource = "https://x/ECC"\nref = "v2.2.3"\n')
        escrever(self.codex / "plugins/cache/ecc/velho", "cache velho")
        escrever(self.codex / ".tmp/marketplaces/ecc/m", "tmp velho")
        antes = self.foto()
        r = self.apply(env={"FALHA_CODEX": "plugin add"})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(antes, self.foto())
        self.assertTrue(any("marketplace remove ecc" in l for l in self.chamadas()))

    def test_codex_troca_de_origem_e_desfazer_restaura_por_arquivo(self):
        escrever(self.codex / "config.toml", 'model = "x"\n\n[marketplaces.ecc]\nsource_type = "git"\nsource = "https://x/ECC"\nref = "v2.2.3"\n')
        escrever(self.codex / "plugins/cache/ecc/velho", "cache velho")
        original = self.foto()
        self.apply()
        cfg = (self.codex / "config.toml").read_text()
        self.assertNotIn("https://x/ECC", cfg)
        self.assertIn(str(self.raiz / "build/v2.2.3"), cfg)
        n = len(self.chamadas())
        r = self.rodar("--desfazer")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(original, self.foto())
        self.assertEqual([l for l in self.chamadas()[n:] if l.startswith("codex")], [])

    def test_desfazer_preserva_mudanca_posterior_do_usuario(self):
        self.apply()
        with (self.claude / "CLAUDE.md").open("a") as f:
            f.write("\nlinha minha\n")
        dados = json.loads((self.claude / "settings.json").read_text())
        dados["permissions"]["allow"].append("Write")
        dados["novo"] = True
        (self.claude / "settings.json").write_text(json.dumps(dados))
        (self.claude / "skills/s1").unlink()
        os.symlink("/usr/bin", self.claude / "skills/s1")
        with (self.codex / "config.toml").open("a") as f:
            f.write("\n[meu]\nx = 1\n")
        r = self.rodar("--desfazer")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.claude / "CLAUDE.md").read_text().strip(), "linha minha")
        dados = json.loads((self.claude / "settings.json").read_text())
        self.assertEqual(dados["permissions"]["allow"], ["Write"])
        self.assertTrue(dados["novo"])
        self.assertNotIn("hooks", dados)
        self.assertEqual(os.readlink(self.claude / "skills/s1"), "/usr/bin")
        cfg = (self.codex / "config.toml").read_text()
        self.assertIn("[meu]", cfg)
        self.assertNotIn("[agents.ag]", cfg)
        self.assertFalse((self.claude / "agents/ag.md").exists())

    def test_instrucoes_sem_marcas_sao_envolvidas_sem_duplicar(self):
        escrever(self.claude / "CLAUDE.md", "antes\n\nRegra pública\n\ndepois\n")
        self.apply("--sem-plugins")
        texto = (self.claude / "CLAUDE.md").read_text()
        self.assertEqual(texto.count("Regra pública"), 1)
        self.assertIn("<!-- harness:inicio -->\nRegra pública\n<!-- harness:fim -->", texto)
        self.assertTrue(texto.startswith("antes") and texto.rstrip().endswith("depois"))
        # o texto mudou: o bloco é trocado, não repetido
        escrever(self.raiz / "modelos/instrucoes.md", "Regra nova\n")
        self.apply("--sem-plugins")
        texto = (self.claude / "CLAUDE.md").read_text()
        self.assertEqual(texto.count("harness:inicio"), 1)
        self.assertIn("Regra nova", texto)
        self.assertNotIn("Regra pública", texto)
        self.rodar("--desfazer")
        self.assertEqual((self.claude / "CLAUDE.md").read_text(), "antes\n\nRegra pública\n\ndepois\n")

    def test_avisa_agents_override(self):
        escrever(self.codex / "AGENTS.override.md", "x")
        self.assertIn("AGENTS.override.md", self.apply("--sem-plugins").stdout)

    def test_overlay_projeto_worktree_e_ausente(self):
        self.montar_overlay()
        r = self.apply("--overlay", str(self.overlay))
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        h = self.home
        self.assertEqual(os.readlink(h / ".harness-privado"), str(self.overlay))
        self.assertEqual(os.readlink(self.claude / "skills/priv"), f"{h}/.harness-privado/skills/priv")
        self.assertEqual(os.readlink(self.claude / "agents/pg.md"), f"{h}/.harness/build/claude-agentes/pg.md")
        self.assertEqual(os.readlink(self.claude / "skills/ps"), f"{h}/.harness-privado/project-skills/ps")  # globais
        for base in (self.proj, self.wt):
            for b in (".claude/skills", ".agents/skills"):
                self.assertEqual(os.readlink(base / b / "ps"), f"{h}/.harness-privado/project-skills/ps")
        self.assertFalse((self.fora / ".claude").exists())
        self.assertIn("ausente", r.stdout)
        exclude = (self.proj / ".git/info/exclude").read_text()
        self.assertIn("/.claude/skills/ps", exclude)
        self.assertIn("/.agents/skills/ps", exclude)
        self.assertIn("Regra privada", (self.claude / "CLAUDE.md").read_text())
        self.assertNotIn("Regra pública", (self.claude / "CLAUDE.md").read_text())
        self.assertEqual(json.loads((self.claude / "settings.json").read_text())["permissions"]["allow"], ["Read", "Grep"])
        self.assertIn("[agents.pg]", (self.codex / "config.toml").read_text())
        # o overlay é lembrado: repetir sem a opção não faz nada
        r2 = self.apply()
        self.assertIn("nada a fazer", r2.stdout)
        self.rodar("--desfazer")
        self.assertFalse((self.wt / ".claude/skills/ps").exists())
        self.assertEqual((self.proj / ".git/info/exclude").read_text().count("harness"), 0)

    def test_desfazer_com_worktree_apagado(self):
        self.montar_overlay()
        self.apply("--overlay", str(self.overlay), "--sem-plugins")
        shutil.rmtree(self.wt)
        r = self.rodar("--desfazer")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.claude / "skills/s1").exists())

    def test_cli_ausente_so_avisa(self):
        for n in ("claude", "codex"):
            (self.fakes / n).unlink()
        r = self.apply()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("claude ausente", r.stdout)
        self.assertIn("codex ausente", r.stdout)

    def test_troca_de_versao_atualiza_build_e_plugins(self):
        self.apply()
        git(self.raiz / "vendor/ecc", "fetch", "-q", "--depth", "1", f"file://{self.up}", "refs/tags/v2.2.4:refs/tags/v2.2.4")
        git(self.raiz / "vendor/ecc", "checkout", "-q", "v2.2.4")
        n = len(self.chamadas())
        r = self.apply()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(nucleo.atual(self.raiz), "v2.2.4")
        self.assertTrue((self.raiz / "build/v2.2.3/.pronto").exists())
        novas = [l for l in self.chamadas()[n:] if not l.startswith("git ")]
        self.assertIn("claude plugin marketplace update ecc", novas)
        self.assertIn("claude plugin update ecc@ecc", novas)
        self.assertIn("codex plugin marketplace remove ecc", novas)
        self.assertTrue(any(l.startswith("codex plugin marketplace add") and l.endswith("build/v2.2.4") for l in novas))
        self.assertEqual(self.manifesto()["plugins"]["claude"]["tag"], "v2.2.4")
        self.assertEqual(self.rodar("--check").returncode, 0)

    def test_submodulo_nao_inicializado_da_erro_claro(self):
        shutil.rmtree(self.raiz / "vendor/ecc/.git")
        antes = self.foto()
        r = self.apply()
        self.assertEqual(r.returncode, 1)
        self.assertIn("submodule update --init", r.stderr)
        self.assertEqual(antes, self.foto())

    def test_build_pronto_nao_refaz_nem_usa_rede(self):
        self.apply("--sem-plugins")
        npm = len([l for l in self.chamadas() if l.startswith("npm")])
        self.assertEqual(npm, 1)
        shutil.rmtree(self.claude / "skills")
        self.apply("--sem-plugins")
        self.assertEqual(len([l for l in self.chamadas() if l.startswith("npm")]), 1)
        self.assertEqual([l for l in self.chamadas() if "fetch" in l or "ls-remote" in l], [])

    def test_sigkill_deixa_diario_aberto_e_a_proxima_execucao_desfaz(self):
        r = self.apply("--sem-plugins", env={"HARNESS_MORRER_EM": "json"})
        self.assertEqual(r.returncode, -9)
        self.assertEqual(len(self.manifesto()["ops"][-1:]), 1)
        self.assertEqual(self.manifesto()["ops"][-1]["estado"], "pendente")
        chk = self.rodar("--check", "--sem-plugins")
        self.assertEqual(chk.returncode, 1)
        self.assertIn("interrompida", chk.stdout)
        r = self.apply("--sem-plugins")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("desfeita", r.stdout)
        self.assertEqual(self.rodar("--check", "--sem-plugins").returncode, 0)
        self.assertEqual(self.manifesto()["ops"][-1]["estado"], "feito")
        self.assertEqual(json.loads((self.codex / "hooks.json").read_text())["hooks"]["Stop"][0]["hooks"][0]["timeout"], 10)

    def test_primeiro_anterior_nunca_e_sobrescrito(self):
        settings = '{"model":   "opus"}'
        escrever(self.claude / "settings.json", settings)
        escrever(self.claude / "CLAUDE.md", "original\n")
        escrever(self.codex / "config.toml", 'a = 1\n')
        original = fotografia(self.home, self.codex, self.claude)
        self.apply("--sem-plugins")
        escrever(self.raiz / "modelos/instrucoes.md", "v2\n")
        escrever(self.raiz / "modelos/claude-settings.json", json.dumps({"extra": [1]}))
        self.apply("--sem-plugins")
        escrever(self.raiz / "modelos/instrucoes.md", "v3\n")
        self.apply("--sem-plugins")
        self.rodar("--desfazer")
        self.assertEqual(original, fotografia(self.home, self.codex, self.claude))
        self.assertEqual((self.claude / "settings.json").read_text(), settings)

    def test_config_file_relativo_e_ecc_conhecido_sao_assumidos(self):
        escrever(self.raiz / "build/x", "")  # o build é criado depois; só garante a pasta
        shutil.rmtree(self.raiz / "build")
        ecc = nucleo.toml_ecc(self.raiz / "vendor/ecc", "ecc_explorer")
        escrever(self.codex / "agents/ecc-explorer.toml", ecc)
        escrever(self.codex / "agents/ecc-reviewer.toml", "outro conteúdo\n")
        escrever(self.codex / "config.toml", '[agents.ecc_explorer]\ndescription = "d"\nconfig_file = "agents/ecc-explorer.toml"\n\n[agents."ecc_reviewer"]\ndescription = "d"\nconfig_file = "agents/ecc-reviewer.toml"\n')
        r = self.apply("--sem-plugins")
        self.assertEqual(r.returncode, 0, r.stderr)
        cfg = (self.codex / "config.toml").read_text()
        self.assertIn(f'config_file = "{self.raiz}/build/codex-agentes/ecc-explorer.toml"', cfg)
        self.assertIn('config_file = "agents/ecc-reviewer.toml"', cfg)  # difere e não há --migrar-de
        self.assertIn("conflito", r.stdout)
        self.assertEqual(cfg.count("ecc_reviewer"), 1)  # cabeçalho com aspas é o mesmo que sem aspas: sem duplicar
        r = self.apply("--sem-plugins", "--migrar-de", str(self.t / "qualquer"))
        self.assertIn("build/codex-agentes/ecc-reviewer.toml", (self.codex / "config.toml").read_text())

    def test_formas_nao_suportadas_de_agents_param_sem_editar(self):
        for texto in ('agents = { x = 1 }\n', '[[agents.x]]\na = 1\n', 'agents.x = 1\n', '[[agents]]\n'):
            with self.subTest(texto=texto):
                escrever(self.codex / "config.toml", texto)
                antes = self.foto()
                r = self.apply("--sem-plugins")
                self.assertEqual(r.returncode, 1)
                self.assertIn("edite à mão", r.stderr)
                self.assertEqual(antes, self.foto())

    def test_agents_com_chaves_simples_e_aceita(self):
        escrever(self.codex / "config.toml", '[agents]\nmax_threads = 2\n')
        r = self.apply("--sem-plugins")
        self.assertEqual(r.returncode, 0, r.stderr)
        cfg = (self.codex / "config.toml").read_text()
        self.assertIn('[agents]\nmax_threads = 2\ndefault_subagent_model = "gpt-i"\n', cfg)

    def test_agents_dentro_de_outra_tabela_nao_e_tabela_agents(self):
        escrever(self.codex / "config.toml", '[x]\nagents.a = 1\n')
        self.assertEqual(self.apply("--sem-plugins").returncode, 0)

    def test_hash_do_build_diverge_no_check(self):
        self.apply("--sem-plugins")
        self.assertEqual(self.rodar("--check", "--sem-plugins").returncode, 0)
        (self.raiz / "build/v2.2.3/agents/a1.md").write_text("adulterado")
        r = self.rodar("--check", "--sem-plugins")
        self.assertEqual(r.returncode, 1)
        self.assertIn("diverge", r.stdout)

    def test_avisa_agendamento_antigo(self):
        escrever(self.home / "Library/LaunchAgents/com.leo.ecc-atualizar.plist", "<string>/x/.ecc-personal/bin/ecc-atualizar</string>")
        self.assertIn("com.leo.ecc-atualizar", self.apply("--sem-plugins").stdout)

    def test_gravar_aborta_se_outro_programa_mudou_o_arquivo(self):
        f = escrever(self.t / "a.json", "{}")
        with self.assertRaises(nucleo.Erro):
            nucleo.gravar(f, "{1}", b"outro")
        self.assertEqual(f.read_text(), "{}")

    def test_hook_profile_escolhido_pelo_usuario_nao_e_trocado(self):
        escrever(self.claude / "settings.json", json.dumps({"pluginConfigs": {"hook_profile": "strict"}}))
        self.apply()
        linha = next(l for l in self.chamadas() if l.startswith("claude plugin install"))
        self.assertNotIn("hook_profile", linha)
        self.assertIn("hooks_enabled=true", linha)

    def test_exclude_registra_so_o_que_acrescentou_e_desfazer_remove_so_isso(self):
        self.montar_overlay()
        ex = self.proj / ".git/info/exclude"
        ex.write_text("# meu\n/.claude/skills/ps\n")
        self.apply("--overlay", str(self.overlay), "--sem-plugins")
        texto = ex.read_text()
        self.assertEqual(texto.count("/.claude/skills/ps"), 1)
        self.assertIn("/.agents/skills/ps", texto)
        self.rodar("--desfazer")
        self.assertEqual(ex.read_text(), "# meu\n/.claude/skills/ps\n")

    def test_pastas_criadas_sao_registradas_e_removidas(self):
        self.apply("--sem-plugins")
        self.assertTrue((self.home / ".agents/skills").is_dir())
        self.rodar("--desfazer")
        self.assertFalse((self.home / ".agents").exists())
        self.assertFalse((self.home / ".harness").exists())

    def test_hook_reconhecido_pelo_script_e_comando_com_espaco_entre_aspas(self):
        script = f"{self.home}/.harness/bin/ecc-conversa"
        cmd = f"/usr/bin/python3 '{script}' --gancho"  # outra forma de citar o mesmo script
        escrever(self.codex / "hooks.json", json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": cmd}]}]}}))
        self.apply("--sem-plugins")
        self.assertEqual((self.codex / "hooks.json").read_text().count("--gancho"), 1)
        comando = json.loads((self.claude / "settings.json").read_text())["hooks"]["Stop"][0]["hooks"][0]["command"]
        self.assertIn(f"'{self.home}/.harness/bin/ecc-conversa'" if " " in str(self.home) else "ecc-conversa", comando)
        self.assertEqual(self.rodar("--check", "--sem-plugins").returncode, 0)

    def test_config_que_e_symlink_continua_symlink(self):
        real = escrever(self.t / "dotfiles/settings.json", '{"model": "x"}\n')
        os.symlink(real, self.claude / "settings.json")
        outro = escrever(self.t / "dotfiles/instrucoes.md", "base\n")
        os.symlink(outro, self.claude / "CLAUDE.md")
        os.symlink(outro, self.codex / "AGENTS.md")
        self.apply("--sem-plugins")
        self.assertTrue((self.claude / "settings.json").is_symlink())
        self.assertIn("ecc-conversa", real.read_text())
        self.assertEqual(outro.read_text().count("harness:inicio"), 1)  # destinos iguais contam como um
        self.rodar("--desfazer")
        self.assertEqual(real.read_text(), '{"model": "x"}\n')
        self.assertTrue((self.claude / "settings.json").is_symlink())
        self.assertEqual(outro.read_text(), "base\n")


class Robustez(Base):
    """Casos que o contestador reproduziu contra a primeira versão: perda de dado, SIGKILL, Ctrl-C, CLIs reais."""

    def js(self, rel="settings.json"):
        return json.loads((self.claude / rel).read_text())

    def mata(self, alvo, args=()):
        """Roda o instalar e mata o processo logo depois da primeira mutação, sem nenhum salvar() extra da costura."""
        cod = f"""
import sys,os,signal,runpy
sys.path.insert(0,{str(LIB)!r}); sys.dont_write_bytecode=True
import diario
{alvo}
sys.argv=['instalar','--raiz',{str(self.raiz)!r},'--apply',*{list(args)!r}]
runpy.run_path({str(BIN / 'instalar')!r},run_name='__main__')
"""
        return subprocess.run([PY, "-c", cod], env=self.env, capture_output=True, text=True)

    def test_claude_desfazer_devolve_o_plugin_anterior(self):
        o = {"enabledPlugins": {"ecc@ecc": True, "x@y": True},
             "extraKnownMarketplaces": {"ecc": {"source": {"source": "directory", "path": "/velho"}}},
             "pluginConfigs": {"ecc@ecc": {"options": {"hook_profile": "standard", "hooks_enabled": True}}}}
        escrever(self.claude / "settings.json", json.dumps(o, indent=2) + "\n")
        escrever(self.claude / "plugins/known_marketplaces.json", json.dumps({"ecc": {"source": {"source": "directory", "path": "/velho"}}, "outro": {}}))
        escrever(self.claude / "plugins/installed_plugins.json", json.dumps({"version": 2, "plugins": {"ecc@ecc": [{"version": "2.2.3"}], "x@y": []}}))
        escrever(self.claude / "plugins/cache/ecc/ecc/2.2.3/f", "cache original")
        antes = fotografia(self.claude / "plugins")
        r = self.apply()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.js()["pluginConfigs"], o["pluginConfigs"])  # a escolha do usuário fica
        self.assertEqual(self.js("plugins/known_marketplaces.json")["ecc"]["source"]["path"], f"{self.raiz}/build/atual")
        r = self.rodar("--desfazer")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.js(), o)
        self.assertEqual(self.js("plugins/known_marketplaces.json")["ecc"]["source"]["path"], "/velho")
        self.assertEqual(self.js("plugins/known_marketplaces.json")["outro"], {})
        self.assertEqual(fotografia(self.claude / "plugins"), antes)  # inclusive o cache, sem .orphaned_at

    def test_claude_desfazer_sem_plugin_anterior_nao_deixa_chaves_vazias(self):
        escrever(self.claude / "settings.json", '{\n  "env": {"A": "1"}\n}\n')
        antes = self.foto()
        self.apply()
        self.assertTrue(self.js()["enabledPlugins"]["ecc@ecc"])
        self.rodar("--desfazer")
        self.assertEqual(self.js(), {"env": {"A": "1"}})
        self.assertEqual(antes, self.foto())

    def test_claude_desfazer_respeita_o_que_o_usuario_mudou_depois(self):
        self.apply()
        dados = self.js()
        dados["enabledPlugins"]["ecc@ecc"] = False
        dados["enabledPlugins"]["outro@x"] = True
        (self.claude / "settings.json").write_text(json.dumps(dados))
        r = self.rodar("--desfazer")
        self.assertIn("mantido", r.stdout)
        dados = self.js()
        self.assertIs(dados["enabledPlugins"]["ecc@ecc"], False)
        self.assertTrue(dados["enabledPlugins"]["outro@x"])

    def test_codex_desfazer_mantem_secao_que_o_usuario_mudou(self):
        self.apply()
        cfg = self.codex / "config.toml"
        cfg.write_text(cfg.read_text().replace("enabled = true", "enabled = false"))
        r = self.rodar("--desfazer")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("mantida", r.stdout)
        self.assertIn('[plugins."ecc@ecc"]\nenabled = false', cfg.read_text())
        self.assertNotIn("[marketplaces.ecc]", cfg.read_text())

    def test_sigkill_real_em_link_preserva_o_link_original(self):
        v = self.t / "velho/skills/s1"
        escrever(v / "SKILL.md", "x")
        (self.claude / "skills").mkdir()
        dst = self.claude / "skills/s1"
        dst.symlink_to(v)
        r = self.mata("_o=os.symlink\ndef f(a,b,*k):\n    if str(b).endswith('claude/skills/s1'): os.kill(os.getpid(),signal.SIGKILL)\n    return _o(a,b,*k)\nos.symlink=f",
                      ["--migrar-de", str(self.t / "velho")])
        self.assertEqual(r.returncode, -9, r.stderr)
        self.rodar("--desfazer")
        self.assertEqual(os.readlink(dst), str(v))

    def test_sigkill_real_com_pasta_identica_preserva_a_pasta(self):
        (self.claude / "skills").mkdir()
        dst = self.claude / "skills/s1"
        shutil.copytree(self.raiz / "skills/s1", dst)
        r = self.mata("_o=os.symlink\ndef f(a,b,*k):\n    if str(b).endswith('claude/skills/s1'): os.kill(os.getpid(),signal.SIGKILL)\n    return _o(a,b,*k)\nos.symlink=f")
        self.assertEqual(r.returncode, -9, r.stderr)
        self.rodar("--desfazer")
        self.assertTrue((dst / "SKILL.md").exists())

    def test_sigkill_real_no_codex_depois_do_remove_restaura_secao_e_clone(self):
        orig = 'model = "x"\n\n[marketplaces.ecc]\nsource_type = "git"\nsource = "u"\nref = "v2.2.3"\n'
        escrever(self.codex / "config.toml", orig)
        escrever(self.codex / ".tmp/marketplaces/ecc/g", "clone")
        r = self.mata("_o=diario.run\ndef f(c,**k):\n    r=_o(c,**k)\n    if c[:4]==['codex','plugin','marketplace','remove']: os.kill(os.getpid(),signal.SIGKILL)\n    return r\ndiario.run=f")
        self.assertEqual(r.returncode, -9, r.stderr)
        self.rodar("--desfazer")
        self.assertEqual((self.codex / "config.toml").read_text(), orig)
        self.assertEqual((self.codex / ".tmp/marketplaces/ecc/g").read_text(), "clone")

    def test_ctrl_c_desfaz_o_que_foi_feito(self):
        antes = self.foto()
        p = subprocess.Popen([PY, str(BIN / "instalar"), "--raiz", str(self.raiz), "--apply"], env=dict(self.env, DORME_CLAUDE="3"),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for _ in range(200):
            if "claude plugin" in self.log.read_text():
                break
            time.sleep(.05)
        p.send_signal(signal.SIGINT)
        out, err = p.communicate()
        self.assertNotIn(p.returncode, (0, None))
        time.sleep(3.2)
        self.assertEqual(antes, self.foto(), err[-300:])

    def test_manifesto_ilegivel_nao_vira_vazio(self):
        self.apply()
        m = self.xdg / "ai-harness/manifesto.json"
        m.write_text('{"ops": [')
        for modo in ("--desfazer", "--apply"):
            r = self.rodar(modo)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("ilegível", r.stderr)
        self.assertEqual(m.read_text(), '{"ops": [')

    def test_desfazer_com_falha_mantem_o_diario_e_pode_repetir(self):
        self.apply("--sem-plugins")
        n = len(self.manifesto()["ops"])
        (self.claude / "settings.json").write_text("{ quebrado")  # a volta do json vai falhar
        r = self.rodar("--desfazer")
        self.assertEqual(r.returncode, 1)
        self.assertIn("VOLTA INCOMPLETA", r.stderr)
        restantes = self.manifesto()["ops"]
        self.assertEqual(restantes[-1]["tipo"], "json")  # a que falhou e as anteriores a ela
        self.assertEqual(restantes[-1]["dst"], str(self.claude / "settings.json"))
        (self.claude / "settings.json").write_text("{}")
        r = self.rodar("--desfazer")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.manifesto()["ops"], [])
        self.assertLess(len(restantes), n)

    def test_troca_de_secao_preserva_comentario_e_chaves_do_usuario(self):
        d = self.t / "velho"
        escrever(d / "ag.toml", "x")
        escrever(self.codex / "config.toml", f'[agents.ag]\ndescription = "a"\nconfig_file = "{d}/ag.toml"\nnickname_candidates = ["Z"]\n\n# comentario do usuario sobre sandbox\n[sandbox]\nx = 1\n')
        r = self.apply("--migrar-de", str(d), "--sem-plugins")
        self.assertEqual(r.returncode, 0, r.stderr)
        t = (self.codex / "config.toml").read_text()
        self.assertIn("# comentario do usuario sobre sandbox\n[sandbox]", t)
        self.assertIn('nickname_candidates = ["Z"]', t)
        self.assertIn("build/codex-agentes/ag.toml", t)
        self.assertEqual(t.count("[agents.ag]"), 1)

    def test_array_multilinha_no_toml(self):
        escrever(self.codex / "config.toml", 'x = [\n  ["a", "b"],\n  ["c"]\n]\ny = { a = [\n 1,\n] }\n')
        r = self.apply("--sem-plugins")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_build_alterado_e_refeito_pelo_apply(self):
        self.apply("--sem-plugins")
        (self.raiz / "build/v2.2.3/rules/java/j.md").write_text("VELHO")
        self.assertEqual(self.rodar("--check", "--sem-plugins").returncode, 1)
        r = self.apply("--sem-plugins")
        self.assertIn("refeito", r.stdout)
        self.assertEqual(self.rodar("--check", "--sem-plugins").returncode, 0)

    def test_sem_plugins_e_lembrado_pelo_atualizar_e_pelo_proximo_apply(self):
        self.apply("--sem-plugins")
        self.log.write_text("")
        r = self.rodar("--apply", "--versao", "v2.2.4", script="ecc-atualizar")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.apply().returncode, 0)
        self.assertEqual([l for l in self.chamadas() if l.startswith(("claude", "codex"))], [])
        self.apply("--com-plugins")
        self.assertTrue(any(l.startswith("claude plugin") for l in self.chamadas()))

    def test_skill_e_agent_removidos_da_raiz_saem_dos_destinos(self):
        self.apply()
        shutil.rmtree(self.raiz / "skills/s1")
        (self.raiz / "agents/claude/ag.md").unlink()
        tabela = json.loads((self.raiz / "modelos/papeis.json").read_text())
        del tabela["variantes_codex"]["ag-forte"]  # a variante exige que seu agent de origem exista
        escrever(self.raiz / "modelos/papeis.json", json.dumps(tabela))
        self.assertEqual(self.rodar("--check").returncode, 1)
        r = self.apply()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.lexists(self.claude / "skills/s1"))
        self.assertFalse(os.path.lexists(self.claude / "agents/ag.md"))
        self.assertNotIn("[agents.ag]", (self.codex / "config.toml").read_text())
        self.assertEqual(self.rodar("--check").returncode, 0)

    def test_orfao_dentro_do_projeto_e_retirado(self):
        o = self.montar_overlay()
        d = self.t / "velho"
        escrever(d / "zz/SKILL.md", "z")
        link = self.proj / ".claude/skills/zz"
        link.parent.mkdir(parents=True)
        link.symlink_to(d / "zz")
        r = self.apply("--overlay", str(o), "--migrar-de", str(d), "--sem-plugins")
        self.assertFalse(link.is_symlink())
        self.assertIn("zz", r.stdout)
        self.rodar("--desfazer")
        self.assertTrue(link.is_symlink())

    def test_dois_apply_ao_mesmo_tempo_se_enfileiram(self):
        ps = [subprocess.Popen([PY, str(BIN / "instalar"), "--raiz", str(self.raiz), "--apply"], env=self.env,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
        saidas = [p.communicate() for p in ps]
        self.assertEqual([p.returncode for p in ps], [0, 0], saidas)
        self.assertEqual((self.codex / "config.toml").read_text().count("[agents.ag]"), 1)
        self.assertEqual((self.claude / "CLAUDE.md").read_text().count("harness:inicio"), 1)
        self.assertEqual(self.rodar("--check").returncode, 0)

    def test_pasta_de_estado_e_manifesto_sao_privados(self):
        escrever(self.claude / "settings.json", '{"token": "segredo"}')
        self.apply("--sem-plugins")
        est = self.xdg / "ai-harness"
        self.assertEqual(est.stat().st_mode & 0o777, 0o700)
        self.assertEqual((est / "manifesto.json").stat().st_mode & 0o777, 0o600)
        for p in (est / "backup").rglob("*"):
            if p.is_dir():
                self.assertEqual(p.stat().st_mode & 0o077, 0, p)

    def test_roundtrip_com_usuario_editando(self):
        o = '{"permissions":{"allow":["Read","Meu"]},"theme":"x"}'
        escrever(self.claude / "settings.json", o)
        escrever(self.claude / "CLAUDE.md", "sem newline")
        escrever(self.codex / "config.toml", "a = 1\r\n[b]\r\nc = 2\r\n")
        self.apply("--sem-plugins")
        d = self.js()
        d["novo"] = 1
        (self.claude / "settings.json").write_text(json.dumps(d))
        self.rodar("--desfazer")
        self.assertEqual(self.js(), dict(json.loads(o), novo=1))
        self.assertEqual((self.claude / "CLAUDE.md").read_text(), "sem newline")
        self.assertEqual((self.codex / "config.toml").read_bytes(), b"a = 1\r\n[b]\r\nc = 2\r\n")

    def test_skills_que_e_link_para_agents_skills_nao_da_conflito(self):
        (self.home / ".agents/skills").mkdir(parents=True)
        (self.claude / "skills").symlink_to(self.home / ".agents/skills")
        r = self.apply("--sem-plugins")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("conflito", r.stdout)
        self.assertEqual(self.rodar("--check", "--sem-plugins").returncode, 0)
        self.rodar("--desfazer")
        self.assertTrue((self.claude / "skills").is_symlink())

    def test_config_toml_que_e_link_guarda_os_bytes_do_destino_real(self):
        orig = 'model = "x"\n\n[marketplaces.ecc]\nsource_type = "git"\nsource = "u"\n'
        real_ = escrever(self.t / "dotfiles/config.toml", orig)
        self.codex.mkdir(exist_ok=True)
        os.symlink(real_, self.codex / "config.toml")
        r = self.apply(env={"FALHA_CODEX": "plugin add"})
        self.assertEqual(r.returncode, 1)
        self.assertTrue((self.codex / "config.toml").is_symlink())
        self.assertEqual(real_.read_text(), orig)
        for b in (self.xdg / "ai-harness/backup").rglob("*config.toml"):
            self.assertFalse(b.is_symlink(), b)

    def test_gravar_distingue_esperava_ausente_de_sem_comparacao(self):
        f = escrever(self.t / "g.txt", "existe")
        with self.assertRaises(nucleo.Erro):
            nucleo.gravar(f, "novo", None)  # esperava ausente, mas existe
        nucleo.gravar(f, "livre")  # sem comparação
        self.assertEqual(f.read_text(), "livre")
        nucleo.gravar(self.t / "novo.txt", "x", None)

    def test_gravar_revalida_imediatamente_antes_do_replace(self):
        f = escrever(self.t / "g.txt", "um")
        real_copymode = shutil.copymode

        def mexe(a, b):
            f.write_text("outro processo escreveu")  # depois de lido o esperado, antes do replace
            return real_copymode(a, b)
        with mock.patch.object(nucleo.shutil, "copymode", mexe):
            with self.assertRaises(nucleo.Erro):
                nucleo.gravar(f, "meu", b"um")
        self.assertEqual(f.read_text(), "outro processo escreveu")

    def test_check_confere_os_arquivos_reais_dos_clientes_e_nao_so_o_manifesto(self):
        self.apply()
        self.assertEqual(self.rodar("--check").returncode, 0)
        dados = self.js()
        dados["extraKnownMarketplaces"].pop("ecc")
        dados["enabledPlugins"].pop("ecc@ecc")
        (self.claude / "settings.json").write_text(json.dumps(dados))
        (self.claude / "plugins/known_marketplaces.json").unlink()
        (self.claude / "plugins/installed_plugins.json").unlink()
        r = self.rodar("--check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("plugin claude", r.stdout)
        n = len(self.chamadas())
        self.apply()
        self.assertTrue(any(l.startswith("claude plugin marketplace add") for l in self.chamadas()[n:]))
        self.assertEqual(self.rodar("--check").returncode, 0)
        cfg = self.codex / "config.toml"
        sec = nucleo.secoes(cfg.read_text())
        linhas = cfg.read_text().splitlines(keepends=True)
        ini, fim = sec[("marketplaces", "ecc")]
        cfg.write_text("".join(linhas[:ini] + linhas[fim:]))
        r = self.rodar("--check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("plugin codex", r.stdout)

    def test_name_do_agent_vira_caminho_so_se_for_seguro(self):
        escrever(self.raiz / "agents/claude/mau.md", AGENTE.format(n="../fora"))
        antes = self.foto([self.t])
        r = self.apply("--sem-plugins")
        self.assertEqual(r.returncode, 1)
        self.assertIn("name", r.stderr)
        self.assertFalse((self.raiz / "build/fora.toml").exists())
        self.assertFalse((self.raiz / "fora.toml").exists())

    # ---- rodada 3, achados do contestador ----
    def velho_claude(self):
        mk = {"source": {"source": "directory", "path": "/velho"}, "installLocation": "/velho", "lastUpdated": "2026-01-01"}
        escrever(self.claude / "settings.json", json.dumps({"enabledPlugins": {"ecc@ecc": True}, "extraKnownMarketplaces": {"ecc": {"source": mk["source"]}}}))
        escrever(self.claude / "plugins/known_marketplaces.json", json.dumps({"ecc": mk}))
        escrever(self.claude / "plugins/installed_plugins.json", json.dumps({"version": 2, "plugins": {"ecc@ecc": [{"version": "1"}]}}))
        escrever(self.claude / "plugins/cache/ecc/f", "velho")

    def test_claude_marketplace_update_do_usuario_nao_deixa_a_volta_pela_metade(self):
        self.velho_claude()
        self.assertEqual(self.apply().returncode, 0)
        k = self.js("plugins/known_marketplaces.json")
        k["ecc"]["lastUpdated"] = "2026-12-25"  # o que `claude plugin marketplace update` reescreve
        (self.claude / "plugins/known_marketplaces.json").write_text(json.dumps(k))
        r = self.rodar("--desfazer")
        self.assertEqual(r.returncode, 0, r.stderr)
        a = self.js("plugins/known_marketplaces.json")["ecc"]["source"]["path"]
        b = self.js()["extraKnownMarketplaces"]["ecc"]["source"]["path"]
        self.assertEqual((a, b), ("/velho", "/velho"), r.stdout)

    def test_claude_marketplace_mudado_pelo_usuario_fica_nos_dois_arquivos(self):
        self.velho_claude()
        self.apply()
        d = self.js()
        d["extraKnownMarketplaces"]["ecc"]["source"]["path"] = "/do/usuario"
        (self.claude / "settings.json").write_text(json.dumps(d))
        self.rodar("--desfazer")
        self.assertEqual(self.js()["extraKnownMarketplaces"]["ecc"]["source"]["path"], "/do/usuario")
        self.assertEqual(self.js("plugins/known_marketplaces.json")["ecc"]["source"]["path"], f"{self.raiz}/build/atual")

    def test_volta_interrompida_do_claude_conclui_o_marketplace_na_repeticao(self):
        self.velho_claude()
        self.apply()
        d = self.js()
        d["extraKnownMarketplaces"]["ecc"] = {"source": {"source": "directory", "path": "/velho"}}  # settings já voltou
        (self.claude / "settings.json").write_text(json.dumps(d))  # e o known_marketplaces ainda não
        r = self.rodar("--desfazer")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.js("plugins/known_marketplaces.json")["ecc"]["source"]["path"], "/velho")

    def test_volta_do_toml_acha_o_trecho_mesmo_se_o_cli_converteu_o_fim_de_linha(self):
        (self.codex / "config.toml").write_bytes(b'model = "x"\r\n')
        self.apply("--sem-plugins")
        cfg = self.codex / "config.toml"
        cfg.write_bytes(cfg.read_bytes().replace(b"\r\n", b"\n"))  # um CLI regravou em LF
        self.rodar("--desfazer")
        self.assertNotIn(b"[agents.", cfg.read_bytes())

    def test_desfazer_incompleto_diz_quantas_operacoes_ficaram(self):
        self.apply("--sem-plugins")
        r = self.roda_patch(self.FALHA_VOLTA % "CLAUDE.md", ["--desfazer"])
        self.assertIn("ficaram no diário", r.stderr)
        self.assertIn("--desfazer de novo", r.stderr)

    def test_gravar_que_aborta_na_revalidacao_nao_e_invertido_pelo_rollback(self):
        d = diario.Diario(self.xdg / "ai-harness", escreve=True)
        grupo = {"hooks": [{"type": "command", "command": "antigo --gancho"}]}
        f = escrever(self.t / "s.json", json.dumps({"hooks": {"Stop": [grupo]}}))
        op = {"tipo": "json", "dst": str(f), "desejado": {}, "trocas": [{"caminho": ["hooks", "Stop"], "de": grupo, "para": None}]}
        real_gravar = diario.gravar

        def aborta(path, *a, **k):
            if str(path) == str(f):
                raise nucleo.Erro("mudou")
            return real_gravar(path, *a, **k)
        with mock.patch.object(diario, "gravar", aborta):
            with self.assertRaises(nucleo.Erro):
                diario.executar(op, None, d)
        self.assertTrue(op["nao_aplicada"])
        diario.desfazer(op, None, d)
        self.assertEqual(json.loads(f.read_text())["hooks"]["Stop"], [grupo])  # um só, não duplicado

    def test_marca_nao_aplicada_preserva_o_item_que_o_usuario_acrescentou_na_corrida(self):
        d = diario.Diario(self.xdg / "ai-harness", escreve=True)
        f = escrever(self.t / "s.json", '{"permissions":{"allow":["A"]}}')
        real_gravar = diario.gravar

        def corrida(p, x, *a, **k):
            if str(p) == str(f) and a:  # o usuário acrescenta o mesmo item entre a leitura e o replace
                f.write_text('{"permissions":{"allow":["A","Read"]}}')
            return real_gravar(p, x, *a, **k)
        op = {"tipo": "json", "dst": str(f), "desejado": {"permissions": {"allow": ["Read"]}}, "trocas": []}
        ctx = type("C", (), {"claude": self.t, "codex": self.t, "raiz": self.t})()
        with mock.patch.object(diario, "gravar", corrida):
            with self.assertRaises(nucleo.Erro):
                diario.rodar([op], ctx, d)
        self.assertTrue(op["nao_aplicada"])
        diario.desfazer_ops(d.ops, ctx, d, [])
        self.assertEqual(json.loads(f.read_text())["permissions"]["allow"], ["A", "Read"])
        # sem a marca, o desfazer estrutural tiraria o "Read" do usuário
        op.pop("nao_aplicada")
        diario.desfazer(op, ctx, d)
        self.assertEqual(json.loads(f.read_text())["permissions"]["allow"], ["A"])

    def test_codex_instalado_exige_o_manifesto_do_plugin_no_cache(self):
        self.apply()
        for m in (self.codex / "plugins/cache/ecc").rglob("plugin.json"):
            m.unlink()
        r = self.rodar("--check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("plugin codex", r.stdout)

    def test_build_ou_codex_agentes_que_e_symlink_da_erro_antes_de_escrever(self):
        fora = self.t / "fora"
        fora.mkdir()
        for alvo in ("build", "build/codex-agentes"):
            with self.subTest(alvo=alvo):
                if alvo != "build":
                    (self.raiz / "build").mkdir(exist_ok=True)
                os.symlink(fora, self.raiz / alvo)
                antes = self.foto([fora])
                r = self.apply("--sem-plugins")
                self.assertEqual(r.returncode, 1)
                self.assertIn("link simbólico", r.stderr)
                self.assertEqual(antes, self.foto([fora]))
                try:
                    (self.raiz / alvo).unlink()
                except PermissionError:
                    # O sandbox do macOS pode bloquear a retirada do link que aponta para uma pasta temporária.
                    pass

    def test_desfazer_da_retirada_nao_duplica_a_tabela_que_o_usuario_recriou(self):
        d = self.t / "velho"
        escrever(d / "v.toml", "x")
        escrever(self.codex / "config.toml", f'[agents.velho]\ndescription = "d"\nconfig_file = "{d}/v.toml"\n')
        self.apply("--migrar-de", str(d), "--sem-plugins")
        self.assertNotIn("[agents.velho]", (self.codex / "config.toml").read_text())
        with (self.codex / "config.toml").open("a") as f:
            f.write('\n[agents.velho]\ndescription = "do usuario"\nconfig_file = "/meu.toml"\n')
        r = self.rodar("--desfazer")
        self.assertEqual(r.returncode, 0, r.stderr)
        cfg = (self.codex / "config.toml").read_text()
        self.assertEqual(cfg.count("[agents.velho]"), 1)
        self.assertIn("do usuario", cfg)
        self.assertIn("mantida", r.stdout)

    def test_projeto_retirado_do_overlay_perde_os_links_do_checkout(self):
        o = self.montar_overlay()
        self.apply("--overlay", str(o), "--sem-plugins")
        self.assertTrue((self.proj / ".claude/skills/ps").is_symlink())
        escrever(o / "harness.json", '{"projetos": []}')
        self.apply("--sem-plugins")
        self.assertFalse((self.proj / ".claude/skills/ps").is_symlink())
        self.assertFalse((self.wt / ".agents/skills/ps").is_symlink())

    def test_link_do_usuario_para_dentro_do_harness_nao_e_retirado(self):
        self.apply("--sem-plugins")
        meu = self.claude / "skills/minha"
        meu.symlink_to(self.home / ".harness/vendor/ecc/rules")
        r = self.apply("--sem-plugins")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(meu.is_symlink())
        self.assertNotIn("minha", r.stdout)

    def test_comentario_do_usuario_depois_da_secao_do_ecc_sobrevive_ao_desfazer(self):
        self.apply()
        with (self.codex / "config.toml").open("a") as f:
            f.write("\n# meu comentario\n")
        self.rodar("--desfazer")
        self.assertIn("# meu comentario", (self.codex / "config.toml").read_text())
        self.assertNotIn("[plugins", (self.codex / "config.toml").read_text())

    def test_crlf_desfazer_remove_as_secoes_e_nao_converte_para_lf(self):
        (self.codex / "config.toml").write_bytes(b'model = "x"\r\n[b]\r\nc = 2\r\n')
        self.apply("--sem-plugins")  # o codex falso lê e grava em modo texto
        with (self.codex / "config.toml").open("ab") as f:
            f.write(b"# do usuario\r\n")
        self.rodar("--desfazer")
        dados = (self.codex / "config.toml").read_bytes()
        self.assertNotIn(b"[agents.", dados)
        self.assertIn(b"# do usuario\r\n", dados)
        self.assertEqual(dados.count(b"\n"), dados.count(b"\r\n"))

    # ---- rodada 3 ----
    FALHA_VOLTA = ("_o = diario._desfazer_arquivo\n"
                   "def f(op):\n"
                   "    if op['dst'].endswith(%r): raise OSError('volta falhou')\n"
                   "    return _o(op)\n"
                   "diario._desfazer_arquivo = f\n")

    def test_rollback_do_apply_que_falha_mantem_o_lote_e_o_proximo_apply_recupera_antes(self):
        patch = self.FALHA_VOLTA % "settings.json"
        r = self.roda_patch(patch, ["--apply"], env={"HARNESS_FALHAR_EM": "plugin:2"})
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("VOLTA INCOMPLETA", r.stderr)
        restantes = self.manifesto()["ops"]
        self.assertTrue(restantes)
        self.assertTrue(all(o["estado"] == "pendente" for o in restantes))
        self.assertIn("json", [o["tipo"] for o in restantes])
        # a recuperação do lote anterior falha de novo: sai 1 e não escreve nada novo
        antes = self.foto()
        r = self.roda_patch(patch, ["--apply"])
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertEqual(antes, self.foto())
        self.assertEqual(self.manifesto()["ops"], restantes)
        # sem o defeito, o apply recupera o lote e instala
        r = self.apply()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.rodar("--check").returncode, 0)

    def test_desfazer_para_na_primeira_falha_e_mantem_a_que_falhou_e_as_anteriores(self):
        self.apply("--sem-plugins")
        tipos = [(o["tipo"], o.get("dst", "")[-12:]) for o in self.manifesto()["ops"]]
        r = self.roda_patch(self.FALHA_VOLTA % "CLAUDE.md", ["--desfazer"])
        self.assertEqual(r.returncode, 1, r.stdout)
        ops = self.manifesto()["ops"]
        i = next(k for k, o in enumerate(ops) if o.get("dst", "").endswith("CLAUDE.md"))
        self.assertEqual(len(ops), i + 1)  # a que falhou e todas as anteriores; as posteriores já voltaram
        self.assertEqual(ops[-1]["dst"], str(self.claude / "CLAUDE.md"))
        self.assertNotIn("harness:inicio", (self.codex / "AGENTS.md").read_text() if (self.codex / "AGENTS.md").exists() else "")
        self.assertTrue((self.claude / "skills/s1").is_symlink())  # anterior à falha: ainda não foi desfeita
        self.assertEqual(len(tipos), len(self.manifesto()["ops"]) + len([t for t in tipos[i + 1:]]))
        self.assertEqual(self.rodar("--desfazer").returncode, 0)
        self.assertFalse((self.claude / "skills/s1").exists())

    def test_primeira_atualizacao_interrompida_sem_build_anterior_remove_o_que_criou(self):
        r = self.rodar("--apply", "--versao", "v2.2.4", script="ecc-atualizar", env={"HARNESS_MORRER_EM": "tomls"})
        self.assertEqual(r.returncode, -9, r.stderr)
        self.assertTrue((self.raiz / "build/codex-agentes").is_dir())
        r = self.rodar("--apply", "--versao", "v2.2.3", script="ecc-atualizar")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.tag_vendor(), "v2.2.3")
        self.assertFalse(os.path.lexists(self.raiz / "build/atual"))
        self.assertFalse((self.raiz / "build/codex-agentes").exists())

    def test_backup_vem_dos_mesmos_bytes_lidos_para_a_edicao(self):
        d = diario.Diario(self.xdg / "ai-harness", escreve=True)
        f = escrever(self.t / "alvo.txt", "base")
        op = {"tipo": "trecho", "dst": str(f)}
        original = d.guardar_bytes
        def depois(nome, dados):
            f.write_text("outro processo escreveu")  # logo depois de lido, antes de qualquer outra leitura
            return original(nome, dados)
        d.guardar_bytes = depois
        r, bruto = diario._preparar(op, d)
        self.assertEqual(bruto, b"base")
        self.assertEqual(Path(op["backup"]).read_bytes(), b"base")

    def test_instalado_so_com_registro_real(self):
        self.apply()
        self.assertEqual(self.rodar("--check").returncode, 0)
        shutil.rmtree(self.codex / "plugins/cache/ecc")  # só o cache do Codex
        r = self.rodar("--check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("plugin codex", r.stdout)
        self.apply()
        self.assertEqual(self.rodar("--check").returncode, 0)
        ip = self.claude / "plugins/installed_plugins.json"
        dados = json.loads(ip.read_text())
        dados["plugins"].pop("ecc@ecc")  # enabledPlugins continua dizendo que está
        ip.write_text(json.dumps(dados))
        self.assertTrue(self.js()["enabledPlugins"]["ecc@ecc"])
        self.assertEqual(self.rodar("--check").returncode, 1)
        self.apply()
        shutil.rmtree(self.claude / "plugins/cache/ecc")  # registro sem a pasta installPath
        self.assertEqual(self.rodar("--check").returncode, 1)

    def test_estado_dentro_da_raiz_ou_do_overlay_e_recusado_antes_de_criar_algo(self):
        o = self.montar_overlay()
        for base in (self.raiz, o):
            with self.subTest(base=str(base)):
                estado = base / "estado"
                r = self.rodar("--apply", "--overlay", str(o), env={"XDG_STATE_HOME": str(estado)})
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn("pasta de estado", r.stderr)
                self.assertFalse(estado.exists())
                self.assertFalse((self.raiz / "build").exists())

    def test_toml_gerado_substitui_symlink_em_vez_de_segui_lo(self):
        versionado = escrever(self.raiz / "skills/s1/alvo.toml", "arquivo versionado\n")
        (self.raiz / "build/codex-agentes").mkdir(parents=True)
        os.symlink(versionado, self.raiz / "build/codex-agentes/ag.toml")
        r = self.apply("--sem-plugins")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(versionado.read_text(), "arquivo versionado\n")
        gerado = self.raiz / "build/codex-agentes/ag.toml"
        self.assertFalse(gerado.is_symlink())
        self.assertIn('name = "ag"', gerado.read_text())

    def test_secao_que_o_usuario_apagou_nao_e_recriada(self):
        escrever(self.codex / "config.toml", 'model = "x"\n\n[marketplaces.ecc]\nsource_type = "git"\nsource = "u"\n')
        self.apply()
        cfg = self.codex / "config.toml"
        sec = nucleo.secoes(cfg.read_text())
        linhas = cfg.read_text().splitlines(keepends=True)
        ini, fim = sec[("marketplaces", "ecc")]
        cfg.write_text("".join(linhas[:ini] + linhas[fim:]))
        self.rodar("--desfazer")
        self.assertNotIn("[marketplaces.ecc]", cfg.read_text())

    def test_restaurar_codex_nao_recria_secao_apagada_nem_pelo_caminho_exato(self):
        d = diario.Diario(self.xdg / "ai-harness", escreve=True)
        original = 'model = "x"\n\n[marketplaces.ecc]\nsource = "u"\n'
        orig = escrever(self.t / "orig.toml", original)
        snap = {"secoes": {"marketplaces.ecc": '[marketplaces.ecc]\nsource = "u"\n'}, "config": str(orig),
                "pastas": {}, "pais": [], "pos": {"marketplaces.ecc": '[marketplaces.ecc]\nsource = "novo"\n'}}
        cfg = escrever(self.codex / "config.toml", 'model = "x"\n')  # o usuário apagou a seção que o CLI pôs
        diario.restaurar_codex(snap, self.codex)
        self.assertEqual(cfg.read_text(), 'model = "x"\n')

    def test_crlf_e_preservado_na_leitura_e_na_escrita_do_toml(self):
        escrever(self.codex / "config.toml", "")
        (self.codex / "config.toml").write_bytes(b'model = "x"\r\n[b]\r\nc = 2\r\n')
        self.apply("--sem-plugins")
        dados = (self.codex / "config.toml").read_bytes()
        self.assertIn(b"[agents.ag]", dados)
        self.assertEqual(dados.count(b"\n"), dados.count(b"\r\n"))  # nenhuma quebra solta
        self.assertEqual(self.apply("--sem-plugins").stdout.count("nada a fazer"), 1)
        self.rodar("--desfazer")
        self.assertEqual((self.codex / "config.toml").read_bytes(), b'model = "x"\r\n[b]\r\nc = 2\r\n')


class Parser(unittest.TestCase):
    def test_cabecalhos_normalizados(self):
        s = nucleo.secoes('[agents."x"]\na=1\n[ agents . y ] # c\n[agents.\'z w\']\n')
        self.assertEqual(set(s), {("agents", "x"), ("agents", "y"), ("agents", "z w")})

    def test_cabecalho_dentro_de_string_ignorado(self):
        s = nucleo.secoes('a = """\n[agents.x]\n"""\n[b]\nc = \'\'\'\n[d]\n\'\'\'\n')
        self.assertEqual(set(s), {("b",)})

    def test_aspas_triplas_na_mesma_linha(self):
        s = nucleo.secoes('a = """x"""\n[b]\n')
        self.assertEqual(set(s), {("b",)})

    def test_ajustar_agent_e_idempotente(self):
        a = nucleo.ajustar(AGENTE.format(n="z"))
        self.assertIn("SendMessage", a)
        self.assertEqual(nucleo.ajustar(a), a)


if __name__ == "__main__":
    unittest.main()
