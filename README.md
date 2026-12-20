# ai-harness

Harness para Claude Code e Codex: skills e agents genéricos em português, com o [ECC](https://github.com/affaan-m/ECC) como submódulo e um instalador que simula antes de mudar qualquer coisa.

## Instalar

Precisa de `git` e Python 3.9 ou mais novo. `node` e `npm` são recomendados. Claude Code e Codex são opcionais, e o instalador configura os que encontrar.

```bash
git clone --recurse-submodules https://github.com/leonardorodriguesds/ai-harness.git ~/.harness
~/.harness/bin/instalar            # simula, não escreve nada
~/.harness/bin/instalar --apply    # instala, com backup
~/.harness/bin/instalar --check    # confere a instalação
~/.harness/bin/instalar --desfazer # volta ao que havia antes
```

Esqueceu o `--recurse-submodules`? Rode `git submodule update --init` dentro de `~/.harness`.

Depois abra uma sessão nova. No Codex, aprove os hooks em `/hooks`: ele confia por hash, e o instalador não aprova por você.

## Overlay privado

Skills de projeto ficam em outro repositório, ao lado deste:

```bash
~/.harness/bin/instalar --overlay ~/.harness-privado --apply
```

O overlay pode ter `skills/`, `agents/claude/`, `project-skills/`, `instrucoes.md`, `claude-settings.json`, `papeis.json` e `harness.json`:

```json
{
  "skills_de_projeto_globais": false,
  "projetos": [{"nome": "Loja", "checkout": "~/dev/loja", "skills": ["loja-testes"]}]
}
```

## Modelo por papel

Modelo caro pensa, planeja e revisa; modelo barato implementa. A divisão fica em [`modelos/papeis.json`](modelos/papeis.json) e vale para os dois clientes:

| Papel | Claude Code | Codex |
|---|---|---|
| pensar, revisar | Opus | GPT-6.3 Astra |
| investigar | Sonnet | GPT-6.2 Sol |
| implementar | Sonnet | GPT-6 Luna |
| varrer | Haiku | GPT-6 Luna |

Para mudar, edite a tabela e rode `instalar --apply`. Um `papeis.json` no overlay complementa e prevalece. O modelo da sua sessão não é alterado.

```bash
~/.harness/bin/modelos      # papel e modelo de cada agent
~/.harness/bin/modelos uso  # consumo da última sessão, por papel
```

## Atualizar o ECC

```bash
~/.harness/bin/ecc-atualizar            # compara a versão instalada com a última release
~/.harness/bin/ecc-atualizar --apply    # atualiza; se algo falhar, volta sozinho
~/.harness/bin/ecc-atualizar --voltar   # volta à versão anterior, sem rede
```

O submódulo `vendor/ecc` nunca é alterado. O ajuste que permite aos agents do ECC trocar mensagens entra numa cópia em `build/`, fora do git. Depois de atualizar, faça commit do novo ponteiro do submódulo.

## Limite conhecido

Se `settings.json` ou `config.toml` for um link e você apontá-lo para outro arquivo depois da instalação, o `--desfazer` age no arquivo novo. Rode `instalar --desfazer` antes de trocar o link.

## O que há aqui

| Pasta | Conteúdo |
|---|---|
| `skills/` | `equipe`, `revisao-minuciosa`, `aprendizado-guiado`, `present-solution`, `human-explain`, `ask-with-context`, `mensagem-de-negocio`, `doc-code` |
| `agents/claude/` | contestador, corretor, revisor, mentor, troubleshooter de Java e arquiteto de agents; a versão do Codex é gerada |
| `bin/` | instalador, atualizador, `modelos` (papéis e consumo), `ecc-conversa` (grafo da conversa entre agents) e hooks opcionais do RTK |
| `vendor/ecc` | ECC, numa release fixa |

## Testes

```bash
python3 -m unittest discover -s tests
```

## Licença

MIT. O ECC também é MIT; veja `NOTICE`.
