// Uso por usuário (chamadas + custo, agregado total) — padrão do admin:
// busca, linha clicável abre o detalhe com tokens in/out. Leitura pura.

import { useEffect, useMemo, useState } from "react";
import { api } from "../../api";
import type { UsageRow, UserRow } from "../../types";
import { Dialog, EmptyState, Skeleton } from "../ui";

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
