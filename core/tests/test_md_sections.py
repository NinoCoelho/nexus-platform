# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""md_sections: sections, blocks, slides, durations and section excerpts."""

from __future__ import annotations

from platform_core.dashboards import md_sections as m

USER = "# 1 abc\ntexto um\n## 1.1 def\ntexto dois\n"


def test_user_example_parent_excludes_child():
    secs = m.parse_sections(USER)
    assert [(s.level, s.title) for s in secs] == [(1, "1 abc"), (2, "1.1 def")]
    assert secs[0].body_text == "texto um" and secs[1].body_text == "texto dois"
    slides, trunc = m.build_slides(USER, grouping="per_heading")
    assert not trunc
    assert [(s["title"], s["markdown"]) for s in slides] == [("1 abc", "texto um"), ("1.1 def", "texto dois")]


def test_heading_in_fence_hash_without_space_setext_frontmatter_crlf():
    t = "---\r\ntitle: x\r\n---\r\n# A\r\n```py\r\n# not heading\r\n```\r\n#tag\r\nSetext\r\n===\r\n~~~\r\n## no\r\n~~~\r\n"
    secs = m.parse_sections(t)
    assert [s.title for s in secs] == ["A"]
    assert "# not heading" in secs[0].body_text and "#tag" in secs[0].body_text and "## no" in secs[0].body_text
    assert "title: x" not in secs[0].body_text and "\r" not in secs[0].body_text


def test_unclosed_frontmatter_kept_and_unclosed_fence_runs_to_end():
    assert [(x.level, x.title) for x in m.parse_sections("---\n# A\n")] == [(0, ""), (1, "A")]  # not frontmatter
    secs = m.parse_sections("# A\n```chart\nx\n# B\n")
    assert [s.title for s in secs] == ["A"]
    assert m.split_blocks(secs[0].body_text)[0].kind == "chart"


def test_intro_and_empty_title_and_closing_hashes():
    secs = m.parse_sections("antes\n# T ##\n##\nx\n")
    assert [(s.level, s.title) for s in secs] == [(0, ""), (1, "T"), (2, "(sem título)")]


def test_heading_only_section_skipped():
    slides, _ = m.build_slides("# Cap\n## Sub\ncorpo\n", grouping="per_heading")
    assert [s["title"] for s in slides] == ["Sub"]
    slides, _ = m.build_slides("# Cap\n## Sub\ncorpo\n", skip_empty=False, grouping="per_heading")
    assert [s["title"] for s in slides] == ["Cap", "Sub"]


def test_table_chart_mermaid_are_own_slides_with_text_around():
    t = "# S\nantes\n| a | b |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |\n\ndepois\n```chart\n{}\n```\n```mermaid\ngraph TD\n```\n```py\nx=1\n```\n"
    slides, _ = m.build_slides(t, grouping="per_heading")
    assert [s["kind"] for s in slides] == ["text", "table", "text", "chart", "diagram", "text"]
    assert [(s["part"], s["parts"]) for s in slides] == [(i, 6) for i in range(1, 7)]
    assert slides[1]["markdown"].count("\n") == 3 and "x=1" in slides[5]["markdown"]
    assert all(s["title"] == "S" for s in slides)


def test_table_without_rows_and_non_table_pipe():
    blocks = m.split_blocks("| a | b |\n|---|---|\n\ntexto | com pipe\n---\n")
    assert [(b.kind, b.rows) for b in blocks] == [("table", 0), ("text", 0)]


def test_max_level_folds_deeper_headings_into_parent():
    t = "# A\nx\n## B\ny\n### C\nz\n"
    slides, _ = m.build_slides(t, max_level=2, grouping="per_heading")
    assert [s["title"] for s in slides] == ["A", "B"]
    assert "### C" in slides[1]["markdown"] and "z" in slides[1]["markdown"]
    slides, _ = m.build_slides("## B\ny\n", max_level=1, fallback_title="doc")
    assert [(s["title"], s["level"]) for s in slides] == [("doc", 0)]


def test_no_headings_is_single_intro_with_file_name_and_include_intro():
    slides, _ = m.build_slides("só texto", fallback_title="meu-doc", include_intro=False)
    assert [(s["title"], s["level"], s["markdown"]) for s in slides] == [("meu-doc", 0, "só texto")]
    slides, _ = m.build_slides("intro\n# A\nx", include_intro=False)
    assert [s["title"] for s in slides] == ["A"]
    slides, _ = m.build_slides("intro\n# A\nx", fallback_title="doc")
    assert [s["title"] for s in slides] == ["doc", "A"]


def test_stable_ids_and_duplicates():
    a = m.build_slides("# A\none\n# B\ntwo\n# B\nthree\n", grouping="per_heading")[0]
    b = m.build_slides("# A\nONE EDITED\n# B\ntwo\n# B\nthree changed\n", grouping="per_heading")[0]
    assert [s["id"] for s in a] == [s["id"] for s in b]
    assert len({s["id"] for s in a}) == 3


def test_durations():
    long = "# L\n" + "palavra " * 600
    assert m.build_slides("# S\num dois")[0][0]["duration"] == 5
    assert m.build_slides(long)[0][0]["duration"] == 40
    mid = m.build_slides("# S\n" + "w " * 50)[0][0]["duration"]
    assert mid == 13  # 3 + 50/5
    assert m.build_slides("# S\n```chart\n{}\n```")[0][0]["duration"] == 8
    tbl = "# S\n|a|b|\n|-|-|\n" + "|1|2|\n" * 100
    assert m.build_slides(tbl)[0][0]["duration"] == 30
    assert m.build_slides("# S\n|a|b|\n|-|-|\n")[0][0]["duration"] == 6
    assert m.build_slides("# S\num dois", speed=2)[0][0]["duration"] == 2
    assert m.build_slides("# S\num dois", interval=20)[0][0]["duration"] == 20
    assert m.build_slides("# S\num dois", interval="manual")[0][0]["duration"] == 0


def test_caps_60_slides_and_60k_chars():
    slides, trunc = m.build_slides("".join(f"# T{i}\nx\n" for i in range(100)), grouping="per_heading")
    assert len(slides) == 60 and trunc
    big = "".join(f"# T{i}\n" + "a" * 20_000 + "\n" for i in range(5))
    slides, trunc = m.build_slides(big, grouping="per_heading")
    assert trunc and sum(len(s["markdown"]) for s in slides) <= 60_000 and len(slides) == 3
    slides, trunc = m.build_slides("# T\n" + "a" * 70_000)
    assert trunc and len(slides[0]["markdown"]) == 60_000


def test_outline_refs_ordinals_words():
    t = "# Notas\na b\n## X\n# Notas\nc\n## X\n"
    o = m.outline(t)
    assert [r["ref"] for r in o] == ["Notas", "Notas > X", "Notas#2", "Notas > X#2"]
    assert [r["ordinal"] for r in o] == [1, 1, 2, 2]
    assert o[0]["words"] == 2 and o[0]["level"] == 1


def test_find_section_children_and_refs():
    t = "intro\n# A\na\n## B\nb\n### C\nc\n## D\nd\n# A\nsecond\n"
    ref, md = m.find_section(t, "A", include_children=False)
    assert ref == "A" and md == "# A\na"
    _, md = m.find_section(t, "A", include_children=True)
    assert md == "# A\na\n## B\nb\n### C\nc\n## D\nd"
    _, md = m.find_section(t, "A > B", include_children=True)
    assert md == "## B\nb\n### C\nc"
    assert m.find_section(t, "B")[1] == "## B\nb\n### C\nc"
    ref, md = m.find_section(t, "A#2")
    assert ref == "A#2" and md.endswith("second")
    assert m.find_section(t, "Nada") is None and m.find_section(t, "A#3") is None


TABLE = "| m | v |\n|---|---|\n| a | 1 |\n| b | 2 |"
CHART = "```chart\nfrom: table\ntype: bar\nx: m\ny: v\n```"


def test_chart_from_table_carries_table_copy_without_extra_slide():
    for g in ("auto", "per_heading"):
        slides, _ = m.build_slides(f"# S\n{TABLE}\n\n{CHART}\n", grouping=g)
        assert [s["kind"] for s in slides] == ["table", "chart"]
        assert slides[1]["markdown"] == f"{TABLE}\n\n{CHART}"
        assert slides[1]["duration"] == slides[0]["duration"] - slides[0]["duration"] + 8


def test_chart_from_table_needs_adjacent_table_and_inline_unchanged():
    far = f"# S\n{TABLE}\n\ntexto\n\n{CHART}\n"
    assert m.build_slides(far, grouping="per_heading")[0][-1]["markdown"] == CHART
    other = f"# S\n{TABLE}\n## T\n{CHART}\n"
    assert m.build_slides(other, grouping="per_heading")[0][-1]["markdown"] == CHART
    inline = f"# S\n{TABLE}\n```chart\ntype: bar\ndata: [1]\n```\n"
    assert m.build_slides(inline, grouping="per_heading")[0][-1]["markdown"].count("|") == 0


def _words(n, w="p"):
    return " ".join(f"{w}{i}" for i in range(n))


def test_auto_groups_short_sections_user_example():
    slides, _ = m.build_slides(USER)
    assert len(slides) == 1
    s = slides[0]
    assert s["title"] == "1 abc" and s["markdown"] == "texto um\n\n### 1.1 def\n\ntexto dois"
    assert s["id"] == m.build_slides(USER, grouping="per_heading")[0][0]["id"]


def test_auto_heading_only_groups_with_child_and_alone_is_skipped():
    slides, _ = m.build_slides("# Cap\n## Sub\ncorpo\n")
    assert [(s["title"], s["markdown"]) for s in slides] == [("Cap", "### Sub\n\ncorpo")]
    slides, _ = m.build_slides("# Cap\n# Outro\ncorpo\n")
    assert [s["title"] for s in slides] == ["Outro"]


def test_auto_never_joins_level1_or_shallower_text_groups():
    t = "# A\nx\n# B\ny\n### C\nz\n## D\nw\n"  # 2 text groups only: below the 3-slide merge
    slides, _ = m.build_slides(t)
    assert [(s["title"], s["kind"]) for s in slides] == [("A", "text"), ("B", "text")]
    assert "### C" in slides[1]["markdown"] and "### D" in slides[1]["markdown"]
    slides, _ = m.build_slides("### C\nz\n## D\nw\n")  # shallower than the group's first heading
    assert [s["title"] for s in slides] == ["C", "D"]


def test_auto_target_words_limit_and_order():
    t = f"# A\n{_words(60, 'a')}\n## B\n{_words(50, 'b')}\n## C\n{_words(50, 'c')}\n"
    slides, _ = m.build_slides(t, target_words=120)
    assert [s["title"] for s in slides] == ["A", "C"]
    assert "### B" in slides[0]["markdown"] and slides[0]["markdown"].index("a0") < slides[0]["markdown"].index("b0")
    assert [(s["part"], s["parts"]) for s in slides] == [(1, 1), (1, 1)]
    assert slides[0]["duration"] == m.build_slides(t, target_words=120)[0][0]["duration"]


def test_auto_splits_big_section_on_paragraph_limits():
    paras = [_words(60, f"q{i}x") for i in range(8)]
    lst = "- a1\n\n- a2\n- a3"
    fence = "```py\n" + "\n\n".join(["x"] * 3) + "\n```"
    t = "# A\n" + "\n\n".join([*paras, lst, fence]) + "\n"
    slides, _ = m.build_slides(t, target_words=100)
    assert len(slides) > 2 and all(s["kind"] == "text" and s["title"] == "A" for s in slides)
    assert [s["part"] for s in slides] == list(range(1, len(slides) + 1))
    assert all(s["parts"] == len(slides) for s in slides)
    assert len({s["id"] for s in slides}) == len(slides)
    joined = "\n\n".join(s["markdown"] for s in slides)
    for p in paras:
        assert p in joined  # no paragraph cut
    assert any(lst in s["markdown"] for s in slides) and any(fence in s["markdown"] for s in slides)


def test_auto_giant_paragraph_stays_whole_and_per_heading_never_splits():
    t = f"# A\n{_words(600)}\n"
    assert len(m.build_slides(t)[0]) == 1
    big = "\n\n".join(_words(100, f"z{i}") for i in range(6))
    assert len(m.build_slides(f"# A\n{big}\n", grouping="per_heading")[0]) == 1


def test_three_slides_in_a_row_merge_into_slides_of_blocks():
    t = "# A\num\n\ndois\n# B\ntres\n# C\nquatro\n\ncinco\n\nseis\n"
    slides, _ = m.build_slides(t)
    assert [s["title"] for s in slides] == ["A", "C"]  # 3 in a row -> 2 blocks + 1 plain slide
    assert [(b["title"], b["paragraphs"]) for b in slides[0]["blocks"]] == [("A", 2), ("B", 1)]
    assert "blocks" not in slides[1]
    assert slides[0]["markdown"].startswith("um\n\ndois\n\n### B")
    two, _ = m.build_slides("# A\num\n# B\ndois\n")  # only two: stay separate, no blocks
    assert len(two) == 2 and all("blocks" not in s for s in two)
    assert len(m.build_slides(t, grouping="per_heading")[0]) == 3


def test_merge_mixes_kinds_and_chunks_up_to_two_blocks():
    t = f"# A\na\n{TABLE}\n## B\nb\n"
    slides, _ = m.build_slides(t)
    assert [b["kind"] for b in slides[0]["blocks"]] == ["text", "table"] and len(slides) == 2
    assert slides[0]["kind"] == "text" and slides[0]["duration"] >= 8
    many, _ = m.build_slides("".join(f"# T{i}\nx\n" for i in range(7)))
    assert [len(s.get("blocks", [])) for s in many] == [2, 2, 2, 0]


def test_text_parts_of_one_big_section_are_not_merged():
    paras = "\n\n".join(_words(60, f"q{i}x") for i in range(8))
    slides, _ = m.build_slides(f"# A\n{paras}\n", target_words=100)
    assert len(slides) > 2 and all("blocks" not in s for s in slides)
