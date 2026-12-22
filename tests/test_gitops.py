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


def test_parse_status_preserves_unknown_ahead_and_behind():
    prefix = "# branch.head main\n# branch.upstream origin/main\n"
    assert gitops.parse_status(prefix) == ("main", 0, None, None, True)
    assert gitops.parse_status(prefix + "# branch.ab +? -?\n") == ("main", 0, None, None, True)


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


@pytest.mark.parametrize("url,expected", [
    ("https://github.com/Owner/Repo.git\n", "Owner/Repo"),
    ("https://github.com/owner/repo", "owner/repo"),
    ("https://github.com/owner/repo/", "owner/repo"),
    ("https://GitHub.com/owner/repo.git", "owner/repo"),
    ("https://github.com:443/owner/repo", "owner/repo"),
    ("https://x-access-token:tok@github.com/owner/repo.git", "owner/repo"),
    ("git@github.com:owner/repo.git", "owner/repo"),
    ("github.com:owner/repo", "owner/repo"),
    ("git@github.com:123/repo.git", "123/repo"),
    ("ssh://git@github.com/owner/repo.git", "owner/repo"),
    ("ssh://git@github.com:22/owner/repo.git", "owner/repo"),
    ("ssh://git@ssh.github.com:443/owner/repo.git", "owner/repo"),
    ("ssh://git@ssh.github.com/owner/repo.git", "owner/repo"),
])
def test_remote_name_accepts_github(url, expected):
    assert gitops.remote_name(url) == expected


@pytest.mark.parametrize("url", [
    "",
    "/some/local/path",
    "C:\\Users\\me\\repo",
    "https://gitlab.com/owner/repo.git",
    # look-alike hosts
    "https://evilgithub.com/owner/repo.git",
    "https://github.com.evil.com/owner/repo.git",
    "https://notgithub.com/owner/repo",
    "https://github.com./owner/repo",
    "https://gíthub.com/owner/repo",
    "https://www.github.com/owner/repo",
    # github.com only in the path / user-info / query / fragment
    "https://evil.example/github.com/owner/repo.git",
    "https://evil.example/x@github.com/owner/repo",
    "https://github.com@evil.example/owner/repo",
    "https://github.com:pw@evil.example/owner/repo",
    "https://evil.example/owner/repo?u=github.com/a/b",
    "https://evil.example/owner/repo#github.com/a/b",
    "https://github.com/owner/repo?x=1",
    "https://github.com/owner/repo#frag",
    # wrong scheme / port for the host
    "http://github.com/owner/repo",
    "git://github.com/owner/repo",
    "https://github.com:8443/owner/repo",
    "ssh://git@github.com:2222/owner/repo.git",
    "https://ssh.github.com/owner/repo",
    "ssh://git@ssh.github.com:22/owner/repo.git",
    "https://github.com:notaport/owner/repo",
    # wrong path shape / invalid names
    "https://github.com/owner",
    "https://github.com/owner/repo/extra",
    "https://github.com/owner/repo/extra/owner/repo",
    "https://github.com//repo",
    "https://github.com/../repo",
    "https://github.com/owner/..",
    "https://github.com/ow%6Eer/repo",
    "https://github.com/owner/re po",
    "https://github.com\\@evil.example/owner/repo",
    "git@github.com:owner/repo/extra",
    "git@github.com:owner/repo\nextra",
    "evil@host:github.com:owner/repo",
    "git@evilgithub.com:owner/repo.git",
])
def test_remote_name_rejects_everything_else(url):
    assert gitops.remote_name(url) is None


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


def test_state_distinguishes_a_deleted_upstream_from_zero_divergence(tmp_path):
    _, work = make_pair(tmp_path)
    git(work, "update-ref", "-d", "refs/remotes/origin/main")
    state = gitops.state(Repo("o/work", work))
    assert state.cloned and state.has_upstream and not state.error
    assert state.ahead is None and state.behind is None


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


# ---- command resolution: no fallback, PATH only ------------------------------------------

def _tool(directory, name, body="echo hi"):
    directory.mkdir(parents=True, exist_ok=True)
    f = directory / name
    f.write_text(f"#!/bin/sh\n{body}\n")
    f.chmod(0o755)
    return f


def test_resolve_command_finds_on_path_and_skips_non_absolute_entries(tmp_path, monkeypatch):
    real = _tool(tmp_path / "bin", "mytool")
    monkeypatch.chdir(tmp_path)
    _tool(tmp_path, "cwdtool")  # present in the current directory, but not on PATH
    search = os.pathsep.join(["", ".", "relative/dir", str(tmp_path / "bin")])
    # pathext="" -> exact names, so the same assertions hold on Windows (where "mytool" alone
    # would otherwise need an extension from PATHEXT)
    assert gitops.resolve_command("mytool", search, pathext="") == str(real)
    assert gitops.resolve_command("cwdtool", search, pathext="") is None  # "." and "" are never searched
    assert gitops.resolve_command("missing", search, pathext="") is None


# lower-case so the test also works on case-sensitive file systems (Windows ignores case)
EXTS = ".com;.exe;.bat;.cmd"


def test_resolve_command_honours_pathext(tmp_path):
    d = tmp_path / "bin"
    d.mkdir()
    (d / "npm.cmd").write_text("x")
    (d / "npm").write_text("x")  # extension-less shell script: not runnable by CreateProcess
    (d / "tool.exe").write_text("x")
    for f in d.iterdir():
        f.chmod(0o755)
    assert gitops.resolve_command("npm", str(d), EXTS) == str(d / "npm.cmd")
    assert gitops.resolve_command("tool", str(d), EXTS) == str(d / "tool.exe")
    assert gitops.resolve_command("tool.exe", str(d), EXTS) == str(d / "tool.exe")
    assert gitops.resolve_command("nothing", str(d), EXTS) is None
    # without PATHEXT (POSIX) the exact name is used
    assert gitops.resolve_command("npm", str(d), "") == str(d / "npm")


def test_run_in_has_no_fallback_when_path_resolution_fails(tmp_path, monkeypatch):
    _, work = make_pair(tmp_path)
    _tool(work, "localtool")  # exists in the repo (the process cwd and the child's cwd) only
    monkeypatch.chdir(work)
    real_run, launched = subprocess.run, []

    def spy(argv, *a, **k):
        launched.append(argv[0])
        return real_run(argv, *a, **k)

    monkeypatch.setattr(gitops.subprocess, "run", spy)
    code, out = gitops.run_in(Repo("o/work", work), ["localtool"])
    assert (code, out) == (127, "command not found: localtool")
    assert "localtool" not in launched  # the bare name was never handed to the OS


@pytest.mark.skipif(os.name == "nt", reason="uses a shell script")
def test_run_in_explicit_relative_path_still_runs_in_repo(tmp_path):
    _, work = make_pair(tmp_path)
    _tool(work, "script", "echo explicit")
    code, out = gitops.run_in(Repo("o/work", work), ["./script"])
    assert (code, out) == (0, "explicit")


# ---- .cmd/.bat argument safety (BatBadBut) ------------------------------------------------

@pytest.mark.parametrize("arg", ["a&b", "a|b", "a<b", "a>b", "a^b", "%PATH%", "!x!", 'a"b', "a\nb", "a\rb", "x&calc"])
def test_batch_file_rejects_cmd_metacharacters(arg):
    for exe in ("C:\\bin\\npm.cmd", "/x/tool.BAT", "mytool.Cmd"):
        problem = gitops.batch_file_problem(exe, ["ok", arg])
        assert problem and "cmd.exe would interpret" in problem


@pytest.mark.parametrize("arg", ["test", "--flag=value", "path/with spaces/file.txt", "C:\\Users\\me", "日本語", "a,b;c", "(x)", "a=b", "100", "it's"])
def test_batch_file_allows_ordinary_arguments(arg):
    assert gitops.batch_file_problem("npm.cmd", [arg]) is None


def test_other_executables_are_not_restricted():
    assert gitops.batch_file_problem("git.exe", ["a&b", "%x%"]) is None
    assert gitops.batch_file_problem("/usr/bin/git", ["a&b"]) is None


@pytest.mark.skipif(os.name == "nt", reason="uses a shell script; see the Windows test below")
def test_run_in_refuses_unsafe_batch_args_without_running_anything(tmp_path, monkeypatch):
    _, work = make_pair(tmp_path)
    marker = tmp_path / "ran"
    _tool(tmp_path / "bin", "tool.cmd", f"touch {marker}")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    repo = Repo("o/work", work)
    code, out = gitops.run_in(repo, ["tool.cmd", "a&echo pwned"])
    assert code == 126 and "cmd.exe would interpret" in out
    assert not marker.exists()
    code, _ = gitops.run_in(repo, ["tool.cmd", "fine"])
    assert code == 0 and marker.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="needs cmd.exe")
def test_windows_cmd_tool_runs_and_injection_is_blocked(tmp_path, monkeypatch):
    _, work = make_pair(tmp_path)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    marker = tmp_path / "pwned.txt"
    (bin_dir / "mytool.cmd").write_text("@echo off\r\necho ARG=%~1\r\n")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    repo = Repo("o/work", work)
    code, out = gitops.run_in(repo, ["mytool", "hello world"])
    assert code == 0 and "ARG=hello world" in out
    code, out = gitops.run_in(repo, ["mytool", f"x&echo y>{marker}"])
    assert code == 126 and not marker.exists()


def test_shell_run_reports_missing_command_instead_of_falling_back(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))  # nothing runnable on PATH
    with pytest.raises(shell.CommandError) as e:
        shell.run(["git", "--version"])
    assert e.value.code == 127 and "command not found: git" in e.value.stderr


def test_shell_run_uses_the_resolved_absolute_path(tmp_path, monkeypatch):
    seen = []
    real_run = subprocess.run

    def spy(argv, *a, **k):
        seen.append(argv[0])
        return real_run(argv, *a, **k)

    monkeypatch.setattr(shell.subprocess, "run", spy)
    shell.run(["git", "--version"])
    assert os.path.isabs(seen[0])
