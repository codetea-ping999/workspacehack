import os
import subprocess
import sys

import pytest

from ws import gitops, shell
from ws.config import Repo


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


def make_pair(tmp_path):
    """A bare 'remote' plus one clone with an initial commit pushed."""
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(remote)], check=True, capture_output=True)
    work = tmp_path / "work"
    subprocess.run(["git", "clone", str(remote), str(work)], check=True, capture_output=True)
    (work / "a.txt").write_text("1")
    git(work, "add", ".")
    git(work, "commit", "-m", "init")
    git(work, "push", "-u", "origin", "HEAD:main")
    git(work, "branch", "--set-upstream-to=origin/main", "main")
    # Present origin as a github.com URL (what ws verifies) while still pushing/pulling locally.
    git(work, "config", "remote.origin.url", "https://github.com/o/work.git")
    git(work, "config", f"url.{remote}.insteadOf", "https://github.com/o/work.git")
    return remote, work


def test_parse_status():
    out = "# branch.oid abc\n# branch.head main\n# branch.upstream origin/main\n# branch.ab +2 -3\n1 .M N... 1 1 1 a b f\n? new.txt\n"
    assert gitops.parse_status(out) == ("main", 2, 2, 3, True)


def test_state_clean_dirty_and_uncloned(tmp_path):
    _, work = make_pair(tmp_path)
    repo = Repo("o/work", work)
    s = gitops.state(repo)
    assert s.cloned and s.branch == "main" and s.dirty == 0 and s.has_upstream
    (work / "b.txt").write_text("x")
    assert gitops.state(repo).dirty == 1
    assert not gitops.state(Repo("o/none", tmp_path / "none")).cloned


def test_pull_skips_dirty_and_ffs_clean(tmp_path):
    remote, work = make_pair(tmp_path)
    other = tmp_path / "other"
    subprocess.run(["git", "clone", str(remote), str(other)], check=True, capture_output=True)
    (other / "c.txt").write_text("2")
    git(other, "add", ".")
    git(other, "commit", "-m", "second")
    git(other, "push")

    repo = Repo("o/work", work)
    (work / "dirty.txt").write_text("x")
    assert gitops.pull(repo).startswith("skipped (1 uncommitted")
    (work / "dirty.txt").unlink()
    assert gitops.pull(repo) == "updated"
    assert (work / "c.txt").exists()
    assert gitops.pull(repo) == "up to date"


def test_run_in(tmp_path):
    _, work = make_pair(tmp_path)
    code, out = gitops.run_in(Repo("o/work", work), ["git", "rev-parse", "--abbrev-ref", "HEAD"])
    assert (code, out) == (0, "main")
    assert gitops.run_in(Repo("o/none", tmp_path / "none"), ["true"])[0] == 127
    assert gitops.run_in(Repo("o/work", work), ["definitely-not-a-cmd"])[0] == 127


def test_remote_name_variants():
    f = gitops.remote_name
    assert f("https://github.com/Owner/Repo.git\n") == "Owner/Repo"
    assert f("git@github.com:owner/repo.git") == "owner/repo"
    assert f("ssh://git@github.com/owner/repo") == "owner/repo"
    assert f("https://github.com/owner/repo/") == "owner/repo"
    assert f("ssh://git@ssh.github.com:443/owner/repo.git") == "owner/repo"
    assert f("https://github.com:443/owner/repo") == "owner/repo"
    assert f("git@github.com:123/repo.git") == "123/repo"
    assert f("https://x-access-token:tok@github.com/owner/repo.git") == "owner/repo"
    assert f("https://evilgithub.com/owner/repo.git") is None
    assert f("https://github.com.evil.com/owner/repo.git") is None
    assert f("https://gitlab.com/owner/repo.git") is None
    assert f("/some/local/path") is None


def test_origin_mismatch_is_refused(tmp_path):
    _, work = make_pair(tmp_path)
    wrong = Repo("someone/else", work)
    assert "expected someone/else" in gitops.origin_error(wrong)
    st = gitops.state(wrong)
    assert st.cloned and "origin is o/work" in st.error
    assert gitops.pull(wrong).startswith("error")
    code, out = gitops.run_in(wrong, ["touch", "x"])
    assert code == 126 and "refusing" in out and not (work / "x").exists()
    with pytest.raises(shell.CommandError, match="origin is o/work"):
        gitops.clone(wrong)
    assert gitops.origin_error(Repo("O/Work", work)) == ""  # case-insensitive


def test_clone_refuses_non_empty_non_repo_dir(tmp_path):
    d = tmp_path / "occupied"
    d.mkdir()
    (d / "file").write_text("x")
    with pytest.raises(shell.CommandError, match="not empty"):
        gitops.clone(Repo("o/occupied", d))


def test_fetch_updates_behind(tmp_path):
    remote, work = make_pair(tmp_path)
    other = tmp_path / "other"
    subprocess.run(["git", "clone", str(remote), str(other)], check=True, capture_output=True)
    (other / "n.txt").write_text("n")
    git(other, "add", ".")
    git(other, "commit", "-m", "n")
    git(other, "push")
    repo = Repo("o/work", work)
    assert gitops.state(repo).behind == 0
    assert gitops.fetch(repo) == ""
    assert gitops.state(repo).behind == 1


def test_run_in_decodes_utf8_output(tmp_path):
    _, work = make_pair(tmp_path)
    code, out = gitops.run_in(
        Repo("o/work", work),
        [sys.executable, "-c",
         "import sys; sys.stdout.buffer.write('\\u65e5\\u672c\\u8a9e \\U0001f512 \\u2014 ok'.encode('utf-8'))"],
    )  # escapes keep argv ASCII, so this passes under any locale
    assert code == 0 and out == "\u65e5\u672c\u8a9e \U0001f512 \u2014 ok"


def test_run_in_resolves_tools_via_path_not_repo_dir(tmp_path, monkeypatch):
    _, work = make_pair(tmp_path)
    tools = tmp_path / "tools"
    tools.mkdir()

    def make_tool(directory, name, text):
        if sys.platform == "win32":
            (directory / f"{name}.cmd").write_text(f"@echo off\r\necho {text}\r\n")
        else:
            (directory / name).write_text(f"#!/bin/sh\necho {text}\n")
            (directory / name).chmod(0o755)

    make_tool(tools, "mytool", "from-path-tool")
    make_tool(tools, "shadow", "from-path-tool")
    make_tool(work, "shadow", "from-repo")
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    repo = Repo("o/work", work)
    code, out = gitops.run_in(repo, ["mytool"])
    assert code == 0 and "from-path-tool" in out
    code, out = gitops.run_in(repo, ["shadow"])  # a same-named file in the repo must not win
    assert code == 0 and "from-path-tool" in out and "from-repo" not in out
