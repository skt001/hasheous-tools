# Hasheous DAT SHA-1 ツール

No-Intro DAT を [Hasheous](https://hasheous.org/) の公開データベースと照合する2つのツールです。

- `dat-sha1-hasheous.py`: DAT 内の重複しない ROM SHA-1 を Hasheous MCP エンドポイントで検索し、正規化した結果を JSONL に保存します。
- `dat-sha1-residual.html`: JSONL の検索結果を使って照合内容を確認し、すべての ROM エントリが照合結果一覧に含まれるゲームエントリを除いた DAT と、確認一覧の TSV を出力します。

[English version](README.md)

## 必要な環境

- Python ツール: Python 3.11 以上と [`uv`](https://docs.astral.sh/uv/)。`httpx` はスクリプト内の依存関係宣言に基づき、`uv run` が自動で解決します。
- ブラウザツール: JavaScript が有効な最新のブラウザ。追加の依存関係はありません。

## 1. SHA-1 を検索する

No-Intro DAT を指定して実行します。

```sh
uv run dat-sha1-hasheous.py --dat "path/to/input.dat" --out-dir ./output
```

`--out-dir` は省略可能で、省略時は `./output` に出力します。別の MCP エンドポイントを使う場合は `--endpoint URL` を指定します。既定のエンドポイントは `https://hasheous.org/api/v1/Mcp` です。

スクリプトは DAT から SHA-1 を読み取り、正規化・重複排除して Hasheous に問い合わせます。設定したエンドポイントには SHA-1 が送信され、DAT 自体はローカルで読み取られます。出力先には次のファイルが追記されます。

| ファイル | 内容 |
|---|---|
| `games.jsonl` | ゲーム情報 |
| `game_countries.jsonl` | ゲームと国の対応 |
| `game_languages.jsonl` | ゲームと言語の対応 |
| `roms.jsonl` | ROM 情報 |
| `game_roms.jsonl` | ゲームと ROM の対応 |
| `processed_sha1.jsonl` | SHA-1 ごとの検索ステータス |

再実行時は `processed_sha1.jsonl` に記録済みの SHA-1 をスキップするため、同じ出力先を指定して処理を再開できます。`error` または `warn` の SHA-1 を再検索するには、実行前に該当行をこのファイルから削除してください。HTTP 429 の場合は60秒待機して1回再試行します。それ以外のリクエスト失敗時は処理を中断し、後から再開できます。

## 2. 結果を確認して残存 DAT を作る

ブラウザで `dat-sha1-residual.html` を開き、次のファイルを選択します。

1. 検索に使った DAT
2. 生成された JSONL ファイル（複数選択可。ファイル名で判別します。選択しないファイルは空として扱います）

**Match** を押すと、概要と照合結果の一覧が表示されます。照合された ROM ごとに、スコアが最も高いゲームと ROM の組を選択します。次のファイルを出力できます。

- ROM エントリがすべて一覧に含まれるゲームエントリを取り除いた残存 DAT
- 表示中の一覧を TSV にしたファイル

ブラウザアプリは選択されたファイルをローカルで処理し、アップロードしません。

## ライセンス

MIT — [LICENSE](LICENSE) を参照してください。
