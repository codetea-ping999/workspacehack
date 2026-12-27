# workspacehack

[日本語](README.ja.md)

See which pull requests need attention, then check which local branches can safely fast-forward.

![Fictional dashboard with six issues and four PRs. Pull skips a missing upstream and a dirty tree, and flags a wrong origin.](docs/dashboard.svg)

The illustration combines two separate commands. `ws dash` reads GitHub. `ws pull` checks local Git state independently of CI.

- **`ws dash`** – one Markdown page with open issues, PRs and CI status for every repo.
- **`ws clone / pull / status / run`** – clone everything, fast-forward every clean repo, see which repos are dirty or behind, and run a command in all of them.
- **`ws init`** – generate the repo list from your GitHub account.

## Quick start

Use Git and Python 3.11+ for this offline preview (Bash). After cloning, neither command needs GitHub credentials.

```sh
git clone https://github.com/codetea-ping999/workspacehack && cd workspacehack
./ws.sh list -c docs/demo.toml
./ws.sh status -c docs/demo.toml
```

Expect three fictional entries marked `not cloned` on a fresh checkout. Use this file only for offline inspection. Python 3.10 needs `tomli`, included when installing the package.

### Build your dashboard

In an activated virtual environment, install the CLI and sign in with [GitHub CLI](https://cli.github.com/). Review the generated list and remove unwanted entries before running bulk commands. A dashboard needs no local clones.

```sh
python3 -m pip install -e .
gh auth login
ws init                     # defaults to your account, skips forks and archived repos
ws list
# Review repos.toml before continuing
ws dash --anonymize-private -o reports/dashboard.md
```

Open the Markdown preview locally. For local work, check the root (default `~/workspace`) and paths first. Replace `OWNER/REPO` with one reviewed entry.

```sh
ws clone -r OWNER/REPO
ws status --fetch -r OWNER/REPO
ws pull -r OWNER/REPO
```

### Windows

Works in PowerShell, `cmd.exe` and Git Bash (Python 3.10+, Git for Windows, `gh`). Run without installing via `.\ws.cmd status` (uses `py -3`), or `pip install -e .` for a `ws.exe`. Output and files are always UTF-8. `ws run` resolves tools through `PATH`/`PATHEXT`, so `.cmd` tools such as `npm` work; `cmd.exe` built-ins need `ws run -- cmd /c echo hello`.

## Commands

All commands except `init` accept `-c repos.toml`, `-t TAG`, `-r REPO` (repeatable) and `-j JOBS`.

| Command | What it does |
|---|---|
| `ws init [--owner X] [-o repos.toml]` | Build `repos.toml` from your account/org |
| `ws list` | Show the managed repos and their paths |
| `ws clone` | Clone repos that are missing locally |
| `ws pull` | `git pull --ff-only` on each repo; skips dirty trees and branches without an upstream |
| `ws status [--fetch] [--json]` | Branch, clean/dirty, and ahead/behind for each repo. `--fetch` requests current remote information. `--json` emits a report for scripts. |
| `ws run -- <cmd…>` | Run a command in every cloned repo, e.g. `ws run -t app -- pytest -q`. Only the first `--` is consumed, so `ws run -- git checkout -- file` works as written |
| `ws dash [-o FILE]` | Markdown dashboard (issues, PRs with CI icon, default-branch CI, last push). `--no-pr-ci` skips the per-PR CI lookups (2 API calls per PR; only the first 30 PRs per repo are looked up anyway) |

`repos.toml` (see `repos.example.toml`) is plain TOML; add `tags = [...]` to group repos and `path = "..."` to override a location. `-r` accepts `owner/name`, or just `name` when it is unique.

### Status reports

`ws status` returns exit code 1 when a checkout or requested fetch fails. Missing
clones appear as informational rows. If a fetch fails, the table marks available
ahead/behind counts as cached and keeps the fetch error alongside any local changes.

`ws status --json` returns `fetch_requested` and one object per repository in
`repositories`. Each row includes `cloned`, `branch`, the number of changed entries
in `dirty`, and upstream details. Unavailable counts are `null`. Use `error` for
checkout failures and `fetch_error` to detect cached counts after a failed refresh.

### Safety checks

- Repos live at `<root>/<owner>/<repo>`, so `team-a/tools` and `team-b/tools` never share a directory; two repos resolving to the same path is a config error.
- Names must be valid GitHub `owner/repo` names.
- Before `status`, `pull`, `run` or `clone` touches an existing checkout, its `origin` must be the configured repository. Otherwise the repo is reported as an error and **not** operated on (`ws run` exits 126 for it).
- `ws clone` refuses a non-empty directory that is not a git checkout.
- `ws pull` is `--ff-only` and skips dirty trees.

A missing upstream or uncommitted changes cause a skip. A mismatched origin or failed fast-forward causes an error (exit 1). Inspect `git remote -v` and `git branch -vv` locally before retrying. The origin check does not guarantee that the branch tracks origin.

## Daily dashboard in GitHub Actions

`.github/workflows/dashboard.yml` builds the dashboard every day and shows it as the job summary. To enable it:

1. Make **this repository private** – the workflow refuses to run in a public repo, because a public job summary would expose private issue/PR titles.
2. Add a repository secret `WS_TOKEN`: a personal access token that can read your repositories (classic `repo` scope, or fine-grained read access to Issues, Pull requests, Actions and Metadata).

## Privacy

`repos.toml` and `reports/` are git-ignored because they can contain private repository names and issue titles.

For output you intend to share, use `ws dash --anonymize-private`: private repos are collapsed into one aggregate row (no names, links, titles or per-repo counts; they still count toward the totals). `--hide-private-titles` is the weaker option: it hides only titles and still shows private repo names, links and counts.

## Real-machine verification

`python scripts/verify_real_machine.py --owner <your-login>` exercises `ws` against your real account and a throw-away sandbox (Windows, macOS or Linux) and prints PASS / FAIL / SKIP / HUMAN per check; it exits 1 on any FAIL. It only reads from your repositories. See Issue #5 for the per-OS procedure and pass criteria.

## Development

```sh
pip install -e ".[test]" && pytest -q
```

The **Python CI pilot** runs the same test suite on Python 3.10 and 3.13 when a pull request changes either test workflow or the pilot caller. Once the pilot is on the default branch, it can also be run from the Actions tab. The reusable workflow accepts a Python version and expects the package to declare a `test` extra with pytest.

The dashboard talks to the GitHub REST API (`gh api`), not GraphQL.

## License

[MIT](LICENSE)
