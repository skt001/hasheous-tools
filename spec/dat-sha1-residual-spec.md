# dat-sha1-residual 設計書

## 1. 用語

| 用語 | 定義 |
|---|---|
| DAT | No-Intro 形式の XML ファイル |
| DAT エントリ | DAT 内の game 要素。出力 DAT で取り除く単位 |
| ROM エントリ | DAT 内の rom 要素。DAT エントリの子で、照合の単位 |
| ゲーム | games.jsonl の1レコード |
| ROM | roms.jsonl の1レコード |
| 候補ペア | ゲームと ROM の組。game_roms.jsonl の1レコードが1組を表す |

## 2. 目的と形態

ツール dat-sha1-hasheous は、DAT の ROM エントリの SHA-1 を Hasheous で検索し、結果を JSONL に書き出す。本アプリは、その JSONL と同じ DAT を入力として、次の2つを得る。

1. 一覧(8章): Hasheous の検索結果から game-ROM ペアが定まった ROM エントリを、ペアとともに確認できる。
2. 出力 DAT(9章): 同定されたエントリを取り除き、同定されなかったエントリだけを残した DAT。

形態は、ブラウザ上で動作するクライアントサイドの HTML アプリケーションである。

## 3. 入力

### 3.1 DAT

利用者がブラウザのファイル選択で指定した DAT を、XML として解析する。DAT エントリの列は DAT 内の game 要素を、ROM エントリの列は DAT 内の rom 要素を、それぞれ文書順に並べたものである。

### 3.2 JSONL

利用者がブラウザのファイル選択で指定する。

| ファイル | 項目 | 主キー |
|---|---|---|
| games.jsonl | id, name, year, publisher, platform, score | id |
| roms.jsonl | id, name, size, crc, md5, sha1, sha256 | id |
| game_roms.jsonl | game_id, rom_id | (game_id, rom_id) |
| processed_sha1.jsonl | sha1, status | sha1 |
| game_countries.jsonl | game_id, code, name | (game_id, code) |
| game_languages.jsonl | game_id, code, name | (game_id, code) |

- 各ファイルは UTF-8 で、1行が1件の JSON オブジェクトである。
- 各ファイル内で、主キーは一意である。
- games.id、roms.id、game_id、rom_id は整数、score は数値である。
- 指定されないファイルと、存在しないファイルは、レコード0件として扱う。

## 4. 照合キー

1. 正規形: 値の前後の空白を除去し、英小文字にした文字列。
2. 有効な照合キー: 正規形が40桁の16進小文字(`^[0-9a-f]{40}$`)である値。
3. ROM エントリの照合キー: sha1 属性の正規形。属性があり、正規形が有効な場合に、照合キーを持つ。
4. JSONL 側の照合キー: roms.sha1 と processed_sha1.sha1 の、それぞれの正規形。有効なものが照合キーとなる。
5. 照合キーの一致は、文字列の完全一致で判定する。

## 5. 索引

JSONL の読み込み時に、次の索引を1回だけ構築する。以降の層は、これらの索引を参照する。

| 索引 | 内容 | 構築元 |
|---|---|---|
| processed | 照合キー → status | processed_sha1.jsonl |
| games | game_id → ゲーム | games.jsonl |
| roms | rom_id → ROM | roms.jsonl |
| rom_games | rom_id → game_id の集合 | game_roms.jsonl |
| sha1_to_roms | 照合キー → rom_id の集合 | roms.jsonl |
| countries | game_id → 国情報の配列 | game_countries.jsonl |
| languages | game_id → 言語情報の配列 | game_languages.jsonl |

## 6. 層1: 照合結果

- 単位: ROM エントリ
- 入力: ROM エントリの照合キー、processed
- 規則: processed[照合キー] が hit の場合に hit とする。それ以外のすべてを non-hit とする。
- 出力: ROM エントリごとの hit / non-hit

## 7. 層2: ペア作成

- 単位: hit の ROM エントリ
- 入力: ROM エントリの照合キー、sha1_to_roms、rom_games、games

### 7.1 手順

1. sha1_to_roms[照合キー] から ROM の集合を得る。
2. 各 ROM について、rom_games[rom_id] からゲームの集合を得る。
3. (ゲーム, ROM) のすべての組を、候補ペアとする。
4. 候補ペアが1件以上の場合は、7.2の規則で1組を選択ペアとする。候補ペアが0件の場合は、ペア作成不可とする。

### 7.2 選択規則

候補ペアを、(ゲームの score の降順、ゲーム ID の昇順、ROM ID の昇順)の順で比較し、先頭の1組を選択ペアとする。

- 出力: hit の ROM エントリごとの、選択ペア またはペア作成不可

## 8. 層3: 一覧

- 単位: 選択ペアを持つ ROM エントリ。一覧の1項目が ROM エントリ1件に対応する。
- 入力: 層2の出力、games、roms、countries、languages、ROM エントリ

### 8.1 項目の内容

一覧には、各項目の内容を、日本語の項目名とともに示す。

| 区分 | 内容 |
|---|---|
| ゲーム情報 | 選択ペアのゲームの ID、名前、年、発売元、プラットフォーム、スコア |
| ROM 情報 | 選択ペアの ROM の ID、名前、サイズ、CRC、MD5、SHA-1、SHA-256 |
| 国情報 | 選択ペアのゲームに関連付けられた全件の、コードと名称。該当が無い場合は空 |
| 言語情報 | 選択ペアのゲームに関連付けられた全件の、コードと名称。該当が無い場合は空 |
| DAT 情報 | ROM エントリを持つ DAT エントリの名前と説明、ROM エントリの名前、サイズ、CRC、MD5、SHA-1、SHA-256、ステータス(存在する項目) |

### 8.2 順序と反映

一覧の項目は、ROM エントリの文書順に並べる。一覧の画面への反映は、DOM 更新をまとめて行う。

- 出力: 一覧

## 9. 層4: 出力 DAT

- 入力: 入力 DAT の XML 文書、一覧

### 9.1 取り除く DAT エントリ

ROM エントリを1つ以上持つ DAT エントリのうち、そのすべての ROM エントリが一覧に載る DAT エントリを、取り除く DAT エントリとする。

### 9.2 出力 DAT

入力 DAT の XML 文書から、9.1の game 要素を、それぞれの親要素から削除した XML 文書を、出力 DAT とする。出力 DAT は XML として直列化し、利用者がダウンロードできる形で提供する。

## 10. エラー処理

エラーを検出した場合は、エラーを表示して処理を中止する。

1. DAT の読み込みまたは XML 解析に失敗した場合
2. 指定された JSONL の読み込みに失敗した場合、または1行でも JSON オブジェクトとして解析できない場合
3. 索引の構築時に、次のデータ不整合を検出した場合
   - 主キーが重複するレコード
   - games に存在しない game_id を持つ、game_roms、game_countries、game_languages のレコード
   - roms に存在しない rom_id を持つ、game_roms のレコード
   - 数値でない score を持つゲーム
