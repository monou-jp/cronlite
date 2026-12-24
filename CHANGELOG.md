# 変更履歴

このプロジェクトの主な変更を記録します。形式は [Keep a Changelog](https://keepachangelog.com/ja/1.1.0/) に、版の付け方は [Semantic Versioning](https://semver.org/lang/ja/) に従います。

## [1.1.0] - 2026-12-24

### 追加

- `cancel` 命令と `Queue.cancel()`: 待っている仕事を取り消す（新しい状態 `cancel` / 取消）
- `show` 命令: 1件の詳しい内容（エラーの全文など）を見る
- `jobs` 命令: 仕事のファイルに登録された仕事とタイマーを一覧する
- `status --json` / `show --json`: 監視の仕組みと組み合わせるための JSON 出力
- `status --name`、`Queue.list(name=...)`: 仕事の名前で絞り込む
- `status` で、やり直し待ちの仕事がいつから実行されるかを表示
- `add --key / --after / --tries`: コマンドから預けるときにも重複防止キーなどを指定できる
- `purge --failed`、`Queue.purge(failed=True)`: 失敗した記録も消す
- `work --max-jobs`: 1回に実行する件数の上限
- サンプル（`examples/`）: 仕事のファイルと、標準ライブラリだけで動く Web 画面のデモ
- GitHub Actions によるテスト（Linux / Windows / macOS）

### 修正

- **`@job(tries=...)` の指定が、`Queue.add()` で預けた仕事に効いていなかった**（常に3回まで実行されていた）。`_tries` を省略したときは、実行するときに `@job` の指定を使うようにした。`tries=1` にしたメール送信などが二重に動くおそれがあった
- `@daily` と `@every` を切り替えると、`work` が毎回エラーで止まっていた
- 時間切れで止めたとき、仕事が起動した子プロセスが残っていた（プロセスグループごと止めるようにした）
- `work` が Ctrl+C や `kill`（SIGTERM）で止められたとき、実行中の子プロセスが残り、仕事が「実行中」のままになっていた
- 引数を読む前に仕事のプロセスが落ちると、`BrokenPipeError` で `work` が止まっていた
- `add` 命令の引数チェックに `assert` を使っていたため、`python -O` で `_key` などの予約された名前を渡せてしまった
- 壊れた実行中の記録（`cronlite_meta`）があると `work` が動かなかった

### 変更

- 新しく作る DB を、持ち主だけが読み書きできる権限（600）で作るようにした（POSIX）
- エラーのトレースバックから cronlite 自身の行を省き、仕事のコードの行だけを残すようにした
- `Queue.list()` が `args` と `result` を、`Queue.get()` と同じく JSON から戻した値で返すようにした
- `@job` の `timeout` / `tries`、`@every` の分の指定を確かめるようにした
- 同じ名前の仕事かどうかを、ファイル名と行番号で見分けるようにした

## [1.0.0] - 2026-12-23

- 最初の公開
