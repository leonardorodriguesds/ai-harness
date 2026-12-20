"""Testes do bin/ecc-atualizar. Mesmo ambiente isolado do test_instalar: sem rede, sem o HOME real."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
from test_instalar import Base, GIT, PY, fotografia  # noqa: E402
import cli  # noqa: E402
import diario  # noqa: E402
import plano  # noqa: E402

ATUALIZAR = "ecc-atualizar"


class Atualizar(Base):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.apply().returncode, 0)

    def atualizar(self, *args, env=None):
        return self.rodar(*args, script=ATUALIZAR, env=env)

    def estado(self):
        """O que a volta tem de devolver: submódulo, atual, TOMLs, registro de plugins, config do Codex e pastas."""
        raiz = self.raiz
        return {"tag": self.tag_vendor(), "atual": (raiz / "build/atual").resolve().name,
                "tomls": fotografia(raiz / "build/codex-agentes"), "plugins": self.manifesto()["plugins"],
                "home": fotografia(self.home, self.codex, self.claude),
                "ops": len(self.manifesto()["ops"])}

    def sem_rede(self, linhas):
        return [l for l in linhas if any(x in l for x in (" fetch", "ls-remote", "npm "))]

    def test_sem_flag_so_mostra(self):
        antes = self.estado()
        r = self.atualizar()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Instalada: v2.2.3", r.stdout)
        self.assertIn("Última release: v3.0.0", r.stdout)
        self.assertEqual(antes, self.estado())

    def test_apply_troca_tudo_e_avisa_do_gitlink(self):
        n = len(self.chamadas())
        r = self.atualizar("--apply", "--versao", "v2.2.4")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("gitlink", r.stdout)
        self.assertEqual(self.tag_vendor(), "v2.2.4")
        self.assertEqual((self.raiz / "build/atual").resolve().name, "v2.2.4")
        self.assertEqual(self.manifesto()["anterior"], "v2.2.3")
        self.assertEqual(self.manifesto()["plugins"]["codex"]["tag"], "v2.2.4")
        novas = self.chamadas()[n:]
        self.assertTrue(any(" fetch " in l and "v2.2.4" in l for l in novas))
        self.assertIn("claude plugin update ecc@ecc", novas)
        self.assertTrue(any(l.startswith("codex plugin marketplace add") and l.endswith("build/v2.2.4") for l in novas))
        self.assertEqual(subprocess.run([GIT, "-C", str(self.raiz / "vendor/ecc"), "status", "--porcelain"], capture_output=True, text=True).stdout, "")
        self.assertEqual(self.rodar("--check").returncode, 0)
        r = self.atualizar("--apply", "--versao", "v2.2.4")
        self.assertIn("já está em v2.2.4", r.stdout)

    def test_voltar_nao_usa_rede(self):
        self.atualizar("--apply", "--versao", "v2.2.4")
        n = len(self.chamadas())
        r = self.atualizar("--voltar")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.tag_vendor(), "v2.2.3")
        self.assertEqual((self.raiz / "build/atual").resolve().name, "v2.2.3")
        novas = self.chamadas()[n:]
        self.assertEqual(self.sem_rede(novas), [])
        self.assertTrue(any(l.startswith("codex plugin marketplace add") and l.endswith("build/v2.2.3") for l in novas))
        self.assertEqual(self.manifesto()["plugins"]["claude"]["tag"], "v2.2.3")
        self.assertEqual(self.rodar("--check").returncode, 0)

    def test_voltar_regera_build_antigo_com_tabela_nova_sem_rede_ou_npm(self):
        self.atualizar("--apply", "--versao", "v2.2.4")
        tabela = json.loads((self.raiz / "modelos/papeis.json").read_text())
        tabela["papeis"]["revisar"]["claude"]["model"] = "haiku"
        (self.raiz / "modelos/papeis.json").write_text(json.dumps(tabela))
        n = len(self.chamadas())
        r = self.atualizar("--voltar", env={"HARNESS_PROIBIR_REDE": "1", "HARNESS_PROIBIR_NPM": "1"})
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(self.tag_vendor(), "v2.2.3")
        self.assertIn("model: haiku", (self.raiz / "build/v2.2.3/agents/a1.md").read_text())
        chamadas = self.chamadas()[n:]
        self.assertEqual(self.sem_rede(chamadas), [])
        self.assertFalse(any(l.startswith("npm ") for l in chamadas))

    def test_repetir_volta_preserva_edicao_e_arquivo_novo_apos_falha_plugin(self):
        self.atualizar("--apply", "--versao", "v2.2.4")
        gerado = self.raiz / "build/claude-agentes/ag.md"
        editar = gerado.read_text() + "\n# edição do usuário\n"
        gerado.write_text(editar)
        meu = gerado.parent / "meu.md"
        meu.write_text("arquivo do usuário\n")
        patch = ("def falha(*a, **k): raise RuntimeError('plugin execução simulada')\n"
                 "diario.executar_plugin = falha\n"
                 "def falha_restaurar(*a, **k): raise OSError('plugin restauração simulada')\n"
                 "diario.desfazer_plugin = falha_restaurar\n")
        primeira = self.roda_patch(patch, ["--voltar"], script=ATUALIZAR)
        self.assertEqual(primeira.returncode, 1, primeira.stderr + primeira.stdout)
        codigo = f"""import sys
sys.path.insert(0, {str(Path(__file__).resolve().parent.parent / 'lib')!r})
import cli, diario, plano
c = plano.Ctx({str(self.raiz)!r})
d = diario.Diario(c.estado, escreve=True, proibidas=(c.raiz,))
try:
    falhas = cli.abertas_desfeitas(c, d)
    print(falhas)
finally:
    d.trava.close()
"""
        recuperacao = subprocess.run([PY, "-c", codigo], env=self.env, capture_output=True, text=True)
        self.assertEqual(recuperacao.returncode, 0, recuperacao.stderr)
        self.assertIn("[]", recuperacao.stdout)
        self.assertEqual(gerado.read_text(), editar)
        self.assertEqual(meu.read_text(), "arquivo do usuário\n")

    def test_falha_apos_limpar_variante_restaura_toml_e_registro_codex(self):
        cfg = self.codex / "config.toml"
        gerado = self.raiz / "build/codex-agentes/ag-forte.toml"
        self.assertTrue(gerado.is_file())
        self.assertIn("[agents.ag-forte]", cfg.read_text())
        tabela = json.loads((self.raiz / "modelos/papeis.json").read_text())
        tabela["variantes_codex"].pop("ag-forte")
        (self.raiz / "modelos/papeis.json").write_text(json.dumps(tabela))
        r = self.atualizar("--apply", "--versao", "v2.2.4", env={"HARNESS_FALHAR_EM": "plugins"})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(self.tag_vendor(), "v2.2.3")
        self.assertIn("[agents.ag-forte]", cfg.read_text())
        self.assertTrue(gerado.is_file())
        self.assertIn(str(gerado), cfg.read_text())

    def test_voltar_sem_anterior_da_erro(self):
        r = self.atualizar("--voltar")
        self.assertEqual(r.returncode, 1)
        self.assertIn("anterior", r.stderr)

    def test_falha_em_cada_passo_volta_a_versao_anterior(self):
        for passo in ("fetch", "checkout", "build", "atual", "tomls", "plugins", "check"):
            with self.subTest(passo=passo):
                antes = self.estado()
                n = len(self.chamadas())
                r = self.atualizar("--apply", "--versao", "v2.2.4", env={"HARNESS_FALHAR_EM": passo})
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn("voltei para v2.2.3", r.stderr)
                self.assertEqual(antes, self.estado())
                self.assertEqual(subprocess.run([GIT, "-C", str(self.raiz / "vendor/ecc"), "status", "--porcelain"], capture_output=True, text=True).stdout, "")
                # a ida pode usar rede (fetch, npm); a volta não acrescenta nenhuma
                volta = self.chamadas()[n:]
                self.assertLessEqual(len(self.sem_rede(volta)), 2, volta)
        self.assertEqual(self.atualizar("--apply", "--versao", "v2.2.4").returncode, 0)

    def test_falha_ao_preparar_build_remove_agents_e_pronto_novos(self):
        self.assertFalse((self.raiz / "build/v2.2.4/.pronto").exists())
        r = self.atualizar("--apply", "--versao", "v2.2.4", env={"HARNESS_FALHAR_EM": "build"})
        self.assertEqual(r.returncode, 1)
        self.assertFalse((self.raiz / "build/v2.2.4/.pronto").exists())
        self.assertFalse((self.raiz / "build/v2.2.4/agents").exists())

    def test_overlay_lembrado_ausente_bloqueia_atualizador_antes_da_transacao(self):
        overlay = self.montar_overlay()
        self.assertEqual(self.apply("--overlay", str(overlay)).returncode, 0)
        antes = self.estado()
        indisponivel = overlay.with_name(overlay.name + ".temporariamente-indisponivel")
        overlay.rename(indisponivel)
        try:
            r = self.atualizar("--apply", "--versao", "v2.2.4")
            self.assertEqual(r.returncode, 1)
            self.assertIn("overlay", r.stderr)
            self.assertEqual(antes, self.estado())
            self.assertEqual(self.tag_vendor(), "v2.2.3")
        finally:
            indisponivel.rename(overlay)

    def test_atualizador_recusa_toml_final_invalido_e_reverte(self):
        cfg = self.codex / "config.toml"
        cfg.write_text('review_model = "a"\nreview_model = "b"\n')
        antes = self.estado()
        r = self.atualizar("--apply", "--versao", "v2.2.4")
        self.assertEqual(r.returncode, 1)
        self.assertIn("config.toml", r.stderr)
        self.assertEqual(antes, self.estado())
        self.assertEqual(self.tag_vendor(), "v2.2.3")

    def test_falha_real_do_plugin_do_claude_volta_tudo(self):
        antes = self.estado()
        r = self.atualizar("--apply", "--versao", "v2.2.4", env={"FALHA_CLAUDE": "plugin update"})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(antes, self.estado())

    def test_falha_real_do_codex_restaura_config_por_arquivo(self):
        antes = self.estado()
        n = len(self.chamadas())
        r = self.atualizar("--apply", "--versao", "v2.2.4", env={"FALHA_CODEX": "plugin add"})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(antes, self.estado())
        novas = self.chamadas()[n:]
        self.assertEqual([l for l in novas if "ls-remote" in l], [])
        self.assertLessEqual(len([l for l in novas if " fetch " in l]), 1)

    def test_recusa_vendor_sujo(self):
        (self.raiz / "vendor/ecc/VERSAO").write_text("sujo\n")
        r = self.atualizar("--apply", "--versao", "v2.2.4")
        self.assertEqual(r.returncode, 1)
        self.assertIn("sujo", r.stderr)
        self.assertEqual(self.tag_vendor(), "v2.2.3")

    def test_auto_aplica_minor_e_so_avisa_de_major(self):
        r = self.atualizar("--auto")  # a última é a v3.0.0: MAJOR
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("MAJOR", r.stdout)
        self.assertEqual(self.tag_vendor(), "v2.2.3")
        git = ["git", "-c", "user.email=t@t", "-c", "user.name=t", "-C", str(self.up)]
        subprocess.run([*git, "tag", "-d", "v3.0.0"], check=True, capture_output=True)
        r = self.atualizar("--auto")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(self.tag_vendor(), "v2.3.0")

    def test_apaga_so_builds_mais_antigas_que_a_anterior(self):
        self.atualizar("--apply", "--versao", "v2.2.4")
        self.assertTrue((self.raiz / "build/v2.2.3").is_dir())
        self.atualizar("--apply", "--versao", "v2.3.0")
        self.assertFalse((self.raiz / "build/v2.2.3").exists())
        self.assertTrue((self.raiz / "build/v2.2.4/.pronto").exists())
        self.assertTrue((self.raiz / "build/v2.3.0/.pronto").exists())
        self.assertEqual(self.manifesto()["anterior"], "v2.2.4")

    def test_desfazer_depois_de_atualizar_volta_ao_original(self):
        # estado original (antes do apply do setUp) é refeito num HOME novo: aqui só se confere que nada fica
        self.atualizar("--apply", "--versao", "v2.2.4")
        r = self.rodar("--desfazer")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.claude / "skills/s1").exists())
        self.assertFalse((self.home / ".harness").exists())
        self.assertNotIn("marketplaces.ecc", (self.codex / "config.toml").read_text() if (self.codex / "config.toml").exists() else "")
        self.assertFalse((self.codex / "plugins").exists())
        self.assertEqual(self.manifesto()["plugins"], {})

    def test_sigkill_durante_a_atualizacao_e_desfeito_na_proxima_escrita(self):
        r = self.atualizar("--apply", "--versao", "v2.2.4", env={"HARNESS_MORRER_EM": "plugin"})
        self.assertEqual(r.returncode, -9)
        chk = self.rodar("--check")
        self.assertIn("interrompida", chk.stdout)
        r = self.rodar("--apply")
        self.assertIn("desfeita", r.stdout)

    def test_sigkill_em_cada_passo_volta_a_uma_versao_so(self):
        for passo in ("fetch", "checkout", "build", "atual", "tomls", "plugins", "check"):
            with self.subTest(passo=passo):
                antes = self.estado()
                r = self.atualizar("--apply", "--versao", "v2.2.4", env={"HARNESS_MORRER_EM": passo})
                self.assertEqual(r.returncode, -9, r.stderr)
                self.assertEqual(self.manifesto()["ops"][-1 if passo != "plugins" else -2]["tipo"] in ("atualizacao", "plugin"), True)
                # a próxima execução que escreve recupera ANTES de ler a versão instalada
                r = self.atualizar("--apply", "--versao", "v2.2.3")
                self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
                self.assertIn("desfeita", r.stdout)
                self.assertIn("já está em v2.2.3", r.stdout)
                depois = self.estado()
                for k in ("tag", "atual", "tomls", "plugins"):
                    self.assertEqual(antes[k], depois[k], (passo, k))
                self.assertEqual(self.rodar("--check").returncode, 0)
        self.assertEqual(self.atualizar("--apply", "--versao", "v2.2.4").returncode, 0)

    def test_instalar_tambem_recupera_troca_interrompida(self):
        self.atualizar("--apply", "--versao", "v2.2.4", env={"HARNESS_MORRER_EM": "tomls"})
        r = self.apply()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.tag_vendor(), "v2.2.3")
        self.assertEqual((self.raiz / "build/atual").resolve().name, "v2.2.3")

    def test_sem_flag_avisa_troca_interrompida_sem_escrever(self):
        self.atualizar("--apply", "--versao", "v2.2.4", env={"HARNESS_MORRER_EM": "atual"})
        antes = fotografia(self.raiz / "build", self.xdg)
        r = self.atualizar()
        self.assertIn("interrompidas", r.stdout)
        self.assertEqual(antes, fotografia(self.raiz / "build", self.xdg))

    def test_anterior_e_gravado_junto_com_o_fim_da_transacao_antes_de_limpar_builds(self):
        self.atualizar("--apply", "--versao", "v2.2.4")
        patch = ("_o = shutil.rmtree\n"
                 "def f(p, *a, **k):\n"
                 "    if 'v2.2.3' in str(p) and not str(p).endswith('codex-agentes'): os.kill(os.getpid(), signal.SIGKILL)\n"
                 "    return _o(p, *a, **k)\n"
                 "shutil.rmtree = f\n")
        r = self.roda_patch(patch, ["--apply", "--versao", "v2.3.0"], script="ecc-atualizar")
        self.assertEqual(r.returncode, -9, r.stderr)
        m = self.manifesto()
        self.assertEqual(m["anterior"], "v2.2.4")
        self.assertNotIn("atualizacao", [o["tipo"] for o in m["ops"]])
        self.assertEqual(self.tag_vendor(), "v2.3.0")
        r = self.atualizar("--voltar")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.tag_vendor(), "v2.2.4")

    def test_limpeza_de_builds_so_apaga_pasta_nossa(self):
        b = self.raiz / "build"
        (b / "v0.1.0").mkdir()  # sem .pronto: não é nosso
        (b / "v0.1.1").mkdir()
        (b / "v0.1.1/.pronto").write_text(json.dumps({"tag": "v0.1.1", "hash": "x"}))
        (b / "v0.1.2").mkdir()
        (b / "v0.1.2/.pronto").write_text(json.dumps({"tag": "outra", "hash": "x"}))  # tag diferente
        (b / "vfoo").mkdir()
        outro = self.t / "alheio"
        outro.mkdir()
        os.symlink(outro, b / "v0.1.3")  # link: não segue
        self.atualizar("--apply", "--versao", "v2.2.4")
        self.atualizar("--apply", "--versao", "v2.3.0")
        self.assertFalse((b / "v0.1.1").exists())
        for ficou in ("v0.1.0", "v0.1.2", "vfoo", "v0.1.3"):
            self.assertTrue(os.path.lexists(b / ficou), ficou)
        self.assertTrue(outro.is_dir())


if __name__ == "__main__":
    unittest.main()
