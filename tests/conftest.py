# -*- coding: utf-8 -*-
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app  # noqa: E402


class DummyManager:
    def __init__(self):
        self.cv = threading.Condition()
        self.jobs = []

    def has_active(self):
        return False

    def persist_now(self):
        pass

    def snapshot(self):
        return {"jobs": list(self.jobs)}

    def kill_all(self):
        pass

    def pause_all_for_exit(self):
        pass


@pytest.fixture
def api_env(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "DATA_DIR", tmp_path)
    monkeypatch.setattr(app, "SETTINGS_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(app, "UI_STATE_PATH", tmp_path / "ui_state.json")
    monkeypatch.setattr(app, "LOG_PATH", tmp_path / "app.log")
    return tmp_path


@pytest.fixture
def dummy_api(api_env, monkeypatch):
    api = object.__new__(app.Api)
    api._window = None
    api._cdp_port = 0
    api._login_state = None
    api._login_lock = threading.RLock()
    api._clip_ignored = set()
    api._clip_session_ignored = set()
    api._update_lock = threading.RLock()
    api._update_state = {"phase": "idle"}
    api._settings_lock = threading.RLock()
    api._parse_lock = threading.RLock()
    api._parse_procs = {}
    api._parse_cancelled = set()
    api._settings = dict(app.DEFAULT_SETTINGS)
    api._settings["output_dir"] = str(api_env / "out")
    api._extractors = {"total": 0, "broken": 0, "working": 0, "items": []}
    api._platforms = {"groups": []}
    api._runtimes = []
    api._manager = DummyManager()
    api._tray = None
    api._quitting = False
    api._ytdlp_version = ""
    api._ffmpeg_version = ""
    api._restored_jobs = 0
    monkeypatch.setattr(app, "log", lambda *a, **k: None)
    return api
