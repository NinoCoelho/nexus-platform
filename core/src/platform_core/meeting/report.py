# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""The report written when a meeting ends (``meetings/<id>/note.md``).

What the report looks like is a meta prompt the USER owns: ``meetings/report-template.md`` in the vault (created with a
sensible default the first time a meeting starts; edit it in the satellite note window, the Vault or by asking the chat).
The report is written by the ladder in :mod:`.ladder` (one call, part by part, section by section) and, when no
model can, without AI. The template is plain markdown instructions plus the structure wanted; ``{{title}}``, ``{{topic}}``, ``{{date}}``,
``{{duration}}`` are filled in. The model only sees the transcript, the typed notes and the list of drafts.
"""

from __future__ import annotations

import datetime as _dt
import logging
import re
from typing import Awaitable, Callable

from .. import vault
from . import ladder
from .coverage import extractive
from .presets import language
from .profile import MeetingContext, system_block

log = logging.getLogger(__name__)
Complete = Callable[[str, str, bool], Awaitable[str]]

TEMPLATE_PATH = "meetings/report-template.md"
MIN_LINES = 3  # fewer spoken lines than this and there is nothing worth a report
BUDGET_S = 900  # all the model calls of one report; the routes wait a little longer than this

DEFAULT_TEMPLATE = """---
type: meeting-report-template
---

# Modelo do relatório da reunião

Este arquivo é o "meta prompt" do relatório final: edite à vontade. O texto abaixo é enviado ao modelo junto com a
transcrição. Pode usar {{title}}, {{topic}}, {{date}} e {{duration}}.

Escreva o relatório no idioma em que a reunião foi falada. Seja objetivo, use somente o que está na transcrição e
nas anotações, e marque como "(a confirmar)" o que for dedução sua. Não invente nomes, prazos nem números.

Estrutura do relatório (markdown):

## Resumo
Cinco linhas no máximo: o que foi discutido e o resultado.

## Pontos principais
Os assuntos tratados, na ordem, cada um com 1 a 3 linhas.

## Decisões
Lista do que foi decidido, quem decidiu e o motivo, quando disser.

## Itens de ação
Tabela com as colunas: Ação | Responsável | Prazo | Contexto. Use "—" quando não foi dito.

## Problemas e riscos identificados
Problemas levantados, riscos, bloqueios e dependências, com a gravidade percebida (alta/média/baixa).

## Perguntas em aberto
O que ficou sem resposta e quem poderia responder.

## Termos e siglas
Termos técnicos, siglas e processos de negócio citados, com uma linha de explicação.

## Próximos passos
O que acontece depois desta reunião e quando.
"""

_SYSTEM = (
    "You write the final report of a meeting someone just attended. Follow the TEMPLATE below exactly: it is the user's "
    "own instruction for the report's content, structure and tone. Use ONLY the transcript, the notes the user typed "
    "and the list of drafts; never invent facts, names, dates or numbers. Lines marked 'Você' are the user, 'Outros' "
    "are the other participants (names are rarely known). Output only the report in markdown, no preamble.\n\n"
    "TEMPLATE:\n{template}"
)

DEFAULT_TEMPLATES = {
    "pt": DEFAULT_TEMPLATE,
    "en": """---
type: meeting-report-template
---

# Meeting report template

This file is the "meta prompt" of the final report: edit it freely. The text below is sent to the model with the
transcript. You can use {{title}}, {{topic}}, {{date}} and {{duration}}.

Write the report in the language the meeting was spoken in. Be objective, use only what is in the transcript and the
notes, and mark your own inferences as "(to confirm)". Do not invent names, dates or numbers.

Report structure (markdown):

## Summary
Five lines at most: what was discussed and the outcome.

## Main points
The subjects covered, in order, 1 to 3 lines each.

## Decisions
What was decided, who decided and why, when said.

## Action items
A table with the columns: Action | Owner | Due | Context. Use "—" when it was not said.

## Problems and risks
Problems raised, risks, blockers and dependencies, with the perceived severity (high/medium/low).

## Open questions
What was left unanswered and who could answer it.

## Terms and acronyms
Technical terms, acronyms and business processes mentioned, one line each.

## Next steps
What happens after this meeting and when.
""",
    "es": """---
type: meeting-report-template
---

# Plantilla del informe de la reunión

Este archivo es el "meta prompt" del informe final: edítalo libremente. El texto de abajo se envía al modelo junto con
la transcripción. Puedes usar {{title}}, {{topic}}, {{date}} y {{duration}}.

Escribe el informe en el idioma en que se habló la reunión. Sé objetivo, usa solo lo que está en la transcripción y
las notas, y marca tus deducciones como "(por confirmar)". No inventes nombres, plazos ni cifras.

Estructura del informe (markdown):

## Resumen
Cinco líneas como máximo: qué se trató y el resultado.

## Puntos principales
Los temas tratados, en orden, de 1 a 3 líneas cada uno.

## Decisiones
Qué se decidió, quién y por qué, cuando se diga.

## Acciones
Tabla con las columnas: Acción | Responsable | Plazo | Contexto. Usa "—" cuando no se haya dicho.

## Problemas y riesgos
Problemas, riesgos, bloqueos y dependencias, con la gravedad percibida (alta/media/baja).

## Preguntas abiertas
Lo que quedó sin respuesta y quién podría responder.

## Términos y siglas
Términos técnicos, siglas y procesos citados, una línea cada uno.

## Próximos pasos
Qué ocurre después de esta reunión y cuándo.
""",
}

def ensure_template(lang: str | None = None) -> None:
    """Creates the default template the first time; never touches one the user already has."""
    try:
        if not vault.resolve_path(TEMPLATE_PATH).exists():
            vault.write_file(TEMPLATE_PATH, DEFAULT_TEMPLATES[language(lang)])
    except Exception:  # noqa: BLE001 — plan mode / shared folder: the report falls back to the built-in default
        log.warning("[meeting] cannot create the report template", exc_info=True)


def load_template(path: str = "") -> str:
    """The report template: the profile's when it exists, else the user's global one, else the built-in default."""
    if path:
        try:
            own = re.sub(r"^---\n.*?\n---\n?", "", vault.resolve_path(path).read_text(encoding="utf-8"), count=1, flags=re.S).strip()
            if own:
                return own
        except Exception:  # noqa: BLE001
            log.info("[meeting] profile template %r unreadable; using the global one", path)
    try:
        raw = vault.resolve_path(TEMPLATE_PATH).read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001
        raw = ""
    raw = re.sub(r"^---\n.*?\n---\n?", "", raw, count=1, flags=re.S).strip()
    return raw or re.sub(r"^---\n.*?\n---\n?", "", DEFAULT_TEMPLATE, count=1, flags=re.S).strip()


def fill(template: str, **vals: str) -> str:
    for k, v in vals.items():
        template = template.replace("{{" + k + "}}", v)
    return template


def _one(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()[:120]


def duration_label(seconds: float) -> str:
    m = int(seconds // 60)
    return f"{m // 60}h{m % 60:02d}" if m >= 60 else f"{m} min"


async def condense(complete: Complete, text: str, limit: int = 60000) -> str:
    """``text`` summarized part by part until it fits ``limit`` characters."""
    return await ladder.condense(ladder.Run(complete, ladder.model_window(), BUDGET_S), text, limit)


async def generate(
    complete: Complete,
    *,
    meeting_id: str,
    folder: str,
    title: str,
    topic: str,
    transcript: str,
    lines: int,
    elapsed: float,
    artifacts: list[tuple[str, str]],
    now: "_dt.datetime | None" = None,
    context: "MeetingContext | None" = None,
    instructions: str = "",
    fallback: bool = True,
) -> str | None:
    """Writes ``<folder>/note.md`` and returns its vault path.

    None when the meeting was too short to report on, or when no model could write it and ``fallback`` is off (with it
    on, a report assembled without AI is written and marked ``report: fallback``)."""
    if lines < MIN_LINES:
        return None
    now = now or _dt.datetime.now()
    template = fill(
        load_template(context.report_template if context else ""),
        title=title or "Reunião",
        topic=topic or "",
        date=now.strftime("%Y-%m-%d"),
        duration=duration_label(elapsed),
    )
    listing = "\n".join(f"- {label}: {path}" for label, path in artifacts) or "(none)"
    header = (
        f"Meeting: {title or meeting_id}\nTopic detected: {topic or 'unknown'}\nDuration: {duration_label(elapsed)}\n"
        f"Drafts written during the meeting:\n{listing}"
    )
    extra = system_block(context)
    if instructions.strip():
        extra += f"\n\nThe user asked for this version of the report:\n{instructions.strip()[:2000]}"
    prep = ladder.Prep(header, template, _SYSTEM.replace("{template}", template) + extra, extra)
    run = ladder.Run(complete, ladder.model_window(), BUDGET_S)
    report = await ladder.climb(run, prep, transcript)
    without_ai = report is None
    if without_ai:
        if not fallback:
            return None
        report = extractive(transcript)
    links = ["- [Transcrição](transcript.md)"] + [f"- [{label}](artifacts/{path.rsplit('/', 1)[-1]})" for label, path in artifacts]
    head = (
        "---\ntype: meeting-note\n"
        f"meeting: {meeting_id}\ntitle: {_one(title or 'Reunião')}\n"
        f"topic: {_one(topic)}\ndate: {now.strftime('%Y-%m-%d')}\nduration: {duration_label(elapsed)}\n"
        f"template: {context.report_template if context and context.report_template else TEMPLATE_PATH}\n"
        + (f"profile: {_one(context.name)}\n" if context and context.name else "")
        + ("report: fallback\n" if without_ai else "")
        + "---\n\n"
    )
    rel = f"{folder}/note.md"
    vault.write_file(rel, head + report + "\n\n## Arquivos da reunião\n" + "\n".join(links) + "\n")
    return rel


async def regenerate(complete: Complete, meeting_id: str, instructions: str = "") -> None:
    """Writes the report of a filed meeting again, keeping the current one so it can be brought back."""
    from . import store
    from .profile import MeetingContext

    m = store.read_meeting(meeting_id)
    old = vault.resolve_path(f"{m['folder']}/note.md")
    previous = old.read_text(encoding="utf-8") if old.is_file() else ""
    template = store.front(previous).get("template", "")
    lines = store.spoken_lines(m["transcript"])
    if lines < MIN_LINES:
        raise store.MeetingError("the meeting is too short for a report")
    try:
        started = _dt.datetime.fromisoformat(m["started"])
    except ValueError:
        started = None
    written = await generate(
        complete,
        meeting_id=meeting_id,
        folder=m["folder"],
        title=m["title"],
        topic=m["topic"],
        transcript=m["transcript"],
        lines=lines,
        elapsed=m["duration_s"],
        artifacts=[(a["label"], a["path"]) for a in m["artifacts"]],
        now=started,
        context=MeetingContext(name=m["profile"], report_template="" if template == TEMPLATE_PATH else template),
        instructions=instructions,
        fallback=not previous,  # never trade an existing report for the one without AI
    )
    if not written:
        raise RuntimeError("the model could not write the report")
    if previous:
        vault.write_file_bytes(f"{m['folder']}/{store.NOTE_BACKUP}", previous.encode("utf-8"))
    if m["tags"]:
        store.update_meeting(meeting_id, tags=m["tags"])

