# dat-sha1-hasheous

No-Intro DAT から ROM の SHA-1 を抽出し、Hasheous 公開 MCP でハッシュ検索を行い、結果を正規化 JSONL に出力するツール。

## 実行環境

- Python 3.11 以上
- 依存: `httpx`（PEP 723 インラインメタデータにより `uv run` で自動解決）

## 使い方

```bash
uv run dat-sha1-hasheous.py \
  --dat "Nintendo - Super Nintendo Entertainment System (Parent-Clone) (20261005-040320).dat" \
  --out-dir ./output
```

| 引数 | 必須 | 説明 |
|------|------|------|
| `--dat` | はい | 入力 DAT ファイルのパス |
| `--out-dir` | いいえ | JSONL 出力先（省略時 `./output`） |

## 入力

- DAT から取得するのは各 `rom` 要素の SHA-1 のみ。
- SHA-1 は前後空白除去・小文字化・40桁16進検証を行う。不正な値はスキップして警告を出す。
- 同一 SHA-1 は1回だけ検索する（重複排除）。

## 出力ファイル

`--out-dir` 以下に次のファイルを生成・追記する。

| ファイル | 内容 |
|----------|------|
| `games.jsonl` | ゲーム本体（id, name, year, publisher, platform, score） |
| `game_countries.jsonl` | ゲームと国コードの対応 |
| `game_languages.jsonl` | ゲームと言語コードの対応 |
| `roms.jsonl` | ROM（id, name, size, crc, md5, sha1, sha256） |
| `game_roms.jsonl` | ゲームと ROM の対応 |
| `processed_sha1.jsonl` | 処理結果（レジューム用） |

共通形式: UTF-8 / 1行1 JSON オブジェクト / インデントなし / 行末改行。

出力の名前・ID・platform 等はすべて Hasheous 応答の値を使用する。DAT 側の情報は使わない。

## レジューム

- 起動時に `processed_sha1.jsonl` から処理済み SHA-1 を復元し、未処理分のみを検索する。
- 各 JSONL の末尾に不完全な行がある場合は自動で切り捨てて修復する。
- 既存レコードは主キーで重複スキップするため、再実行は冪等。

## 処理結果 status

`processed_sha1.jsonl` に記録される status の意味:

| status | 意味 |
|--------|------|
| `hit` | 1件以上のゲームが返った。関連 JSONL に反映済み |
| `miss` | 0件。検索は成功したが該当なし |
| `error` | 検索失敗（JSON-RPC error / isError 等） |
| `warn` | 応答に整合性の問題があったが、取得できたゲームは反映 |

`hit` / `miss` / `error` / `warn` のいずれも処理済みとして記録され、再検索されない。

`error` または `warn` の SHA-1 を再検索したい場合は、`processed_sha1.jsonl` から該当行を削除してから再実行する。

## 中断・エラー時の挙動

次の場合、当該 SHA-1 を未処理のまま非0で終了する（同じ `--out-dir` で再実行すればそこから再開できる）:

- HTTP 5xx
- HTTP 429 以外の 4xx
- タイムアウト・接続エラー
- 応答のパース失敗・形式エラー

HTTP 429 の場合は 60秒待機後に1回だけ再送する。再送後も 429 なら同様に未処理のまま終了する。

進捗および待ち・中断メッセージは標準エラー出力に表示される。
