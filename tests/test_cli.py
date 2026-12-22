import json

import pytest

from ws import cli, dash, gitops, shell


def write_cfg(tmp_path, body=""):
    f = tmp_path / "repos.toml"
    f.write_text(
        f'root = "{(tmp_path / "ws").as_posix()}"\n[[repo]]\nname = "o/a"\ntags = ["x"]\n[[repo]]\nname = "o/b"\n{body}',
        encoding="utf-8",
    )
    return str(f)


def test_list_and_filters(tmp_path, capsys):
    cfg = write_cfg(tmp_path)
    assert cli.main(["list", "-c", cfg, "-t", "x"]) == 0
    out = capsys.readouterr().out
    assert "o/a" in out and "o/b" not in out


def test_no_match_is_error(tmp_path, capsys):
    assert cli.main(["list", "-c", write_cfg(tmp_path), "-r", "nope"]) == 2
    assert "matches no configured" in capsys.readouterr().err


def test_no_tag_match_is_error(tmp_path, capsys):
    assert cli.main(["list", "-c", write_cfg(tmp_path), "-t", "nothing"]) == 2
    assert "no repositories matched" in capsys.readouterr().err


def test_missing_config(tmp_path, capsys):
    assert cli.main(["status", "-c", str(tmp_path / "x.toml")]) == 2


def test_status_not_cloned(tmp_path, capsys):
    assert cli.main(["status", "-c", write_cfg(tmp_path)]) == 0
    assert "not cloned" in capsys.readouterr().out


def test_run_requires_command(tmp_path, capsys):
    assert cli.main(["run", "-c", write_cfg(tmp_path)]) == 2


def test_run_strips_only_the_leading_separator(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(gitops, "run_in", lambda repo, cmd: (seen.append(list(cmd)) or (0, "")))
    cfg = write_cfg(tmp_path)
    assert cli.main(["run", "-c", cfg, "-r", "o/a", "--", "git", "checkout", "--", "file.txt"]) == 0
    assert seen == [["git", "checkout", "--", "file.txt"]]
    seen.clear()
    assert cli.main(["run", "-c", cfg, "-r", "o/a", "--", "echo", "--", "--"]) == 0
    assert seen == [["echo", "--", "--"]]


def test_dash_creates_output_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(dash, "fetch", lambda name, pr_ci=True: dash.RepoReport(name))
    out = tmp_path / "reports" / "nested" / "dashboard.md"
    assert cli.main(["dash", "-c", write_cfg(tmp_path), "-o", str(out)]) == 0
    assert out.read_text().startswith("# Repository dashboard")


def test_dash_flags_are_passed_through(tmp_path, monkeypatch, capsys):
    seen = {}
    monkeypatch.setattr(dash, "fetch", lambda name, pr_ci=True: (seen.setdefault("pr_ci", pr_ci), dash.RepoReport(name, private=True))[1])
    assert cli.main(["dash", "-c", write_cfg(tmp_path), "--no-pr-ci", "--anonymize-private"]) == 0
    out = capsys.readouterr().out
    assert seen["pr_ci"] is False and "o/a" not in out and "2 private repos" in out


def test_init_creates_parent_dir_and_skips_forks(tmp_path, monkeypatch):
    def api(path, paginate=False):
        if path == "user":
            return {"login": "me"}
        return [{"full_name": "me/keep", "archived": False, "fork": False},
                {"full_name": "me/old", "archived": True, "fork": False},
                {"full_name": "me/forked", "archived": False, "fork": True}]
    monkeypatch.setattr(shell, "gh_api", api)
    out = tmp_path / "sub" / "repos.toml"
    assert cli.main(["init", "-o", str(out)]) == 0
    text = out.read_text()
    assert "me/keep" in text and "me/old" not in text and "me/forked" not in text


def test_init_org_fallback_only_on_404(tmp_path, monkeypatch, capsys):
    def make_api(err):
        def api(path, paginate=False):
            if path == "user":
                return {"login": "me"}
            if path.startswith("orgs/"):
                raise shell.CommandError(["gh"], 1, err)
            return [{"full_name": "bob/pub", "archived": False, "fork": False}]
        return api

    monkeypatch.setattr(shell, "gh_api", make_api("gh: Not Found (HTTP 404)"))
    assert cli.main(["init", "--owner", "bob", "-o", "-"]) == 0
    captured = capsys.readouterr()
    assert "bob/pub" in captured.out and "public repos only" in captured.err

    monkeypatch.setattr(shell, "gh_api", make_api("gh: API rate limit exceeded (HTTP 403)"))
    assert cli.main(["init", "--owner", "bob", "-o", "-"]) == 1


def test_status_fetch_flag(tmp_path, monkeypatch, capsys):
    fetched = []
    monkeypatch.setattr(gitops, "fetch", lambda repo: (fetched.append(repo.name) or ""))
    cfg = write_cfg(tmp_path)
    cli.main(["status", "-c", cfg, "--fetch"])
    assert sorted(fetched) == ["o/a", "o/b"]
    fetched.clear()
    cli.main(["status", "-c", cfg])
    assert fetched == [] and "ws status --fetch" in capsys.readouterr().out


def test_status_reports_fetch_failure_even_for_dirty_tree(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(gitops, "fetch", lambda repo: "remote unavailable" if repo.name == "o/a" else "")
    monkeypatch.setattr(
        gitops,
        "state",
        lambda repo: gitops.RepoState(repo, True, "main", 2, 0, 3, True)
        if repo.name == "o/a" else gitops.RepoState(repo, True, "main", has_upstream=True),
    )
    cfg = write_cfg(tmp_path)
    assert cli.main(["status", "-c", cfg, "--fetch"]) == 1
    output = capsys.readouterr().out
    assert "↑0 ↓3 (cached)" in output
    assert "2 changed; fetch failed: remote unavailable" in output
    assert "upstream unavailable" in output

    assert cli.main(["status", "-c", cfg, "--fetch", "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["fetch_requested"] is True
    first, second = report["repositories"]
    assert first["repo"] == "o/a" and first["dirty"] == 2 and first["behind"] == 3
    assert first["fetch_error"] == "remote unavailable"
    assert second["has_upstream"] and second["ahead"] is None and second["behind"] is None


def test_status_json_keeps_rows_for_errors_and_uncloned_checkouts(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        gitops,
        "state",
        lambda repo: gitops.RepoState(repo, True, error="origin mismatch")
        if repo.name == "o/a" else gitops.RepoState(repo, False),
    )
    assert cli.main(["status", "-c", write_cfg(tmp_path), "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["fetch_requested"] is False
    wrong, missing = report["repositories"]
    assert wrong["cloned"] and wrong["error"] == "origin mismatch" and wrong["dirty"] is None
    assert not missing["cloned"] and missing["error"] is None and missing["branch"] is None


def test_dash_file_output_is_utf8(tmp_path, monkeypatch):
    rep = dash.RepoReport("o/a", private=True, main_ci="✅")
    monkeypatch.setattr(dash, "fetch", lambda name, pr_ci=True: rep)
    out = tmp_path / "d.md"
    assert cli.main(["dash", "-c", write_cfg(tmp_path), "-o", str(out)]) == 0
    text = out.read_bytes().decode("utf-8")  # must be UTF-8 whatever the locale codec is
    assert "✅" in text and "🔒" in text


def test_init_writes_windows_root_as_valid_toml(tmp_path, monkeypatch):
    monkeypatch.setattr(shell, "gh_api", lambda path, paginate=False: {"login": "me"} if path == "user" else
                        [{"full_name": "me/keep", "archived": False, "fork": False}])
    out = tmp_path / "repos.toml"
    assert cli.main(["init", "--root", "C:\\Users\\me\\work space", "-o", str(out)]) == 0
    from ws.config import tomllib  # tomli on 3.10
    data = tomllib.loads(out.read_text(encoding="utf-8"))  # raises on unescaped backslashes
    assert data["root"] == "C:\\Users\\me\\work space"
    assert [r["name"] for r in data["repo"]] == ["me/keep"]


def test_invalid_toml_is_a_clean_error(tmp_path, capsys):
    bad = tmp_path / "repos.toml"
    bad.write_text('root = "C:\\Users\\x"\n', encoding="utf-8")  # raw backslashes: invalid TOML
    assert cli.main(["list", "-c", str(bad)]) == 2
    assert "invalid TOML" in capsys.readouterr().err
