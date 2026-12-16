"""Tests for the pywebview native save bridge used by the desktop window."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import desktop_app


class FakeJobs:
    def __init__(self, job: dict | None) -> None:
        self._job = job

    def get(self, job_id: str):
        return self._job if job_id == "j1" else None


class FakeHttpd:
    def __init__(self, job: dict | None = None) -> None:
        self.job_store = FakeJobs(job)


def test_rejects_wrong_token() -> None:
    api = desktop_app.DesktopApi(FakeHttpd({}), "secret")
    result = api.save_output("j1", "file", "nope")
    assert result["ok"] is False
    assert "令牌" in result["error"]


def test_missing_job() -> None:
    api = desktop_app.DesktopApi(FakeHttpd(None), "secret")
    result = api.save_output("gone", "file", "secret")
    assert result["ok"] is False
    assert "任务不存在" in result["error"]


def test_missing_output_file(tmp_path: Path) -> None:
    job = {"pdf_path": tmp_path / "not-generated.png"}
    api = desktop_app.DesktopApi(FakeHttpd(job), "secret")
    result = api.save_output("j1", "file", "secret")
    assert result["ok"] is False
    assert "尚未生成" in result["error"]


def test_canceled_save_dialog(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "src.png"
    source.write_bytes(b"png-bytes")
    job = {"pdf_path": source}

    window = SimpleNamespace(create_file_dialog=lambda *a, **k: None)
    fake_webview = SimpleNamespace(
        SAVE_DIALOG=30,
        active_window=lambda: window,
        windows=[window],
    )
    monkeypatch.setitem(sys.modules, "webview", fake_webview)

    api = desktop_app.DesktopApi(FakeHttpd(job), "secret")
    result = api.save_output("j1", "file", "secret")
    assert result == {"ok": False, "canceled": True}


def test_save_output_copies_file_to_chosen_destination(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "shot.redacted.png"
    source.write_bytes(b"redacted-bytes")
    destination = tmp_path / "chosen.png"
    job = {"pdf_path": source}

    captured: dict = {}

    def create_dialog(dialog_type, **kwargs):
        captured["save_filename"] = kwargs.get("save_filename")
        captured["file_types"] = kwargs.get("file_types")
        return str(destination)

    window = SimpleNamespace(create_file_dialog=create_dialog)
    fake_webview = SimpleNamespace(
        SAVE_DIALOG=30,
        active_window=lambda: window,
        windows=[window],
    )
    monkeypatch.setitem(sys.modules, "webview", fake_webview)

    api = desktop_app.DesktopApi(FakeHttpd(job), "secret")
    result = api.save_output("j1", "file", "secret")

    assert result["ok"] is True
    assert Path(result["path"]) == destination
    assert destination.read_bytes() == b"redacted-bytes"
    assert captured["save_filename"] == "shot.redacted.png"
    assert any("PNG" in item for item in captured["file_types"])


def test_save_report_uses_report_path(tmp_path: Path, monkeypatch) -> None:
    report = tmp_path / "report.json"
    report.write_text("{}", encoding="utf-8")
    destination = tmp_path / "chosen.json"
    job = {"pdf_path": tmp_path / "x.png", "report_path": report}

    window = SimpleNamespace(create_file_dialog=lambda *a, **k: (str(destination),))
    fake_webview = SimpleNamespace(
        SAVE_DIALOG=30,
        active_window=lambda: window,
        windows=[window],
    )
    monkeypatch.setitem(sys.modules, "webview", fake_webview)

    api = desktop_app.DesktopApi(FakeHttpd(job), "secret")
    result = api.save_output("j1", "report", "secret")
    assert result["ok"] is True
    assert destination.exists()
