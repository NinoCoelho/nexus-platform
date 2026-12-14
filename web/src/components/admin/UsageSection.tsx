// Uso por usuário (chamadas + custo, agregado total) — padrão do admin:
// busca, linha clicável abre o detalhe com tokens in/out. Leitura pura.
// Abaixo, o bloco "por modelo e estratégia" (/admin/usage/models): cada
// linha é modelo × estratégia — '' = escolha direta de modelo.

import { useEffect, useMemo, useState } from "react";
import { api, ApiError } from "../../api";
import {
  listUsageByModel,
  strategyLabel,
  type ModelUsageRow,
} from "../../apiModels";
import type { UsageRow, UserRow } from "../../types";
import { Dialog, EmptyState, Skeleton } from "../ui";
import "../../styles/models.css";

export default function UsageSection({ users }: { users: UserRow[] }) {
  const [usage, setUsage] = useState<UsageRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [detail, setDetail] = useState<UsageRow | null>(null);

  const refresh = useMemo(
    () => async () => {
      setError("");
      try {
        setUsage((await api<{ rows: UsageRow[] }>("GET", "/admin/usage")).rows);
      } catch (e) {
        setError(String(e));
      } finally {
        setLoading(false);
      }
    },
    [],
  );
  useEffect(() => {
    void refresh();
  }, [refresh]);

  const emails = useMemo(() => new Map(users.map((u) => [u.id, u.email])), [users]);
  const term = search.trim().toLowerCase();
  const filtered = useMemo(
    () =>
      usage.filter(
        (r) =>
          !term ||
          r.user_id.toLowerCase().includes(term) ||
          (emails.get(r.user_id) ?? "").toLowerCase().includes(term),
      ),
    [usage, term, emails],
  );

  return (
    <section className="wide">
      <h2>Uso</h2>

      <div className="admin-toolbar">
        <input
          className="admin-search"
          placeholder="buscar por usuário…"
          value={search}
          aria-label="Buscar uso por usuário"
          onChange={(e) => setSearch(e.target.value)}
        />
      </div>

      {error && <div className="banner">{error}</div>}

      {loading ? (
        <div className="admin-loading">
          <Skeleton style={{ height: 34 }} />
          <Skeleton style={{ height: 34 }} />
        </div>
      ) : filtered.length === 0 ? (
        <EmptyState message={usage.length === 0 ? "nenhum uso registrado" : "nenhum resultado para a busca"} />
      ) : (
        <table>
          <thead>
            <tr>
              <th>Usuário</th>
              <th>Chamadas</th>
              <th>Custo</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((row) => (
              <tr
                key={row.user_id}
                className="admin-row"
                tabIndex={0}
                aria-label={`Detalhes de uso de ${emails.get(row.user_id) ?? row.user_id}`}
                onClick={() => setDetail(row)}
                onKeyDown={(e) => e.key === "Enter" && setDetail(row)}
              >
                <td>{emails.get(row.user_id) ?? `${row.user_id.slice(0, 8)}…`}</td>
                <td className="num">{row.calls}</td>
                <td className="num">${Number(row.cost_usd).toFixed(4)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <UsageByModel />

      <Dialog
        open={detail !== null}
        title="Uso acumulado"
        onClose={() => setDetail(null)}
      >
        {detail && (
          <div className="admin-form-grid">
            <label className="settings-field">
              <span>Usuário</span>
              <input readOnly value={emails.get(detail.user_id) ?? detail.user_id} />
            </label>
            <label className="settings-field">
              <span>Chamadas</span>
              <input readOnly className="num" value={detail.calls} />
            </label>
            <label className="settings-field">
              <span>Tokens de entrada</span>
              <input readOnly className="num" value={(detail.input_tokens ?? 0).toLocaleString("pt-BR")} />
            </label>
            <label className="settings-field">
              <span>Tokens de saída</span>
              <input readOnly className="num" value={(detail.output_tokens ?? 0).toLocaleString("pt-BR")} />
            </label>
            <label className="settings-field">
              <span>Custo</span>
              <input readOnly className="num" value={`$${Number(detail.cost_usd).toFixed(4)}`} />
            </label>
          </div>
        )}
      </Dialog>
    </section>
  );
}

/* ---- por modelo e estratégia ---------------------------------------------- */

/** Bloco "por modelo e estratégia" — GET /admin/usage/models: cada linha é
 * modelo × estratégia ('' = escolha direta; "automatic" = roteado pela
 * heurística). Leitura pura; rota pode não existir num gateway velho — 404
 * vira aviso local, o resto da seção segue de pé. */
function UsageByModel() {
  const [rows, setRows] = useState<ModelUsageRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");

  const refresh = useMemo(
    () => async () => {
      setError("");
      try {
        setRows(await listUsageByModel());
      } catch (e) {
        setError(
          e instanceof ApiError && e.status === 404
            ? "Visão por modelo ainda não disponível neste gateway."
            : String(e),
        );
      } finally {
        setLoading(false);
      }
    },
    [],
  );
  useEffect(() => {
    void refresh();
  }, [refresh]);

  const term = search.trim().toLowerCase();
  const filtered = useMemo(() => {
    const list = rows.filter(
      (r) => !term || r.model.toLowerCase().includes(term) || strategyLabel(r.strategy).toLowerCase().includes(term),
    );
    // mais caro primeiro — a leitura natural de "onde está o custo"
    return [...list].sort(
      (a, b) => Number(b.cost_usd) - Number(a.cost_usd) || b.calls - a.calls,
    );
  }, [rows, term]);

  return (
    <div className="usage-by-model">
      <h3>Por modelo e estratégia</h3>

      <div className="admin-toolbar">
        <input
          className="admin-search"
          placeholder="buscar por modelo ou estratégia…"
          value={search}
          aria-label="Buscar uso por modelo ou estratégia"
          onChange={(e) => setSearch(e.target.value)}
        />
      </div>

      {error && <div className="banner">{error}</div>}

      {loading ? (
        <div className="admin-loading">
          <Skeleton style={{ height: 34 }} />
          <Skeleton style={{ height: 34 }} />
        </div>
      ) : filtered.length === 0 ? (
        <EmptyState
          message={rows.length === 0 ? "nenhum uso registrado por modelo" : "nenhum resultado para a busca"}
        />
      ) : (
        <table>
          <thead>
            <tr>
              <th>Modelo</th>
              <th>Estratégia</th>
              <th>Chamadas</th>
              <th>Tokens</th>
              <th>Custo</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((r) => (
              <tr key={`${r.model}·${r.strategy}`}>
                <td>
                  <strong>{r.model}</strong>
                </td>
                <td className="muted">
                  {r.strategy === "" ? "direto (sem estratégia)" : strategyLabel(r.strategy)}
                </td>
                <td className="num">{r.calls}</td>
                <td className="num">
                  {((r.input_tokens ?? 0) + (r.output_tokens ?? 0)).toLocaleString("pt-BR")}
                </td>
                <td className="num">${Number(r.cost_usd).toFixed(4)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
