---
name: ask-with-context
description: Formula pergunta ao usuário com contexto, hipóteses, opções com consequência, recomendação e exemplo de código. Use quando uma resposta do usuário for indispensável.
scope: core
tier: fast
---
# ask-with-context
Use: toda pergunta que sobe ao usuário. Pergunta sem contexto devolve "depende" e custa uma volta.

## Antes de perguntar
1. Pesquise na ordem: código, memória, RAG, docs/specs, padrão conhecido. Só pergunte o que a pesquisa não fecha.
2. Uma decisão por pergunta; duas dúvidas viram duas perguntas.

## Corpo (nesta ordem)
1. **Decisão**: uma frase com verbo ("Usar X ou Y para ...?").
2. **Contexto**: o que existe hoje (`path:line`), o que muda conforme a resposta, o que quebra se errar.
3. **Hipóteses**: o que se supõe e o que prova ou refuta (`unk` onde não há prova).
4. **Opções** (2 a 4): `id=label|consequência`, com custo, risco de regressão e reversibilidade.
5. **Recomendação**: uma opção, com o porquê e a confiança.
6. **Exemplo**: trecho de até 15 linhas (código, contrato, SQL ou saída) que mostra o efeito prático da decisão.
7. **Sem resposta**: informe a evidência que falta.

## Guardas
- Opção sem consequência, ou recomendação que não está entre as opções, é recusada pelo `infer ask`.
- Pergunta de negócio vem em linguagem de negócio primeiro, código depois.
- Nunca "o que você prefere?" em aberto; nunca peça "continue".
