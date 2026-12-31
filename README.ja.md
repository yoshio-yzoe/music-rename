# music-rename

[English](README.md)

macOS の「ミュージック」アプリで、**海外アーティストのカタカナ表記** を英語表記に一括で直すツールです
（例: `マドンナ` → `Madonna`、`エルトン・ジョン & キキ・ディー` → `Elton John & Kiki Dee`）。
日本のアーティスト（`スピッツ`、`ヨルシカ` など）はそのままにします。
海外アーティストの**曲名・アルバム名**が邦題になっているものも、カタログの英語表記に戻します（例: Tom Waits の `地獄に落ちた男の歌` → `Down, Down, Down`）。

- アカウント不要。英語名は公開されている **iTunes Search API** から取得します
- Apple Developer Program に入っている人は **Apple Music API（MusicKit）** も使えます（任意）
- 変更内容は **CSV で確認してから** 反映します（確認なしにもできます）
- 書き換える前に必ず記録するので、**`undo`** で元に戻せます

## Mac アプリ版

ターミナルを使わずに、ダブルクリックで使える版があります（macOS 14.4 以降、Apple シリコン）。
[Releases](https://github.com/yoshio-yzoe/music-rename/releases) から `MusicRename-<版>.dmg` をダウンロードして、
アプリを「アプリケーション」フォルダに入れてください。英語名を調べるために、アーティスト名と一部のアルバム名・曲名を
Apple の iTunes 検索と MusicBrainz に送ります。以下はターミナル版の説明です。

## 必要なもの

- macOS と「ミュージック」アプリ（macOS 26 で動作確認）
- Python 3.11 以降
- 初回実行時に「ターミナルがミュージックを制御しようとしています」と聞かれるので許可してください
  （システム設定 → プライバシーとセキュリティ → オートメーション）

## インストール

```sh
uv tool install music-rename          # または pipx install music-rename
uv tool install 'music-rename[musickit]'   # Apple Music API も使う場合
```

## 使い方

ミュージックアプリを開いたまま実行します。

```sh
music-rename scan                     # カタカナを含む名前の一覧（通信なし）

music-rename plan -o plan.csv         # 英語名を調べて CSV に書き出す
#   plan.csv を編集: action を apply / skip に、必要なら proposed を直す
music-rename apply plan.csv --dry-run # 何が変わるかだけ表示
music-rename apply plan.csv           # 書き換え

music-rename undo ~/Library/Application\ Support/music-rename/backups/<ファイル>.jsonl
```

### 確認ステップの ON / OFF

| | 確認 ON（既定） | 確認 OFF |
|---|---|---|
| コマンド | `plan` → CSV を編集 → `apply` | `run --no-review`（または設定で `review = false`） |
| 海外・信頼度 high | 書き換え | 書き換え |
| 海外・信頼度 medium / low | skip（CSV で判断） | **書き換え** |
| 日本人と推定 | skip | skip |

確認 OFF でも CSV（実施記録）とバックアップは必ず残るので、`undo` で戻せます。
**最初は確認 ON で試すのがおすすめです**（日本人かどうかの判定は推定のため）。

### CSV の列

| 列 | 意味 |
|---|---|
| `action` | `apply` か `skip`。ここを編集します |
| `original` | ライブラリの今の値（編集しない） |
| `proposed` | 変更後の値。別の表記にしたければ編集します |
| `confidence` | `high` / `medium` / `low` / `none`。カタログ側の作品とライブラリの作品がどれだけ一致したか。`medium` の名前は、手元の曲がカタログで提案どおりの英語名でクレジットされていれば `high` に上がる。うまく見つからない共演表記は、手元の曲の英語クレジットをそのまま使う（`ルイ・アームストロング&オールスターズ` → `Louis Armstrong and His All Stars`）。iTunes のみ。確認 1 曲あたり約 6 秒 |
| `origin` | `jp` / `foreign` / `unknown`。理由は `origin_reason` |
| `fields` | アーティスト名の行は `artist;album_artist`、曲名の行は `name`、アルバム名の行は `album` |
| `artist` | 曲名・アルバム名の行だけ。どのアーティスト（適用後の名前）の曲を変えるか |
| `track_count`, `sample_albums`, `catalog_url`, `note` | 確認用の情報 |

## 判定のしくみ

1. **候補**: カタカナ名を日本のストアで英語指定（`lang=en_us`）で検索します。共演表記（`A & B`、`A feat. B`）は
   まず全体で探し（`サイモン&ガーファンクル` → `Simon & Garfunkel`）、だめなら分けて探します
2. **信頼度**: 候補アーティストのアルバム名・曲名をライブラリと突き合わせます。アルバム 1 件か曲 2 件が一致で `high`
3. **日本人かどうか**: 漢字・ひらがなを含む名前は日本人とみなします。それ以外は MusicBrainz（出身国 `JP`）と
   日本系ジャンル（J-Pop、アニメ など）で推定します。Apple のカタログには出身国の項目がないため、
   MusicKit を使ってもこの部分の精度は変わりません。カタカナ名で見つからなければ英語名でも引き、
   どちらでも確認できないものは `skip` にして確認に回します
4. **曲名・アルバム名**: MusicBrainz で海外の国と確認できたアーティスト（日本系ジャンルでなく、`[exclude]` にない）だけが対象です。
   英語名の日本人アーティストの邦題は変わりません。アルバムは名前で探し、ストア上の名前が違うときは曲から探します
   （`ポーギーとベス` は `Porgy and Bess` として売られています）。見つけたアルバムを日本と英語（`verify_country`）の
   ストアで引き、英語のストアで売っていなければアーティストの出身国（MusicBrainz）のストアで引きます。
   曲をカタログの ID で対応づけるので、似ていない邦題でも正しく対応します。推測はせず、どのストアにも無いアルバムは
   そのままです。ローマ字に見える行や、かっこ内の日本人名だけがローマ字になる行（`feat. 太華`）は `skip` にします。
   iTunes のときだけ動きます。初回はアルバム 1 枚あたり約 9 秒です

## 設定

[`config.example.toml`](config.example.toml) を `~/.config/music-rename/config.toml` にコピーして使います。

- `[exclude] artists`: 絶対に変えたくない名前
- `[overrides]`: 自分用の `"カタカナ" = "English"` 辞書（API より優先）

### Apple Music API（任意）

1. Apple Developer アカウントで MusicKit のキーを作り、`.p8` ファイルをダウンロード
2. `[musickit]` の `key_path`・`key_id`・`team_id`（または環境変数 `MUSIC_RENAME_MUSICKIT_*`）を設定し、
   `--source musickit` で実行

キーは手元から出ません。開発者トークンはメモリ上でだけ作ります。

## 注意点と制限

- **速度**: iTunes Search API は 1 分あたり約 20 回までなので、初回は 1 名あたり約 6 秒かかります。結果は 30 日間キャッシュします
- **iCloud ミュージックライブラリ**: Apple Music の曲を書き換えた場合も、作者の環境では Mac で保持され iPhone にも反映されました。
  ただし Apple 側の仕様で変わる可能性があります
- アーティスト名を条件にしたスマートプレイリストは、手で条件を直す必要があります
- API に送るのは、アーティスト名、邦題のある海外アーティストのアルバム名（`fields` から `name` と `album` を外すと送らない）、`medium` の名前を曲で確認するときの曲名（1 名あたり最大 2 曲。`verify_titles = 0` で送らない）だけです。ライブラリのそれ以外の情報は Mac の外に出ません

## 開発

```sh
uv sync
uv run ruff check && uv run ruff format --check && uv run mypy && uv run pytest
MUSIC_RENAME_TEST_PID=<persistent id> uv run pytest -m music   # 実際の 1 曲を一時的に書き換えるテスト
uv run python scripts/smoke_live.py                            # 実際の API の形式確認
```

## リリース

`pyproject.toml` の `version` を上げてコミットし、同じ番号のタグを push します（`git tag v0.1.0 && git push origin v0.1.0`）。Release ワークフローがテスト・ビルドのあと Trusted Publishing で PyPI に公開します。

## ライセンス

MIT
