"""The report ladder: direct, rolling, sections and the report without AI, with a fake model."""

import json
import re

import pytest

from platform_core import vault
from platform_core.meeting import ladder
from platform_core.meeting import report as rp
from platform_core.meeting.coverage import coverage, extractive

GOOD = "## Resumo\nEles trataram do plano de migração e do orçamento, e combinaram os próximos passos.\n" * 1


@pytest.fixture
def vault_root(tmp_path, monkeypatch):
    monkeypatch.setattr(vault, "_vault_root", lambda: tmp_path)
    return tmp_path


@pytest.fixture
def window(monkeypatch):
    def set_(n):
        monkeypatch.setattr(ladder, "model_window", lambda: n)

    set_(200_000)
    return set_


def transcript(minutes):
    out = []
    for m in range(minutes):
        for k in range(3):
            out.append(f"[00:{m:02d}:{k * 20:02d}] **Outros:** discutindo o roadmap do trimestre, SENT-{m:04d} item {k} do plano")
    out.append("[00:00:30] > **Você escreveu** perguntar ao financeiro")
    return "\n".join(out)


class Model:
    """Answers each kind of prompt; ``fail`` names the kinds that raise."""

    def __init__(self, fail=(), direct=None, error="boom", limit=0):
        self.fail, self.direct, self.error, self.limit = set(fail), direct, error, limit
        self.calls = []

    async def __call__(self, system, user, fast):
        kind = "ops" if "structured notes" in system else "section" if "ONE section" in system else \
            "extract" if system.startswith("Extract") else "direct"
        self.calls.append((kind, system, user, fast))
        if self.limit and len(system) + len(user) > self.limit:
            raise RuntimeError("400: prompt is too long for the context limit of 4096")
        if kind in self.fail:
            raise RuntimeError(self.error)
        if kind == "ops":
            found = dict.fromkeys(re.findall(r"SENT-\d{4}", user.split("NEW FRAGMENT")[1]))
            return json.dumps({"ops": [{"op": "add", "section": "Pontos principais", "text": f"{s} discutido"} for s in found]})
        if kind == "extract":
            return "\n".join(f"- {s}" for s in dict.fromkeys(re.findall(r"SENT-\d{4}", user)))
        if kind == "section":
            section = user.split("SECTION TEMPLATE:\n")[1]
            head = section.split("\n")[0]
            body = "\n".join(f"- {s} em {head[3:]}" for s in dict.fromkeys(re.findall(r"SENT-\d{4}", user.split("FACTS:")[1])))
            return f"{head}\n{body or 'conteúdo da seção escrito a partir dos fatos da reunião'}"
        return self.direct if self.direct is not None else GOOD

    def kinds(self):
        return [c[0] for c in self.calls]


async def run(model, minutes=4, **kw):
    rel = await rp.generate(
        model, meeting_id="m1", folder="meetings/m1", title="Revisão", topic="", transcript=transcript(minutes),
        lines=minutes * 3, elapsed=minutes * 60, artifacts=[], **kw,
    )
    return vault.resolve_path(rel).read_text(encoding="utf-8") if rel else None


async def test_a_short_meeting_is_one_call(vault_root, window):
    model = Model()
    note = await run(model)
    assert model.kinds() == ["direct"] and "orçamento" in note and "report: fallback" not in note


async def test_a_long_meeting_on_a_small_model_is_read_part_by_part_and_keeps_everything(vault_root, window):
    window(8192)
    model = Model()
    note = await run(model, 60, instructions="foco em riscos")
    assert "direct" not in model.kinds() and model.kinds().count("ops") >= 3 and "extract" not in model.kinds()
    assert all(f"SENT-{m:04d}" in note for m in range(60))
    assert all(c[3] and "foco em riscos" in c[1] for c in model.calls)  # short replies on a small window
    assert max(len(c[1]) + len(c[2]) for c in model.calls) < 8192 * 3.3


async def test_bad_json_from_the_rolling_rung_falls_to_sections(vault_root, window):
    window(8192)

    class Prose(Model):
        async def __call__(self, system, user, fast):
            if "structured notes" in system:
                self.calls.append(("ops", system, user, fast))
                return "claro, aqui vão as notas"
            return await super().__call__(system, user, fast)

    model = Prose()
    note = await run(model, 40)
    assert model.kinds().count("ops") == 4  # both parts, one re-prompt each
    assert "extract" in model.kinds() and "SENT-0039" in note and "report: fallback" not in note


async def test_a_looping_direct_report_falls_to_sections(vault_root, window):
    model = Model(direct="a mesma linha\n" * 30)
    note = await run(model)
    assert model.kinds()[:2] == ["direct", "extract"] and "a mesma linha" not in note and "SENT-0003" in note


async def test_a_context_overflow_shrinks_the_window_and_reads_in_parts(vault_root, window):
    model = Model(limit=9000)
    note = await run(model, 40)
    assert model.kinds()[0] == "direct" and "ops" in model.kinds()
    assert "SENT-0039" in note and "report: fallback" not in note


async def test_a_dead_model_leaves_the_report_without_ai(vault_root, window):
    model = Model(fail={"direct", "extract"})
    note = await run(model)
    assert model.kinds() == ["direct", "extract"]
    assert "report: fallback" in note and "sem IA" in note and "## Linha do tempo" in note
    assert "perguntar ao financeiro" in note and "boom" not in note


async def test_a_hung_model_is_cut_off_and_leaves_the_report_without_ai(vault_root, window, monkeypatch):
    import asyncio

    monkeypatch.setattr(rp, "BUDGET_S", 0.05)

    async def hang(*_):
        await asyncio.sleep(30)

    assert "report: fallback" in await run(hang)


async def test_low_coverage_is_retried_and_still_beats_no_ai(vault_root, window):
    window(8192)

    class Vague(Model):
        async def __call__(self, system, user, fast):
            self.calls.append(("ops" if "structured notes" in system else "other", system, user, fast))
            if "structured notes" in system:
                return json.dumps({"ops": [{"op": "add", "section": "Resumo", "text": "conversa geral"}]})
            if "ONE section" in system:
                head = user.split("SECTION TEMPLATE:\n")[1].split("\n")[0]
                return f"{head}\ntexto vago sobre {head[3:]}, sem nada do que foi dito, mas longo o bastante para validar"
            raise RuntimeError("down")

    model = Vague()
    note = await run(model, 60)
    assert "other" in model.kinds() and "texto vago" in note and "report: fallback" not in note


async def test_regenerate_keeps_the_good_report_when_the_model_is_down(vault_root, window):
    from platform_core.meeting.transcript import TranscriptFile

    tf = TranscriptFile("2026-01-01-1000", "Revisão")
    for i in range(4):
        tf.say("me", f"vamos fechar o orçamento parte {i}", i * 10)
    tf.close()
    await rp.regenerate(Model(), tf.meeting_id)
    path = vault.resolve_path(f"{tf.folder}/note.md")
    good = path.read_text(encoding="utf-8")
    with pytest.raises(RuntimeError):
        await rp.regenerate(Model(fail={"direct", "extract"}), tf.meeting_id)
    assert path.read_text(encoding="utf-8") == good


def test_overflow_messages_are_recognised():
    assert ladder.overflow("prompt (17652 tokens) + max_tokens (2048) exceeds the context limit of 16384").limit == 16384
    assert ladder.overflow("context_length_exceeded").limit == 0
    assert ladder.overflow("401 unauthorized") is None


def test_coverage_and_the_extractive_report_need_no_model():
    t = transcript(12)
    assert coverage([t], "nada") < 0.2 < coverage([t], t)
    assert extractive(t) == extractive(t) and "roadmap" in extractive(t)
    assert "## Linha do tempo" in extractive("")
