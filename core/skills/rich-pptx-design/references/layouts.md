# Catálogo de layouts

Escolha pelo **trabalho do slide**. Limites são validados pelo build; o lint cobre o resto.
Todo slide de conteúdo exige `title` (a conclusão). Campos entre [colchetes] são opcionais.

| Layout | Trabalho | Campos | Limites / quando NÃO usar |
|---|---|---|---|
| `cover` | abrir | title, [subtitle, meta] | título ≤ 2 linhas |
| `agenda` | mapa da fala; repetir entre capítulos com `active` (índice) | items[{heading,[text]}] | 3–6 itens; não use em deck ≤ 6 slides |
| `section` | virar de capítulo | title, [number, subtitle] | ≤ 1 a cada 4 slides |
| `kpis` | 2–4 números-chave | items[{value,label,[delta,bad]}], [takeaway] | `value` curto (≤ 12 car.); unidade vai no label |
| `big_stat` | UM número que carrega o argumento | value, label, text, [source] | um por deck, no máximo dois; não use se houver comparação (use `kpis`/`chart`) |
| `chart` | tendência/comparação visual | chart{type,series,[format,horizontal]}, takeaway[título,…detalhe] | bar/line/pie/doughnut; pizza só ≤ 5 partes somando 100% |
| `cards` / `two_col` | 2–4 pontos paralelos, antes/depois, prós/contras | items[{heading, bullets≤4 \| text}], [takeaway] | itens de peso igual; se há ordem, use `process`/`timeline` |
| `table` | comparar opções em ≤ 4 atributos | columns, rows (≤ 8), [note] | > 8 linhas: filtre ou mova para anexo |
| `timeline` | marcos no tempo | items[{when,heading,text}] 3–5, [takeaway] | sem datas, use `process` |
| `process` | sequência de passos ou fluxo | items[{heading,text}] 3–4, [takeaway] | para arquitetura complexa use `diagram-maker` + `bullets`/imagem |
| `callout` | a recomendação / frase-chave | claim, bullets ≤ 4 | um por deck costuma bastar (o slide da decisão) |
| `quote` | prova de terceiros | quote, author, [role] | citação real e atribuível; nunca invente depoimento |
| `split` | imagem + argumento curto, meia-sangria | image{path,alt,[fit]}, bullets≤4 \| text | exige imagem boa (foto/ilustração); sem imagem use `bullets` |
| `bullets` | ≤ 5 pontos curtos, imagem opcional | bullets, [image, note] | é o fallback; nunca 3 seguidos; diagrama largo vai abaixo do texto sozinho |
| `closing` | fechar com a decisão/contato | title, [subtitle, bullets≤4, meta] | último slide |

## Orçamento de texto (por slide)
~700 caracteres no máximo (o lint avisa). Referência: bullet ≤ 90 car.; card ≤ 120; takeaway ≤ 110; claim ≤ 80.

## Imagens
PNG ou JPEG, sempre com `alt` descritivo (o lint rejeita alt vazio ou nome de arquivo). `split` recorta (`cover`);
nos demais, a imagem cabe inteira (`contain`) sem deformar. Diagramas: gere PNG com `diagram-maker`.

## Exemplos
`example-outline.json` (decisão/resultados) e `example-outline-pitch.json` (agenda, big_stat, process, split, quote, closing).
