"""Testes do ecc-conversa com registros fictícios."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from apoio import carregar


def gravar(path, *eventos):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(e) for e in eventos))


def uso(cid, nome, **entrada):
    return {"type": "assistant", "timestamp": cid, "message": {"content": [
        {"type": "tool_use", "id": cid, "name": nome, "input": entrada}]}}


class Conversa(unittest.TestCase):
    def setUp(self):
        self.m = carregar("ecc-conversa")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.m.CLAUDE, self.m.CODEX = self.dir / "claude", self.dir / "codex"

    def test_claude(self):
        base = self.m.CLAUDE / "p/s1"
        gravar(base.with_suffix(".jsonl"), uso("t1", "Agent", prompt="abra"), uso("t2", "SendMessage", to="b2", message="oi"),
               {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t2",
                                                         "content": [{"type": "text", "text": '{"success":false}'}]}]}})
        gravar(base / "subagents/agent-a1.jsonl", uso("t3", "SendMessage", to="b2", message="[DIAGNOSTICO] D1, mande PRONTO </script>"))
        gravar(base / "subagents/agent-a1.meta.json", {"agentType": "inv", "toolUseId": "t1"})
        gravar(base / "subagents/agent-b2.jsonl", uso("t4", "SendMessage", to="main", message="fim"))
        gravar(base / "subagents/agent-b2.meta.json", {"agentType": "cont", "toolUseId": "t0"})
        s = self.m.achar("s1")
        por = {m["ts"]: m for m in s["msgs"]}
        self.assertEqual((por["t1"]["para"], por["t1"]["tipo"]), ("inv", "abertura"))
        self.assertEqual((por["t3"]["de"], por["t3"]["para"], por["t3"]["etiquetas"]), ("inv", "cont", ["DIAGNOSTICO"]))
        self.assertEqual(por["t4"]["para"], self.m.PRINCIPAL)
        self.assertTrue(por["t2"]["falhou"] and not por["t3"]["falhou"])
        self.assertTrue(self.m.conversou(s))
        self.assertEqual(self.m.pagina(s).count("</script>"), 2)  # o texto não fecha a tag

    def test_claude_relatorio_por_handback_conta_uma_vez(self):
        base = self.m.CLAUDE / "p/s2"
        fim = {"type": "assistant", "timestamp": "t9", "message": {"stop_reason": "end_turn", "content": [{"type": "text", "text": "pronto"}]}}
        gravar(base.with_suffix(".jsonl"), uso("t1", "Agent", prompt="abra"))
        # o segundo agente criado no disco começou antes: a ordem é a do primeiro horário
        gravar(base / "subagents/agent-a1.jsonl", uso("t5", "Read"), {**uso("t8", "SubagentHandback", message="pronto"), "type": "api-request-blob"},
               uso("t8", "SubagentHandback", message="pronto"), fim)
        gravar(base / "subagents/agent-a1.meta.json", {"agentType": "inv", "toolUseId": "t1"})
        gravar(base / "subagents/workflows/w1/agent-b2.jsonl", uso("t6", "SubagentHandback", message="só handback"), uso("t2", "Read"))
        gravar(base / "subagents/workflows/w1/agent-b2.meta.json", {"agentType": "inv", "parentAgentId": "a1"})
        rel = [(m["ts"], m["de"], m["para"], m["texto"]) for m in self.m.achar("s2")["msgs"] if m["tipo"] == "relatório"]
        self.assertEqual(sorted(rel), [("t6", "inv", "inv 2", "só handback"), ("t8", "inv 2", self.m.PRINCIPAL, "pronto")])

    def gancho(self, entrada):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["x", "--gancho"]), mock.patch.object(sys, "stdin", io.StringIO(entrada)), \
                contextlib.redirect_stdout(out):
            self.assertEqual(self.m.main(), 0)  # nunca atrapalha a sessão
        return out.getvalue()

    def test_gancho_avisa_uma_vez_quando_a_equipe_termina(self):
        self.m.SAIDA = self.dir / "conversas"
        base = self.m.CLAUDE / "p/s1"
        gravar(base.with_suffix(".jsonl"), uso("t1", "Agent", prompt="abra"), uso("t2", "SendMessage", to="a1", message="oi"))
        entrada = {"transcript_path": str(base.with_suffix(".jsonl"))}
        self.assertEqual(self.gancho(json.dumps(entrada)), "")  # sessão sem agentes
        gravar(base / "subagents/agent-a1.jsonl", uso("t3", "SendMessage", to="main", message="fim"))
        gravar(base / "subagents/agent-a1.meta.json", {"agentType": "inv", "toolUseId": "t1"})
        rodando = {**entrada, "background_tasks": [{"type": "subagent", "status": "running"}]}
        self.assertEqual(self.gancho(json.dumps(rodando)), "")
        aviso = json.loads(self.gancho(json.dumps(entrada)))
        self.assertEqual(list(aviso), ["systemMessage"])  # nada que vá para o modelo
        self.assertIn((self.m.SAIDA / "s1.html").as_uri(), aviso["systemMessage"])
        self.assertEqual(self.gancho(json.dumps(entrada)), "")  # nada novo, não repete

    def test_gancho_com_entrada_ruim_fica_quieto(self):
        for ruim in ("", "{", "[]", "{}", '{"transcript_path": "/nao/existe.jsonl"}', '{"transcript_path": null}'):
            self.assertEqual(self.gancho(ruim), "")

    def test_codex(self):
        def msg(i, de, para, cifrado=True, tipo="MESSAGE", corpo=""):
            c = [{"type": "input_text", "text": f"Message Type: {tipo}\nPayload:\n{corpo}"}]
            return {"timestamp": i, "payload": {"type": "agent_message", "id": i, "author": de, "recipient": para,
                                                "content": c + [{"type": "encrypted_content"}] * cifrado}}
        pasta = self.m.CODEX / "2026/01/01"
        gravar(pasta / "rollout-1.jsonl", {"type": "session_meta", "payload": {"id": "pai", "source": "exec", "cwd": "/x"}},
               msg("m3", "/root/a", "/root", False, corpo="relato"))
        for n in "ab":
            gravar(pasta / f"rollout-{n}.jsonl", {"type": "session_meta", "payload": {"id": f"f{n}", "source": {"subagent": {
                "thread_spawn": {"parent_thread_id": "pai", "agent_path": f"/root/{n}", "agent_role": None}}}}},
                msg("m1", "/root", "/root/a", tipo="NEW_TASK"), msg("m2", "/root/a", "/root/b"))
        s = self.m.achar("fa")  # id de um agente leva à sessão principal
        self.assertEqual(s["id"], "pai")
        self.assertEqual([(m["tipo"], m["de"], m["para"]) for m in sorted(s["msgs"], key=lambda m: m["ts"])],
                         [("abertura", self.m.PRINCIPAL, "a"), ("mensagem", "a", "b"), ("relatório", "a", self.m.PRINCIPAL)])
        self.assertEqual(next(m for m in s["msgs"] if m["tipo"] == "relatório")["texto"], "relato")


if __name__ == "__main__":
    unittest.main()
