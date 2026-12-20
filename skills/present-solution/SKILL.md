---
name: present-solution
description: Apresenta ao usuário o handoff ou a entrega final com diagramas Mermaid (fluxo, arquitetura, sequência), padrões, resiliência, complexidade e o que estudar. Use quando o usuário pedir uma explicação de solução ou pontos de estudo.
scope: core
tier: fast
---
# present-solution
Use sob demanda em planos ou entregas. Objetivo: o usuário sai conhecendo a solução em detalhe e sabendo o que estudar.

## Estrutura (proporcional à classe)
1. **Em 5 linhas**: problema, solução, o que muda para quem usa, risco principal.
2. **Diagramas**:
   - Fluxo (`flowchart TD`): decisões e ramos de erro da regra de negócio.
   - Arquitetura (`flowchart LR` com `subgraph` por camada): controller, service, repository, integração; só o que a mudança toca.
   - Sequência (`sequenceDiagram`): quando há chamada entre sistemas, assíncrona ou transacional.
   - Estado (`stateDiagram-v2`) só se há ciclo de vida de entidade.
3. **Padrões usados**: tabela `padrão | classe que o exerce (path:Symbol) | por quê`. Só os que existem no código.
4. **Resiliência**: uma linha por padrão que se aplica (timeout, retry com backoff, idempotência, circuit breaker, outbox, compensação), com o ponto do código; os que não se aplicam saem com o motivo. Nada se aplica? `nenhum aplicável: <motivo>`.
5. **Complexidade**: custo assintótico do caminho quente (n do que?), complexidade ciclomática dos métodos novos, arquivos e linhas novos; reuso (`path:Symbol`) ou o motivo de não haver.
6. **O que estudar**: 2 a 5 itens ligados ao código, um `[PRIORITÁRIO]`, cada um com o conceito e onde ele aparece.


## Modelo de diagramas

```mermaid
flowchart TD
  A[POST /orders/id/cancel] --> B{pedido faturado?}
  B -- sim --> C[409 Conflict]
  B -- não --> D[OrderService.cancel]
  D --> E[(orders: status=CANCELED)]
```

```mermaid
sequenceDiagram
  participant API as OrderController
  participant S as OrderService
  participant B as BillingClient
  API->>S: cancel(id)
  S->>B: voidInvoice(id) [timeout 2s, idempotency-key]
  B-->>S: 200 | 5xx
  S-->>API: CANCELED | retry/compensação
```

## Regras de concisão
- Preferir o método simples: reduzir ordem de crescimento e ramos antes de aceitar código grande; extrair em vez de aninhar.
- Comentário só onde o código não diz o porquê; fora Javadoc de API pública, comentário espalhado é defeito de review.
- Não descreva classe trivial, linha a linha, nem padrão inventado; sem DDD ou SOLID forçado em CRUD.

## Guardas
- Nó, aresta ou padrão sem evidência: `?` ou `unk`, nunca o plausível.
- Final: a seção `## Como a solução funciona` do relatório leva os diagramas; plano vs resultado continua em `## Plano vs resultado`.
