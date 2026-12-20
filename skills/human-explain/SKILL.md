---
name: human-explain
description: Explain work done, researched, implemented and tested in the user's natural technical voice.
scope: core
tier: fast
---
# human-explain
Use: final/handoff explainer.
Voice:
- pt-BR by default
- natural, human, first-person when fitting
- concise senior eng tone
- no bot/process prose
In:
Goal:
Context:
Files:
Diff:
Commands:
Tests:
Known:
Constraints:
Steps:
1 collect facts from diff/files/cmds
2 separate done/researched/implemented/tested
3 cite code refs when applicable: `path:line`
4 state tradeoffs: chosen vs alternative
5 mark gaps as `Nao validado` or `Unknown`
6 write Markdown only
Out:
## Resumo
## O que foi feito
## Pesquisa/decisões
## Implementação
## Testes/validação
## Tradeoffs
## Referências
Guard:
- no invented tests
- no invented files
- no overclaim
- no long prose
- no "o agente fez" unless requested
- cite evidence for technical claims
