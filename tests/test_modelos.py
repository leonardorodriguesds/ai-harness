"""Testes do bin/modelos. Tudo em pasta temporária, sem rede, sem HOME real, com lib/papeis.py trocado por um dublê."""
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
import apoio  # noqa: E402

TABELA = {
    "papeis": {
        "revisar": {"claude": {"model": "opus", "effort": "high"}, "codex": {"model": "gpt-6.3-astra", "model_reasoning_effort": "high"}},
        "investigar": {"claude": {"model": "sonnet", "effort": "medium"}, "codex": {"model": "gpt-6-luna", "model_reasoning_effort": "high"}},
        "implementar": {"claude": {"model": "sonnet", "effort": "medium"}, "codex": {"model": "gpt-6-luna", "model_reasoning_effort": "high"}},
    },
    "padrao": "implementar",
    "agentes": {"*-reviewer": "revisar", "mentor": "implementar", "ecc_explorer": "investigar"},
    "variantes_codex": {"mentor-forte": {"de": "mentor", "papel": "revisar"}},
}


def u(entrada=0, e5=0, e1=0, leitura=0, saida=0):
    return {"input_tokens": entrada, "cache_creation_input_tokens": e5 + e1, "cache_read_input_tokens": leitura,
            "output_tokens": saida, "cache_creation": {"ephemeral_5m_input_tokens": e5, "ephemeral_1h_input_tokens": e1}}


def msg(id_, modelo, usage, texto="SEGREDO-NAO-IMPRIMIR"):
    return json.dumps({"type": "assistant", "message": {"id": id_, "model": modelo, "usage": usage,
                                                         "content": [{"type": "text", "text": texto}]}})


class Base(unittest.TestCase):
    def setUp(self):
        self.mod = apoio.carregar("modelos")
        self.tmp = tempfile.TemporaryDirectory(prefix="modelos teste ")
        self.addCleanup(self.tmp.cleanup)
        t = Path(self.tmp.name).resolve()
        self.cwd, self.claude, self.codex = t / "proj.x", t / "claude", t / "codex"
        self.cwd.mkdir()
        env = {"HOME": str(t), "CLAUDE_CONFIG_DIR": str(self.claude), "CODEX_HOME": str(self.codex),
               "XDG_STATE_HOME": str(t / "estado")}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        self.raiz = t / "harness"
        (self.raiz / "modelos").mkdir(parents=True)
        (self.raiz / "modelos/papeis.json").write_text(json.dumps(TABELA))
        precos = Path(__file__).resolve().parent.parent / "modelos/precos.json"
        (self.raiz / "modelos/precos.json").write_bytes(precos.read_bytes())
        mentor = self.raiz / "agents/claude/mentor.md"
        mentor.parent.mkdir(parents=True)
        mentor.write_text("---\nname: mentor\nmodel: sonnet\neffort: medium\n---\n\nCorpo.\n")
        self.antes = os.getcwd()
        os.chdir(self.cwd)
        self.addCleanup(os.chdir, self.antes)
        self.proj = self.claude / "projects" / re.sub(r"[/.]", "-", str(self.cwd))
        self.proj.mkdir(parents=True)
        self.mod.RAIZ = self.raiz

    def rodar(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = self.mod.main(list(args))
        return rc, out.getvalue(), err.getvalue()

    def sessao(self, nome, linhas, mtime=None):
        arq = self.proj / f"{nome}.jsonl"
        arq.write_text("\n".join(linhas) + "\n")
        if mtime:
            os.utime(arq, (mtime, mtime))
        return arq

    def sub(self, sessao, nome, tipo, linhas):
        d = self.proj / sessao / "subagents"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{nome}.jsonl").write_text("\n".join(linhas) + "\n")
        if tipo:
            (d / f"{nome}.meta.json").write_text(json.dumps({"agentType": tipo}))


class Tabela(Base):
    def test_lista_agents_variantes_e_padrao(self):
        self.preparar_codex_ecc()
        rc, out, err = self.rodar()
        self.assertEqual(rc, 0, err)
        self.assertRegex(out, r"\*-reviewer\s+revisar\s+opus/high\s+gpt-6\.3-astra/high")
        self.assertRegex(out, r"mentor-forte \(codex, de mentor\)\s+revisar")
        self.assertRegex(out, r"ecc_explorer\s+investigar\s+—\s+gpt-6-luna/high")

    def test_sem_papeis_py_diz_e_sai_com_1(self):
        with mock.patch.dict(sys.modules, {"papeis": None}):
            rc, _, err = self.rodar()
        self.assertEqual((rc, "papeis"in err), (1, True))

    def test_erro_da_tabela_vira_mensagem(self):
        import papeis
        with mock.patch.object(papeis, "carregar", side_effect=ValueError("papel inexistente: x")):
            rc, _, err = self.rodar()
            self.assertEqual(rc, 1)
            self.assertIn("papel inexistente: x", err)

    def test_overlay_do_manifesto_chega_ao_carregar(self):
        est = Path(os.environ["XDG_STATE_HOME"]) / "ai-harness"
        est.mkdir(parents=True)
        (est / "manifesto.json").write_text(json.dumps({"overlay": "/o/x"}))
        import papeis
        with mock.patch.object(papeis, "carregar", return_value=TABELA) as carregar:
            self.rodar()
            self.assertEqual(carregar.call_args_list[0].args, (self.mod.RAIZ, Path("/o/x")))
            self.assertEqual(carregar.call_args_list[1].args[:2], (self.mod.RAIZ, Path("/o/x")))

    def escrever_agent(self, raiz, arquivo, nome, modelo, effort="low"):
        p = raiz / "agents" / arquivo
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"---\nname: {nome}\nmodel: {modelo}\neffort: {effort}\n---\n\nCorpo.\n")
        return p

    def preparar_codex_ecc(self):
        base = self.raiz / "vendor/ecc"
        for arquivo, nome in (("explorer", "ecc_explorer"), ("reviewer", "ecc_reviewer"),
                              ("docs-researcher", "ecc_docs_researcher")):
            p = base / ".codex/agents" / f"{arquivo}.toml"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(f'name = "{nome}"\ndescription = "ECC"\nmodel = "old"\nmodel_reasoning_effort = "medium"\n')

    def test_lista_agents_reais_com_modelo_gerado_e_variante_so_codex(self):
        base = self.raiz / "vendor/ecc"
        self.escrever_agent(base, "opensource-forker.md", "opensource-forker", "haiku")
        self.escrever_agent(base, "ecc-explorer.md", "ecc_explorer", "sonnet")
        p = self.raiz / "agents/claude/local.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("---\nname: local\nmodel: haiku\neffort: low\n---\n\nCorpo.\n")
        (p.parent / "mentor.md").write_text("---\nname: mentor\nmodel: sonnet\neffort: medium\n---\n\nCorpo.\n")
        self.preparar_codex_ecc()
        pessoal = self.raiz / "agents/claude/mentor.md"
        pessoal.parent.mkdir(parents=True, exist_ok=True)
        pessoal.write_text("---\nname: mentor\nmodel: sonnet\neffort: medium\n---\n\nCorpo.\n")
        rc, out, err = self.rodar()
        self.assertEqual(rc, 0, err)
        self.assertRegex(out, r"opensource-forker\s+\(do agent\)\s+haiku/low\s+—")
        self.assertRegex(out, r"local\s+\(do agent\)\s+haiku/low")
        self.assertRegex(out, r"ecc_explorer\s+investigar\s+sonnet/medium\s+gpt-6-luna/high")
        self.assertRegex(out, r"mentor-forte \(codex, de mentor\)\s+revisar\s+—\s+gpt-6\.3-astra/high")

    def test_modelos_do_overlay_sao_exibidos_sem_filtro(self):
        overlay = Path(os.environ["HOME"]) / "overlay"
        overlay.mkdir()
        (overlay / "papeis.json").write_text(json.dumps({"papeis": {
            "implementar": {"claude": {"model": "overlay-haiku", "effort": "max"},
                            "codex": {"model": "overlay-gpt", "model_reasoning_effort": "ultra"}}}}))
        est = Path(os.environ["XDG_STATE_HOME"]) / "ai-harness"
        est.mkdir(parents=True)
        (est / "manifesto.json").write_text(json.dumps({"overlay": str(overlay)}))
        self.preparar_codex_ecc()
        rc, out, err = self.rodar()
        self.assertEqual(rc, 0, err)
        self.assertRegex(out, r"mentor\s+implementar\s+overlay-haiku/max\s+overlay-gpt/ultra")

    def test_agent_ecc_so_no_claude_nao_recebe_modelo_codex(self):
        self.escrever_agent(self.raiz / "vendor/ecc", "ecc-explorer.md", "ecc_explorer", "sonnet")
        rc, out, err = self.rodar()
        self.assertEqual(rc, 0, err)
        self.assertRegex(out, r"ecc_explorer\s+investigar\s+sonnet/medium\s+—")

    def test_build_atual_tem_precedencia_sobre_vendor_para_agents_ecc(self):
        vendor = self.raiz / "vendor/ecc"
        self.escrever_agent(vendor, "opensource-packager.md", "opensource-packager", "sonnet")
        self.preparar_codex_ecc()
        build = self.raiz / "build/v1"
        self.escrever_agent(build, "opensource-packager.md", "opensource-packager", "haiku")
        (self.raiz / "build").mkdir(exist_ok=True)
        (self.raiz / "build/atual").symlink_to("v1")
        _, out, _ = self.rodar()
        self.assertRegex(out, r"opensource-packager\s+\(do agent\)\s+haiku/low")


class UsoClaude(Base):
    def test_sem_sessao(self):
        rc, out, _ = self.rodar("uso")
        self.assertEqual(rc, 0)
        self.assertIn("nenhuma sessão", out)

    def test_id_repetido_vale_o_ultimo_usage_e_calcula_dolar(self):
        # opus: 1M entrada*4 + 1M e5*5 + 1M e1*8 + 1M leitura*0.2 + 1M saída*20 = 37,20
        self.sessao("s1", [msg("m1", "claude-opus-5-5", u(saida=1)),
                           msg("m1", "claude-opus-5-5-20261001", u(10**6, 10**6, 10**6, 10**6, 10**6))])
        rc, out, _ = self.rodar("uso")
        self.assertEqual(rc, 0)
        self.assertRegex(out, r"claude-opus-5-5-20261001\s+1\.000\.000\s+1\.000\.000\s+1\.000\.000\s+1\.000\.000\s+1\.000\.000\s+37,2000")
        self.assertIn("não é cobrança", out)
        self.assertNotIn("SEGREDO", out)

    def test_separa_principal_de_agent_e_soma_por_papel(self):
        self.sessao("s1", [msg("a", "claude-sonnet-5-5", u(saida=10**6))])
        self.sub("s1", "agent-1", "code-reviewer", [msg("b", "claude-opus-5-5", u(saida=10**6))])
        self.sub("s1", "agent-2", None, [msg("c", "claude-opus-5-5", u(saida=10**6))])
        _, out, _ = self.rodar("uso")
        self.assertRegex(out, r"\(sessão principal\) / claude-sonnet-5-5.*10,0000")
        self.assertRegex(out, r"code-reviewer / claude-opus-5-5.*20,0000")
        self.assertRegex(out, r"\(sem agent\) / claude-opus-5-5")
        self.assertRegex(out, r"(?m)^  revisar\s.*20,0000")
        self.assertRegex(out, r"(?m)^  \(sessão principal\)\s.*10,0000")

    def test_id_repetido_entre_arquivos_usa_timestamp_mais_recente(self):
        principal = json.loads(msg("m", "claude-opus-5-5", u(saida=40)))
        principal["timestamp"] = "2026-12-20T12:00:00Z"
        sub = json.loads(msg("m", "claude-opus-5-5", u(saida=20)))
        sub["timestamp"] = "2026-12-20T11:00:00Z"
        self.sessao("s1", [json.dumps(principal)])
        self.sub("s1", "agent-1", "code-reviewer", [json.dumps(sub)])
        _, out, _ = self.rodar("uso")
        self.assertRegex(out, r"(?m)^  claude-opus-5-5\s+0\s+0\s+0\s+0\s+40\s+0,0008$")

    def test_id_repetido_entre_principal_e_subagent_conta_so_o_ultimo(self):
        self.sessao("s1", [msg("m", "claude-opus-5-5", u(saida=10))])
        self.sub("s1", "agent-1", "code-reviewer", [msg("m", "claude-opus-5-5", u(saida=20))])
        _, out, _ = self.rodar("uso")
        self.assertRegex(out, r"(?m)^  claude-opus-5-5\s+0\s+0\s+0\s+0\s+20\s+0,0004$")
        self.assertNotIn("30", out)

    def test_modelo_sem_preco_mostra_tokens(self):
        self.sessao("s1", [msg("a", "claude-xyz-9", u(entrada=123))])
        _, out, _ = self.rodar("uso")
        self.assertRegex(out, r"claude-xyz-9\s+123\s.*sem preço")

    def test_haiku_troca_de_faixa_por_tamanho_do_prompt(self):
        self.sessao("s1", [msg("a", "claude-haiku-5-5", u(entrada=100000, saida=10**6)),
                           msg("b", "claude-haiku-5-5", u(entrada=100001, saida=10**6))])
        # 0,01+0,50 na faixa até 100 mil; 0,05+2,50 acima
        _, out, _ = self.rodar("uso")
        self.assertIn("3,0600", out.split("Por papel")[0])

    def test_linha_invalida_e_ignorada_e_contada(self):
        self.sessao("s1", ["{quebrado", "", msg("a", "claude-opus-5-5", u(saida=1)), "[1,2]"])
        _, out, _ = self.rodar("uso")
        self.assertIn("1 linha(s) JSON inválida(s) ignorada(s)", out)

    def test_escolhe_a_mais_recente_e_aceita_id_e_arquivo(self):
        velho = self.sessao("velho", [msg("a", "claude-opus-5-5", u(entrada=111))], mtime=1000)
        self.sessao("novo", [msg("b", "claude-opus-5-5", u(entrada=222))], mtime=2000)
        self.assertIn("novo.jsonl", self.rodar("uso")[1])
        self.assertIn("velho.jsonl", self.rodar("uso", "--sessao", "velho")[1])
        self.assertIn("velho.jsonl", self.rodar("uso", "--sessao", str(velho))[1])
        self.assertIn("nenhuma sessão", self.rodar("uso", "--sessao", "nao-existe")[1])

    def test_usage_sem_detalhe_de_cache_vai_para_5m_e_vazio_e_ignorado(self):
        self.sessao("s1", [msg("a", "claude-opus-5-5", {"input_tokens": 0, "cache_creation_input_tokens": 1000000, "output_tokens": 0}),
                           msg("z", "<synthetic>", u())])
        _, out, _ = self.rodar("uso")
        self.assertIn("5,0000", out)
        self.assertNotIn("synthetic", out)

    def test_agent_type_estranho_nao_vaza(self):
        self.sessao("s1", [msg("a", "claude-opus-5-5", u(saida=1))])
        self.sub("s1", "agent-1", "texto com espaço\nlivre", [msg("b", "claude-opus-5-5", u(saida=1))])
        self.assertNotIn("texto com", self.rodar("uso")[1])


class UsoCodex(Base):
    def rollout(self, linhas, nome="2026/12/20/rollout-2026-12-20T10-00-00-x.jsonl", mtime=None):
        arq = self.codex / "sessions" / nome
        arq.parent.mkdir(parents=True, exist_ok=True)
        arq.write_text("\n".join(linhas) + "\n")
        if mtime:
            os.utime(arq, (mtime, mtime))

    @staticmethod
    def rec(resp, modelo, ent, cache, saida):
        return json.dumps({"type": "token_usage_record", "payload": {"model": modelo, "response_id": resp, "usage": {
            "input_tokens": ent, "cached_input_tokens": cache, "output_tokens": saida}}})

    def test_sem_rollout(self):
        self.assertIn("nenhum rollout", self.rodar("uso", "--codex")[1])

    def test_sem_dado_por_modelo_diz(self):
        self.rollout([json.dumps({"type": "event_msg", "payload": {"type": "token_count", "info": {}}})])
        self.assertIn("sem token_usage_record", self.rodar("uso", "--codex")[1])

    def test_creditos_com_cache_fora_da_entrada_e_resposta_repetida_uma_vez(self):
        # astra: (1M-0,5M)*200 + 0,5M*10 + 1M*1000 = 100 + 5 + 1000 = 1105
        self.rollout([self.rec("r1", "gpt-6.3-astra", 5, 0, 5), self.rec("r1", "gpt-6.3-astra-20261201", 10**6, 5 * 10**5, 10**6),
                      self.rec("r2", "gpt-nova", 70, 10, 5), "{ruim"])
        rc, out, _ = self.rodar("uso", "--codex")
        self.assertEqual(rc, 0)
        self.assertRegex(out, r"gpt-6\.3-astra-20261201\s+500\.000\s+500\.000\s+1\.000\.000\s+1\.105,0000")
        self.assertRegex(out, r"gpt-nova\s+60\s+10\s+5\s+sem preço")
        self.assertIn("1 linha(s) JSON inválida(s)", out)
        self.assertIn("não é cobrança", out)

    def test_usa_o_rollout_mais_recente(self):
        self.rollout([self.rec("a", "gpt-6-luna", 1, 0, 1)], nome="2026/12/19/rollout-a.jsonl", mtime=1000)
        self.rollout([self.rec("b", "gpt-6.2-sol", 2, 0, 2)], nome="2026/12/20/rollout-b.jsonl", mtime=2000)
        out = self.rodar("uso", "--codex")[1]
        self.assertIn("rollout-b", out)
        self.assertNotIn("gpt-6-luna", out)


if __name__ == "__main__":
    unittest.main()
