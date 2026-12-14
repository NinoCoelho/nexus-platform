import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { Button } from "../components/Button";
import { Input } from "../components/Input";
import { Dialog } from "../components/ui";
import "../styles/apps.css";

type Table = { path: string; title?: string; row_count?: number };
type Database = { folder: string; title?: string; icon?: string | null; table_count?: number };
type Field = { name: string; kind?: string };
type Row = Record<string, unknown>;

function cell(v: unknown): string {
  if (v == null) return "";
  if (typeof v === "object") return Array.isArray(v) ? v.join(", ") : JSON.stringify(v);
  return String(v);
}

export default function Apps() {
  const [databases, setDatabases] = useState<Database[]>([]);
  const [tables, setTables] = useState<Table[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [columns, setColumns] = useState<string[]>([]);
  const [rows, setRows] = useState<Row[]>([]);
  const [error, setError] = useState("");
  const [creating, setCreating] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [activeDb, setActiveDb] = useState<string | null>(null);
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
        const data = await api<{ databases: Database[] }>("GET", "/api/vault/datatable/databases");
        setDatabases(Array.isArray(data.databases) ? data.databases : []);
      } catch (e) { setError(String(e)); }
      finally { setLoaded(true); }
    })();
  }, []);

  const openTable = useCallback(async (path: string) => {
    setError("");
    setSelected(path);
    try {
      const data = await api<Record<string, unknown>>("GET", `/api/vault/datatable?path=${encodeURIComponent(path)}`);
      // The table's own schema names the columns; fall back to the first row's keys.
      const fields = ((data.schema as { fields?: Field[] } | undefined)?.fields ?? []).map((f) => f.name).filter(Boolean);
      const cols = fields.length ? fields : Object.keys((data.rows as Row[] | undefined)?.[0] ?? {}).filter((k) => k !== "_id");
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
      setCreating(false);
      await openTable(selected);
    } catch (e) { setError(String(e)); }
  }

  const tableName = selected ? selected.split("/").pop() : "";

  return (
    <div className="apps-wrap ap">
      <aside className="apps-sidebar ap-side">
        <h3 className="ap-label">Bases de dados</h3>
        {!loaded && !error && <p className="ap-note">Carregando…</p>}
        {loaded && databases.length === 0 && (
          <p className="ap-note">Nenhuma base ainda. Tabelas CSV ou parquet colocadas no vault aparecem aqui.</p>
        )}
        {databases.map((db) => (
          <button
            key={db.folder}
            className={`vault-item ap-item${db.folder === activeDb ? " active" : ""}`}
            onClick={() => { setActiveDb(db.folder); setSelected(null); void loadTables(db.folder); }}
            title={db.folder || "raiz do vault"}
          >
            {db.icon ? `${db.icon} ` : ""}{db.title || db.folder || "raiz do vault"}
            {typeof db.table_count === "number" && <span className="ap-count"> · {db.table_count}</span>}
          </button>
        ))}
        {tables.length > 0 && (
          <>
            <h3 className="ap-label ap-label-gap">Tabelas</h3>
            {tables.map((t) => (
              <button key={t.path} className={`vault-item ap-item${t.path === selected ? " active" : ""}`} onClick={() => void openTable(t.path)}>
                {t.title || t.path.split("/").pop()}
              </button>
            ))}
          </>
        )}
        {activeDb && tables.length === 0 && <p className="ap-note">Esta base não tem tabelas.</p>}
      </aside>
      <div className="apps-main ap-main">
        {error && <p className="banner ap-banner" role="alert">{error}</p>}
        {selected ? (
          <>
            <div className="vault-toolbar ap-toolbar">
              <div className="ap-heading">
                <h2 className="ap-title">{tableName}</h2>
                <span className="ap-path">{selected} · {rows.length} {rows.length === 1 ? "linha" : "linhas"}</span>
              </div>
              <Button variant="primary" size="compact" onClick={() => setCreating(true)} disabled={columns.length === 0}>+ Linha</Button>
            </div>
            <div className="apps-table ap-table">
              <table>
                <thead>
                  <tr>{columns.map((c) => <th key={c}>{c}</th>)}</tr>
                </thead>
                <tbody>
                  {rows.map((row, i) => (
                    <tr key={i}>{columns.map((c) => <td key={c}>{cell(row[c])}</td>)}</tr>
                  ))}
                  {rows.length === 0 && (
                    <tr>
                      <td className="ap-empty" colSpan={Math.max(columns.length, 1)}>
                        Esta tabela ainda não tem linhas.
                        {columns.length > 0 && (
                          <> <button className="link" onClick={() => setCreating(true)}>Adicionar a primeira linha</button></>
                        )}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
            <Dialog
              open={creating}
              wide
              title="Nova linha"
              onClose={() => setCreating(false)}
              actions={
                <>
                  <Button variant="ghost" onClick={() => setCreating(false)}>Cancelar</Button>
                  <Button variant="primary" onClick={() => void addRow()}>Adicionar</Button>
                </>
              }
            >
              <div className="ap-form">
                {columns.map((col) => (
                  <label key={col} className="ap-field">
                    <span>{col}</span>
                    <Input value={form[col] ?? ""} onChange={(e) => setForm({ ...form, [col]: e.target.value })} />
                  </label>
                ))}
              </div>
            </Dialog>
          </>
        ) : (
          <div className="ap-welcome">
            <h2 className="ap-title">Apps</h2>
            <p>
              Aqui ficam as tabelas de dados do vault, as mesmas que alimentam os mini-apps. Escolha uma
              base na lateral e depois uma tabela para ver e acrescentar linhas.
            </p>
          </div>
        )}
      </div>
    </div>
  );
}
