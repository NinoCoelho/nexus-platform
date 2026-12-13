import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { Button } from "../components/Button";
import { Input } from "../components/Input";

type Table = { path: string; title?: string };
type Row = Record<string, unknown>;

export default function Apps() {
  const [databases, setDatabases] = useState<string[]>([]);
  const [tables, setTables] = useState<Table[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [columns, setColumns] = useState<string[]>([]);
  const [rows, setRows] = useState<Row[]>([]);
  const [error, setError] = useState("");
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState<Record<string, string>>({});

  const loadTables = useCallback(async (folder: string) => {
    try {
      const data = await api<{ tables: Table[] }>("GET", `/api/vault/datatable/list?folder=${encodeURIComponent(folder)}`);
      setTables(Array.isArray(data.tables) ? data.tables : []);
    } catch (e) { setError(String(e)); }
  }, []);

  useEffect(() => {
    (async () => {
      try {
        const data = await api<{ databases: string[] }>("GET", "/api/vault/datatable/databases");
        setDatabases(Array.isArray(data.databases) ? data.databases : []);
      } catch (e) { setError(String(e)); }
    })();
  }, []);

  const openTable = useCallback(async (path: string) => {
    setError("");
    setSelected(path);
    try {
      const data = await api<Record<string, unknown>>("GET", `/api/vault/datatable?path=${encodeURIComponent(path)}`);
      const cols = (data.columns as string[] | undefined) ?? Object.keys((data.rows as Row[] | undefined)?.[0] ?? {});
      setColumns(cols);
      setRows((data.rows as Row[] | undefined) ?? []);
    } catch (e) { setError(String(e)); }
  }, []);

  async function addRow() {
    if (!selected) return;
    setError("");
    try {
      await api("POST", `/api/vault/datatable/rows?path=${encodeURIComponent(selected)}`, { row: form });
      setForm({});
      await openTable(selected);
    } catch (e) { setError(String(e)); }
  }

  return (
    <div className="apps-wrap">
      <aside className="apps-sidebar">
        <h3 className="muted">Bases de dados</h3>
        {databases.length === 0 && <p className="muted">nenhuma base (data-tables no vault)</p>}
        {databases.map((db) => (
          <button key={db} className="vault-item" onClick={() => void loadTables(db)}>
            {db}
          </button>
        ))}
        {tables.length > 0 && (
          <>
            <h3 className="muted" style={{ marginTop: "0.8rem" }}>Tabelas</h3>
            {tables.map((t) => (
              <button key={t.path} className={`vault-item ${t.path === selected ? "active" : ""}`} onClick={() => void openTable(t.path)}>
                {t.title || t.path.split("/").pop()}
              </button>
            ))}
          </>
        )}
        {error && <p className="error">{error}</p>}
      </aside>
      <div className="apps-main">
        {selected ? (
          <>
            <div className="vault-toolbar">
              <strong>{selected}</strong>
              <Button variant="secondary" size="compact" onClick={() => setCreating((v) => !v)}>+ Linha</Button>
            </div>
            {creating && (
              <div className="row" style={{ flexWrap: "wrap", padding: "0.6rem 1rem" }}>
                {columns.map((col) => (
                  <Input key={col} placeholder={col} value={form[col] ?? ""} onChange={(e) => setForm({ ...form, [col]: e.target.value })} />
                ))}
                <Button variant="primary" size="compact" onClick={() => void addRow()}>Adicionar</Button>
                <Button variant="ghost" size="compact" onClick={() => setCreating(false)}>Cancelar</Button>
              </div>
            )}
            <div className="apps-table">
              <table>
                <thead>
                  <tr>{columns.map((c) => <th key={c}>{c}</th>)}</tr>
                </thead>
                <tbody>
                  {rows.map((row, i) => (
                    <tr key={i}>{columns.map((c) => <td key={c}>{String(row[c] ?? "")}</td>)}</tr>
                  ))}
                  {rows.length === 0 && <tr><td className="muted" colSpan={columns.length}>sem linhas</td></tr>}
                </tbody>
              </table>
            </div>
          </>
        ) : (
          <p className="muted" style={{ padding: "1.5rem" }}>
            Selecione uma base e uma tabela (data-tables CSV/parquet no vault — mini-apps DuckDB).
          </p>
        )}
      </div>
    </div>
  );
}
