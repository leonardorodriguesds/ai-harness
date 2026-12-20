---
name: equipe
description: "Trabalho em equipe entre agentes que conversam direto: investigam, contestam o diagnóstico, implementam, revisam e mudam o plano quando a evidência pede. É o modo padrão em tarefa média ou grande de desenvolvimento: vários arquivos, causa incerta, mudança de contrato, segurança ou dados. Não use em tarefa pequena, pergunta ou leitura. Para só revisar algo pronto, use revisao-minuciosa."
argument-hint: "<tarefa>"
metadata:
  origin: personal
---

# Equipe

A sessão principal coordena e é dona do plano. Os agentes do ECC fazem o trabalho e falam direto entre si, sem passar cada mensagem pela sessão principal.

## When to Activate

| Tamanho | Sinal | Como trabalhar | Orçamento |
|---|---|---|---|
| Pequena | um arquivo, solução óbvia | direto, sem equipe | nenhum agente |
| Média | 2 a 5 arquivos, ou causa incerta | investigador, implementador, contestador | 3 agentes, 1 plano novo |
| Grande | muitos arquivos, contrato, segurança, dados | some planejador e revisor da especialidade | 5 agentes, 2 planos novos |

Diga o tamanho em uma linha e siga. Em tarefa média, os três papéis são três agentes, mesmo que a causa apareça logo: quem investiga não confere a si mesmo, e a sessão principal coordena, não investiga nem edita no lugar deles. Acima disso, some só o agente que cobre um risco concreto.

O orçamento orienta, não trava. Ao chegar nele, não abra mais agentes: termine com o que já tem, rode os testes você mesmo e diga no relatório o que ficou sem contestação. Se o tamanho estava errado, reclassifique em uma linha e siga.

## How It Works

### Papéis

| Papel | Claude | Codex |
|---|---|---|
| Investigador | `ecc:code-explorer`, `java-troubleshooter` | `ecc_explorer` |
| Planejador | `ecc:planner` ou `ecc:architect` | agente do projeto, se houver, ou agente padrão |
| Contestador | `equipe-contestador` | `equipe-contestador` |
| Implementador | `ecc:tdd-guide` ou `equipe-corretor` | `equipe-corretor`; na escalada, `equipe-corretor-forte` |
| Revisor | `ecc:<linguagem>-reviewer`, `ecc:security-reviewer`, `ecc:database-reviewer` | `equipe-revisor` com a lente |

### Modelos

Modelo caro pensa, planeja e revisa; modelo barato implementa e varre. O modelo de cada agente vem de `modelos/papeis.json`, já aplicado pelo instalador. `~/.harness/bin/modelos` mostra a divisão, e `~/.harness/bin/modelos uso`, o consumo.

- **Sessão principal:** planeja, decide e confere. Não implementa tarefa média ou grande nem lê o código inteiro: pede ao investigador caminhos, linhas e conclusão, e abre só os trechos que decidem.
- **Passo fechado:** o implementador recebe objetivo, arquivos, comportamento esperado, casos de erro e critério de aceite. Decisão em aberto volta para a sessão principal.
- **Não passe `model` ao abrir um agente** que já tem papel. Passe só em agente genérico: `sonnet` para implementar, `haiku` para varrer.
- **Varredura:** saída longa de teste, log ou busca fica com o agente, que devolve o resumo e o que falhou.

Escalada, por passo:

1. Na segunda devolução do contestador pelo mesmo defeito, a sessão principal refaz o diagnóstico e reescreve o passo.
2. Se falhar de novo, só esse passo sobe de modelo: no Claude, abra o implementador com `model: opus`; no Codex, abra `equipe-corretor-forte`.
3. O passo seguinte volta ao modelo barato. Diga no relatório o que subiu e por quê.

Segurança, dados e contrato público passam sempre por um revisor, mesmo em tarefa pequena.

### Abrir

1. Escreva o plano `v1`: objetivo, causa suposta, passos, arquivos de cada um e critério de aceite.
2. Abra todos em segundo plano (no Claude, `run_in_background: true`): agente aberto em modo bloqueante não conversa com os outros. Abra primeiro o contestador e guarde o id. Depois o investigador, já com esse id no prompt. O implementador só abre com a causa confirmada ou um passo do plano liberado, e recebe isso no prompt.
3. A cada agente novo, mande a lista `papel -> id` a quem vai falar com ele. No Claude, `SendMessage` usa o id, ou o nome se a ferramenta `Agent` aceitar `name`. No Codex, `send_message` fala com quem está ativo e `followup_task` acorda quem terminou.
4. Só um agente edita cada arquivo. Passe caminhos e critério de aceite, não a conversa inteira.
5. Se a ferramenta recusar mais um agente por limite de simultâneos, espere um terminar e abra o próximo.

### Conversar

```text
[DIAGNOSTICO | ACHADO | CONTESTA | ACEITA | PRONTO | MUDA-PLANO] <id> plano v<N>
Onde: arquivo:linha
Evidência: comando e saída, ou caminho de execução
Pede: o que o colega deve fazer
```

1. Investigador manda `DIAGNOSTICO` ao contestador, que tenta derrubar. Os dois trocam evidência até concordar ou fechar em disputa. Assuntos prontos ao mesmo tempo vão num envio só.
2. Com a causa confirmada, o implementador faz um passo por vez, com teste que falha antes, e manda `PRONTO` ao contestador e ao revisor.
3. Eles respondem direto ao implementador. Ele corrige ou rebate com evidência.
4. Discordância que não fecha em três idas e voltas: a sessão principal decide pela evidência e segue. Correção que falha de novo segue a escalada de modelos.

Agente sem terminal avisa, e a sessão principal roda o comando para ele.

### Mudar o plano

Qualquer agente manda `MUDA-PLANO` quando o código contradiz o plano. A sessão principal confere a evidência, manda parar o passo afetado, reescreve o plano com número novo e envia a todos. O implementador responde `ACEITA` com a versão nova antes de editar de novo, e `PRONTO` de versão antiga volta sem avaliação. Pergunte ao usuário só se mudar contrato público, schema, escopo pedido ou dado de produção.

### Fechar

Turno encerrado não é trabalho concluído. Feche quando cada id estiver aceito, refutado ou em disputa e todo `PRONTO` tiver resposta; o que estiver sem resposta, cobre uma vez de quem deve. Releia o diff e rode os testes você mesmo. Relate: o que mudou, o que a conversa entre os agentes alterou no diagnóstico ou no plano, testes rodados, passos que subiram de modelo e o que ficou sem verificar.

## Examples

- "O cupom falha na segunda tentativa" com causa incerta → investigador, contestador e implementador.
- "Adicione autenticação por token na API" → planejador, implementador, contestador e `ecc:security-reviewer`.
- "Corrija o texto deste botão" → direto, sem equipe.

## Nunca

Registrar mensagem que não aconteceu; dois agentes editando o mesmo arquivo; tratar concordância como evidência; commitar ou publicar sem pedido; criar hook, gate ou arquivo de estado.
