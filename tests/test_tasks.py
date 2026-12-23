# -*- coding: utf-8 -*-
import json
import sys
import threading
import time
from collections import deque
from pathlib import Path

import app


class FakeProc:
    def __init__(self, pid=4321):
        self.pid = pid
        self.killed = False
        self.waited = False
        self._poll = None

    def poll(self):
        return self._poll

    def kill(self):
        self.killed = True
        self._poll = 1

    def wait(self, timeout=None):
        self.waited = True
        self._poll = 1
        return 1


def test_terminate_process_falls_back_when_taskkill_nonzero(monkeypatch):
    proc = FakeProc()
    calls = []

    class R:
        returncode = 1

    monkeypatch.setattr(app.subprocess, "run", lambda *a, **k: calls.append(a) or R())
    app._terminate_process(proc)
    assert calls and proc.killed is True and proc.waited is True


def test_run_capture_normal_and_timeout():
    code, out = app.run_capture([sys.executable, "-c", "print('hello')"], timeout=10)
    assert code == 0 and "hello" in out
    t0 = time.time()
    code, out = app.run_capture([sys.executable, "-c", "import time; time.sleep(10)"], timeout=0.4)
    elapsed = time.time() - t0
    assert code == -9
    assert elapsed < 4.0
    assert "timeout" in out.lower() or "超时" in out


def _mk_manager(tmp_path):
    mgr = object.__new__(app.DownloadManager)
    mgr.lock = threading.RLock()
    mgr.cv = threading.Condition(mgr.lock)
    mgr.jobs = {}
    mgr.order = []
    mgr.pending = deque()
    mgr.running = 0
    mgr._retry_timers = {}
    mgr.restored_count = 0
    mgr._persist_path = tmp_path / "jobs.json"
    return mgr


def test_queued_dismiss_removes_job_and_clear_failed_scope(tmp_path):
    mgr = _mk_manager(tmp_path)
    for jid, status in (("q1", "queued"), ("e1", "error"), ("c1", "canceled"), ("d1", "done")):
        mgr.jobs[jid] = {"id": jid, "url": "https://example.test/v", "status": status, "stage": "", "percent": 0}
        mgr.order.append(jid)
    mgr.pending.append("q1")
    mgr.dismiss_job("q1")
    assert "q1" not in mgr.jobs and "q1" not in mgr.order and "q1" not in mgr.pending
    assert mgr.bulk_action("clear_failed") == 1
    assert "e1" not in mgr.jobs and "c1" in mgr.jobs
    assert mgr.bulk_action("clear_canceled") == 1
    assert "c1" not in mgr.jobs
    assert mgr.clear_finished() == 1
    assert "d1" not in mgr.jobs


def test_resume_error_resets_attempts_and_cancels_timer(tmp_path):
    mgr = _mk_manager(tmp_path)
    mgr.jobs["e1"] = {"id": "e1", "url": "https://example.test/v", "status": "error", "stage": "",
                      "percent": 0, "attempts": 2, "error": "x", "_auto": True}
    mgr.order.append("e1")
    timer = threading.Timer(10, lambda: None)
    mgr._retry_timers["e1"] = timer
    assert mgr.resume_job("e1") is True
    assert mgr.jobs["e1"]["status"] == "queued"
    assert mgr.jobs["e1"]["attempts"] == 0
    assert "e1" not in mgr._retry_timers
    # timer callback must not requeue/alter an already queued job
    mgr._fire_auto_requeue("e1")
    assert mgr.jobs["e1"]["status"] == "queued"


def test_cancel_error_job_stops_auto_retry(tmp_path):
    mgr = _mk_manager(tmp_path)
    mgr.jobs["e1"] = {"id": "e1", "url": "https://example.test/v", "status": "error", "stage": "3 秒后自动重试",
                      "percent": 50, "attempts": 0, "error": "x"}
    mgr.order.append("e1")
    fired = []
    mgr._retry_timers["e1"] = threading.Timer(10, lambda: fired.append(1))
    mgr.cancel_job("e1")
    assert mgr.jobs["e1"]["status"] == "canceled"
    assert "e1" not in mgr._retry_timers
    mgr._auto_requeue("e1")
    assert mgr.jobs["e1"]["status"] == "canceled"
    assert mgr.jobs["e1"]["percent"] == 0.0


def test_pause_all_for_exit_persists_paused(tmp_path):
    mgr = _mk_manager(tmp_path)
    mgr.jobs["r1"] = {"id": "r1", "url": "https://example.test/v", "status": "running", "stage": "", "percent": 20}
    mgr.jobs["q1"] = {"id": "q1", "url": "https://example.test/v", "status": "queued", "stage": "", "percent": 0}
    mgr.order = ["r1", "q1"]
    mgr.pause_all_for_exit()
    assert mgr.jobs["r1"]["status"] == "paused" and mgr.jobs["q1"]["status"] == "paused"
    data = json.loads(mgr._persist_path.read_text(encoding="utf-8"))
    assert all(x["status"] == "paused" for x in data)


def test_load_history_marks_interrupted_paused(tmp_path):
    mgr = _mk_manager(tmp_path)
    mgr._persist_path.write_text(json.dumps([
        {"id": "a", "url": "https://example.test/v", "status": "running"},
        {"id": "b", "url": "https://example.test/v", "status": "queued"},
        {"id": "c", "url": "https://example.test/v", "status": "done"},
    ]), encoding="utf-8")
    mgr._load_history()
    assert mgr.jobs["a"]["status"] == "paused" and "继续" in mgr.jobs["a"]["stage"]
    assert mgr.jobs["b"]["status"] == "paused"
    assert mgr.jobs["c"]["status"] == "done"
    assert mgr.restored_count == 2


def test_add_job_validates_and_batches_persist(tmp_path):
    mgr = _mk_manager(tmp_path)
    mgr.api = type("A", (), {"_settings": {}})()
    assert mgr.add_job({"url": ""}) is None
    assert mgr.add_job({"url": "x" * 5000}) is None
    assert mgr.add_job("bad") is None
    jid = mgr.add_job({"url": "https://example.test/v", "title": "t", "mode": "video"}, persist=False)
    assert jid and jid in mgr.jobs
    assert not mgr._persist_path.exists()
    mgr.persist_now()
    assert mgr._persist_path.is_file()


def test_cleanup_partial_files(tmp_path):
    target = tmp_path / "video.mp4"
    target.write_bytes(b"final")
    (tmp_path / "video.mp4.part").write_bytes(b"p")
    (tmp_path / "video.mp4.part-Frag1").write_bytes(b"p")
    (tmp_path / "video.f137.mp4.part").write_bytes(b"stream")
    (tmp_path / "video.mp4.ytdl").write_text("{}", encoding="utf-8")
    other = tmp_path / "other.mp4.part"
    other.write_bytes(b"other")
    assert app._cleanup_partial_files(str(target)) == 4
    assert target.is_file(), "target body must NEVER be deleted"
    assert not (tmp_path / "video.mp4.part").exists()
    assert not (tmp_path / "video.mp4.part-Frag1").exists()
    assert not (tmp_path / "video.f137.mp4.part").exists()
    assert not (tmp_path / "video.mp4.ytdl").exists()
    assert other.exists()


def test_cleanup_partial_files_respects_since(tmp_path):
    import os
    target = tmp_path / "v.mp4"
    old_part = tmp_path / "v.mp4.part"
    old_part.write_bytes(b"old")
    old_time = time.time() - 3600
    os.utime(old_part, (old_time, old_time))
    new_part = tmp_path / "v.mp4.part-Frag9"
    new_part.write_bytes(b"new")
    now = time.time()
    assert app._cleanup_partial_files(str(target), since=now) == 1
    assert old_part.exists() and not new_part.exists()


def _bare_manager(tmp_path):
    import threading
    from collections import deque
    mgr = object.__new__(app.DownloadManager)
    mgr.lock = threading.RLock()
    mgr.cv = threading.Condition(mgr.lock)
    mgr.jobs = {}
    mgr.order = []
    mgr.pending = deque()
    mgr.running = 0
    mgr._retry_timers = {}
    mgr.restored_count = 0
    mgr._persist_path = tmp_path / "jobs.json"
    return mgr


def test_cancel_during_popen_window_still_stops_process(tmp_path, monkeypatch):
    import io
    mgr = _bare_manager(tmp_path)
    mgr.jobs["j1"] = {"id": "j1", "url": "https://example.test/v", "status": "queued",
                      "mode": "video", "subtitles": False, "title": "t", "percent": 0}
    mgr.order.append("j1")
    killed = []

    class FakeProc:
        pid = 99123
        stdout = io.StringIO("")

        def poll(self):
            return 0

        def wait(self):
            return 0

        def kill(self):
            pass

    fake = FakeProc()

    class FakeApi:
        _settings = {"auto_retry": False}

        def build_download_cmd(self, job):
            return ["fake-ytdlp"]

        def _tray_notify(self, *a):
            pass

    mgr.api = FakeApi()
    orig_popen = app.subprocess.Popen

    def slow_popen(args, *a, **k):
        if isinstance(args, list) and args and args[0] == "fake-ytdlp":
            # Cancel arrives after status='running' but before _proc is stored.
            mgr.cancel_job("j1")
            return fake
        return orig_popen(args, *a, **k)

    monkeypatch.setattr(app.subprocess, "Popen", slow_popen)
    monkeypatch.setattr(app, "_attach_proc_job", lambda p: None)
    monkeypatch.setattr(app, "_close_proc_job", lambda p: None)
    monkeypatch.setattr(app, "_terminate_process", lambda proc, **k: killed.append(proc))
    app.DownloadManager._run_job(mgr, "j1")
    assert killed == [fake], "process started in cancel window must be terminated once _proc is known"
    assert mgr.jobs["j1"]["status"] == "canceled"
    assert mgr.jobs["j1"]["status"] != "done"


def test_dismiss_queued_during_build_cmd_never_starts_process(tmp_path, monkeypatch):
    mgr = _bare_manager(tmp_path)
    mgr.jobs["j1"] = {"id": "j1", "url": "https://example.test/v", "status": "queued",
                      "mode": "video", "subtitles": False, "title": "t", "percent": 0}
    mgr.order.append("j1")
    spawned = []

    class FakeApi:
        _settings = {}

        def build_download_cmd(self, job):
            mgr.dismiss_job("j1")  # user removes queued job while command is being built
            return ["fake"]

        def _tray_notify(self, *a):
            pass

    orig_popen = app.subprocess.Popen

    def guarded_popen(args, *a, **k):
        if isinstance(args, list) and args and args[0] == "fake":
            spawned.append(args)
            raise AssertionError("must not spawn yt-dlp")
        return orig_popen(args, *a, **k)

    mgr.api = FakeApi()
    monkeypatch.setattr(app.subprocess, "Popen", guarded_popen)
    app.DownloadManager._run_job(mgr, "j1")
    assert spawned == []
    assert "j1" not in mgr.jobs


def test_job_object_terminates_assigned_process():
    if app.os.name != "nt":
        return
    import subprocess
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                            creationflags=app.CREATE_NO_WINDOW)
    job = app._attach_proc_job(proc)
    try:
        app._terminate_process(proc, timeout=5)
        assert proc.poll() is not None
    finally:
        app._close_proc_job(proc)
        try:
            proc.kill()
        except Exception:
            pass


def test_build_download_cmd_includes_tmp_marker(dummy_api, tmp_path, monkeypatch):
    dummy_api._settings["output_dir"] = str(tmp_path)
    monkeypatch.setattr(app, "YTDLP", Path("yt-dlp.exe"))
    monkeypatch.setattr(app, "FFMPEG_DIR", tmp_path)
    cmd = app.Api.build_download_cmd(dummy_api, {"url": "https://example.test/v", "mode": "video"})
    idxs = [i for i, x in enumerate(cmd) if x == "--print"]
    prints = [cmd[i + 1] for i in idxs]
    assert "before_dl:@TMP|%(filename)s|%(ext)s" in prints
    assert any(p.startswith("after_move:@FILE|") for p in prints)


def test_atmp_real_format_sets_exact_target_and_cancel_cleans(tmp_path, monkeypatch):
    import io
    target = tmp_path / "u - video.mp4"
    target.write_bytes(b"preexisting-or-partial-body")
    (tmp_path / "u - video.mp4.part").write_bytes(b"partial")
    (tmp_path / "u - video.mp4.part-Frag1").write_bytes(b"frag")

    class FakeProc:
        pid = 99881
        stdout = io.StringIO(f"@TMP|{target}|mp4\n")

        def poll(self):
            return -9

        def wait(self):
            return -9

        def kill(self):
            pass

    mgr = _bare_manager(tmp_path)
    mgr.jobs["j1"] = {"id": "j1", "url": "https://example.test/v", "status": "queued", "mode": "video",
                      "subtitles": False, "title": "t", "percent": 0, "_cancel": False}

    class FakeApi:
        _settings = {"auto_retry": False}

        def build_download_cmd(self, job):
            return ["fake-ytdlp"]

        def _tray_notify(self, *a):
            pass

    mgr.api = FakeApi()
    monkeypatch.setattr(app.subprocess, "Popen", lambda *a, **k: FakeProc())
    monkeypatch.setattr(app, "_attach_proc_job", lambda p: None)
    monkeypatch.setattr(app, "_close_proc_job", lambda p: None)
    # Cancel after @TMP has been parsed (just before proc.wait()).
    orig_wait = FakeProc.wait

    def cancel_on_wait(self):
        mgr.cancel_job("j1")
        return -9

    monkeypatch.setattr(FakeProc, "wait", cancel_on_wait)
    monkeypatch.setattr(app, "_terminate_process", lambda p, **k: None)
    app.DownloadManager._run_job(mgr, "j1")
    assert mgr.jobs["j1"].get("_tmp_target") == str(target), "must not double-append extension"
    assert mgr.jobs["j1"]["status"] == "canceled"
    assert target.exists(), "target file body itself must be preserved"
    assert not (tmp_path / "u - video.mp4.part").exists()
    assert not (tmp_path / "u - video.mp4.part-Frag1").exists()


def test_cancel_does_not_delete_partials_shared_by_another_running_job(tmp_path, monkeypatch):
    import io
    target = tmp_path / "shared.mp4"
    part = tmp_path / "shared.mp4.part"
    part.write_bytes(b"active download partial")

    class FakeProc:
        pid = 99882
        stdout = io.StringIO("")

        def poll(self):
            return -9

        def wait(self):
            return -9

        def kill(self):
            pass

    mgr = _bare_manager(tmp_path)
    mgr.jobs["c1"] = {"id": "c1", "url": "https://example.test/a", "status": "queued", "mode": "video",
                      "subtitles": False, "title": "t", "percent": 0}
    mgr.jobs["r2"] = {"id": "r2", "url": "https://example.test/b", "status": "running", "mode": "video",
                      "title": "t", "percent": 20, "_tmp_target": str(target)}

    class FakeApi:
        _settings = {"auto_retry": False}

        def build_download_cmd(self, job):
            # c1 gets same target while r2 is still running with that target.
            job["_tmp_target"] = str(target)
            job["_cancel"] = True
            return ["fake-ytdlp"]

        def _tray_notify(self, *a):
            pass

    mgr.api = FakeApi()
    monkeypatch.setattr(app.subprocess, "Popen", lambda *a, **k: FakeProc())
    monkeypatch.setattr(app, "_attach_proc_job", lambda p: None)
    monkeypatch.setattr(app, "_close_proc_job", lambda p: None)
    monkeypatch.setattr(app, "_terminate_process", lambda p, **k: None)
    app.DownloadManager._run_job(mgr, "c1")
    assert part.exists(), "shared partial owned by another running job must not be deleted"
