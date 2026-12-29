# dotfiles

[chezmoi](https://www.chezmoi.io/) で管理している Mac の設定ファイル。新しい Mac は、このリポジトリを入口にして次の役割分担で立ち上げる。

| 対象 | 担当 |
|---|---|
| `.zshrc`、`.gitconfig`、`.Brewfile`、mise の設定 | chezmoi（このリポジトリ） |
| CLI、アプリ、App Store アプリ | Homebrew（`~/.Brewfile`） |
| 開発ツールのバージョン（Node、Bun、pnpm、APM） | mise（`~/.config/mise/config.toml`） |
| Homebrew の導入、ai-config と docs の取得、AI 設定の symlink、plugin と LaunchAgent | mise bootstrap（`~/.config/mise/conf.d/bootstrap.toml`） |
| 署名鍵と SSH の push | マシンごとの `~/.gitconfig.local`（管理外） |

## 新しい Mac での初回セットアップ

始める前に App Store にサインインしておく。Brewfile の App Store アプリ（Bitwarden）を入れるのに使う。

### 1. chezmoi を一度だけ実行する

Homebrew がまだないので、公式スクリプトで取得した chezmoi を一度だけ実行する。リポジトリは public なので認証はいらない。途中で管理者パスワードと gh のブラウザでのログインを聞かれる。

```sh
sh -c "$(curl -fsLS https://get.chezmoi.io)" -- init --apply --purge-binary km-tr
```

chezmoi は設定ファイルを配置した後、`run_once_after_mise-bootstrap.sh` を実行する。このスクリプトは公式スクリプトで mise を入れて `mise bootstrap --skip-dirty` を実行し、終わったらその mise を消す。chezmoi と mise は Brewfile から入るので、`--purge-binary` と合わせて、公式スクリプトで入れた本体はどちらも残らない。

途中で失敗したら、原因を直して `chezmoi apply` を実行し直す。Homebrew の mise がもう入っている場合はスクリプトが何もしないので、`mise bootstrap --skip-dirty` を手で実行する。

### 2. mise bootstrap が行うこと

`~/.config/mise/conf.d/bootstrap.toml` に従って、次を順に行う。何度実行しても、足りないものだけを入れる。

1. Homebrew を入れ、Brewfile のうち入っていないものを入れる（既存のパッケージは更新しない）。`brew autoupdate` が動いていなければ 12 時間ごとの `brew update` を始める（カタログの取得だけで `--upgrade` はなし）。gh にログインする
2. `~/hoge/ai-config` と `~/docs` を clone し、`~/.claude/CLAUDE.md` や `~/.agents/skills` などの symlink を張る
   - 業務のリポジトリは、private の ai-config にある `.agents/mise/work-repos.toml` に書いてある。`bootstrap` タスクが repos をもう一度実行して clone する
   - Claude・Codex・Pi の設定のうち、ai-config の `.agents/settings/` に書いたキー（権限、好み、モデル）を各設定ファイルに合流させる。ほかのキー、認証、Mac ごとの記録には触れない
3. `config.toml` に従って、開発ツールと Codex・Claude Code・Sentry・Grok・Antigravity CLI のネイティブ版、Pi の Node.js 版を mise で入れる
4. `bootstrap` タスクで、次を入れる
   - 公式インストーラーで Blacksmith CLI を入れる
   - Claude Code・Codex・Pi の自作 hooks（ai-config の plugin と package）と、外部の plugin・package（ponytail など）
   - ai-config の `launchd/` にある自作の LaunchAgent。旧 Bun 版を更新する `codex-update` は停止する
   - CUA Driver と Ego Lite を入れ、Claude Code・Codex・Pi に CUA Driver を MCP サーバーとして登録する

`--skip-dirty` は、未コミットの変更があるリポジトリで止まらずにスキップするための指定。

bootstrap の後に手で行うこと:

- Codex の hooks は承認するまで動かないので、`codex` を起動して `/hooks` で kmtr-codex-hooks の hook を承認する
- claude.ai の組織から配布される plugin は、claude.ai へのログインで入る
- CUA Driver で GUI を操作するには、`cua-driver permissions grant` を実行し、アクセシビリティと画面収録を許可する。 [CUA Driver の権限設定](https://cua.ai/docs/cua-driver/reference/cli/serve-and-configure#cua-driver-permissions-grant)
- Ego Lite を開き、初回の案内に沿って公式スキルと CLI の設定を済ませる。Chrome からの移行は、必要な場合だけ行う。 [Ego Lite の初回セットアップ](https://www.egolite.ai/document/en/docs/quick-start)
- `fseventsd` など macOS システムサービスの暴走（CPU 150% 超またはメモリ 2 GiB 超が 10 分連続）を自動再起動させるため、Stim の runaway service helper を登録する。実行後、「システム設定 → 一般 → ログイン項目と機能拡張」で Stim Host を許可し、`stim service status` が `Runaway service helper: registered` になることを確かめる（外すときは `stim service uninstall --helper`）。

  ```sh
  stim service install --helper
  stim service status
  ```

- MacBook で SSH 接続やバックグラウンド処理が途切れないように、AC 電源に接続している間だけ本体とディスクの自動スリープを無効にする。バッテリー駆動時はこれまでどおりスリープする。

  ```sh
  sudo pmset -c sleep 0 disksleep 0
  ```

- 別の Mac から操作する場合は、次の手順で画面共有（Screen Sharing）を設定する。 [Apple の設定手順](https://support.apple.com/ja-jp/guide/mac-help/-mh11848/mac)
  1. 操作される側の Mac で「システム設定 → 一般 → 共有」を開き、「画面共有」をオンにする。
  2. 「画面共有」の情報ボタンをクリックし、「アクセスを許可」で「次のユーザのみ」を選ぶ。接続に使うアカウントを追加する。
  3. 同じ LAN 上の別の Mac で Finder を開き、「ネットワーク」から対象の Mac を選ぶ。「画面を共有」をクリックして接続を確かめる。

mise では、ncli のダウンロード数チェックの例外を、パッケージ単位で設定している。

### 3. SSH 鍵と署名を設定する

秘密鍵は Mac の間で運ばず、Mac ごとに新しく作って GitHub に登録する。鍵はパスフレーズ付きにし、パスフレーズはキーチェーンに保存するので、無人の作業（LaunchAgent の git pull や worker のコミット）でも聞かれない。Mac を手放すときは、その Mac の鍵だけを GitHub から外す。

```sh
ssh-keygen -t ed25519 -f ~/.ssh/github -C "$(scutil --get ComputerName)"
/usr/bin/ssh-add --apple-use-keychain ~/.ssh/github
gh auth refresh -s admin:public_key,admin:ssh_signing_key
gh ssh-key add ~/.ssh/github.pub --type authentication --title "$(scutil --get ComputerName)"
gh ssh-key add ~/.ssh/github.pub --type signing --title "$(scutil --get ComputerName)"
```

GitHub では、同じ公開鍵でも認証用と署名用を別々に登録する。署名用の登録がないと、署名したコミットが GitHub で Verified にならない。

鍵を登録したら `chezmoi apply` をもう一度実行する。`~/.config/git/allowed_signers` は `~/.ssh/github.pub` から作るので、鍵を作る前に apply すると空になり、自分のコミットの署名検証が通らない。

`~/.ssh/config` に次を書く。このファイルは chezmoi で管理しない。

```
Host github.com
  AddKeysToAgent yes
  UseKeychain yes
  IdentityFile ~/.ssh/github
```

`~/.gitconfig.local` を作る。このファイルも chezmoi で管理しない。

```ini
[user]
	signingkey = ~/.ssh/github.pub
[commit]
	gpgsign = true
[url "git@github.com:"]
	pushInsteadOf = https://github.com/
```

このファイルがない間は、署名なしでコミットし、HTTPS（gh の認証）で push する。

確認する。

```sh
ssh -T git@github.com            # "successfully authenticated" と出る
/usr/bin/ssh-add -T ~/.ssh/github.pub   # ssh-agent で署名と検証が通る
git log -1 --format=%G?          # 署名したコミットで "G" と出る（"N" なら chezmoi apply をやり直す）
```

次回のログインからは、ai-config の LaunchAgent がキーチェーンからこの鍵を読み込む。Pi の SSH 署名は Node.js 版と `pi-sandbox` の `network.allowSSHAgentSocket` を使う。既定アカウントの設定は `mise bootstrap --skip-dirty` で反映する。

### 4. 確認する

新しいターミナルを開いて、次を確かめる。

```sh
apm --version                   # mise の config.toml にある APM のバージョン
git -C ~/docs fetch             # private リポジトリに HTTPS でつながる
ls -l ~/.claude/CLAUDE.md       # ai-config への symlink
```

## 普段の運用

| やりたいこと | コマンド |
|---|---|
| ローカルで編集した設定を反映する | `chezmoi apply` |
| 別の Mac での変更を取り込む | `msync`（下の「Mac の間の同期」） |
| アプリや CLI を Brewfile に足して入れる | `bba [--cask] <name>`（`brew bundle add --global`、`install --no-upgrade`、`chezmoi re-add ~/.Brewfile`。コミットは手で行う） |
| Brewfile から外す | `bbr [--cask] <name>`（`brew bundle remove --global`、`chezmoi re-add ~/.Brewfile`、続けて `brew bundle cleanup --global` の dry-run で削除候補を表示する。アンインストールは候補を確認して手で行う） |
| 手で入れた・消した結果をまとめて Brewfile へ反映する | `bbd` の後に `chezmoi re-add ~/.Brewfile` してコミット |
| Homebrew のカタログ（`brew update`）の自動取得を確認する | `brew autoupdate status`（12 時間ごと、`--upgrade` なし。パッケージの更新は手で行う） |
| mise のツールを更新して dotfiles へ反映する | `mup`（APM を含むツールの更新、`chezmoi re-add`、push まで） |
| Claude・Codex・Pi・Antigravity の設定を各 Mac で変えた値を ai-config に戻す | `settings-capture`（ai-config の `.agents/settings/` にあるキーだけを書き戻し、差分を見せて止まる。コミットと push は手で行う） |
| ai-config の APM のスキルを更新する | `apmup`（`apm update`、スキルが消えていないかの確認、APM のファイルだけのコミット、push まで） |
| 同時に走る cargo build の本数を変える | `CARGO_GLOBAL_SLOTS=2 cargo build`。既定はユーザーごとに 4 本（`~/.cargo/config.toml` の `jobs = 3` と合わせて 12 コア）で、枠待ちは先着順、別のユーザーとは枠を分け合わない（枠は各ユーザーの `~/.cache/cargo-global-slots` に置く）。0 なら無制限。build 系だけが枠に入り、`nice -n 5` で優先度が下がる。`run` と `test` はコンパイルの間だけ枠を持つ。`fmt` や `metadata` は待たない。起動済みのシェルやエージェントのセッションは、開き直すまでラッパーを通らない（ラッパーは `~/.local/wrappers/cargo`） |
| Orca のワークツリーで cargo build する | `~/.agents/bin/cargo-output verify --evidence <log> -- <cmd>` か `~/.agents/bin/cargo-output reuse -- <cmd>`。`~/orca/workspaces` 配下で出力先を指定せずに build 系を実行すると、ワークツリー直下に `target/` が残るため、ラッパーが終了コード 2 で止める。`CARGO_TARGET_DIR`、`CARGO_BUILD_TARGET_DIR`、`--target-dir` のどれかで出力先を指定すれば通る。直下に出したいときは `CARGO_ALLOW_WORKSPACE_TARGET_DIR=1` を付ける |
| sccache のキャッシュ上限を変える | 現在は 40 GiB。dotfiles の `private_Library/Application Support/Mozilla.sccache/config` にある `size`（バイト単位）を書き換え、`chezmoi apply` で反映する。起動中の sccache サーバーには再起動後に効く |
| Brewfile の内容をまとめて入れる | `brew bundle --global` |
| Brewfile の不足、ai-config と docs、symlink、plugin、LaunchAgent をまとめて揃える | `mise bootstrap --skip-dirty` |
| ai-config・docs と業務のリポジトリを最新にする | `mise bootstrap repos update --skip-dirty` |

### Mac の間の同期

ai-config・docs・業務のリポジトリは、LaunchAgent（`com.kmtr.repos-update`）が1時間ごとに fast-forward する。dotfiles と、それに合わせた導入は自動では入らないので、使う Mac で `msync` を実行する。中身は次の3つ。

```sh
chezmoi update                              # dotfiles を pull してホームに反映する
mise bootstrap repos update --skip-dirty    # ai-config・docs・業務のリポジトリを fast-forward する
mise bootstrap --skip-dirty                 # 反映された設定に合わせて、足りないものを入れる
```

- `chezmoi update` は、手元で直接書き換えたファイル（`mise upgrade --bump` の後の `config.toml` など）があると、上書きする前に確認を聞く。手元の変更を残したいときは、先に `chezmoi re-add` してコミットする
- `mise bootstrap` は、ないリポジトリを clone するだけで、すでにあるものは pull しない。最新にするのは `repos update` の役目
- 未コミットの変更があるリポジトリは、`--skip-dirty` で飛ばされる
- Claude Code と Pi の自作 hooks は、ai-config を pull すれば次の起動から反映される。Codex は登録（`codex/hooks/hooks.json`）を変えたときだけ、`codex plugin add kmtr-codex-hooks@ai-config` をやり直し、`/hooks` で承認し直す
