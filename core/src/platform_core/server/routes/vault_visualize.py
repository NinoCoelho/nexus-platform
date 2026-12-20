# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""POST /vault/visualize/propose — LLM-suggested charts for a markdown table.

The client sends the table header plus a few sample rows; the model proposes
chart specs; we validate every proposal against the real columns so the UI
never offers a chart that cannot render. Accepted proposals are written by the
client as ```chart fences (``from: table``) right after the table.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import PurePosixPath
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status

from ...sql_util import quote_ident

log = logging.getLogger(__name__)

router = APIRouter()

CHART_TYPES = ("bar", "stacked-bar", "line", "area", "pie", "scatter")
MAX_PROPOSALS = 5
_AGG = re.compile(r"^(count|sum|avg)(?::(.+))?$", re.IGNORECASE)

_PROMPT = (
    "You are a data-visualization assistant. Given a table (header and sample rows), "
    "propose up to {n} useful charts a person would want to see.\n\n"
    "Columns: {headers}\n"
    "Total rows: {total}\n"
    "Sample rows (JSON):\n{sample}\n\n"
    "Chart types: bar, stacked-bar, line, area, pie, scatter.\n"
    "Rules:\n"
    "- `x` must be exactly one column name.\n"
    "- `y` is a list of column names holding numbers, OR a single aggregation: "
    "[\"count\"], [\"sum:<column>\"], [\"avg:<column>\"] (groups rows by x).\n"
    "- line/area suit time or ordered x; pie suits few categories (<=8) of one measure; "
    "scatter needs numeric x and y.\n"
    "- Reply in the same language as the column names for `title` and `why` (short).\n"
    "Respond with ONLY a JSON array, no prose, no fences:\n"
    '[{{"type":"bar","x":"<col>","y":["<col>"],"title":"...","why":"..."}}]\n'
)


def validate_proposals(raw: Any, headers: list[str]) -> list[dict[str, Any]]:
    """Keep only proposals whose type and columns exist; dedupe; cap the count."""
    if not isinstance(raw, list):
        return []
    lookup = {h.strip().lower(): h for h in headers}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        ctype = str(item.get("type", "")).strip().lower()
        x = lookup.get(str(item.get("x", "")).strip().lower())
        ys_raw = item.get("y")
        if isinstance(ys_raw, str):
            ys_raw = [ys_raw]
        if ctype not in CHART_TYPES or x is None or not isinstance(ys_raw, list) or not ys_raw:
            continue
        ys: list[str] = []
        for y in ys_raw:
            y = str(y).strip()
            m = _AGG.match(y)
            if m:
                kind, col = m.group(1).lower(), (m.group(2) or "").strip()
                if kind == "count":
                    ys = ["count"]
                    break
                col_real = lookup.get(col.lower())
                if col_real is None:
                    ys = []
                    break
                ys = [f"{kind}:{col_real}"]
                break
            col_real = lookup.get(y.lower())
            if col_real is None:
                ys = []
                break
            ys.append(col_real)
        if not ys:
            continue
        if ctype == "pie" or ctype == "scatter":
            ys = ys[:1]
        key = f"{ctype}|{x}|{','.join(ys)}"
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "type": ctype,
            "x": x,
            "y": ys,
            "title": str(item.get("title", "")).strip()[:120],
            "why": str(item.get("why", "")).strip()[:240],
        })
        if len(out) >= MAX_PROPOSALS:
            break
    return out


_WIDGET_TYPES = {
    "bar": "bar", "stacked-bar": "bar", "line": "line", "area": "area", "pie": "pie",
}  # scatter has no dashboard-widget equivalent


def proposal_to_widget(p: dict[str, Any], *, sql_table: str, query_table: str) -> dict[str, Any] | None:
    """Translate a validated chart proposal into a dashboard-widget draft.

    The widget runs SQL over the folder's tables (data-tables and CSVs, see
    ``widget_query``). Returns ``None`` for chart types a widget cannot show.
    """
    viz = _WIDGET_TYPES.get(p["type"])
    if viz is None:
        return None
    x, ys = p["x"], p["y"]
    tbl = quote_ident(sql_table)
    m = _AGG.match(ys[0])
    if len(ys) == 1 and m:
        kind, col = m.group(1).lower(), (m.group(2) or "").strip()
        if kind == "count":
            alias, expr = "count", "COUNT(*)"
        else:
            alias, expr = f"{kind}_{col}", f"{kind.upper()}({quote_ident(col)})"
        sql = (
            f"SELECT {quote_ident(x)}, {expr} AS {quote_ident(alias)} FROM {tbl} "
            f"GROUP BY 1 ORDER BY 1"
        )
        y_fields = [alias]
    else:
        cols = ", ".join(quote_ident(y) for y in ys)
        sql = f"SELECT {quote_ident(x)}, {cols} FROM {tbl} ORDER BY 1 LIMIT 500"
        y_fields = list(ys)
    title = p.get("title") or f"{', '.join(y_fields)} / {x}"
    # The id comes from what the chart plots, never from the LLM's title (which
    # changes between runs): suggesting again and re-adding the same chart
    # replaces the widget instead of piling up a duplicate.
    slug = re.sub(r"[^a-z0-9]+", "-", f"{p['type']}-{x}".lower()).strip("-")[:40] or "chart"
    digest = hashlib.sha1(f"{query_table}|{p['type']}|{x}|{ys}".encode()).hexdigest()[:6]
    config: dict[str, Any] = {
        "x_field": x, "y_field": y_fields[0], "y_fields": y_fields, "title": title,
    }
    if p["type"] == "stacked-bar":
        config["stacked"] = True
    return {
        "id": f"{slug}-{digest}",
        "title": title,
        "viz_type": viz,
        "query": sql,
        "query_tables": [query_table],
        "viz_config": config,
        "refresh": "manual",
    }


def load_source(path: str) -> dict[str, Any]:
    """Header, sample rows and widget-query names for a CSV/TSV or data-table."""
    from ... import vault_csv, vault_datatable
    from ...widget_query import _derive_table_name

    posix = PurePosixPath(path)
    folder = posix.parent.as_posix()
    folder = "" if folder == "." else folder
    base = posix.name
    if posix.suffix.lower() in (".csv", ".tsv"):
        sample = vault_csv.csv_sample(path, "head", 20)
        total = vault_csv.csv_schema(path)["row_count"]
        headers = [str(c) for c in sample["columns"]]
        rows = [[r.get(h) for h in headers] for r in sample["rows"]]
    else:
        tbl = vault_datatable.read_table(path)
        fields = [f["name"] for f in (tbl.get("schema") or {}).get("fields", []) if f.get("name")]
        headers = [h for h in fields if h != "_id"]
        all_rows = tbl.get("rows") or []
        total = len(all_rows)
        rows = [[r.get(h) for h in headers] for r in all_rows[:20]]
    return {
        "headers": headers, "rows": rows, "total": total, "folder": folder,
        "sql_table": _derive_table_name(base), "query_table": base,
    }


def parse_llm_json(raw: str) -> Any:
    raw = (raw or "").strip()
    m = re.match(r"```(?:json)?\s*\n?(.*?)```", raw, re.DOTALL)
    if m:
        raw = m.group(1).strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        start, end = raw.find("["), raw.rfind("]")
        if start >= 0 and end > start:
            try:
                return json.loads(raw[start : end + 1])
            except json.JSONDecodeError:
                return []
        return []


async def _ask_llm(request: Request, prompt: str) -> str:
    from ...agent.llm import ChatMessage, Role

    agent = request.app.state.agent
    cfg = request.app.state.mutable_state.get("cfg")
    provider, upstream = agent._resolve_provider(cfg.agent.default_model or "")
    if provider is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "no LLM provider configured")
    resp = await provider.chat(
        [ChatMessage(role=Role.USER, content=prompt)], model=upstream, max_tokens=1500,
    )
    return (resp.content or "").strip()


@router.post("/vault/visualize/propose")
async def propose_visualizations(request: Request) -> dict[str, Any]:
    body = await request.json()
    source = body.get("source")
    src: dict[str, Any] | None = None
    if isinstance(source, dict) and isinstance(source.get("path"), str):
        try:
            src = load_source(source["path"])
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
        body = {"headers": src["headers"], "rows": src["rows"], "total_rows": src["total"]}
    headers = body.get("headers")
    rows = body.get("rows") or []
    if not isinstance(headers, list) or not headers or not all(isinstance(h, str) for h in headers):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "`headers` must be a non-empty list of strings")
    if not isinstance(rows, list):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "`rows` must be a list")
    sample = [
        dict(zip(headers, ["" if c is None else str(c) for c in r]))
        for r in rows[:20] if isinstance(r, list)
    ]
    total = body.get("total_rows")
    prompt = _PROMPT.format(
        n=MAX_PROPOSALS,
        headers=json.dumps(headers, ensure_ascii=False),
        total=total if isinstance(total, int) else len(rows),
        sample=json.dumps(sample, ensure_ascii=False),
    )
    raw = await _ask_llm(request, prompt)
    proposals = validate_proposals(parse_llm_json(raw), headers)
    if src is None:
        return {"proposals": proposals}
    # Vault files that are not markdown: each proposal also carries the
    # dashboard widget draft it would become (scatter has none → dropped).
    from ... import vault_dashboard

    try:
        existing = {
            (w.get("viz_type"), w.get("query"))
            for w in vault_dashboard.read_dashboard(src["folder"]).get("widgets", [])
        }
    except Exception:  # noqa: BLE001 — a broken dashboard must not block suggestions
        existing = set()
    out: list[dict[str, Any]] = []
    seen: set[tuple[Any, Any]] = set()
    for p in proposals:
        w = proposal_to_widget(p, sql_table=src["sql_table"], query_table=src["query_table"])
        if w is None:
            continue
        key = (w["viz_type"], w["query"])
        # Skip charts already on the dashboard and look-alikes within this
        # batch (e.g. bar and stacked-bar over the same single series).
        if key in existing or key in seen:
            continue
        seen.add(key)
        out.append({**p, "widget": w})
    return {"proposals": out, "folder": src["folder"]}
