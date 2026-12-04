"""Local git operations across the cloned workspace."""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from typing import Sequence
from urllib.parse import urlsplit

from . import config, shell
from .config import Repo


@dataclass
class RepoState:
    repo: Repo
    cloned: bool
    branch: str = ""
    dirty: int = 0
    ahead: int = 0
    behind: int = 0
    has_upstream: bool = False
    error: str = ""


def parse_status(porcelain_v2: str) -> tuple[str, int, int, int, bool]:
    """Parse `git status --porcelain=v2 --branch` -> (branch, dirty, ahead, behind, has_upstream)."""
    branch, ahead, behind, dirty, upstream = "", 0, 0, 0, False
    for line in porcelain_v2.splitlines():
        if line.startswith("# branch.head "):
            branch = line.split(" ", 2)[2]
        elif line.startswith("# branch.upstream "):
            upstream = True
        elif line.startswith("# branch.ab "):
            _, _, a, b = line.split()
            ahead, behind = int(a.lstrip("+")), abs(int(b))
        elif line and not line.startswith("#"):
            dirty += 1
    return branch, dirty, ahead, behind, upstream


# Remote hosts we accept, and the ports/schemes valid for each. Anything else is "not GitHub".
#   https://github.com[:443]/owner/repo[.git]
#   ssh://[user@]github.com[:22]/owner/repo[.git]  and  ssh://[user@]ssh.github.com[:443]/owner/repo[.git]
#   [user@]github.com:owner/repo[.git]              (scp-style)
_ALLOWED = {
    ("https", "github.com"): {None, 443},
    ("ssh", "github.com"): {None, 22},
    ("ssh", "ssh.github.com"): {None, 443},
}
_SCP_RE = re.compile(r"^(?:[A-Za-z0-9_.-]+@)?github\.com:([^/:\s]+)/([^/:\s]+)$", re.IGNORECASE)
_BAD_CHARS = re.compile(r"[\s\\\x00-\x1f\x7f%]")


def _clean_repo_path(owner: str, repo: str) -> str | None:
    repo = repo[:-4] if repo.endswith(".git") else repo
    name = f"{owner}/{repo}"
    return name if config.valid_name(name) else None


def remote_name(url: str) -> str | None:
    """'owner/repo' if url is a GitHub remote, else None.

    The URL is parsed (not pattern-searched), and the *host* must be exactly github.com or
    ssh.github.com: a look-alike host ("evilgithub.com", "github.com.evil.com") or a URL that
    only mentions github.com in its path or user-info is rejected.
    """
    url = url.strip()
    if not url or _BAD_CHARS.search(url):
        return None
    if "://" not in url:
        m = _SCP_RE.match(url)
        return _clean_repo_path(*m.groups()) if m else None
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port  # .port raises ValueError if malformed
    except ValueError:
        return None
    if host is None or port not in _ALLOWED.get((parts.scheme.lower(), host), set()):
        return None
    if parts.query or parts.fragment:
        return None
    segments = parts.path.strip("/").split("/")
    if len(segments) != 2 or "" in segments:
        return None
    return _clean_repo_path(*segments)


def origin_error(repo: Repo) -> str:
    """'' if the checkout at repo.path has origin == repo.name, else a human-readable problem."""
    # raw configured URL (not insteadOf-expanded), so a github.com remote reads as github.com
    proc = shell.run(["git", "config", "--get", "remote.origin.url"], cwd=repo.path, check=False)
    if proc.returncode != 0:
        return "no 'origin' remote"
    found = remote_name(proc.stdout)
    if found is None:
        return f"origin is not a github.com URL: {proc.stdout.strip()}"
    if found.lower() != repo.name.lower():
        return f"origin is {found}, expected {repo.name}"
    return ""


def state(repo: Repo) -> RepoState:
    if not (repo.path / ".git").exists():
        return RepoState(repo, cloned=False)
    bad = origin_error(repo)
    if bad:
        return RepoState(repo, cloned=True, error=bad)
    try:
        out = shell.run(["git", "status", "--porcelain=v2", "--branch"], cwd=repo.path).stdout
    except shell.CommandError as e:
        return RepoState(repo, cloned=True, error=e.stderr.strip())
    branch, dirty, ahead, behind, upstream = parse_status(out)
    return RepoState(repo, True, branch, dirty, ahead, behind, upstream)


def clone(repo: Repo) -> str:
    if (repo.path / ".git").exists():
        bad = origin_error(repo)
        if bad:
            raise shell.CommandError(["ws", "clone", repo.name], 1, f"{repo.path} exists but {bad}")
        return "already cloned"
    if repo.path.exists() and any(repo.path.iterdir()):
        raise shell.CommandError(["ws", "clone", repo.name], 1, f"{repo.path} exists and is not empty")
    repo.path.parent.mkdir(parents=True, exist_ok=True)
    try:
        shell.run(["gh", "repo", "clone", repo.name, str(repo.path)])
    except (shell.CommandError, FileNotFoundError):
        # gh missing / not logged in: fall back to plain git (works for public repos
        # and for private ones when a git credential helper or SSH key is set up).
        shell.run(["git", "clone", f"https://github.com/{repo.name}.git", str(repo.path)])
    return "cloned"


def pull(repo: Repo) -> str:
    """Fast-forward only, and never touch a dirty tree."""
    st = state(repo)
    if not st.cloned:
        return "skipped (not cloned; run `ws clone`)"
    if st.error:
        return f"error: {st.error}"
    if st.dirty:
        return f"skipped ({st.dirty} uncommitted change(s))"
    if not st.has_upstream:
        return f"skipped (branch {st.branch!r} has no upstream)"
    proc = shell.run(["git", "pull", "--ff-only"], cwd=repo.path, check=False)
    if proc.returncode != 0:
        return "error: " + (proc.stderr.strip().splitlines() or ["pull failed"])[-1]
    last = proc.stdout.strip().splitlines()
    return "up to date" if not last or "up to date" in last[0].lower() else "updated"


def fetch(repo: Repo) -> str:
    """Refresh remote-tracking refs so ahead/behind is current. Returns '' or an error."""
    if not (repo.path / ".git").exists() or origin_error(repo):
        return ""
    proc = shell.run(["git", "fetch", "--quiet", "--prune"], cwd=repo.path, check=False)
    return "" if proc.returncode == 0 else (proc.stderr.strip().splitlines() or ["fetch failed"])[-1]


def resolve_command(name: str, search_path: str | None = None, pathext: str | None = None) -> str | None:
    """Absolute path of `name` found on PATH, or None. There is deliberately no fallback.

    Only absolute PATH entries are searched: never the current directory, never the repository,
    never a relative entry such as "." (a cloned repo must not be able to shadow a command).
    On Windows each PATHEXT extension is tried, which is what makes `npm` find `npm.cmd`.
    """
    if search_path is None:
        search_path = os.environ.get("PATH", "")
    if pathext is None:
        pathext = os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD") if os.name == "nt" else ""
    exts = [e for e in pathext.split(";") if e]
    for directory in search_path.split(os.pathsep):
        if not directory or not os.path.isabs(directory):
            continue
        base = os.path.join(directory, name)
        has_ext = os.path.splitext(name)[1].upper() in {e.upper() for e in exts}
        candidates = [base] if (has_ext or not exts) else []
        candidates += [base + e for e in exts]
        for cand in candidates:
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
    return None


# Characters cmd.exe interprets even inside a quoted argument (& | < > ^ %VAR% !VAR! and quotes
# or line breaks that end the quoting). CreateProcess runs .cmd/.bat files through cmd.exe, and
# Python's argument quoting does not neutralise these, so an argument holding one could run a
# second command ("BatBadBut"). We refuse instead of trying to escape.
_CMD_METACHARS = frozenset('&|<>^%!"\r\n\0')


def batch_file_problem(exe: str, args: Sequence[str]) -> str | None:
    """Reason to refuse running `exe args...`, if exe is a .cmd/.bat and an argument is unsafe.

    Only the arguments are checked: the executable path comes from PATH resolution or from the
    user's own command line, not from data that cmd.exe would treat as input."""
    if os.path.splitext(exe)[1].lower() not in (".cmd", ".bat"):
        return None
    for arg in args:
        bad = sorted(set(arg) & _CMD_METACHARS)
        if bad:
            shown = " ".join(repr(c) for c in bad)
            return f"refusing to run a .cmd/.bat file with an argument containing {shown} (cmd.exe would interpret it): {arg!r}"
    return None


def run_in(repo: Repo, cmd: Sequence[str]) -> tuple[int, str]:
    if not (repo.path / ".git").exists():
        return 127, "not cloned"
    bad = origin_error(repo)
    if bad:
        return 126, f"refusing to run: {bad}"
    exe = cmd[0]
    if not os.path.dirname(exe):
        # A bare command name is looked up on PATH only. If that fails the command does not
        # exist: we do not hand the bare name to the OS, whose own search (current directory,
        # application directory...) is exactly what resolve_command avoids.
        found = resolve_command(exe)
        if found is None:
            return 127, f"command not found: {exe}"
        exe = found
    problem = batch_file_problem(exe, cmd[1:])
    if problem:
        return 126, problem
    try:
        proc = subprocess.run(
            [exe, *cmd[1:]], cwd=repo.path, capture_output=True, text=True,
            encoding="utf-8", errors="replace",
        )
    except OSError as e:
        return 127, f"cannot run {cmd[0]}: {e}"
    return proc.returncode, ((proc.stdout or "") + (proc.stderr or "")).rstrip()
