"""Card comments tell assignees, earlier commenters and mentioned people."""

from __future__ import annotations

import pytest

from platform_core import assignments


@pytest.fixture
def calls():
    got: list[dict] = []
    assignments.set_hook(lambda p: got.append(p) or {"results": []})
    yield got
    assignments.set_hook(None)


def test_mentions_need_the_at_prefix() -> None:
    assert assignments.mentioned("ping @Ana@x.com. cc bob@x.com and @luis") == ["ana@x.com"]


def test_recipients_exclude_the_author_and_put_mentions_first(calls) -> None:
    assignments.notify_comment(
        "kanban_card", "Shared/a/b.md", "c1", "T", "see @z@x.com", author="me@x.com",
        assignees=["me@x.com", "bot:ops", "ana@x.com"], authors=["agent", "bia@x.com", "me@x.com"])
    assert calls[0]["assignees"] == ["z@x.com", "ana@x.com", "bia@x.com"]
    assert calls[0]["event"] == "comment"


def test_nobody_to_tell_makes_no_call(calls) -> None:
    assignments.notify_comment("kanban_card", "p", "c", "T", "x", author="me@x.com",
                               assignees=["me@x.com"], authors=["agent"])
    assert calls == []
