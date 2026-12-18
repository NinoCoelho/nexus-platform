"""md_sections: sections, blocks, slides, durations and section excerpts."""

from __future__ import annotations

from platform_core.dashboards import md_sections as m

USER = "# 1 abc\ntexto um\n## 1.1 def\ntexto dois\n"


def test_user_example_parent_excludes_child():
    secs = m.parse_sections(USER)
    assert [(s.level, s.title) for s in secs] == [(1, "1 abc"), (2, "1.1 def")]
    assert secs[0].body_text == "texto um" and secs[1].body_text == "texto dois"
    slides, trunc = m.build_slides(USER)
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
    slides, _ = m.build_slides("# Cap\n## Sub\ncorpo\n")
    assert [s["title"] for s in slides] == ["Sub"]
    slides, _ = m.build_slides("# Cap\n## Sub\ncorpo\n", skip_empty=False)
    assert [s["title"] for s in slides] == ["Cap", "Sub"]


def test_table_chart_mermaid_are_own_slides_with_text_around():
    t = "# S\nantes\n| a | b |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |\n\ndepois\n```chart\n{}\n```\n```mermaid\ngraph TD\n```\n```py\nx=1\n```\n"
    slides, _ = m.build_slides(t)
    assert [s["kind"] for s in slides] == ["text", "table", "text", "chart", "diagram", "text"]
    assert [(s["part"], s["parts"]) for s in slides] == [(i, 6) for i in range(1, 7)]
    assert slides[1]["markdown"].count("\n") == 3 and "x=1" in slides[5]["markdown"]
    assert all(s["title"] == "S" for s in slides)


def test_table_without_rows_and_non_table_pipe():
    blocks = m.split_blocks("| a | b |\n|---|---|\n\ntexto | com pipe\n---\n")
    assert [(b.kind, b.rows) for b in blocks] == [("table", 0), ("text", 0)]


def test_max_level_folds_deeper_headings_into_parent():
    t = "# A\nx\n## B\ny\n### C\nz\n"
    slides, _ = m.build_slides(t, max_level=2)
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
    a = m.build_slides("# A\none\n# B\ntwo\n# B\nthree\n")[0]
    b = m.build_slides("# A\nONE EDITED\n# B\ntwo\n# B\nthree changed\n")[0]
    assert [s["id"] for s in a] == [s["id"] for s in b]
    assert len({s["id"] for s in a}) == 3


def test_durations():
    long = "# L\n" + "palavra " * 600
    assert m.build_slides("# S\num dois")[0][0]["duration"] == 8
    assert m.build_slides(long)[0][0]["duration"] == 60
    mid = m.build_slides("# S\n" + "w " * 33)[0][0]["duration"]
    assert mid == 15  # 5 + 33/3.3
    assert m.build_slides("# S\n```chart\n{}\n```")[0][0]["duration"] == 12
    tbl = "# S\n|a|b|\n|-|-|\n" + "|1|2|\n" * 100
    assert m.build_slides(tbl)[0][0]["duration"] == 45
    assert m.build_slides("# S\n|a|b|\n|-|-|\n")[0][0]["duration"] == 10
    assert m.build_slides("# S\num dois", speed=2)[0][0]["duration"] == 4
    assert m.build_slides("# S\num dois", interval=20)[0][0]["duration"] == 20
    assert m.build_slides("# S\num dois", interval="manual")[0][0]["duration"] == 0


def test_caps_60_slides_and_60k_chars():
    slides, trunc = m.build_slides("".join(f"# T{i}\nx\n" for i in range(100)))
    assert len(slides) == 60 and trunc
    big = "".join(f"# T{i}\n" + "a" * 20_000 + "\n" for i in range(5))
    slides, trunc = m.build_slides(big)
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
