// Provedores do deployment — toolbar (busca + novo), tabela clicável e
// diálogo de criação/edição. Mesmo padrão das outras listas do admin:
// nenhuma edição inline, banner LOCAL de erro, vazio com ação.
//
// A coluna "modelos" mostra quantos modelos estão ligados ao provedor
// (quando o gateway devolve o count; sem count, "—"). Excluir com modelos
// ligados falha 409 provider_in_use — explicado no diálogo.

import { useEffect, useMemo, useState } from "react";
import { Badge, EmptyState } from "../ui";
import { Button } from "../Button";
import { ProviderDialog } from "./ProviderDialog";
import { describeModelError, listAdminProviders, type ProviderRow } from "../../apiModels";
import "../../styles/models.css";

export default function ProvidersSection() {
  const [providers, setProviders] = useState<ProviderRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  // null = fechado; "new" = criação; ProviderRow = edição.
  const [dialog, setDialog] = useState<ProviderRow | "new" | null>(null);

  const refresh = useMemo(
    () => async () => {
      try {
        setProviders(await listAdminProviders());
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
    if (!q) return providers;
    return providers.filter(
      (p) => p.name.toLowerCase().includes(q) || p.base_url.toLowerCase().includes(q),
    );
  }, [providers, search]);

  const openRow = (p: ProviderRow) => setDialog(p);

  return (
    <section className="wide">
      <h2>Provedores</h2>
      <p className="muted">
        Onde vivem a base URL e o NOME da env var da chave. Modelos ligados a
        um provedor herdam os valores dele; linhas sem provedor resolvem os
        próprios.
      </p>

      {error && <div className="banner">{error}</div>}

      <div className="models-toolbar">
        <input
          type="search"
          placeholder="Buscar por nome ou base URL…"
          aria-label="Buscar provedor por nome ou base URL"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <span className="models-toolbar-spacer" />
        <Button variant="primary" size="compact" onClick={() => setDialog("new")}>
          Novo provedor
        </Button>
      </div>

      {loading ? (
        <p className="muted">carregando provedores…</p>
      ) : filtered.length === 0 && providers.length === 0 ? (
        <EmptyState
          message="nenhum provedor ainda"
          action={{ label: "Novo provedor", onClick: () => setDialog("new") }}
        />
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>Nome</th>
              <th>Base URL</th>
              <th>Local</th>
              <th>Estado</th>
              <th>Modelos</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((p) => (
              <tr
                key={p.id}
                className="row-link"
                tabIndex={0}
                role="button"
                aria-label={`Abrir provedor ${p.name}`}
                onClick={() => openRow(p)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    openRow(p);
                  }
                }}
              >
                <td>
                  <strong>{p.name}</strong>
                </td>
                <td className="muted">{p.base_url}</td>
                <td>{p.local ? <Badge tone="accent">local</Badge> : <span className="muted">—</span>}</td>
                <td>
                  {p.enabled ? (
                    <Badge tone="success">ativo</Badge>
                  ) : (
                    <Badge tone="warning">desabilitado</Badge>
                  )}
                </td>
                <td className="num">{p.models_count ?? "—"}</td>
              </tr>
            ))}
            {filtered.length === 0 && (
              <tr>
                <td colSpan={5} className="muted">
                  nenhum provedor com esse nome ou base URL
                </td>
              </tr>
            )}
          </tbody>
        </table>
      )}

      <ProviderDialog
        open={dialog !== null}
        provider={dialog === "new" || dialog === null ? null : dialog}
        onClose={() => setDialog(null)}
        onSaved={() => void refresh()}
      />
    </section>
  );
}
