from pathlib import Path

from smartapi.web.state import AppState


def test_page_executions_falls_back_when_pagination_query_is_unavailable(
    tmp_path: Path, monkeypatch
):
    state = AppState()
    state.data_dir = tmp_path
    (tmp_path / "executions.json").write_text(
        '[{"id":"one","started_at":"2026-08-31T10:00:00"},'
        '{"id":"two","started_at":"2026-08-31T09:00:00"}]',
        encoding="utf-8",
    )

    import smartapi.web.state as state_module

    monkeypatch.delattr(state_module.db, "query_executions_page", raising=False)
    result = state.page_executions(page=1, page_size=1)

    assert result["total"] == 2
    assert result["records"][0]["id"] == "one"


def test_page_executions_throttles_repeated_database_failures(tmp_path, monkeypatch):
    state = AppState()
    state.data_dir = tmp_path
    calls = []

    def query_page(**kwargs):
        calls.append(kwargs)
        return None

    import smartapi.web.state as state_module

    monkeypatch.setattr(state_module.db, "query_executions_page", query_page)
    state.page_executions(page=1, page_size=20)
    state.page_executions(page=1, page_size=20)

    assert len(calls) == 1
