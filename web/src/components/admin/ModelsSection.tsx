// Modelos do deployment — toolbar (busca + novo), tabela clicável e diálogo
// de criação/edição. Nenhuma edição inline: a linha inteira abre o diálogo.
//
// O nome na tabela é o NOME LÓGICO; o upstream real aparece junto, muted
// ("GLM-Flash · GLM5.3-Flash"). Erros de carregamento/ação viram banner
// LOCAL da seção (nada de toast global) e o vazio oferece "Novo modelo".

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
    // Busca pelo nome lógico e pelo upstream real.
    return models.filter(
      (m) =>
        m.name.toLowerCase().includes(q) || m.upstream_model.toLowerCase().includes(q),
    );
  }, [models, search]);

  const openRow = (m: ModelRow) => setDialog(m);

  return (
    <section className="wide">
      <h2>Modelos</h2>
      <p className="muted">
        Catálogo do deployment. Cada linha é um nome lógico que aponta para um
        modelo real (upstream) num provedor — clique para editar; trocar de
        versão é re-apontar o upstream mantendo o nome. Desabilitar ou excluir
        o default ativo falha: promova outro modelo primeiro.
      </p>

      {error && <div className="banner">{error}</div>}

      <div className="models-toolbar">
        <input
          type="search"
          placeholder="Buscar por nome ou upstream…"
          aria-label="Buscar modelo por nome ou upstream"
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
              <th>Modelo · upstream</th>
              <th>Provedor</th>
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
                  {m.upstream_model && (
                    <span className="muted model-cell-upstream"> · {m.upstream_model}</span>
                  )}
                </td>
                <td className="muted">{m.provider_name ?? "—"}</td>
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
                <td colSpan={5} className="muted">
                  nenhum modelo com esse nome ou upstream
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
