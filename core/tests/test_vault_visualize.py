from platform_core.server.routes.vault_visualize import parse_llm_json, validate_proposals

H = ["Mês", "Receita", "Custo", "Região"]


def test_valid_proposal_is_normalized_to_real_column_names():
    out = validate_proposals([{"type": "Bar", "x": "mês", "y": ["receita", "CUSTO"], "title": "T"}], H)
    assert out == [{"type": "bar", "x": "Mês", "y": ["Receita", "Custo"], "title": "T", "why": ""}]


def test_unknown_columns_and_types_are_dropped():
    raw = [
        {"type": "bar", "x": "Nope", "y": ["Receita"]},
        {"type": "radar", "x": "Mês", "y": ["Receita"]},
        {"type": "line", "x": "Mês", "y": ["Receita", "Ghost"]},
        {"type": "line", "x": "Mês", "y": []},
        "junk",
    ]
    assert validate_proposals(raw, H) == []


def test_aggregations_and_pie_single_series_and_dedupe():
    raw = [
        {"type": "pie", "x": "Região", "y": ["count"]},
        {"type": "pie", "x": "Região", "y": ["count"]},
        {"type": "bar", "x": "Região", "y": "sum:receita"},
        {"type": "bar", "x": "Região", "y": ["sum:ghost"]},
        {"type": "pie", "x": "Mês", "y": ["Receita", "Custo"]},
    ]
    out = validate_proposals(raw, H)
    assert [(o["type"], o["y"]) for o in out] == [("pie", ["count"]), ("bar", ["sum:Receita"]), ("pie", ["Receita"])]


def test_cap_at_five():
    raw = [{"type": "bar", "x": "Mês", "y": [c]} for c in ["Receita", "Custo"]] + [
        {"type": t, "x": "Mês", "y": ["Receita"]} for t in ["line", "area", "stacked-bar", "scatter", "pie"]
    ]
    assert len(validate_proposals(raw, H)) == 5


def test_parse_llm_json_handles_fences_and_prose():
    assert parse_llm_json('```json\n[{"a":1}]\n```') == [{"a": 1}]
    assert parse_llm_json('Aqui: [{"a":1}] ok') == [{"a": 1}]
    assert parse_llm_json("nada") == []
