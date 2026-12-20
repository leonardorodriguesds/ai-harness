"""Testes de lib/papeis.py: fusão, validação e resolução do papel de cada agent."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
import papeis  # noqa: E402
from nucleo import Erro  # noqa: E402

P = lambda cl, cx, e="high": {"claude": {"model": cl, "effort": e}, "codex": {"model": cx, "model_reasoning_effort": e}}
PUBLICO = {"papeis": {"pensar": P("opus", "astra"), "implementar": P("sonnet", "luna", "medium")},
           "padrao": "implementar",
           "agentes": {"planner": "pensar", "*-reviewer": "pensar", "code-*": "implementar", "code-reviewer": "pensar"},
           "variantes_codex": {"corretor-forte": {"de": "corretor", "papel": "pensar"}}}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.raiz, self.overlay = Path(tmp.name) / "raiz", Path(tmp.name) / "overlay"
        (self.raiz / "modelos").mkdir(parents=True)
        self.overlay.mkdir()

    def pub(self, dados=PUBLICO):
        (self.raiz / "modelos/papeis.json").write_text(dados if isinstance(dados, str) else json.dumps(dados))

    def ov(self, dados):
        (self.overlay / "papeis.json").write_text(dados if isinstance(dados, str) else json.dumps(dados))

    def tabela(self, publico=PUBLICO, overlay=None, **kw):
        self.pub(publico)
        if overlay is not None:
            self.ov(overlay)
        return papeis.carregar(self.raiz, self.overlay if overlay is not None else None, **kw)


class Carregar(Base):
    def test_sem_overlay_devolve_o_publico(self):
        t = self.tabela()
        self.assertEqual(t["padrao"], "implementar")
        self.assertEqual(set(t["papeis"]), {"pensar", "implementar"})
        self.assertEqual(t["variantes_codex"]["corretor-forte"]["de"], "corretor")

    def test_overlay_sobrescreve_por_chave(self):
        t = self.tabela(overlay={"papeis": {"pensar": P("opus-x", "astra-x"), "novo": P("haiku", "mini")},
                                 "padrao": "novo", "agentes": {"planner": "novo", "meu": "pensar"},
                                 "variantes_codex": {"outra": {"de": "corretor", "papel": "novo"}}}, nomes={"corretor"})
        self.assertEqual(t["papeis"]["pensar"]["claude"]["model"], "opus-x")
        self.assertEqual(t["papeis"]["implementar"]["claude"]["model"], "sonnet")
        self.assertEqual(t["padrao"], "novo")
        self.assertEqual(t["agentes"]["planner"], "novo")
        self.assertEqual(t["agentes"]["*-reviewer"], "pensar")
        self.assertEqual(set(t["variantes_codex"]), {"corretor-forte", "outra"})

    def test_public_ausente_ou_json_invalido(self):
        with self.assertRaises(Erro):
            papeis.carregar(self.raiz)
        for texto in ("{", "[]"):
            self.pub(texto)
            with self.assertRaisesRegex(Erro, "papeis.json"):
                papeis.carregar(self.raiz)
        self.pub()
        self.ov("{")
        with self.assertRaisesRegex(Erro, "papeis.json"):
            papeis.carregar(self.raiz, self.overlay)

    def test_validacoes(self):
        def com(**mudancas):
            d = json.loads(json.dumps(PUBLICO))
            for k, v in mudancas.items():
                d[k] = v
            return d
        casos = {
            "padrao inexistente": com(padrao="nao-existe"),
            "padrao de tipo invalido": com(padrao=[]),
            "agente com papel inexistente": com(agentes={"x": "nao-existe"}),
            "papel de agente de tipo invalido": com(agentes={"x": []}),
            "sem claude.model": com(papeis={"a": {"claude": {"effort": "high"}, "codex": {"model": "m"}}}, padrao="a", agentes={}, variantes_codex={}),
            "sem codex.model": com(papeis={"a": {"claude": {"model": "m"}}}, padrao="a", agentes={}, variantes_codex={}),
            "effort claude invalido": com(papeis={"a": P("m", "n", "ultra")}, padrao="a", agentes={}, variantes_codex={}),
            "effort codex invalido": com(papeis={"a": P("m", "n", "enorme")}, padrao="a", agentes={}, variantes_codex={}),
            "modelo com espaco": com(papeis={"a": P("m x", "n")}, padrao="a", agentes={}, variantes_codex={}),
            "modelo vazio": com(papeis={"a": P("", "n")}, padrao="a", agentes={}, variantes_codex={}),
            "modelo com aspas": com(papeis={"a": P('m"', "n")}, padrao="a", agentes={}, variantes_codex={}),
            "variante com papel inexistente": com(variantes_codex={"v": {"de": "corretor", "papel": "x"}}),
            "origem de variante de tipo invalido": com(variantes_codex={"v": {"de": [], "papel": "pensar"}}),
        }
        for nome, dados in casos.items():
            with self.subTest(nome):
                self.pub(dados)
                with self.assertRaises(Erro):
                    papeis.carregar(self.raiz, nomes={"corretor"})

    def test_codex_aceita_ultra_e_claude_nao(self):
        ok = {"papeis": {"a": {"claude": {"model": "m", "effort": "max"}, "codex": {"model": "n", "model_reasoning_effort": "ultra"}}},
              "padrao": "a", "agentes": {}, "variantes_codex": {}}
        self.assertEqual(self.tabela(ok)["papeis"]["a"]["codex"]["model_reasoning_effort"], "ultra")
        ok["papeis"]["a"]["claude"]["effort"] = "ultra"
        with self.assertRaises(Erro):
            self.tabela(ok)

    def test_variante_cujo_de_nao_existe_ou_colide_com_agent(self):
        with self.assertRaisesRegex(Erro, "corretor"):
            self.tabela(nomes={"outro"})
        with self.assertRaisesRegex(Erro, "corretor-forte"):
            self.tabela(nomes={"corretor", "corretor-forte"})
        with self.assertRaises(Erro):
            self.tabela(nomes={"corretor", "ecc_explorer"}, overlay={"variantes_codex": {"ecc_explorer": {"de": "corretor", "papel": "pensar"}}})
        self.assertTrue(self.tabela())  # sem nomes não há o que conferir

    def test_variante_sem_nomes_valida_tipo_de_de_e_nome_ecc(self):
        for nome, origem in (("v", []), ("ecc_explorer", "corretor")):
            dados = json.loads(json.dumps(PUBLICO))
            dados["variantes_codex"] = {nome: {"de": origem, "papel": "pensar"}}
            self.pub(dados)
            with self.subTest(nome=nome), self.assertRaises(Erro):
                papeis.carregar(self.raiz)

    def test_variante_sem_nomes_rejeita_origem_vazia_invalida_e_autorreferencia(self):
        for origem in ("", "nome inválido", "v"):
            dados = json.loads(json.dumps(PUBLICO))
            dados["variantes_codex"] = {"v": {"de": origem, "papel": "pensar"}}
            self.pub(dados)
            with self.subTest(origem=origem), self.assertRaises(Erro):
                papeis.carregar(self.raiz)

    def test_padrao_que_nao_casa_com_nenhum_agent_nao_e_erro(self):
        self.tabela(overlay={"agentes": {"zzz-*": "pensar"}}, nomes={"corretor"})


class Resolver(Base):
    def setUp(self):
        super().setUp()
        self.t = self.tabela()

    def test_nome_exato_vence_padrao(self):
        self.assertEqual(papeis.papel_de(self.t, "code-reviewer"), "pensar")
        self.assertEqual(papeis.papel_de(self.t, "code-x"), "implementar")

    def test_padrao_com_asterisco_e_o_mais_longo_vence(self):
        t = self.tabela(overlay={"agentes": {"*": "implementar", "java-*-reviewer": "pensar"}})
        self.assertEqual(papeis.papel_de(t, "java-reviewer"), "implementar")  # overlay precede padrão público
        self.assertEqual(papeis.papel_de(t, "java-x-reviewer"), "pensar")  # o mais longo no overlay
        self.assertEqual(papeis.papel_de(t, "qualquer"), "implementar")

    def test_empate_de_tamanho_vai_para_o_overlay(self):
        t = self.tabela(overlay={"agentes": {"a*": "pensar", "*b": "implementar"}})
        self.assertEqual(papeis.papel_de(t, "ab"), "implementar")  # o último na ordem da fusão (overlay) vence

    def test_overlay_precede_padrao_publico_antes_de_comparar_tamanho(self):
        t = self.tabela(publico={**PUBLICO, "agentes": {"ab*": "pensar"}},
                        overlay={"agentes": {"a*": "implementar"}})
        self.assertEqual(papeis.papel_de(t, "abx"), "implementar")

    def test_empate_de_padroes_publicos_usa_ordem_alfabetica(self):
        dados = {**PUBLICO, "agentes": {"*b": "implementar", "a*": "pensar"}}
        t = self.tabela(publico=dados)
        self.assertEqual(papeis.papel_de(t, "ab"), "implementar")

    def test_impressao_reflete_origem_overlay_que_altera_precedencia(self):
        publico = {**PUBLICO, "agentes": {"ab*": "pensar"}}
        a = self.tabela(publico=publico)
        b = self.tabela(publico=publico, overlay={"agentes": {"ab*": "pensar"}})
        self.assertNotEqual(papeis.impressao(a), papeis.impressao(b))

    def test_asterisco_nao_e_regex(self):
        t = self.tabela(overlay={"agentes": {"a.c": "pensar"}})
        self.assertIsNone(papeis.papel_de(t, "abc"))
        self.assertEqual(papeis.papel_de(t, "a.c"), "pensar")

    def test_fora_da_tabela_devolve_none(self):
        self.assertIsNone(papeis.papel_de(self.t, "desconhecido"))

    def test_prefixo_de_plugin(self):
        self.assertEqual(papeis.papel_de(self.t, "ecc:planner"), "pensar")
        self.assertEqual(papeis.papel_de(self.t, "ecc:code-reviewer"), "pensar")

    def test_impressao_muda_com_a_tabela(self):
        a = papeis.impressao(self.t)
        self.assertEqual(a, papeis.impressao(self.tabela()))
        self.assertNotEqual(a, papeis.impressao(self.tabela(overlay={"padrao": "pensar"})))

    def test_modelo_do_papel(self):
        self.assertEqual(papeis.modelo(self.t, "pensar", "claude"), {"model": "opus", "effort": "high"})
        self.assertEqual(papeis.modelo(self.t, "pensar", "codex")["model"], "astra")


import nucleo  # noqa: E402

TAB = {"papeis": {"pensar": P("opus", "astra", "xhigh"), "implementar": P("sonnet", "luna", "medium"),
                  "sem-esforco": {"claude": {"model": "haiku"}, "codex": {"model": "mini"}}},
       "padrao": "implementar", "agentes": {"planner": "pensar", "leve": "sem-esforco"}, "variantes_codex": {}}


class FrontmatterClaude(unittest.TestCase):
    def test_substitui_a_linha_existente_e_nunca_duplica(self):
        t = "---\nname: planner\nmodel: opus\ntools: Read\neffort: low\n---\n\nCorpo\nmodel: x\n"
        r = nucleo.definir_front(t, {"model": "sonnet", "effort": "high"})
        self.assertEqual(r, "---\nname: planner\nmodel: sonnet\ntools: Read\neffort: high\n---\n\nCorpo\nmodel: x\n")

    def test_acrescenta_o_que_falta_antes_do_fecho(self):
        r = nucleo.definir_front("---\nname: a\n---\nCorpo\n", {"model": "haiku", "effort": "medium"})
        self.assertEqual(r, "---\nname: a\nmodel: haiku\neffort: medium\n---\nCorpo\n")

    def test_preserva_crlf_e_o_resto_byte_a_byte(self):
        t = "---\r\nname: a\r\nmodel: opus\r\n---\r\nCorpo\r\n"
        self.assertEqual(nucleo.definir_front(t, {"model": "sonnet", "effort": "low"}),
                         "---\r\nname: a\r\nmodel: sonnet\r\neffort: low\r\n---\r\nCorpo\r\n")

    def test_valor_none_nao_toca_a_linha(self):
        t = "---\nname: a\neffort: low\n---\n"
        self.assertEqual(nucleo.definir_front(t, {"model": "m", "effort": None}), "---\nname: a\neffort: low\nmodel: m\n---\n")

    def test_sem_frontmatter_e_erro(self):
        with self.assertRaises(Erro):
            nucleo.definir_front("sem\n", {"model": "m"})
        with self.assertRaises(Erro):
            nucleo.definir_front("---\nname: a\n", {"model": "m"})

    def test_modelo_do_papel_ou_o_que_o_agent_declara_ou_o_padrao(self):
        com = lambda nome, t: nucleo.com_modelo_claude(t, TAB, nome)
        self.assertIn("model: opus\n", com("planner", "---\nname: planner\nmodel: haiku\n---\n"))
        self.assertIn("effort: xhigh\n", com("planner", "---\nname: planner\n---\n"))
        fora = "---\nname: x\nmodel: haiku\n---\n"
        self.assertEqual(com("x", fora), fora)  # fora da tabela e com model: mantém
        r = com("x", "---\nname: x\n---\n")  # sem model: papel padrão
        self.assertIn("model: sonnet\n", r)
        self.assertIn("effort: medium\n", r)
        self.assertNotIn("effort", com("leve", "---\nname: leve\neffort: low\n---\n").replace("effort: low", ""))  # papel sem esforço: o do agent fica

    def test_ajustar_do_ecc_aplica_modelo_junto_com_sendmessage(self):
        t = "---\nname: planner\ndescription: d\ntools: Read, Grep\nmodel: haiku\n---\n\nCorpo.\n"
        r = nucleo.ajustar(t, TAB, "planner")
        self.assertIn("model: opus\n", r)
        self.assertEqual(r.count("model:"), 1)
        self.assertIn("effort: xhigh\n", r)
        self.assertIn("SendMessage", r)
        self.assertEqual(nucleo.ajustar(r, TAB, "planner"), r)


class TomlPorChave(unittest.TestCase):
    def definir(self, texto, tabela, valor="v"):
        return nucleo.toml_definir(texto, tabela, "k", valor)

    def test_chave_de_topo_entra_antes_do_primeiro_cabecalho(self):
        novo, info = self.definir('a = 1\n\n[b]\nc = 2\n', None)
        self.assertEqual(novo, 'a = 1\nk = "v"\n\n[b]\nc = 2\n')
        self.assertFalse(info["criou_tabela"])

    def test_topo_em_arquivo_vazio_sem_quebra_final_e_crlf(self):
        self.assertEqual(self.definir("", None)[0], 'k = "v"\n')
        self.assertEqual(self.definir("a = 1", None)[0], 'a = 1\nk = "v"\n')
        self.assertEqual(self.definir('a = 1\r\n[b]\r\n', None)[0], 'a = 1\r\nk = "v"\r\n[b]\r\n')

    def test_topo_ignora_cabecalho_e_chave_dentro_de_string_multilinha(self):
        t = 'a = """\n[x]\nk = "u"\n"""\n[b]\n'
        self.assertEqual(nucleo.toml_valor(t, None, "k"), None)
        self.assertEqual(self.definir(t, None)[0], 'a = """\n[x]\nk = "u"\n"""\nk = "v"\n[b]\n')

    def test_valor_lido_aspas_simples_duplas_e_outro_tipo(self):
        self.assertEqual(nucleo.toml_valor('k = "x y"  # c\n', None, "k"), "x y")
        self.assertEqual(nucleo.toml_valor("k = 'x'\n", None, "k"), "x")
        self.assertEqual(nucleo.toml_valor('"k" = "q"\n', None, "k"), "q")
        self.assertIs(nucleo.toml_valor("k = 3\n", None, "k"), nucleo.OUTRO)
        self.assertIsNone(nucleo.toml_valor('[t]\nk = "z"\n', None, "k"))
        self.assertEqual(nucleo.toml_valor('[t]\nk = "z"\n', ("t",), "k"), "z")

    def test_troca_o_valor_existente_e_chave_entre_aspas(self):
        self.assertEqual(self.definir('"k" = "velho"\nb = 1\n', None)[0], '"k" = "v"\nb = 1\n')

    def test_troca_e_volta_preservam_comentario_da_chave(self):
        texto = '"k" = "velho"  # escolha do usuario\r\n'
        novo, _ = nucleo.toml_definir(texto, None, "k", "v")
        self.assertEqual(novo, '"k" = "v"  # escolha do usuario\r\n')
        volta = nucleo.toml_tirar('"k" = "v"  # escolha do usuario\r\n', None, "k", "v", None, False, "")
        self.assertEqual(volta, '# escolha do usuario\r\n')

    def test_tabela_existente_recebe_depois_da_ultima_chave_e_antes_dos_comentarios_finais(self):
        t = '[agents]\nmax = 4\n# do usuário\n\n[agents.x]\ny = 1\n'
        novo, info = self.definir(t, ("agents",))
        self.assertEqual(novo, '[agents]\nmax = 4\nk = "v"\n# do usuário\n\n[agents.x]\ny = 1\n')
        self.assertFalse(info["criou_tabela"])

    def test_tabela_ausente_e_criada_no_fim(self):
        novo, info = self.definir('a = 1\n', ("agents",))
        self.assertEqual(novo, 'a = 1\n\n[agents]\nk = "v"\n')
        self.assertTrue(info["criou_tabela"])
        self.assertEqual(self.definir("", ("agents",))[0], '[agents]\nk = "v"\n')

    def test_tirar_restaura_so_a_nossa_chave(self):
        for tabela in (None, ("agents",)):
            for anterior in (None, "velho"):
                with self.subTest(tabela=tabela, anterior=anterior):
                    base = 'a = 1\n\n[agents]\nm = 2\n\n[z]\nc = 3\n'
                    com = nucleo.toml_definir(base, tabela, "k", "v")[0] if anterior is None else \
                        nucleo.toml_definir(nucleo.toml_definir(base, tabela, "k", "velho")[0], tabela, "k", "v")[0]
                    volta = nucleo.toml_tirar(com, tabela, "k", "v", anterior, False, "")
                    esperado = base if anterior is None else nucleo.toml_definir(base, tabela, "k", "velho")[0]
                    self.assertEqual(volta, esperado)

    def test_tirar_deixa_o_valor_que_o_usuario_mudou_e_a_chave_apagada(self):
        t = 'k = "dele"\n'
        self.assertEqual(nucleo.toml_tirar(t, None, "k", "v", None, False, ""), t)
        self.assertEqual(nucleo.toml_tirar('a = 1\n', None, "k", "v", None, False, ""), 'a = 1\n')
        self.assertEqual(nucleo.toml_tirar('a = 1\n', ("agents",), "k", "v", None, True, ""), 'a = 1\n')

    def test_tirar_retira_o_cabecalho_so_se_nos_criamos_e_ficou_vazio(self):
        com, info = self.definir('a = 1\n', ("agents",))
        self.assertEqual(nucleo.toml_tirar(com, ("agents",), "k", "v", None, info["criou_tabela"], info["sep"]), 'a = 1\n')
        com2 = com.replace('k = "v"\n', 'k = "v"\nmeu = 1\n')
        self.assertEqual(nucleo.toml_tirar(com2, ("agents",), "k", "v", None, True, info["sep"]), 'a = 1\n\n[agents]\nmeu = 1\n')
        self.assertIn("[agents]", nucleo.toml_tirar(com, ("agents",), "k", "v", None, False, ""))  # não era nossa

    def test_tirar_preserva_comentario_no_cabecalho_agents(self):
        com, info = self.definir('a = 1\n', ("agents",))
        com = com.replace("[agents]\n", "[agents] # meu\n")
        volta = nucleo.toml_tirar(com, ("agents",), "k", "v", None, info["criou_tabela"], info["sep"])
        self.assertEqual(volta, 'a = 1\n\n[agents] # meu\n')

    def test_secoes_aceita_agents_com_chaves_simples_e_recusa_o_resto(self):
        self.assertIn(("agents",), nucleo.secoes('[agents]\nx = 1\n[agents.a]\ny = 2\n'))
        for t in ('agents = { x = 1 }\n', '[[agents.x]]\na = 1\n', 'agents.x = 1\n', '[[agents]]\n'):
            with self.assertRaises(Erro):
                nucleo.secoes(t)

    def test_secoes_recusa_inline_e_dotted_agent_dentro_da_tabela_agents(self):
        for t in ('[agents]\nmentor = { config_file = "u.toml" }\n',
                  '[agents]\nmentor.config_file = "u.toml"\n'):
            with self.subTest(texto=t), self.assertRaisesRegex(Erro, "agents.*edite à mão"):
                nucleo.secoes(t)


class TomlDoCodex(unittest.TestCase):
    UPSTREAM = 'model = "gpt-5.5"\nmodel_reasoning_effort = "medium"\nsandbox_mode = "read-only"\n\ndeveloper_instructions = """\nmodel = "nao-mexer"\nmodel_reasoning_effort = "x"\n"""\n'
    COD = {"model": "astra", "model_reasoning_effort": "high"}

    def test_troca_model_e_esforco_so_no_topo(self):
        r = nucleo.toml_com_modelo(self.UPSTREAM, self.COD)
        self.assertEqual(r, 'model = "astra"\nmodel_reasoning_effort = "high"\nsandbox_mode = "read-only"\n\ndeveloper_instructions = """\nmodel = "nao-mexer"\nmodel_reasoning_effort = "x"\n"""\n')

    def test_sem_model_no_upstream_insere_antes_de_sandbox_e_nao_duplica(self):
        base = 'name = "a"\ndescription = "d"\nsandbox_mode = "read-only"\n\ndeveloper_instructions = \'\'\'\nc\n\'\'\'\n'
        r = nucleo.toml_com_modelo(base, self.COD)
        self.assertEqual(r, 'name = "a"\ndescription = "d"\nmodel = "astra"\nmodel_reasoning_effort = "high"\nsandbox_mode = "read-only"\n\ndeveloper_instructions = \'\'\'\nc\n\'\'\'\n')
        self.assertEqual(nucleo.toml_com_modelo(r, self.COD), r)

    def test_sem_esforco_na_tabela_tira_o_do_upstream(self):
        r = nucleo.toml_com_modelo(self.UPSTREAM, {"model": "m"})
        self.assertNotIn('model_reasoning_effort = "medium"', r)
        self.assertIn('model = "m"', r)

    def test_model_entre_aspas_no_topo_e_substituido_sem_duplicar(self):
        texto = '"model" = "old"\n\'model_reasoning_effort\' = \'medium\'\nname = "a"\n'
        r = nucleo.toml_com_modelo(texto, self.COD)
        self.assertEqual(r, 'model = "astra"\nmodel_reasoning_effort = "high"\nname = "a"\n')

    def test_toml_ecc_antigo_continua_sem_a_linha_model(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / ".codex/agents").mkdir(parents=True)
            (Path(d) / ".codex/agents/explorer.toml").write_text(self.UPSTREAM)
            antigo = nucleo.toml_ecc(d, "ecc_explorer")
            self.assertNotIn('model = "gpt-5.5"', antigo)
            self.assertIn('model_reasoning_effort = "medium"', antigo)
            novo = nucleo.toml_ecc_modelo(d, "ecc_explorer", self.COD)
            self.assertIn('model = "astra"', novo)
            self.assertNotIn("gpt-5.5", novo)


if __name__ == "__main__":
    unittest.main()
