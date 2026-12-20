---
name: revisao-minuciosa
description: "Revisão minuciosa em equipe: revisores com lentes diferentes, um contestador e um corretor trocam mensagens diretas, refutam diagnósticos, corrigem e mudam o plano quando a evidência contradiz a causa suposta. Use quando o usuário pedir revisão minuciosa, criteriosa, adversarial ou 'avalie tudo' sobre diff, PR, plano, skill ou configuração, ou quando um diagnóstico precisar ser contestado antes de virar correção. Para um diff pequeno e comum, use ecc:code-review (no Codex, /review)."
argument-hint: "[diff | PR | caminho | plano] [corrigir] [codex]"
metadata:
  origin: personal
---

# Revisão minuciosa

O `santa-method` e o `orch-review` do ECC isolam os revisores e devolvem um veredito. Aqui os agentes conversam: quem acha defende, quem contesta tenta derrubar, quem corrige devolve para nova contestação.

## When to Activate

- Pedido de revisão minuciosa, criteriosa ou adversarial de diff, PR, plano, skill ou configuração.
- Há um plano ou uma causa suposta, e errar o diagnóstico sai caro.

Diff de poucas linhas sem risco: use `ecc:code-review` (no Codex, `/review`) e diga isso em uma linha.

## How It Works

### 1. Montar o dossiê

Reúna pedido original, plano ou causa suposta (se houver), diff ou caminhos, comando de teste e regras do projeto. Passe caminhos, não o conteúdo inteiro. Sem `corrigir` no pedido, ninguém edita.

### 2. Escolher as lentes

De 2 a 3 revisores, cada um com uma lente que o alvo justifique. Esse é o orçamento, junto com o contestador e o corretor: ao chegar nele, feche com o que tem e diga o que ficou sem revisar. A lente é um agente do ECC, lido de `~/.harness/vendor/ecc/agents/<lente>.md`:

| Alvo | Lentes |
|---|---|
| Código | revisor da linguagem (`java-reviewer`, `python-reviewer`, `typescript-reviewer`) + `silent-failure-hunter` |
| Entrada de usuário, auth, dados, segredo | some `security-reviewer` |
| SQL ou migração | some `database-reviewer` |
| Testes fracos ou ausentes | some `pr-test-analyzer` |
| Plano, skill ou configuração | `architect` + `code-explorer` (o que está escrito bate com o que existe?) |

Se o projeto tiver uma skill própria de revisão, some essa skill.

### 3. Abrir a equipe

Os tipos são `equipe-contestador`, `equipe-corretor` (só com `corrigir`) e os revisores. No Claude, o revisor pode ser o próprio agente do ECC (`ecc:<lente>`), que conversa depois do ajuste feito por `~/.harness/bin/instalar`. Se ele disser que não tem `SendMessage`, use `equipe-revisor` nesta sessão e diga no relatório que falta rodar esse script; não o rode durante a revisão. No Codex, use `equipe-revisor` com a lente.

**Claude Code**
1. Abra todos em segundo plano (`run_in_background: true`), senão não conversam. Abra o contestador primeiro e guarde o id. Ele encerra o turno e acorda quando chega mensagem.
2. Abra os revisores em paralelo, com a lente e o id do contestador no prompt.
3. Com `corrigir`, abra o corretor no primeiro achado confirmado, com o achado e o id do contestador no prompt, e mande o id dele ao contestador. Se a ferramenta `Agent` aceitar `name`, use o nome no lugar do id.

**Codex**
1. Abra os mesmos papéis, na mesma ordem, com `spawn_agent`; eles se acham por `list_agents`. Se houver recusa por limite de simultâneos, espere um terminar.
2. `send_message` entrega a quem está ativo. Para acordar quem já terminou, use `followup_task`.

O modelo de cada papel já vem definido: revisores e contestador no modelo forte, corretor no barato. Se o contestador devolver duas vezes a mesma correção, siga a escalada da skill `equipe`.

### 4. Conversar

Cada assunto segue esta forma. Os que estão prontos ao mesmo tempo vão num envio só, porque cada mensagem acorda o colega e custa:

```text
[ACHADO | CONTESTA | ACEITA | PRONTO | MUDA-PLANO] <id> plano v<N>
Onde: arquivo:linha
Evidência: comando e saída, ou o caminho de execução
Pede: o que o colega deve fazer
```

O id leva a lente (`java-1`, `seguranca-2`), para dois revisores não usarem o mesmo.

- Revisor manda `ACHADO` ao contestador, sem passar pela sessão principal.
- Contestador tenta reproduzir ou derrubar e responde ao revisor. Também aponta o que faltou.
- Achado confirmado vai do contestador ao corretor. O `PRONTO` volta ao contestador, que roda o teste de novo e procura efeito colateral.
- Agente sem permissão de terminal avisa na primeira mensagem. A sessão principal roda os comandos e devolve a saída, e o relatório diz quem executou o quê.
- Três idas e voltas sem acordo: o achado sai como "em disputa", com a evidência dos dois lados. O resto continua.

### 5. Mudar o plano

Qualquer agente que encontre evidência contra o plano manda `MUDA-PLANO` ao contestador e à sessão principal. Se o contestador confirmar, a sessão principal:

1. manda o corretor parar o passo afetado;
2. reescreve o plano com número novo, com a causa descartada, a evidência e os passos novos;
3. envia a nova versão a todos. O corretor responde `ACEITA` com ela antes de editar de novo, e `PRONTO` de versão antiga volta sem avaliação.

Só pergunte ao usuário se a mudança alterar contrato público, schema, escopo pedido ou dado de produção.

### 6. Segunda opinião do Codex

Com `codex` no pedido, ou quando um achado grave ficar em disputa. Leve só os pontos em disputa, a um agente único: uma revisão em equipe dentro do Codex já consumiu mais de metade da cota de 5 horas. Equipe lá, só se o usuário pedir. A conversa continua na mesma thread:

```bash
codex exec --json -s read-only "<achado, evidência e pergunta>" </dev/null   # guarde o thread_id
codex exec -s read-only resume <thread_id> --json "<contestação>" </dev/null
```

A resposta entra como mais uma contestação, não como veredito.

### 7. Fechar

Turno encerrado não é trabalho concluído. Feche quando cada id estiver confirmado, refutado ou em disputa e todo `PRONTO` tiver resposta; o que faltar, cobre uma vez de quem deve. Reabra você mesmo os arquivos dos achados graves e rode os testes antes de relatar.

```text
Resultado: aprovado | precisa de correção | corrigido
Confirmados: gravidade, arquivo:linha, efeito, evidência, situação
Refutados: o que parecia defeito e por que não é
Em disputa: os dois lados
Plano: o que mudou e por quê
Não verificado: o que faltou e como verificar
```

## Examples

- `/revisao-minuciosa diff` → três agentes revisam o diff e devolvem achados já contestados, sem editar.
- `/revisao-minuciosa PLANO.md corrigir` → a causa do plano é contestada, o plano muda se estiver errado e a correção sai com teste.
- `/revisao-minuciosa 123 codex` → revisa o PR e leva ao Codex o que ficou em disputa.

## Nunca

Registrar mensagem que não aconteceu; contar concordância como evidência; commitar, enviar ou publicar sem pedido; criar hook, gate ou arquivo de estado.
