# Gosto: o que faz parecer feito por designer

## Recuse os três visuais padrão de IA
1. Barra azul + título + bullets em todo slide.
2. Fundo escuro com neon/gradiente.
3. Creme + terracota "editorial" genérico.
O visual vem da **marca** (brand-kit). Não invente paleta nem fonte; variar é papel do layout, não da cor.

## Hierarquia
- Uma coisa domina cada slide (o número, o gráfico, a frase). O resto é apoio.
- Título 24–28 pt, corpo 14–20 pt, legenda ≥ 9 pt. Se precisa de menos que isso, o slide tem texto demais.
- Cor de destaque (accent) em < 10% da área: um número, uma barra, um marcador. Não pinte tudo.
- Alinhe à mesma borda esquerda; mesma margem em todos os slides.

## Espaço
- Conteúdo ocupa a área útil (da altura do título até o rodapé). Metade vazia embaixo parece erro; metade vazia por escolha parece luxo só quando o conteúdo é grande (big_stat, quote).
- Cartões preenchem o que contêm: se sobra espaço, aumente a fonte ou adicione o `takeaway`, não estique a caixa.

## Texto
- Frases curtas como se fala. Sem "Principais insights:" nem rótulos de enchimento.
- Números em pt-BR: `R$ 14,1 mi`, `1,7%`, `+3 p.p.`, espaço antes de unidade; mesma casa decimal na coluna.
- Delta com sinal explícito (`+18%`, `−0,4 p.p.`) e `bad: true` quando o sentido for negativo.
- Sem centralizar parágrafos; centralize só números e rótulos curtos.

## Gráficos e tabelas
- Uma série = uma cor. Várias séries = paleta da marca em ordem. Rótulos diretos em vez de legenda quando possível.
- Gráfico sempre com `takeaway` dizendo o que olhar. Barra para comparar, linha para tempo, pizza só até 5 partes.
- Tabela: coluna de texto à esquerda, números à direita, ≤ 4 colunas, destaque a linha recomendada no título/takeaway.

## Imagem
- Fotos/ilustrações com propósito (prova, contexto, emoção). Nada de clip-art. Diagramas na paleta da marca.
- `alt` descritivo sempre.

## Depois de gerar
Rode o lint, **olhe** o contact sheet e pergunte: o título de cada slide é uma conclusão? Há um elemento dominante? O ritmo varia?
