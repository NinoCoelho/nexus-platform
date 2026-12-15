/** Palavras vivas do chat: o que o agente "está fazendo", em tom leve.
 *
 * Nada aqui mostra modelo, provedor ou custo — só como o pedido foi lido
 * (`routing_hint`) e palavras que variam para o usuário sentir que há trabalho
 * acontecendo. Listas por ferramenta; a primeira que casar com o nome vence. */

export type RoutingHint = { tier?: string | null; domain?: string | null };

const THINKING = [
  "Pensando", "Matutando", "Ruminando", "Cogitando", "Destrinchando",
  "Conectando os pontos", "Alinhando as ideias", "Fazendo as contas",
  "Mexendo os pauzinhos", "Consultando meus neurônios",
];
const WRITING = ["Escrevendo", "Burilando as frases", "Costurando a resposta", "Dando o acabamento"];
const DIGESTING = ["Lendo as entrelinhas", "Juntando as peças", "Separando o joio do trigo", "Digerindo o resultado"];

/** Casa por trecho do nome da ferramenta (minúsculo). */
const TOOL_WORDS: [RegExp, string[]][] = [
  [/terminal|shell|bash/, ["Metendo a mão no terminal", "Pedindo licença ao shell", "Rodando uns comandos", "Cruzando os dedos pro exit 0"]],
  [/http|fetch|web|api/, ["Batendo na porta da API", "Pedindo ao servidor com educação", "Pescando dados na rede", "Esperando o servidor acordar"]],
  [/vault_(write|edit|append|move)|write|save/, ["Guardando com carinho no vault", "Arrumando a estante", "Etiquetando a nota"]],
  [/vault|file|read|zip/, ["Folheando o vault", "Revirando as gavetas", "Procurando aquela nota", "Desempoeirando arquivos"]],
  [/history_recall|recall/, ["Vasculhando conversas antigas", "Puxando o fio da memória"]],
  [/memory/, ["Cutucando a memória", "Lembrando onde deixei"]],
  [/kanban|card/, ["Mexendo nos post-its", "Arrastando cartões"]],
  [/calendar|heartbeat|schedule/, ["Consultando a agenda", "Procurando um espaço no calendário"]],
  [/datatable|csv|data_table|sql/, ["Contando linhas", "Alinhando colunas", "Conversando com a planilha"]],
  [/visual|dashboard|widget|chart|show_/, ["Desenhando uns gráficos", "Passando o lápis nos eixos"]],
  [/skill/, ["Consultando o manual", "Folheando o livro de receitas"]],
  [/page|browser|chrome/, ["Espiando a página", "Dando uma olhada no navegador"]],
  [/ocr|image|vision/, ["Decifrando a letra", "Apurando a vista"]],
  [/ask_user/, ["Esperando você"]],
  [/delegate|subagent|dispatch/, ["Chamando reforços", "Passando a bola"]],
];

export function toolWords(name: string): string[] {
  const n = name.toLowerCase();
  for (const [re, words] of TOOL_WORDS) if (re.test(n)) return words;
  return [`Executando ${name}`, "Fazendo a mágica acontecer", "Mexendo uns pauzinhos"];
}
export const thinkingWords = () => THINKING;
export const writingWords = () => WRITING;
export const digestingWords = () => DIGESTING;

const DOMAIN: Record<string, string> = {
  coding: "código", reasoning: "análise", writing: "texto", general: "conversa",
};
const TIER: Record<string, string> = {
  simple: "algo rápido", medium: "de médio porte", complex: "um trabalho elaborado", advanced: "um desafio de peso",
};

/** Como o pedido foi lido, em linguagem de gente. Vazio se não houve dica. */
export function hintText(h: RoutingHint | null | undefined): string {
  if (!h || (!h.tier && !h.domain)) return "";
  const d = h.domain ? DOMAIN[h.domain] : "";
  const t = h.tier ? TIER[h.tier] : "";
  if (d && t) return `Entendi: ${d} — ${t}`;
  return d ? `Entendi: ${d}` : t ? `Entendi: ${t}` : "";
}
