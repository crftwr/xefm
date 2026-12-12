"""Which processes hold a file (Discussion #916): the lookup's parsing and
fallbacks, how a failed operation's errors are tagged, and how the error
dialog names the holders."""

import errno
import os
import subprocess
import sys

import pytest

from xefm import file_users
from xefm.file_operations import (OpError, _error, format_op_errors,
                                  name_holders)
from xefm.file_users import FileUser


# --- which errors call for a lookup ----------------------------------------

def test_ebusy_and_etxtbsy_are_in_use():
    assert file_users.is_in_use_error(OSError(errno.EBUSY, "busy"))
    assert file_users.is_in_use_error(OSError(errno.ETXTBSY, "text busy"))
    assert not file_users.is_in_use_error(OSError(errno.ENOENT, "gone"))
    assert not file_users.is_in_use_error(ValueError("nope"))


def test_sharing_violation_is_in_use():
    exc = OSError(errno.EACCES, "used by another process")
    exc.winerror = 32
    assert file_users.is_in_use_error(exc)
    exc.winerror = 33
    assert file_users.is_in_use_error(exc)


def test_a_wrapped_error_is_followed_to_its_cause():
    try:
        try:
            raise OSError(errno.EBUSY, "busy")
        except OSError as inner:
            raise RuntimeError("copy failed") from inner
    except RuntimeError as outer:
        assert file_users.is_in_use_error(outer)


def test_access_denied_on_a_directory_is_worth_a_lookup_on_windows_only(tmp_path, monkeypatch):
    exc = PermissionError(errno.EACCES, "Access is denied")
    exc.winerror = 5
    monkeypatch.setattr(file_users.sys, "platform", "win32")
    assert file_users.may_be_in_use(exc, tmp_path)
    (tmp_path / "f").write_text("x")
    assert not file_users.may_be_in_use(exc, tmp_path / "f")
    monkeypatch.setattr(file_users.sys, "platform", "darwin")
    assert not file_users.may_be_in_use(exc, tmp_path)


def test_remote_paths_are_not_looked_up(monkeypatch):
    called = []
    monkeypatch.setattr(file_users, "_posix_users", lambda *a: called.append(a) or [])
    monkeypatch.setattr(file_users, "_windows_users", lambda *a: called.append(a) or [])
    assert file_users.find_users(["sftp://host/x", "s3://bucket/y"]) == []
    assert called == []


# --- labels -----------------------------------------------------------------

def test_label_names_the_window_title_when_it_says_more():
    assert FileUser(12, "WINWORD.EXE", "report.docx - Word").label() == \
        "WINWORD.EXE (PID 12) - report.docx - Word"
    assert FileUser(12, "vim").label() == "vim (PID 12)"
    assert FileUser(12, "vim", "vim").label() == "vim (PID 12)"
    assert FileUser(7, "python3", is_self=True).label() == "XeFM (this app) (PID 7)"


def test_describe_caps_the_list():
    users = [FileUser(i, f"p{i}") for i in range(10)]
    text = file_users.describe(users, limit=3)
    assert text == "p0 (PID 0), p1 (PID 1), p2 (PID 2), 7 more"
    assert file_users.describe([]) == ""


def test_find_users_dedups_sorts_and_marks_itself(monkeypatch, tmp_path):
    me = os.getpid()
    monkeypatch.setattr(file_users.sys, "platform", "darwin")
    monkeypatch.setattr(file_users, "_posix_users", lambda paths, t, c: ([
        FileUser(me, "python"), FileUser(30, "zed"), FileUser(20, "Alpha"),
        FileUser(30, "zed")], True))
    users = file_users.find_users([tmp_path / "f"])
    assert [(u.pid, u.is_self) for u in users] == [(20, False), (30, False), (me, True)]


# --- lsof -------------------------------------------------------------------

def test_parse_lsof_reads_pid_and_command():
    out = "p123\ncPreview\nf4\np456\ncMicrosoft Word\nf12\nf13\np789\n"
    assert file_users.parse_lsof(out) == [
        FileUser(123, "Preview"), FileUser(456, "Microsoft Word"), FileUser(789, "789")]
    assert file_users.parse_lsof("") == []


def test_lsof_args_by_kind(tmp_path):
    f = tmp_path / "f"
    f.write_text("x")
    assert file_users._lsof_args(str(f)) == ["--", str(f)]
    assert file_users._lsof_args(str(tmp_path)) == ["+D", str(tmp_path)]
    assert file_users._lsof_args("/") == ["+f", "--", "/"]


def test_lsof_run_and_nothing_found(monkeypatch, tmp_path):
    monkeypatch.setattr(file_users, "_lsof_path", lambda: "/usr/sbin/lsof")
    seen = []

    def fake_run(cmd, **kw):
        seen.append(cmd)
        out = "p42\ncvim\n" if cmd[-1].endswith("held") else ""
        return subprocess.CompletedProcess(cmd, 0 if out else 1, out, "")

    monkeypatch.setattr(file_users.subprocess, "run", fake_run)
    users = file_users._posix_users([str(tmp_path / "held"), str(tmp_path / "free")],
                                    None, None)
    assert users == ([FileUser(42, "vim")], True)
    assert seen[0][:6] == ["/usr/sbin/lsof", "-w", "+c", "0", "-F", "pc"]


def test_lsof_timeout_is_skipped(monkeypatch, tmp_path):
    monkeypatch.setattr(file_users, "_lsof_path", lambda: "/usr/sbin/lsof")

    def slow(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))

    monkeypatch.setattr(file_users.subprocess, "run", slow)
    assert file_users._posix_users([str(tmp_path)], None, None) == ([], False)


def test_no_lsof_on_macos_is_unavailable(monkeypatch):
    # macOS: no lsof found, and no Linux procfs to read instead.
    monkeypatch.setattr(file_users, "_lsof_path", lambda: None)
    monkeypatch.setattr(file_users.sys, "platform", "darwin")
    real_isdir = os.path.isdir
    monkeypatch.setattr(file_users.os.path, "isdir",
                        lambda p: False if p == "/proc/self/fd" else real_isdir(p))
    with pytest.raises(file_users.LookupUnavailable):
        file_users._posix_users(["/tmp/x"], 1.0, None)


@pytest.mark.skipif(sys.platform == "win32", reason="lsof is POSIX")
def test_lsof_finds_this_process_holding_a_file(tmp_path):
    if file_users._lsof_path() is None:
        pytest.skip("no lsof here")
    path = os.path.realpath(tmp_path / "held.txt")
    with open(path, "w") as f:
        f.write("x")
        f.flush()
        users = file_users.find_users([path])
    assert any(u.is_self for u in users)


# --- /proc fallback ----------------------------------------------------------

@pytest.mark.skipif(sys.platform == "win32", reason="symlinks stand in for /proc")
def test_proc_users_matches_fds_and_cwd(tmp_path):
    root = os.path.realpath(tmp_path)
    target_dir = os.path.join(root, "data")
    os.makedirs(os.path.join(target_dir, "sub"))
    held = os.path.join(target_dir, "sub", "a.txt")
    open(held, "w").close()
    other = os.path.join(root, "other.txt")
    open(other, "w").close()
    proc = os.path.join(root, "proc")

    def process(pid, comm, cwd, fds):
        base = os.path.join(proc, str(pid))
        os.makedirs(os.path.join(base, "fd"))
        with open(os.path.join(base, "comm"), "w") as f:
            f.write(comm + "\n")
        os.symlink(cwd, os.path.join(base, "cwd"))
        for i, fd in enumerate(fds):
            os.symlink(fd, os.path.join(base, "fd", str(i)))

    process(10, "editor", root, [held])
    process(11, "shell", target_dir, [])
    process(12, "idle", root, [other])
    os.makedirs(os.path.join(proc, "self"))  # not a PID: skipped

    found = file_users.proc_users([held], proc=proc)
    assert [(u.pid, u.name) for u in found] == [(10, "editor")]
    found = file_users.proc_users([target_dir], proc=proc)
    assert sorted(u.pid for u in found) == [10, 11]


# --- Windows directory expansion -------------------------------------------

def test_windows_expands_a_directory_to_its_files(tmp_path, monkeypatch):
    (tmp_path / "d" / "e").mkdir(parents=True)
    for name in ("d/a", "d/b", "d/e/c"):
        (tmp_path / name).write_text("x")
    files = file_users._expand_windows([str(tmp_path / "d"), str(tmp_path / "d" / "a")],
                                       None)
    assert sorted(os.path.relpath(f, tmp_path) for f in files) == sorted(
        [os.path.join("d", "a"), os.path.join("d", "b"),
         os.path.join("d", "e", "c"), os.path.join("d", "a")])
    monkeypatch.setattr(file_users, "MAX_DIR_FILES", 2)
    assert len(file_users._expand_windows([str(tmp_path / "d")], None)) == 2


@pytest.mark.skipif(sys.platform != "win32", reason="Restart Manager is Windows-only")
def test_restart_manager_finds_this_process(tmp_path):
    path = str(tmp_path / "held.txt")
    with open(path, "w") as f:
        f.write("x")
        f.flush()
        users = file_users.find_users([path])
    assert any(u.is_self for u in users)


# --- tagging a failed operation's errors -----------------------------------

def test_error_tags_in_use_and_keeps_the_pair_shape(tmp_path):
    e = _error(tmp_path / "a", OSError(errno.EBUSY, "Resource busy"))
    name, msg = e
    assert name == str(tmp_path / "a") and "busy" in msg
    assert e.in_use and e.lookup
    plain = _error(tmp_path / "a", OSError(errno.ENOSPC, "No space"), "No space")
    assert plain == (str(tmp_path / "a"), "No space")
    assert not plain.in_use and not plain.lookup


def test_a_remote_error_is_never_looked_up():
    e = _error("sftp://host/a", OSError(errno.EBUSY, "busy"))
    assert e.in_use and not e.lookup


def test_name_holders_records_holders_and_retry(monkeypatch):
    held, free, other = "/x/held", "/x/free", "/x/other"
    monkeypatch.setattr(file_users, "find_users_within", lambda paths, **kw:
                        ([FileUser(5, "Word")] if paths == [held] else [], True))
    result = {
        "errors": [OpError(held, "busy", in_use=True, lookup=True),
                   OpError(free, "busy", in_use=True, lookup=True),
                   OpError(other, "No space")],
        "targets": [("held-target", None, "failed", [OpError(held, "busy", in_use=True, lookup=True)]),
                    ("free-target", None, "failed", [OpError(free, "busy", in_use=True, lookup=True)]),
                    ("other-target", None, "failed", [OpError(other, "No space")]),
                    ("ok-target", None, "done", [])],
    }
    name_holders(result)
    assert result["holders"] == {held: [FileUser(5, "Word")]}
    # An in-use error found no holder (another user's process), but closing
    # something may still help: it is retried too.
    assert result["retry"] == ["held-target", "free-target"]


def test_name_holders_does_nothing_without_in_use_errors(monkeypatch):
    monkeypatch.setattr(file_users, "find_users_within",
                        lambda *a, **k: pytest.fail("looked up"))
    result = {"errors": [OpError("/a", "No space")], "targets": []}
    name_holders(result)
    assert "holders" not in result and "retry" not in result


def test_name_holders_stops_when_lookup_is_unavailable(monkeypatch):
    def unavailable(*a, **k):
        raise file_users.LookupUnavailable(errno.ENOENT, "no lsof")
    monkeypatch.setattr(file_users, "find_users_within", unavailable)
    result = {"errors": [OpError("/a", "busy", in_use=True, lookup=True)],
              "targets": [("t", None, "failed", [OpError("/a", "busy", in_use=True, lookup=True)])]}
    name_holders(result)
    assert result["holders"] == {}
    assert result["retry"] == ["t"]


# --- the error dialog --------------------------------------------------------

def test_op_errors_body_names_the_holders():
    result = {"errors": [("/x/a.docx", "in use"), ("/x/b", "No space")],
              "holders": {"/x/a.docx": [FileUser(5, "WINWORD.EXE", "a.docx - Word")]}}
    body = format_op_errors("Delete", result, retry=True)
    assert "  - In use by WINWORD.EXE \\(PID 5\\) - a.docx - Word" in body
    assert body.rstrip().endswith("then **Retry**.")
    assert "Retry" not in format_op_errors("Delete", result)


# --- end to end: a delete held open, then retried ----------------------------

def test_delete_held_open_names_the_holder_and_retries(tmp_path, monkeypatch):
    from xefm import _config
    from xefm.file_operations import FileOperationService
    from xefm.path import Path

    cfg = _config.Config()
    cfg.CONFIRM_DELETE = False
    svc = FileOperationService(cfg)
    held = tmp_path / "held.txt"
    held.write_text("x")
    target = Path(str(held))
    real_unlink = type(target).unlink
    locked = {"on": True}

    def unlink(self, *a, **kw):
        if locked["on"] and str(self) == str(held):
            raise OSError(errno.EBUSY, "Resource busy", str(self))
        return real_unlink(self, *a, **kw)

    monkeypatch.setattr(type(target), "unlink", unlink)
    monkeypatch.setattr(file_users, "find_users_within",
                        lambda paths, **kw: ([FileUser(9, "Word")], True))
    results = []
    svc.delete(None, [target], on_complete=results.append, background=False)
    first = results[-1]
    assert first["failed"] == 1
    assert first["holders"] == {str(held): [FileUser(9, "Word")]}
    assert callable(first["retry"])

    locked["on"] = False  # the user closed Word
    first["retry"]()
    second = results[-1]
    assert second is not first
    assert second["done"] == 1 and not second["errors"]
    assert not held.exists()


# --- Windows, for real: a file this process holds open ----------------------

def _service():
    from xefm import _config
    from xefm.file_operations import FileOperationService
    cfg = _config.Config()
    cfg.CONFIRM_DELETE = cfg.CONFIRM_MOVE = False
    return FileOperationService(cfg)


@pytest.mark.skipif(sys.platform != "win32", reason="a sharing violation is Windows'")
def test_windows_delete_of_an_open_file_names_this_process(tmp_path):
    from xefm.path import Path
    held = tmp_path / "held.txt"
    results = []
    with open(held, "w") as f:
        f.write("x")
        f.flush()
        _service().delete(None, [Path(str(held))], on_complete=results.append,
                          background=False)
    res = results[-1]
    assert res["failed"] == 1
    (err,) = res["errors"]
    assert err.in_use and err.lookup
    assert any(u.is_self for u in res["holders"][str(held)])
    assert callable(res["retry"])
    res["retry"]()  # the file is closed now
    assert results[-1]["done"] == 1 and not held.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="access denied on a folder is Windows'")
def test_windows_move_of_a_folder_with_an_open_file_names_this_process(tmp_path):
    from xefm.path import Path
    src, dest = tmp_path / "src", tmp_path / "dest"
    (src / "inner").mkdir(parents=True)
    dest.mkdir()
    held = src / "inner" / "held.txt"
    results = []
    with open(held, "w") as f:
        f.write("x")
        f.flush()
        _service().move(None, [Path(str(src))], Path(str(dest)),
                        on_complete=results.append, background=False)
    res = results[-1]
    assert res["errors"], res
    holders = res.get("holders") or {}
    assert any(u.is_self for users in holders.values() for u in users), res


# --- Windows lookup in batches (#1209) ---------------------------------------

class _Clock:
    """A fake ``time.monotonic`` that a fake Restart Manager call advances."""

    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def _fake_rm(monkeypatch, cost_of, holder=None):
    clock = _Clock()
    monkeypatch.setattr(file_users.time, "monotonic", clock)
    calls = []

    def rm_get_list(batch):
        calls.append(list(batch))
        clock.now += sum(cost_of(f) for f in batch)
        return [(7, "App")] if holder in batch else []
    monkeypatch.setattr(file_users, "_rm_get_list", rm_get_list)
    return clock, calls


def test_windows_lookup_keeps_to_its_timeout(monkeypatch):
    cheap = [f"c{i}" for i in range(2000)]
    slow = [f"r{i}" for i in range(250)]
    clock, calls = _fake_rm(monkeypatch, lambda f: 0.1 if f[0] == "r" else 0.00005,
                            holder="c1999")
    infos, complete = file_users._rm_lookup((cheap, slow), 10.0, None)
    assert infos == [(7, "App")] and not complete
    assert clock.now < 10.0 + file_users._RM_BATCH_SECONDS * 2
    # The read-only group starts small again rather than at the cheap
    # group's batch size, and its batches stay about half a second long.
    first_slow = next(b for b in calls if b[0][0] == "r")
    assert len(first_slow) == file_users._RM_BATCH_MIN
    assert all(len(b) <= 10 for b in calls if b[0][0] == "r")
    assert len([b for b in calls if b[0][0] == "c"]) < 12


def test_windows_lookup_stops_on_cancel(monkeypatch):
    files = [f"r{i}" for i in range(250)]
    clock, calls = _fake_rm(monkeypatch, lambda f: 0.1)
    infos, complete = file_users._rm_lookup((files, []), 100.0, lambda: clock.now >= 1.0)
    assert infos == [] and not complete and clock.now < 2.0


def test_windows_lookup_without_a_deadline_looks_at_everything(monkeypatch):
    files = [f"r{i}" for i in range(250)]
    clock, calls = _fake_rm(monkeypatch, lambda f: 0.1, holder="r249")
    infos, complete = file_users._rm_lookup((files, []), None, None)
    assert infos == [(7, "App")] and complete


def test_windows_expansion_puts_read_only_files_last(tmp_path, monkeypatch):
    (tmp_path / "d").mkdir()
    for name in ("a", "b", "c"):
        (tmp_path / "d" / name).write_text("x")
    monkeypatch.setattr(file_users, "_is_read_only", lambda e: e.name == "a")
    files, read_only = file_users._expand_windows_split([str(tmp_path / "d")], None)
    assert sorted(os.path.basename(f) for f in files) == ["b", "c"]
    assert [os.path.basename(f) for f in read_only] == ["a"]
    assert os.path.basename(file_users._expand_windows([str(tmp_path / "d")], None)[-1]) == "a"


def test_windows_find_users_passes_the_deadline(monkeypatch):
    seen = []
    monkeypatch.setattr(file_users.sys, "platform", "win32")
    monkeypatch.setattr(file_users.time, "monotonic", lambda: 100.0)
    monkeypatch.setattr(file_users, "_windows_users",
                        lambda paths, deadline, cancelled: seen.append(deadline) or ([], False))
    assert file_users.find_users_within(["/x"], timeout=2.0) == ([], False)
    assert file_users.find_users(["/x"]) == []
    assert seen == [102.0, None]


def test_name_holders_says_when_it_starts_looking(monkeypatch):
    monkeypatch.setattr(file_users, "find_users_within", lambda *a, **k: ([], True))
    started = []
    result = {"errors": [OpError("/a", "busy", in_use=True, lookup=True)], "targets": []}
    name_holders(result, on_start=lambda: started.append(True))
    assert started == [True]
    name_holders({"errors": [OpError("/a", "No space")], "targets": []},
                 on_start=lambda: started.append(False))
    assert started == [True]


def test_the_dialog_names_the_holder_lookup():
    from xefm.file_operations import FileOperationService
    from xefm.i18n import core as _tr
    from xefm.task import Task
    task = Task("Move")
    task.counted = 1
    FileOperationService._show_holder_lookup(task)
    assert task.counted == 0
    assert task.busy_label == _tr.label("file_users.looking_for_holders")


def test_name_holders_shares_two_seconds_and_names_what_it_did_not_finish(monkeypatch):
    from xefm import file_operations
    clock = _Clock()
    monkeypatch.setattr(file_operations.time, "monotonic", clock)
    timeouts = []

    def lookup(paths, timeout, cancelled):
        timeouts.append(timeout)
        clock.now += timeout          # each runs out of what is left
        return [], False
    monkeypatch.setattr(file_users, "find_users_within", lookup)
    names = ["/a", "/b", "/c"]
    result = {"errors": [OpError(n, "busy", in_use=True, lookup=True) for n in names],
              "targets": []}
    name_holders(result)
    assert timeouts == [file_operations._HOLDER_TIMEOUT] == [2.0]
    assert result["holders_unfinished"] == names


def test_name_holders_finished_leaves_nothing_unfinished(monkeypatch):
    monkeypatch.setattr(file_users, "find_users_within",
                        lambda paths, **k: ([FileUser(5, "Word")], True))
    result = {"errors": [OpError("/a", "busy", in_use=True, lookup=True)], "targets": []}
    name_holders(result)
    assert result["holders_unfinished"] == [] and result["holders"] == {"/a": [FileUser(5, "Word")]}


def test_the_error_dialog_offers_to_look_again(monkeypatch):
    from types import SimpleNamespace
    from xefm import app as xefm_app
    from xefm.i18n import core as _tr
    boxes, looked = [], []

    def show_message_box(panel, body, **kw):
        boxes.append((body, kw))
    monkeypatch.setattr(xefm_app, "show_message_box", show_message_box)
    fake = SimpleNamespace(panel=SimpleNamespace(render=lambda: None),
                           _op_errors_title=lambda verb: verb,
                           log_info=lambda msg: None,
                           show_file_users=lambda paths: looked.append([str(p) for p in paths]))
    find = _tr.button("dlg.report_op_failures.button.find_users")
    result = {"errors": [OpError("/a", "busy", in_use=True, lookup=True)],
              "holders": {}, "retry": None, "holders_unfinished": ["/a"]}
    xefm_app.XeFMApp._report_op_failures(fake, "Move", result)
    body, kw = boxes[-1]
    assert kw["buttons"] == (find, _tr.button("dlg.report_op_failures.button.ok"))
    assert find in body
    kw["on_result"](find)
    assert looked == [[str(xefm_app.Path("/a"))]]
    result["holders_unfinished"] = []
    xefm_app.XeFMApp._report_op_failures(fake, "Move", result)
    assert len(boxes[-1][1]["buttons"]) == 1 and find not in boxes[-1][0]
