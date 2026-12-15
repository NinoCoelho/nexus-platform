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
import {
  describeModelError,
  listAdminModels,
  listAdminProviders,
  type ModelRow,
  type ProviderRow,
} from "../../apiModels";
import "../../styles/models.css";

/** US$/Mtok sem zeros à direita (0 → "$0", 3 → "$3", 2.5 → "$2.5"). */
/** Janela de contexto compacta: 128000 → "128k", 1000000 → "1M". */
export function fmtCtx(n: number | null): string {
  if (n == null) return "—";
  if (n >= 1_000_000) return `${Number((n / 1_000_000).toFixed(2))}M`;
  if (n >= 1000) return `${Math.round(n / 1000)}k`;
  return String(n);
}

function fmtPrice(n: number): string {
  return `$${Number(n.toFixed(4))}`;
}

export default function ModelsSection() {
  const [models, setModels] = useState<ModelRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [providers, setProviders] = useState<ProviderRow[]>([]);
  const [search, setSearch] = useState("");
  const [providerFilter, setProviderFilter] = useState("");
  const [stateFilter, setStateFilter] = useState<"" | "enabled" | "disabled">("");
  // null = fechado; "new" = criação; ModelRow = edição.
  const [capFilter, setCapFilter] = useState<"" | "vision" | "text">("");
  const [dialog, setDialog] = useState<ModelRow | "new" | null>(null);

  const refresh = useMemo(
    () => async () => {
      try {
        const [rows, provs] = await Promise.all([
          listAdminModels(),
          // Falha na lista de provedores só tira o badge/filtro — não o catálogo.
          listAdminProviders().catch(() => null),
        ]);
        setModels(rows);
        if (provs) setProviders(provs);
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

  const disabledProviders = useMemo(
    () => new Set(providers.filter((p) => !p.enabled).map((p) => p.id)),
    [providers],
  );

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return models.filter((m) => {
      if (providerFilter && m.provider_id !== providerFilter) return false;
      if (stateFilter === "enabled" && !m.enabled) return false;
      if (stateFilter === "disabled" && m.enabled) return false;
      if (capFilter === "vision" && !m.vision) return false;
      if (capFilter === "text" && m.vision) return false;
      // Busca pelo nome lógico e pelo upstream real.
      return (
        !q || m.name.toLowerCase().includes(q) || m.upstream_model.toLowerCase().includes(q)
      );
    });
  }, [models, search, providerFilter, stateFilter, capFilter]);

  const clearFilters = () => {
    setSearch("");
    setProviderFilter("");
    setStateFilter("");
    setCapFilter("");
  };

  const openRow = (m: ModelRow) => setDialog(m);

  return (
    <section className="wide">
      <h2>Modelos</h2>
      <p className="admin-lede">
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
        <select
          aria-label="Filtrar por provedor"
          value={providerFilter}
          onChange={(e) => setProviderFilter(e.target.value)}
        >
          <option value="">Todos os provedores</option>
          {providers.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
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
          aria-label="Filtrar por capacidade"
          value={capFilter}
          onChange={(e) => setCapFilter(e.target.value as typeof capFilter)}
        >
          <option value="">Todas as capacidades</option>
          <option value="vision">Com visão (imagens)</option>
          <option value="text">Somente texto</option>
        </select>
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
      ) : filtered.length === 0 ? (
        <EmptyState
          message={
            search.trim()
              ? `nenhum resultado para “${search.trim()}”`
              : "nenhum modelo com esses filtros"
          }
          action={{ label: "Limpar busca e filtros", onClick: clearFilters }}
        />
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>Modelo · upstream</th>
              <th>Provedor</th>
              <th className="num">Contexto</th>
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
                  {m.reasoning_levels.length > 0 && (
                    <span
                      className="model-vision"
                      title={`Níveis de raciocínio: ${m.reasoning_levels.join(", ")}`}
                    >
                      raciocínio
                    </span>
                  )}
                  {m.deployment_effective !== "cloud" && (
                    <span className="model-vision" title="Implantação efetiva">
                      {m.deployment_effective === "local" ? "local" : "privado"}
                    </span>
                  )}
                  {!m.routing_enabled && (
                    <span className="model-vision" title="Não participa do roteamento automático">
                      fora do auto
                    </span>
                  )}
                  {m.vision && (
                    <span className="model-vision" title="Aceita imagens">
                      visão
                    </span>
                  )}
                </td>
                <td className="muted">
                  {m.provider_name ?? "—"}
                  {m.provider_id && disabledProviders.has(m.provider_id) && (
                    <>
                      {" "}
                      <Badge tone="warning">provedor desabilitado</Badge>
                    </>
                  )}
                </td>
                <td
                  className="num"
                  title={
                    m.context_window
                      ? `${m.context_window.toLocaleString("pt-BR")} tokens`
                      : m.context_window_effective
                        ? `estimada pelo modelo upstream: ${m.context_window_effective.toLocaleString("pt-BR")} tokens (edite para fixar)`
                        : "janela desconhecida — o worker usa 32k"
                  }
                >
                  {m.context_window
                    ? fmtCtx(m.context_window)
                    : m.context_window_effective
                      ? <span className="muted">{fmtCtx(m.context_window_effective)} (estimada)</span>
                      : "—"}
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
