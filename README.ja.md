# workspacehack

[English](README.md) · [コマンド一覧](README.md#commands)

複数のリポジトリのIssue、PR、CIをMarkdownで一覧にし、手元の変更を確認してから対象を絞って更新できます。

![架空の3件にIssueが6件、PRが4件。追跡先なしと未コミット変更はスキップし、origin不一致はエラーになります。](docs/dashboard.svg)

図はGitHubから取得する `ws dash` と、手元で実行する `ws pull` の結果を並べた例です。CIの成否はpullの実行条件に含まれません。

## アカウントを使わずに試す

Git、Python 3.11以上、Bashを使います。最初のclone後はオフラインで実行できます。

```sh
git clone https://github.com/codetea-ping999/workspacehack && cd workspacehack
./ws.sh list -c docs/demo.toml
./ws.sh status -c docs/demo.toml
```

新しい環境では架空の3件が `not cloned` と表示されます。この設定はオフライン確認専用です。Windowsでは `./ws.sh` を `.\ws.cmd` に置き換えます。Python 3.10ではパッケージのインストール時に入る `tomli` が必要です。

## ダッシュボードを作る

仮想環境を有効にし、[GitHub CLI](https://cli.github.com/)を用意します。各リポジトリのcloneは不要です。

```sh
python3 -m pip install -e .
gh auth login
ws init
ws list
```

生成された `repos.toml` から対象外の項目を除き、`ws dash --anonymize-private -o reports/dashboard.md` で出力します。PRごとのCI照会は各リポジトリの先頭30件までで、1件につきAPIを2回使います。`--no-pr-ci` で省略できます。

## 1件ずつ更新する

保存先（既定は `~/workspace`）を確認し、`OWNER/REPO` を対象の名前に置き換えます。

```sh
ws clone -r OWNER/REPO
ws status --fetch -r OWNER/REPO
ws pull -r OWNER/REPO
```

- 取得失敗時の差分件数はキャッシュです。エラーを解消して再確認してください。
- 未コミット変更がある場合や追跡先がない場合はスキップします。更新は早送りのみで、履歴が分岐している場合は失敗します。
- originが設定と一致しない場合は操作せずエラーになります。手元で `git remote -v` と `git branch -vv` を確認してください。originが正しくてもブランチが別のリモートを追跡している場合があります。

## 共有前の注意

`repos.toml` と `reports/` には非公開の名前やタイトルが含まれ得るため、Gitの管理対象外です。共有前に出力を確認してください。`--anonymize-private` は非公開分を集計行にまとめ、総数には含めます。`--hide-private-titles` では名前、リンク、件数が残ります。

公開リポジトリのジョブ概要は誰でも読めます。日次ダッシュボードは非公開の環境専用で、公開環境では処理を拒否します。[設定とプライバシーの詳細](README.md#daily-dashboard-in-github-actions)
