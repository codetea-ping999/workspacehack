"""Thin subprocess helpers (kept separate so tests can stub them)."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Sequence


class CommandError(Exception):
    def __init__(self, cmd: Sequence[str], code: int, stderr: str):
        super().__init__(f"{' '.join(cmd)} -> exit {code}: {stderr.strip()}")
        self.code = code
        self.stderr = stderr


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


def run(cmd: Sequence[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    # Our own tools (git, gh) are looked up on PATH only, like `ws run` commands: the OS's own
    # search (current directory, application directory) could pick up a planted git.exe.
    if not os.path.dirname(cmd[0]):
        found = resolve_command(cmd[0])
        if found is None:
            raise CommandError(cmd, 127, f"command not found: {cmd[0]}")
        cmd = [found, *cmd[1:]]
    # Explicit UTF-8: the Windows default (cp932 etc.) cannot decode git/gh output.
    proc = subprocess.run(
        cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if check and proc.returncode != 0:
        raise CommandError(cmd, proc.returncode, proc.stderr)
    return proc


def gh_json(args: Sequence[str]) -> Any:
    out = run(["gh", *args]).stdout
    return json.loads(out) if out.strip() else None


def gh_api(path: str, paginate: bool = False) -> Any:
    """Call the GitHub REST API via `gh api`. Paginated results are flattened into one list.

    REST is used on purpose (no GraphQL), so this also works in restricted environments.
    """
    cmd = ["api", path]
    if paginate:
        cmd += ["--paginate", "--slurp"]
    data = gh_json(cmd)
    if paginate and isinstance(data, list):
        flat: list = []
        for page in data:
            flat.extend(page if isinstance(page, list) else [page])
        return flat
    return data
