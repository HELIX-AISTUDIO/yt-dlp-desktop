# -*- coding: utf-8 -*-
import io
import json
import sys
import threading
import time
from collections import deque
from pathlib import Path

import pytest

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


def test_share_text_keeps_part_numbers_and_does_not_duplicate_urls():
    bv = "BV1234567890"
    base = "https://www.bilibili.com/video/" + bv
    text = f"分享 {base}?p=2，{bv}?p=3 {bv} https://example.test/dash.mpd?foo=1"
    assert app._extract_supported_links(text) == [base + "?p=2", "https://example.test/dash.mpd?foo=1", base + "?p=3"]


def test_playlist_keeps_original_indices_across_unavailable_items(dummy_api):
    page = "https://example.test/list"
    parsed = dummy_api._parse_playlist({"entries": [
        {"url": "/one"}, None, {"url": "/three"}, {"url": "/eight", "playlist_index": 8}
    ], "playlist_count": 8}, page)
    assert [(e["index"], e["url"].split("/")[-1]) for e in parsed["entries"]] == [
        (1, "one"), (3, "three"), (8, "eight")]
    assert parsed["count"] == 3 and parsed["truncated"]


def test_pause_during_retry_cancels_timer_without_touching_permanent_failures(tmp_path):
    mgr = _mk_manager(tmp_path)
    q, r, failed = [mgr.add_job({"url": f"https://example.test/{i}"}, persist=False) for i in range(3)]
    mgr.pending = deque([q])
    mgr.jobs[r].update(status="error", retrying=True, attempts=1, percent=35, stage="3 秒后自动重试")
    mgr.jobs[failed].update(status="error", error="no access")
    timer = threading.Timer(5, mgr._fire_auto_requeue, args=(r,))
    mgr._retry_timers[r] = timer
    assert mgr.active_count() == 2
    assert mgr.bulk_action("clear_failed", [r]) == 0
    assert mgr.bulk_action("pause_all") == 2
    assert not mgr.has_active() and mgr.snapshot()["active"] == 0
    assert timer.finished.is_set() and not mgr._retry_timers
    mgr._fire_auto_requeue(r)
    assert mgr.jobs[r]["status"] == "paused" and mgr.jobs[r]["percent"] == 35
    assert not mgr.jobs[r]["retrying"] and mgr.jobs[r]["attempts"] == 1
    assert mgr.jobs[failed]["status"] == "error"
    assert mgr.bulk_action("resume_all") == 2
    assert sorted(mgr.pending) == sorted([q, r])


def test_retry_runs_once_and_obsolete_callback_cannot_steal_it(tmp_path):
    mgr = _mk_manager(tmp_path)
    jid = mgr.add_job({"url": "https://example.test/video"}, persist=False)
    mgr.pending.clear()
    mgr.jobs[jid].update(status="error", retrying=True)
    timer = threading.Timer(0, mgr._fire_auto_requeue, args=(jid,))
    mgr._retry_timers[jid] = timer
    mgr._fire_auto_requeue(jid)
    assert mgr._retry_timers[jid] is timer and not mgr.pending
    timer.start()
    timer.join(timeout=5)
    assert not timer.is_alive()
    assert list(mgr.pending) == [jid] and not mgr._retry_timers
    assert mgr.jobs[jid]["attempts"] == 1


@pytest.mark.parametrize("clean_exit", [True, False])
def test_long_playlist_survives_exit_and_history_limit(tmp_path, dummy_api, monkeypatch, clean_exit):
    monkeypatch.setattr(app, "YTDLP", Path("yt-dlp.exe"))
    mgr = dummy_api._manager = _mk_manager(tmp_path)
    ids = dummy_api.start_downloads([{"url": f"https://example.test/{i}"} for i in range(100)])["ids"]
    assert len(ids) == len(mgr.snapshot()["jobs"]) == 100
    mgr.jobs[ids[0]].update(status="running", _proc=object())
    mgr.jobs[ids[1]].update(status="error", retrying=True, stage="3 秒后自动重试")
    mgr.jobs[ids[2]].update(status="error", retrying=False)
    for n in range(90):
        done = mgr.add_job({"url": f"https://example.test/old-{n}"}, persist=False)
        mgr.jobs[done].update(status="done")
    assert len(mgr.snapshot()["jobs"]) == 180
    if clean_exit:
        mgr.pause_all_for_exit()
    else:
        mgr.persist_now()
    stored = json.loads(mgr._persist_path.read_text(encoding="utf-8"))
    assert len(stored) == 160 and set(ids).issubset(j["id"] for j in stored)
    restored = _mk_manager(tmp_path)
    restored._load_history()
    assert len(restored.jobs) == 160
    assert all(restored.jobs[j]["status"] == ("error" if j == ids[2] else "paused") for j in ids)
    assert restored.jobs[ids[1]]["retrying"] is False
    assert restored.bulk_action("resume_all") == 99
    assert len(set(restored.pending)) == 99


def test_bulk_action_intersects_visible_ids_and_current_state(tmp_path, dummy_api):
    mgr = dummy_api._manager = _mk_manager(tmp_path)
    a, b, c = [mgr.add_job({"url": f"https://example.test/{i}"}, persist=False) for i in range(3)]
    mgr.jobs[a]["status"] = mgr.jobs[b]["status"] = "done"
    assert dummy_api.bulk_job_action("clear_finished", [])["count"] == 0
    assert dummy_api.bulk_job_action("clear_finished", [a, a, c, "stale"])["count"] == 1
    assert set(mgr.jobs) == {b, c}
    assert mgr.bulk_action("pause_all", [b]) == 0
    assert mgr.jobs[c]["status"] == "queued"
    assert mgr.bulk_action("pause_all", [c]) == 1
    assert mgr.jobs[c]["status"] == "paused"


def test_output_templates_separate_full_video_audio_and_clips(dummy_api, monkeypatch):
    monkeypatch.setattr(app, "_find_aria2c", lambda: "")
    monkeypatch.setattr(dummy_api, "_effective_proxy", lambda *a, **kw: "")
    def template(mode, sections=""):
        args = dummy_api.build_download_cmd(dict(url="https://example.test/v", mode=mode, sections=sections))
        assert "--no-overwrites" in args
        return args[args.index("-o") + 1]

    assert template("video") == app.DEFAULT_SETTINGS["filename_template"]
    dummy_api._settings["filename_template"] = "custom-%(id)s.%(ext)s"
    variants = [template(mode, sec) for mode in ("video", "audio")
                for sec in ("", "0:01-0:03", "00:03-00:06")]
    assert len(set(variants)) == 6
    assert all(t.startswith("custom-%(id)s") and t.endswith(".%(ext)s") and ":" not in t for t in variants)
    assert template("video", "00:00:01 - 00:00:03") == variants[1]
    dummy_api._settings["audio_format"] = "m4a"
    assert template("audio") not in variants
    dummy_api._settings["filename_template"] = "%(title).150B"
    assert template("audio") == "%(title).150B [M4A].%(ext)s"


def test_invalid_clip_rejected_before_any_jobs_are_created(tmp_path, dummy_api, monkeypatch):
    monkeypatch.setattr(app, "YTDLP", Path("yt-dlp.exe"))
    dummy_api._manager = _mk_manager(tmp_path)
    res = dummy_api.start_downloads([{"url": "https://example.test/a"},
                                    {"url": "https://example.test/b", "sections": "01:00-00:10"}])
    assert not res["ok"] and "片段" in res["error"]
    assert not dummy_api._manager.jobs


@pytest.mark.parametrize("mode,ext,marker", [("subs", ".srt", "requested_subtitles"), ("thumb", ".jpg", "thumbnails")])
@pytest.mark.parametrize("valid", [True, False])
def test_sidecar_only_requires_reported_nonempty_file(tmp_path, dummy_api, monkeypatch, mode, ext, marker, valid):
    mgr = dummy_api._manager = _mk_manager(tmp_path)
    mgr.api = dummy_api
    out = Path(dummy_api._settings["output_dir"])
    out.mkdir()
    old_video = out / "lesson.mp4"
    old_video.write_bytes(b"untouched")
    actual = out / ("课程 01.en" + ext)
    actual.write_bytes(b"data")
    empty = out / ("empty" + ext)
    empty.touch()
    outside = tmp_path / ("other" + ext)
    outside.write_bytes(b"other")
    candidates = [old_video, outside, empty, out / ("missing" + ext)]
    if valid:
        candidates.append(actual)
    line = "@SIDE|" + json.dumps([str(p) for p in candidates]) + "\n"
    seen = []
    notices = []
    monkeypatch.setattr(dummy_api, "_effective_proxy", lambda *a, **kw: "")
    monkeypatch.setattr(dummy_api, "_auto_proxy_dead", lambda: False)
    monkeypatch.setattr(dummy_api, "_tray_notify", lambda *args: notices.append(args))
    monkeypatch.setattr(mgr, "_persist_locked", lambda: None)
    monkeypatch.setattr(app, "_attach_proc_job", lambda p: None)
    monkeypatch.setattr(app, "_close_proc_job", lambda p: None)

    def fake_run(cmd, **kw):
        seen.extend(cmd)
        p = FakeProc()
        p.stdout = io.StringIO(f"@TMP|{old_video}|mp4\n@SIDE|not-json\n" + line)
        p.wait = p.poll = lambda: 0
        return p

    monkeypatch.setattr(app.subprocess, "Popen", fake_run)
    jid = mgr.add_job({"url": "https://example.test/v", "mode": mode}, persist=False)
    mgr._run_job(jid)
    job = mgr.jobs[jid]
    assert f"after_video:@SIDE|%({marker}.:.filepath)j" in seen
    assert old_video.read_bytes() == b"untouched"
    if valid:
        assert job["status"] == "done" and Path(job["filepath"]) == actual
        assert notices[0][0] == "下载完成"
    else:
        assert job["status"] == "error" and not job["filepath"]
        assert job["error_kind"] == "no_output" and not job["retrying"]
        assert notices[0][0] == "下载失败"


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


# ============================================================
# Video audio integrity: build_qualities audio-group detection & auto-heal
# ============================================================


def _hf_like_formats():
    # Mirrors real `yt-dlp -J` output for Higgsfield HLS: 3 video-only streams + 1 audio group with acodec=None.
    return [
        {"format_id": "group_audio-audio_3", "ext": "mp4", "vcodec": "none", "acodec": None,
         "abr": None, "protocol": "m3u8_native", "tbr": None},
        {"format_id": "1024", "ext": "mp4", "height": 480, "width": 846, "vcodec": "avc1.64001e",
         "acodec": "none", "tbr": 1024.7, "vbr": 1024.7, "protocol": "m3u8_native"},
        {"format_id": "2434", "ext": "mp4", "height": 720, "width": 1268, "vcodec": "avc1.64001f",
         "acodec": "none", "tbr": 2434.7, "vbr": 2434.7, "protocol": "m3u8_native"},
        {"format_id": "4379", "ext": "mp4", "height": 1072, "width": 1888, "vcodec": "avc1.640028",
         "acodec": "none", "tbr": 4379.8, "vbr": 4379.8, "protocol": "m3u8_native"},
    ]


def test_build_qualities_hls_audio_group_none_acodec_never_drops_audio(dummy_api):
    import re
    qs = app.build_qualities({"formats": _hf_like_formats()})
    assert [q["height"] for q in qs] == [1072, 720, 480]
    expected_vid = {1072: "4379", 720: "2434", 480: "1024"}
    for q in qs:
        vid = expected_vid[q["height"]]
        assert q["source_has_audio"] is True
        assert "源无音轨" not in q["label"]
        assert q["selector"].startswith(f"{vid}+group_audio-audio_3/"), q["selector"]
        assert f"{vid}+ba/" in q["selector"], "must fall back to bestaudio before progressive/best"
        assert f"/{vid}/" not in q["selector"], f"bare video-only fallback forbidden: {q['selector']}"
        assert not q["selector"].endswith(f"/{vid}")
        assert re.fullmatch(r"[A-Za-z0-9_.,:=<>\-\+\[\]/*() ]{1,300}", q["selector"])

    cmd = app.Api.build_download_cmd(dummy_api, {
        "url": "https://higgsfield.ai/test", "mode": "video", "selector": qs[0]["selector"],
    })
    assert cmd[cmd.index("-f") + 1] == qs[0]["selector"]


def test_build_qualities_progressive_traditional_audio_and_silent_source():
    # Progressive formats already carrying audio: do NOT append a second audio merge.
    prog = [
        {"format_id": "22", "ext": "mp4", "height": 720, "vcodec": "avc1.64001f", "acodec": "mp4a.40.2", "tbr": 800},
        {"format_id": "137", "ext": "mp4", "height": 1080, "vcodec": "avc1.640028", "acodec": "none", "tbr": 2000},
        {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2", "abr": 128},
    ]
    qs = app.build_qualities({"formats": prog})
    assert qs[0]["height"] == 1080 and qs[0]["source_has_audio"] is True
    assert qs[0]["selector"].startswith("137+140/137+ba/")
    assert "/137/" not in qs[0]["selector"]
    q720 = qs[1]
    assert q720["selector"] == "22/best[height<=720]/best"
    assert "源无音轨" not in q720["label"]

    # Genuinely silent source (no audio in any format): allow pure video and label honestly.
    silent_only = [
        {"format_id": "v720", "ext": "mp4", "height": 720, "vcodec": "avc1.64001f", "acodec": "none", "tbr": 500},
        {"format_id": "v360", "ext": "mp4", "height": 360, "vcodec": "avc1.64001e", "acodec": "none", "tbr": 250},
    ]
    qs_s = app.build_qualities({"formats": silent_only})
    for q in qs_s:
        assert q["source_has_audio"] is False
        assert "源无音轨" in q["label"]
        assert q["selector"] == f"{ 'v720' if q['height']==720 else 'v360' }/best[height<={q['height']}]/best"


def test_media_audio_stream_present_parses_ffprobe_output(tmp_path, monkeypatch):
    from types import SimpleNamespace
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"nonempty-bytes")
    monkeypatch.setattr(app, "_find_ffprobe", lambda: "ffprobe")
    outs = []

    def fake_run(cmd, **kw):
        return SimpleNamespace(returncode=outs.pop(0), stdout=outs.pop(0), stderr=b"")

    monkeypatch.setattr(app.subprocess, "run", fake_run)
    outs.extend([0, b"video\naudio\n"])
    assert app._media_audio_stream_present(media) is True
    outs.extend([0, b"video\n"])
    assert app._media_audio_stream_present(media) is False, "video-only container must return False"
    outs.extend([1, b""])
    assert app._media_audio_stream_present(media) is None, "ffprobe failure must be inconclusive (None), never False"

    called = []
    monkeypatch.setattr(app.subprocess, "run", lambda *a, **k: called.append(1))
    assert app._media_audio_stream_present(tmp_path / "missing.mp4") is None
    assert called == []


def _setup_fake_dl_manager(tmp_path, monkeypatch, out_file, pass_plan):
    """pass_plan: list of (payload_bytes_or_None, rc). Simulates yt-dlp writing out_file per Popen call."""
    import io
    mgr = _bare_manager(tmp_path)
    mgr.jobs["j1"] = {
        "id": "j1", "url": "https://higgsfield.ai/zh/@u/projects/@id__test", "status": "queued",
        "mode": "video", "subtitles": False, "title": "REACH", "percent": 0,
        "selector": "4379/best[height<=1072]/best", "quality_label": "1072p · H.264 · MP4",
    }
    mgr.order.append("j1")
    mgr.running = 1
    calls = []
    noticed = []

    class FakeProc:
        def __init__(self, text):
            self.pid = 88000 + len(calls)
            self.stdout = io.StringIO(text)
            self.returncode = 0

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            return self.returncode

        def kill(self):
            self.returncode = -9

    def fake_popen(cmd, **kw):
        idx = len(calls)
        calls.append(list(cmd))
        payload, rc = pass_plan[idx]
        # Before a new yt-dlp run writes the target, previous file must have been moved away if --no-overwrites.
        text = f"@TMP|{out_file}|mp4\n"
        if payload is not None:
            assert not out_file.exists(), f"pass {idx}: old target still present despite --no-overwrites!"
            out_file.write_bytes(payload)
            text += f"@FILE|{out_file}\n"
        else:
            text += "ERROR: simulated network failure\n"
        p = FakeProc(text)
        p.returncode = rc
        return p

    class FakeApi:
        _settings = {"auto_retry": False, "output_dir": str(tmp_path)}

        def build_download_cmd(self, job):
            return [str(app.YTDLP or "yt-dlp"), "-f", job.get("selector") or "", "--", job["url"]]

        def _tray_notify(self, title, msg):
            noticed.append((title, msg))

    mgr.api = FakeApi()
    monkeypatch.setattr(app.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(app, "_attach_proc_job", lambda p: None)
    monkeypatch.setattr(app, "_close_proc_job", lambda p: None)
    monkeypatch.setattr(app, "_terminate_process", lambda p, **k: None)
    monkeypatch.setattr(mgr, "_persist_locked", lambda: None)
    return mgr, calls, noticed


def test_run_job_auto_repairs_legacy_silent_selector(tmp_path, monkeypatch):
    out_file = tmp_path / "REACH.mp4"
    mgr, calls, noticed = _setup_fake_dl_manager(
        tmp_path, monkeypatch, out_file,
        [(b"SILENT-STREAM-ONLY", 0), (b"VIDEO-PLUS-AUDIO", 0)],
    )
    monkeypatch.setattr(app, "_media_audio_stream_present", lambda p: (
        False if Path(p).read_bytes() == b"SILENT-STREAM-ONLY" else True
    ) if p and Path(p).is_file() else None)

    mgr._run_job("j1")
    j = mgr.jobs["j1"]
    assert len(calls) == 2, f"expected 1 initial run + 1 audio repair run, got {len(calls)}"
    second_sel = calls[1][calls[1].index("-f") + 1]
    assert "+ba" in second_sel and "height<=1072" in second_sel, second_sel
    assert j["status"] == "done"
    assert j["stage"] == "已自动补全音轨"
    assert out_file.read_bytes() == b"VIDEO-PLUS-AUDIO"
    assert not list(tmp_path.glob("*.noaudio.bak")), "silent backup must be removed after successful heal"
    assert any("已补全音轨" in t for t, _ in noticed)


def test_run_job_genuinely_silent_source_retries_once_and_marks_honestly(tmp_path, monkeypatch):
    out_file = tmp_path / "silent.mp4"
    mgr, calls, noticed = _setup_fake_dl_manager(
        tmp_path, monkeypatch, out_file,
        [(b"SILENT", 0), (b"STILL-SILENT", 0), (b"SHOULD-NEVER-REACH", 0)],
    )
    monkeypatch.setattr(app, "_media_audio_stream_present", lambda p: False if p and Path(p).is_file() else None)

    mgr._run_job("j1")
    j = mgr.jobs["j1"]
    assert len(calls) == 2, "must never loop more than 2 attempts (1 initial + 1 repair)"
    assert j["status"] == "done"
    assert "无可用音轨" in j["stage"]
    assert out_file.is_file(), "video file must still be kept for silent source"
    assert not list(tmp_path.glob("*.noaudio.bak"))
    assert any("源无音轨" in t for t, _ in noticed)


def test_run_job_failed_audio_repair_restores_original_and_reports_error(tmp_path, monkeypatch):
    out_file = tmp_path / "restore.mp4"
    mgr, calls, _noticed = _setup_fake_dl_manager(
        tmp_path, monkeypatch, out_file,
        [(b"ORIGINAL-SILENT", 0), (None, 1)],
    )
    monkeypatch.setattr(app, "_media_audio_stream_present", lambda p: False if p and Path(p).is_file() else None)

    mgr._run_job("j1")
    j = mgr.jobs["j1"]
    assert len(calls) == 2
    assert j["status"] == "error", f"failed repair must not mark job done: {j['status']}"
    assert out_file.read_bytes() == b"ORIGINAL-SILENT", "original file must be restored when repair fails"
    assert not list(tmp_path.glob("*.noaudio.bak"))


def test_run_job_normal_video_with_audio_does_not_re_download(tmp_path, monkeypatch):
    out_file = tmp_path / "ok.mp4"
    mgr, calls, _noticed = _setup_fake_dl_manager(
        tmp_path, monkeypatch, out_file,
        [(b"VIDEO-AND-AUDIO", 0)],
    )
    monkeypatch.setattr(app, "_media_audio_stream_present", lambda p: True)

    mgr._run_job("j1")
    j = mgr.jobs["j1"]
    assert len(calls) == 1
    assert j["status"] == "done" and j["stage"] == ""
    assert out_file.read_bytes() == b"VIDEO-AND-AUDIO"
