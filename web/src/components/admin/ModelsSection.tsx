// Modelos do deployment — toolbar (busca + novo), tabela clicável e diálogo
// de criação/edição. Nenhuma edição inline: a linha inteira abre o diálogo.
//
// Erros de carregamento/ação viram banner LOCAL da seção (nada de toast
// global) e o vazio oferece a ação "Novo modelo".

import { useEffect, useMemo, useState } from "react";
import { Badge, EmptyState } from "../ui";
import { Button } from "../Button";
import { ModelDialog } from "./ModelDialog";
import { describeModelError, listAdminModels, type ModelRow } from "../../apiModels";
import "../../styles/models.css";

/** US$/Mtok sem zeros à direita (0 → "$0", 3 → "$3", 2.5 → "$2.5"). */
function fmtPrice(n: number): string {
  return `$${Number(n.toFixed(4))}`;
}

export default function ModelsSection() {
  const [models, setModels] = useState<ModelRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  // null = fechado; "new" = criação; ModelRow = edição.
  const [dialog, setDialog] = useState<ModelRow | "new" | null>(null);

  const refresh = useMemo(
    () => async () => {
      try {
        setModels(await listAdminModels());
        setError("");
      } catch (e) {
        setError(describeModelError(e));
      } finally {
        setLoading(false);
      }
    },
    [],
  );
  useEffect(() => {
    void refresh();
  }, [refresh]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return models;
    return models.filter((m) => m.name.toLowerCase().includes(q));
  }, [models, search]);

  const openRow = (m: ModelRow) => setDialog(m);

  return (
    <section className="wide">
      <h2>Modelos</h2>
      <p className="muted">
        Catálogo do deployment. Clique numa linha para editar — desabilitar ou
        excluir o default ativo falha: promova outro modelo primeiro. Modelos
        com provedor herdam base URL e chave dele.
      </p>

      {error && <div className="banner">{error}</div>}

      <div className="models-toolbar">
        <input
          type="search"
          placeholder="Buscar por nome…"
          aria-label="Buscar modelo por nome"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <span className="models-toolbar-spacer" />
        <Button variant="primary" size="compact" onClick={() => setDialog("new")}>
          Novo modelo
        </Button>
      </div>

      {loading ? (
        <p className="muted">carregando modelos…</p>
      ) : filtered.length === 0 && models.length === 0 ? (
        <EmptyState
          message="nenhum modelo ainda"
          action={{ label: "Novo modelo", onClick: () => setDialog("new") }}
        />
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>Nome</th>
              <th>Provedor</th>
              <th>Upstream (base_url)</th>
              <th className="num">Preço in/out</th>
              <th>Default</th>
              <th>Estado</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((m) => (
              <tr
                key={m.name}
                className="row-link"
                tabIndex={0}
                role="button"
                aria-label={`Abrir modelo ${m.name}`}
                onClick={() => openRow(m)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    openRow(m);
                  }
                }}
              >
                <td>
                  <strong>{m.name}</strong>
                </td>
                <td className="muted">{m.provider_name ?? "—"}</td>
                <td className="muted">
                  {m.upstream_model} · {m.base_url}
                </td>
                <td className="num">
                  {fmtPrice(m.input_price)} / {fmtPrice(m.output_price)}
                </td>
                <td>{m.is_default ? <Badge tone="accent">default</Badge> : <span className="muted">—</span>}</td>
                <td>
                  {m.enabled ? (
                    <Badge tone="success">ativo</Badge>
                  ) : (
                    <Badge tone="warning">desabilitado</Badge>
                  )}
                </td>
              </tr>
            ))}
            {filtered.length === 0 && (
              <tr>
                <td colSpan={6} className="muted">
                  nenhum modelo com esse nome
                </td>
              </tr>
            )}
          </tbody>
        </table>
      )}

      <ModelDialog
        open={dialog !== null}
        model={dialog === "new" || dialog === null ? null : dialog}
        onClose={() => setDialog(null)}
        onSaved={() => void refresh()}
      />
    </section>
  );
}
