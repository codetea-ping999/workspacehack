#!/usr/bin/env python3
"""Real-machine verification for `ws` (Windows / macOS / Linux). Standard library only.

A local agent (or a person) runs this on the real machine; it exercises `ws` against your
real GitHub account and a throw-away sandbox, and prints one PASS / FAIL / SKIP / HUMAN
line per check. Exit status: 0 = no FAIL, 1 = at least one FAIL, 2 = prerequisites missing.

    python scripts/verify_real_machine.py --owner <github-login>
    python scripts/verify_real_machine.py --owner <login> --report verification.md

The sandbox (clones, generated repos.toml, reports) lives in a temporary directory that is
deleted afterwards. Clones are only ever read from (status / pull --ff-only / read-only git).
Nothing is written to your repositories or to GitHub.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
UNICODE_PROBE = (
    "import sys; sys.stdout.buffer.write('\\u65e5\\u672c\\u8a9e \\U0001f512 \\u2014 ok'.encode('utf-8'))"
)
UNICODE_EXPECTED = "\u65e5\u672c\u8a9e \U0001f512 \u2014 ok"


@dataclass
class Result:
    name: str
    status: str  # PASS | FAIL | SKIP | HUMAN
    detail: str = ""


def run(args, cwd=None, env=None, timeout=300):
    """Run a command; returns (exit code, stdout bytes, stderr bytes). Never raises on non-zero."""
    full_env = {**os.environ, **(env or {})}
    try:
        p = subprocess.run(args, cwd=cwd, env=full_env, capture_output=True, timeout=timeout)
    except FileNotFoundError as e:
        return 127, b"", str(e).encode()
    except subprocess.TimeoutExpired:
        return 124, b"", b"timeout"
    return p.returncode, p.stdout, p.stderr


def text(b: bytes) -> str:
    return b.decode("utf-8", errors="replace")


def ws(args, cfg=None, **kw):
    # `-c` goes right after the sub-command: for `ws run` everything after `--` is the command.
    cmd = [PY, "-m", "ws", args[0]]
    if cfg is not None:
        cmd += ["-c", str(cfg)]
    return run(cmd + list(args[1:]), cwd=ROOT, **kw)


def leaked_names(output: str, private_full_names) -> list[str]:
    """Private repositories ('owner/name') whose name appears anywhere in the output."""
    low = output.lower()
    return sorted(n for n in private_full_names if n.lower() in low)


def format_report(results, header: str) -> str:
    icon = {"PASS": "PASS", "FAIL": "FAIL", "SKIP": "SKIP", "HUMAN": "HUMAN"}
    lines = [header, "", "| Result | Check | Detail |", "|---|---|---|"]
    for r in results:
        detail = r.detail.replace("|", "\\|").replace("\n", " ")[:300]
        lines.append(f"| {icon[r.status]} | {r.name.replace('|', chr(92) + '|')} | {detail} |")
    counts = {s: sum(r.status == s for r in results) for s in icon}
    lines += ["", "PASS={PASS} FAIL={FAIL} SKIP={SKIP} HUMAN={HUMAN}".format(**counts)]
    return "\n".join(lines) + "\n"


class Verifier:
    def __init__(self, args, sandbox: Path):
        self.args = args
        self.sandbox = sandbox
        self.cfg = sandbox / "repos.toml"
        self.results: list[Result] = []
        self.repos: list[str] = []
        self.private_names: list[str] = []

    def add(self, name, ok, detail="", skip=False):
        self.results.append(Result(name, "SKIP" if skip else ("PASS" if ok else "FAIL"), detail))

    def human(self, name, detail):
        self.results.append(Result(name, "HUMAN", detail))

    def skipped(self, key):
        return key in self.args.skip

    # --- checks -----------------------------------------------------------------------------

    def prerequisites(self) -> bool:
        ok = True
        v = sys.version_info
        self.add("python >= 3.10", v >= (3, 10), f"{v.major}.{v.minor}.{v.micro} on {sys.platform}")
        ok &= v >= (3, 10)
        for tool in ("git", "gh"):
            path = shutil.which(tool)
            self.add(f"{tool} on PATH", bool(path), path or "not found")
            ok &= bool(path)
        if shutil.which("gh") and not self.skipped("auth"):
            code, out, err = run(["gh", "auth", "status"])
            self.add("gh is logged in", code == 0, text(out + err).strip().splitlines()[0] if (out or err) else "")
            ok &= code == 0
        code, out, _ = ws(["--version"])
        self.add("ws --version", code == 0 and text(out).startswith("ws "), text(out).strip())
        return ok

    def launcher(self):
        if os.name == "nt":
            code, out, err = run(["cmd", "/c", str(ROOT / "ws.cmd"), "--version"])
        else:
            code, out, err = run(["bash", str(ROOT / "ws.sh"), "--version"])
        self.add("launcher (ws.cmd / ws.sh) --version", code == 0 and text(out).startswith("ws "),
                 text(out + err).strip()[:120])

    def init_and_list(self):
        root = self.sandbox / "wsroot"
        if self.args.repos:
            names = self.args.repos
            body = f'root = {json.dumps(str(root), ensure_ascii=False)}\n' + "".join(
                f'[[repo]]\nname = {json.dumps(n)}\n' for n in names)
            self.cfg.write_text(body, encoding="utf-8")
            self.repos = names
            self.add("ws init", True, "skipped: --repos given", skip=True)
        elif self.skipped("init"):
            self.add("ws init", True, "skipped by --skip", skip=True)
            return
        else:
            code, out, err = ws(["init", "--owner", self.args.owner, "--root", str(root), "-o", str(self.cfg)])
            self.add("ws init writes repos.toml", code == 0 and self.cfg.exists(), text(out + err).strip()[:200])
            if code != 0:
                return
        code, out, err = ws(["list"], cfg=self.cfg)
        listed = [l.split()[0] for l in text(out).splitlines()[2:] if l.strip()]
        self.add("ws list reads the generated repos.toml (root path round-trips)", code == 0 and bool(listed),
                 f"{len(listed)} repos; {text(err).strip()[:150]}")
        if not self.args.repos:
            self.repos = listed

    def dash(self):
        if self.skipped("dash") or not self.cfg.exists():
            self.add("ws dash", True, "skipped", skip=True)
            return
        # Restrict to --max-dash repos so a big account does not burn the API quota.
        out_file = self.sandbox / "reports" / "dashboard.md"
        sel = [a for r in self.repos[: self.args.max_dash] for a in ("-r", r)]
        code, out, err = ws(["dash", *sel, "-o", str(out_file)], cfg=self.cfg)
        data = out_file.read_bytes() if out_file.exists() else b""
        try:
            body = data.decode("utf-8")
            utf8 = True
        except UnicodeDecodeError:
            body, utf8 = "", False
        rows = [l for l in body.splitlines() if l.startswith("| [") or l.startswith("| ") and "error:" in l]
        errors = [l for l in rows if "error:" in l]
        self.add("ws dash -o writes a UTF-8 Markdown file (creates reports/ dir)",
                 code == 0 and utf8 and "# Repository dashboard" in body, text(err).strip()[:200])
        self.add("ws dash has data rows for the selected repos",
                 bool(rows) and len(errors) < len(rows), f"{len(rows) - len(errors)} ok / {len(errors)} error rows")
        code, out, err = ws(["dash", *sel[:2], "--no-pr-ci"], cfg=self.cfg)
        self.add("ws dash to stdout (redirected, UTF-8) works", code == 0 and b"# Repository dashboard" in out,
                 text(err).strip()[:150])

    def anonymize(self):
        if self.skipped("anonymize") or not self.cfg.exists():
            self.add("ws dash --anonymize-private leaks no private name", True, "skipped", skip=True)
            return
        code, out, _ = run(["gh", "api", "user/repos?affiliation=owner&per_page=100", "--paginate", "--slurp"])
        names = []
        if code == 0:
            for page in json.loads(text(out)):
                names += [r["full_name"] for r in page if r.get("private")]
        self.private_names = names
        if not names:
            self.add("ws dash --anonymize-private leaks no private name", True,
                     "no private repositories visible; cannot test", skip=True)
            return
        code, out, err = ws(["dash", "--anonymize-private", "--no-pr-ci"], cfg=self.cfg)
        leaks = leaked_names(text(out), names)
        self.add("ws dash --anonymize-private leaks no private name",
                 code == 0 and not leaks and b"# Repository dashboard" in out,
                 f"checked {len(names)} private repos; leaked: {leaks}" if leaks else
                 f"checked {len(names)} private repos; none appear")

    def bulk_ops(self):
        if self.skipped("bulk") or not self.repos:
            self.add("clone / status / pull / run", True, "skipped", skip=True)
            return
        picks = self.repos[: self.args.max_clone]
        sel = [a for r in picks for a in ("-r", r)]
        code, out, err = ws(["clone", *sel], cfg=self.cfg, timeout=900)
        self.add(f"ws clone ({len(picks)} repos into <root>/<owner>/<repo>)",
                 code == 0 and text(out).count("cloned") >= len(picks), text(out + err).strip()[-200:])
        if code != 0:
            return
        code, out, err = ws(["clone", *sel], cfg=self.cfg)
        self.add("second ws clone is idempotent", code == 0 and "already cloned" in text(out), "")
        code, out, err = ws(["status", "--fetch", *sel], cfg=self.cfg, timeout=600)
        body = text(out)
        self.add("ws status --fetch: every clone clean, no error",
                 code == 0 and "clean" in body and "error" not in body, body.strip()[-200:])
        code, out, err = ws(["pull", *sel], cfg=self.cfg, timeout=600)
        self.add("ws pull: up to date / updated (no error)",
                 code == 0 and ("up to date" in text(out) or "updated" in text(out)) and "error" not in text(out),
                 text(out).strip()[-200:])
        code, out, err = ws(["run", *sel, "--", "git", "rev-parse", "--abbrev-ref", "HEAD"], cfg=self.cfg)
        self.add("ws run -- git ... (PATH resolution of a real tool)",
                 code == 0 and f"{len(picks)}/{len(picks)} succeeded" in text(out), text(out).strip()[-160:])
        code, out, err = ws(["run", *sel[:2], "--", "git", "checkout", "--", "does-not-exist.txt"], cfg=self.cfg)
        self.add("ws run keeps the inner `--` (git sees `checkout -- <file>`)",
                 code != 0 and "pathspec" in text(out).lower(), text(out).strip()[-160:])
        code, out, err = ws(["run", *sel[:2], "--", PY, "-c", UNICODE_PROBE], cfg=self.cfg)
        self.add("ws run passes UTF-8 child output through (no UnicodeDecodeError/mojibake)",
                 code == 0 and UNICODE_EXPECTED in text(out), repr(text(out))[:160])
        code, out, err = ws(["run", *sel[:2], "--", "definitely-not-a-real-command-xyz"], cfg=self.cfg)
        self.add("ws run: unknown command is 'command not found' (no OS fallback)",
                 code != 0 and "command not found" in text(out), text(out).strip()[-120:])
        self.origin_guard(picks[0])
        self.windows_cmd_tool(picks[0])

    def origin_guard(self, repo: str):
        owner, name = repo.split("/", 1)
        path = self.sandbox / "wsroot" / owner / name
        if not (path / ".git").exists():
            self.add("origin guard", True, "clone missing", skip=True)
            return
        marker = path / "ws_should_not_exist.txt"
        run(["git", "remote", "set-url", "origin", f"https://evil.example/github.com/{repo}.git"], cwd=path)
        try:
            code, out, _ = ws(["status", "-r", repo], cfg=self.cfg)
            flagged = "error" in text(out) and "origin" in text(out)
            code2, out2, _ = ws(["run", "-r", repo, "--", PY, "-c", f"open({str(marker)!r}, 'w').close()"], cfg=self.cfg)
            self.add("origin guard: look-alike origin URL is refused (status error, ws run does nothing)",
                     flagged and code2 != 0 and not marker.exists(),
                     f"status flagged={flagged}, run exit={code2}, marker created={marker.exists()}")
        finally:
            run(["git", "remote", "set-url", "origin", f"https://github.com/{repo}.git"], cwd=path)

    def windows_cmd_tool(self, repo: str):
        if os.name != "nt":
            self.add(".cmd tool + metacharacter refusal (Windows only)", True, "not Windows", skip=True)
            return
        bin_dir = self.sandbox / "bin"
        bin_dir.mkdir(exist_ok=True)
        (bin_dir / "mytool.cmd").write_text("@echo off\r\necho ARG=%~1\r\n")
        marker = self.sandbox / "pwned.txt"
        env = {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
        code, out, _ = ws(["run", "-r", repo, "--", "mytool", "hello world"], cfg=self.cfg, env=env)
        self.add(".cmd tool on PATH runs via `ws run` (npm.cmd-style)", code == 0 and "ARG=hello world" in text(out),
                 text(out).strip()[-120:])
        code, out, _ = ws(["run", "-r", repo, "--", "mytool", f"x&echo y>{marker}"], cfg=self.cfg, env=env)
        self.add(".cmd tool with `&` in an argument is refused, nothing injected",
                 code != 0 and "cmd.exe would interpret" in text(out) and not marker.exists(),
                 f"exit={code}, marker created={marker.exists()}")

    def human_items(self):
        self.human("Make workspacehack private, add secret WS_TOKEN, run the `dashboard` workflow",
                   "Needs your GitHub account settings; see Issue #5 (a local agent can then check the run with "
                   "`gh run list --workflow dashboard.yml` and read the job summary).")
        self.human("Glance at the terminal rendering of the dashboard and the status arrows",
                   "Only for looks (fonts/emoji width); the automated checks already prove the bytes are valid UTF-8.")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--owner", help="GitHub login/org used by `ws init` (required unless --repos)")
    ap.add_argument("--repos", type=lambda s: [x for x in s.split(",") if x],
                    help="comma-separated owner/name list; skips `ws init` (use for a small, safe sample)")
    ap.add_argument("--max-clone", type=int, default=2, help="repos cloned into the sandbox (default 2)")
    ap.add_argument("--max-dash", type=int, default=5, help="repos queried by `ws dash` (default 5)")
    ap.add_argument("--skip", default="", help="comma list: auth,init,dash,anonymize,bulk,launcher")
    ap.add_argument("--report", help="also write the Markdown report to this file")
    ap.add_argument("--keep", action="store_true", help="keep the sandbox directory")
    args = ap.parse_args(argv)
    args.skip = {s for s in args.skip.split(",") if s}
    if not args.owner and not args.repos:
        ap.error("give --owner or --repos")

    sandbox = Path(tempfile.mkdtemp(prefix="ws-verify-"))
    v = Verifier(args, sandbox)
    try:
        if not v.prerequisites():
            print(format_report(v.results, f"# ws real-machine verification ({sys.platform}) - prerequisites missing"))
            return 2
        if not v.skipped("launcher"):
            v.launcher()
        v.init_and_list()
        v.dash()
        v.anonymize()
        v.bulk_ops()
        v.human_items()
    finally:
        if not args.keep:
            shutil.rmtree(sandbox, ignore_errors=True)
    header = f"# ws real-machine verification ({sys.platform}, Python {sys.version.split()[0]})"
    report = format_report(v.results, header)
    print(report)
    if args.report:
        Path(args.report).write_text(report, encoding="utf-8")
    return 1 if any(r.status == "FAIL" for r in v.results) else 0


if __name__ == "__main__":
    sys.exit(main())
