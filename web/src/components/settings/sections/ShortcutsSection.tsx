// Atalhos de teclado (referência). Só lista atalhos que existem no app.

const MAC = typeof navigator !== "undefined" && /Mac|iP(hone|ad|od)/.test(navigator.platform);
const MOD = MAC ? "⌘" : "Ctrl";

const GROUPS: { title: string; items: { keys: string[]; label: string }[] }[] = [
  {
    title: "Navegação",
    items: [
      { keys: [MOD, "K"], label: "Abrir a paleta de comandos" },
      { keys: ["Esc"], label: "Fechar diálogo ou paleta" },
      { keys: ["↑", "↓"], label: "Mover na paleta" },
      { keys: ["Enter"], label: "Confirmar item da paleta" },
    ],
  },
  {
    title: "Chat",
    items: [
      { keys: ["Enter"], label: "Enviar mensagem" },
      { keys: ["Shift", "Enter"], label: "Nova linha" },
    ],
  },
  {
    title: "Barra lateral",
    items: [{ keys: ["←", "→"], label: "Redimensionar (com o divisor em foco)" }],
  },
];

export function ShortcutsSection() {
  return (
    <section className="settings-section">
      <h3>Atalhos de teclado</h3>
      {GROUPS.map((g) => (
        <div key={g.title} className="set-kbd-group">
          <h4>{g.title}</h4>
          {g.items.map((it) => (
            <div key={it.label} className="set-kbd-row">
              <span>{it.label}</span>
              <span className="set-kbd-keys">{it.keys.map((k) => <kbd key={k}>{k}</kbd>)}</span>
            </div>
          ))}
        </div>
      ))}
    </section>
  );
}
