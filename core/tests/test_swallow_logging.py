import logging

from platform_core import vault_history


def test_corrupt_history_cursors_are_logged_not_raised(tmp_path, monkeypatch, caplog):
    bad = tmp_path / "cursors.json"
    bad.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(vault_history, "_cp", lambda: bad)
    with caplog.at_level(logging.DEBUG, logger=vault_history._log.name):
        assert vault_history._read_cursors() == {}
    assert any("cursors unreadable" in r.getMessage() and r.exc_info for r in caplog.records)
