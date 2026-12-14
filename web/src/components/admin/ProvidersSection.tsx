// Provedores do deployment — toolbar (busca + novo), tabela clicável e
// diálogo de criação/edição. Mesmo padrão das outras listas do admin:
// nenhuma edição inline, banner LOCAL de erro, vazio com ação.
//
// A coluna "Chave" mostra has_key (a chave em si NUNCA volta do servidor —
// fica criptografada nele). Excluir provedor com modelos ligados falha
// 409 provider_in_use — explicado no diálogo.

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
  const [stateFilter, setStateFilter] = useState<"" | "enabled" | "disabled">("");
  const [keyFilter, setKeyFilter] = useState<"" | "with" | "without">("");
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
    return providers.filter((p) => {
      if (stateFilter === "enabled" && !p.enabled) return false;
      if (stateFilter === "disabled" && p.enabled) return false;
      if (keyFilter === "with" && !p.has_key) return false;
      if (keyFilter === "without" && p.has_key) return false;
      return !q || p.name.toLowerCase().includes(q) || p.base_url.toLowerCase().includes(q);
    });
  }, [providers, search, stateFilter, keyFilter]);

  const clearFilters = () => {
    setSearch("");
    setStateFilter("");
    setKeyFilter("");
  };

  const openRow = (p: ProviderRow) => setDialog(p);

  return (
    <section className="wide">
      <h2>Provedores</h2>
      <p className="admin-lede">
        Onde vivem a base URL e a chave de API — criptografada no servidor,
        que nunca a devolve (só se existe). Modelos ligados a um provedor
        herdam os valores dele; a busca de modelos do diálogo de modelo
        acontece no servidor, com a chave dele.
      </p>

      {error && <div className="banner">{error}</div>}

      <div className="models-toolbar">
        <input
          type="search"
          placeholder="Buscar provedor…"
          aria-label="Buscar provedor por nome ou base URL"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <select
          aria-label="Filtrar por estado"
          value={stateFilter}
          onChange={(e) => setStateFilter(e.target.value as typeof stateFilter)}
        >
          <option value="">Todos os estados</option>
          <option value="enabled">Ativos</option>
          <option value="disabled">Desabilitados</option>
        </select>
        <select
          aria-label="Filtrar por chave"
          value={keyFilter}
          onChange={(e) => setKeyFilter(e.target.value as typeof keyFilter)}
        >
          <option value="">Qualquer chave</option>
          <option value="with">Com chave</option>
          <option value="without">Sem chave</option>
        </select>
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
      ) : filtered.length === 0 ? (
        <EmptyState
          message={
            search.trim()
              ? `nenhum resultado para “${search.trim()}”`
              : "nenhum provedor com esses filtros"
          }
          action={{ label: "Limpar busca e filtros", onClick: clearFilters }}
        />
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>Nome</th>
              <th>Base URL</th>
              <th>Local</th>
              <th>Chave</th>
              <th>Estado</th>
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
                <td>
                  {p.local ? <Badge tone="accent">local</Badge> : <span className="muted">—</span>}
                </td>
                <td>
                  {p.has_key ? <Badge tone="success">configurada</Badge> : <span className="muted">sem chave</span>}
                </td>
                <td>
                  {p.enabled ? (
                    <Badge tone="success">ativo</Badge>
                  ) : (
                    <Badge tone="warning">desabilitado</Badge>
                  )}
                </td>
              </tr>
            ))}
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
