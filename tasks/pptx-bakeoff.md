# Bake-off PPTX (fase 0)

Escopo: 3 briefings em pt-BR (executivo, dados, técnico), marca fictícia "acme".
Candidatos: **A** = skill atual (pptxgenjs à mão, só deck executivo), **B** = siril9/presentation-skill padrão,
**C** = siril9 com preset da marca acme, **D** = hands-on-deck (lint) sobre A, B e C.
SHAs: siril9 `efd899c`, hands-on-deck `a24b996`. Tudo rodou em scratchpad; nada mudou no repo.
Arquivos: `/private/tmp/claude-501/s/291734895852/scratchpad/bakeoff/work/{A,B,C}/`.

## Resultado objetivo (deck executivo, 7 slides)
| Métrica | A (à mão) | B (siril9) | C (siril9+marca) |
|---|---|---|---|
| Gráfico / tabela nativos | 1 / 1 | 1 / 1 | 1 / 1 |
| Caixas de texto de enchimento ("Key readout", "TABLE INDEX", "Detail 1:") | **0** | 8 | 8 |
| Achados do hands-on-deck | 3 | 31 | 29 |
| Fonte mínima / mediana | 9 / 15 pt | 9 / 16 pt | 9 / 16 pt |
| Rebuild idêntico (hash do XML) | sim | não testado | não testado |
| Logo da marca no deck | não | não | **não** |
| Cores e fonte da marca | sim | não | sim |

Data e tech: só B e C (A não foi feito). Data: 2 gráficos + 1 tabela; tech: 0 gráficos + 1 tabela; 8 e 8 achados de lint.

## O que vimos
1. **O motor não é o diferencial; o gosto e o QA são.** O deck A, escrito com cuidado em ~100 linhas de pptxgenjs,
   ficou visualmente melhor que B e C: sem texto inventado, cartões e tabela limpos.
   Ressalva honesta: eu o escrevi com atenção total e com a marca nas mãos. O que o SKILL atual produz hoje, sem
   ferramentas de QA e com instruções como "bold aesthetic", é outra coisa. Isso é o que precisa ser consertado.
2. **siril9**: bom sistema de tokens e papéis de slide, mas (a) injeta texto de enchimento em todo slide de
   gráfico/tabela/decisão e o próprio QA dele não pega; (b) rejeita números em pt-BR ("R$ 14,1 mi", "1,7%") no pré-voo;
   (c) trocar a marca exige editar 3 registros (`design_tokens`, `preflight`, presets JS) e não há logo;
   (d) renderer monolítico de 462 KB, repo de 95 MB. Copiar **conceitos**, não código.
3. **hands-on-deck**: a geometria é confiável (achou o que existe) e o `fix`/`diff`/`inspect` valem a pena, mas
   faz ruído: 21 dos 31 achados do B são o trilho decorativo que sangra de propósito para fora do slide.
   Não tem nenhuma checagem semântica.
4. **Nenhuma ferramenta pegou** o que se vê a olho: texto de enchimento, "R$ 14,1 mi" quebrando linha no cartão
   do A, e ~45% do slide vazio. O nosso lint precisa dessas três regras.

## Decisão: o que levar
| Fonte | Levar |
|---|---|
| Deck A (abordagem) | Layouts próprios em pptxgenjs, lendo tokens do `brand-kit`; logo no master. É a base visual. |
| siril9 | Outline declarativo (JSON) com **papéis** de slide; tokens/escala tipográfica; limites 24/13/11/7.5 pt; "corrija a fonte e rebuild". |
| hands-on-deck | Lint de geometria + quase-alinhamento; `fix` com piso de legibilidade; `diff`; erros que ensinam. **Com exceção** para formas decorativas (prefixo de nome). |
| codex-ppt / ppt-master | 12 arquétipos, título = conclusão, orçamento de texto, narrativa antes do layout. |
| Nosso, novo | Lint semântico: texto de enchimento/placeholder, número que quebra linha, área vazia > 40%, logo ausente quando a marca tem. Suporte a números pt-BR. |

## Mudanças no plano
- Fase 1 passa a partir do deck A: transformar aquele script em `build_deck.mjs` + layouts parametrizados pelo outline.
- Fase 1 ganha as regras semânticas acima (não estavam no plano).
- Não instalar nem vendorizar siril9 nem hands-on-deck (confirmado).

## Não verificado
- Deck A só no briefing executivo; rebuild de B/C; renderização no PowerPoint real (só LibreOffice).

## Fase 1 — entregue (aprovada em 2026-12-15)
`core/skills/rich-pptx-design/`: `build_deck.mjs` (outline + marca → pptx, mestres com logo/rodapé/nº, 9 layouts,
validação com erros que ensinam, build determinístico), `deck_lint.py` (geometria + semântica, mede com a fonte da marca),
`deck_render.py` (render + zoom), `schema/outline.schema.json`, `references/example-outline.json`, SKILL.md novo (~1,6k tokens),
`THIRD_PARTY_NOTICES.md`. Testes: `core/tests/test_pptx_lint.py` (14), `test_pptx_builder.py` (6).

Os 3 briefings do bake-off reconstruídos com o builder novo (marca acme): exec, data e tech, todos com 0 erros e 0 avisos
no lint, sem texto de enchimento, logo no mestre, diagrama do `diagram-maker` encaixado com alt.
Defeitos que o lint ou a revisão visual acharam no próprio builder e foram corrigidos: título de cartão quebrando em
2 linhas, tabela com margem em unidade errada, diagrama deformado, KPIs com tamanhos diferentes, rótulos sobrepostos em gráfico de linha.

Limites conhecidos: texto médio por heurística no builder (o lint confere de fato); marcas sem Georgia/Calibri instaladas
caem em medida aproximada (avisado no lint); só PNG/JPEG; fase 2 (mais arquétipos, taste.md/narrative.md) e 3 (editar/rebrandar) pendentes.

## Fase 2 — entregue
15 layouts (novos: agenda, big_stat, process, quote, split, closing), `references/{layouts,narrative,taste}.md`,
`example-outline-pitch.json` + imagem de exemplo, schema atualizado. O lint achou 4 defeitos meus nos layouts novos
(imagem `cover` com dimensões invertidas, fonte do título do split, rodapé coberto, aspas sobrepostas), todos corrigidos.

## Fase 3 — entregue
`scripts/deck_edit.py`: inspect, colors, set-text, swap-image, replace-color, rebrand (cores, fontes, logo; avisa se o logo antigo
fica), apply (tudo ou nada), diff, fix (cresce a caixa, senão reduz a fonte até o piso; re-mede; RESÍDUO e exit 2 para o que não dá).
Testes: `core/tests/test_pptx_edit.py` (9). Verificado visualmente: rebrand acme -> cliente2 (cores, fontes e gráfico trocados).

## Fase 4 — integração
Dependências de sistema já estavam no manifesto (node, pptxgenjs, soffice, pdftoppm); `python-pptx` vem do requirements.txt da skill.
Prerequisitos do SKILL.md usam `soffice --version` (executa o binário, pega o shim quebrado). diagram-maker aponta para o fluxo novo.
Suíte relacionada: 99 testes passando (com python-pptx, Pillow, python-docx, openpyxl).
