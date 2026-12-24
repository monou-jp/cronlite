# cronlite

> 時間のかかる処理を預かり、cron で順番に実行するツール

[![test](https://github.com/monou-jp/cronlite/actions/workflows/test.yml/badge.svg)](https://github.com/monou-jp/cronlite/actions/workflows/test.yml) [![License: BSD 3-Clause](https://img.shields.io/badge/License-BSD%203--Clause-blue.svg)](LICENSE) ![Python 3.7+](https://img.shields.io/badge/Python-3.7%2B-blue.svg) ![依存](https://img.shields.io/badge/dependencies-none-green.svg) ![1ファイル](https://img.shields.io/badge/single--file-yes-green.svg)

帳票の作成やメールの送信を画面の中で行うと、待たされたうえに時間切れになります。cronlite は処理をいったん預かり、cron で1件ずつ実行します。常駐するプログラムが要らないので、共有サーバでも使えます。

![待っている仕事を実行する](docs/img/work.png)

**画像つきのマニュアル: https://monou-jp.github.io/cronlite/**

## 目次

- [こんなときに](#こんなときに)
- [仕組み](#仕組み)
- [機能](#機能)
- [5分で試す](#5分で試す)
- [インストール](#インストール)
- [使い方](#使い方)
- [コマンド](#コマンド)
- [Python API](#python-api)
- [注意点](#注意点)
- [セキュリティ](#セキュリティ)
- [開発](#開発)

## こんなときに

- PDF の作成や集計に時間がかかり、画面が時間切れになる
- 共有サーバ・レンタルサーバなので、常駐するプログラム（Redis や Celery のワーカーなど）を動かせない
- 毎晩の処理が失敗しても、気づくのが遅れる
- 外部サービスへの送信に失敗したとき、自動でやり直したい
- 同じ処理のボタンが何度も押されても、1回だけ動かしたい

## 仕組み

![仕組み](docs/img/architecture.svg)

画面のプログラムは、仕事の名前と引数を SQLite のファイルに書き込むだけです。cron が1分ごとに `cronlite work` を起動し、待っている仕事を古い順に、1件ずつ別のプロセスで実行します。

## 機能

| 機能 | 内容 |
|---|---|
| 待たせない | 画面は預けた番号を受け取るだけ。結果は後から `q.get(番号)` で受け取れる |
| 重ならない | 前の実行が終わっていなければ、次は始めない |
| 影響を広げない | 1件ずつ別のプロセスで動かす。固まっても、強制終了しても、時間切れでも、次の仕事は動く（時間切れのときは、仕事が起動したプロセスもまとめて止める） |
| やり直し | 1分、2分、4分…（最大1時間）と間をあけて再実行。最後まで失敗したものだけを知らせる |
| 決まった時刻の処理 | `@daily("02:30")` や `@every(15)` を付けるだけ |
| 二重に預からない | 同じ `_key` の仕事が待っていれば、重ねて預からない |
| 再起動しても残る | 待っている仕事は SQLite に入っているので消えない |
| 取消・詳細・JSON | 待っている仕事の取消、エラー全文の表示、監視向けの JSON 出力 |

## 5分で試す

サンプル（[examples/](examples/)）で、仕事を預ける画面とその実行を試せます。Python だけで動きます。

```sh
git clone https://github.com/monou-jp/cronlite.git
cd cronlite/examples
python web_demo.py                                  # http://127.0.0.1:8000 を開いて「預ける」を押す
```

別のターミナルで、cron の代わりに手で実行します。

```sh
python ../cronlite.py work demo.db jobs.py -v
```

![デモの画面](docs/img/web-demo.png)

## インストール

必要なのは Python 3.7 以上と、`cronlite.py` の1ファイルだけです（追加のライブラリは不要）。

**1ファイルを置く**（共有サーバ向け）

```sh
curl -O https://raw.githubusercontent.com/monou-jp/cronlite/main/cronlite.py
```

**pip で入れる**（`cronlite` コマンドとして呼び出せます）

```sh
python -m pip install git+https://github.com/monou-jp/cronlite
```

## 使い方

### 1. 仕事を `jobs.py` に書く

```python
from cronlite import job, daily, every

@job(timeout=300, tries=3)          # 300秒で打ち切り、最大3回
def make_report(month):
    ...
    return {"file": "report-%s.pdf" % month}     # 結果も残せる

@job(tries=1)                       # 2回動くと困るものは1回だけ
def send_mail(to, subject):
    ...

@daily("02:30")                     # 毎日 02:30 を過ぎた最初の実行で
def cleanup():
    ...

@every(15)                          # 15分ごと
def sync():
    ...
```

登録できたかは `python3 cronlite.py jobs jobs.py` で確かめられます。

### 2. 画面のプログラムから預ける

```python
from cronlite import Queue

q = Queue("/home/you/private/jobs.db")
number = q.add("make_report", month="2026-12", _key="report-2026-12")   # _key が同じなら重ねて預からない
q.get(number)["state"]                           # wait / run / done / fail / cancel
q.get(number)["result"]                          # 完了したときの戻り値
```

画面側で `jobs.py` を読み込む必要はありません。`tries` などは実行するときに `@job` の指定が使われます。

### 3. cron に登録する

```
MAILTO=you@example.com
* * * * * cd ~/app && python3 cronlite.py work ~/private/jobs.db jobs.py
0 4 * * 0 cd ~/app && python3 cronlite.py purge ~/private/jobs.db --days 30
```

最後まで失敗した仕事だけがエラーとして出力されるので、cron のメール通知で気づけます。Windows では、タスク スケジューラから1分ごとに同じコマンドを呼んでください。

## コマンド

| コマンド | 内容 |
|---|---|
| `cronlite.py work jobs.db jobs.py [-v] [--max-seconds 50] [--max-jobs N]` | 待っている仕事を実行する（cron から呼ぶ） |
| `cronlite.py status jobs.db [--state fail] [--name N] [--limit 15] [--json]` | 待ち・完了・失敗の様子を見る |
| `cronlite.py show jobs.db 12 [--json]` | 1件の詳しい内容（エラーの全文など）を見る |
| `cronlite.py add jobs.db make_report '{"month": "2026-12"}' [--key K] [--after 秒] [--tries N]` | コマンドから預ける |
| `cronlite.py cancel jobs.db 12` | 待っている仕事を取り消す |
| `cronlite.py retry jobs.db 12` | 失敗・取消の仕事を、もう一度預ける |
| `cronlite.py purge jobs.db [--days 30] [--failed]` | 終わった仕事の記録を消す |
| `cronlite.py jobs jobs.py` | 仕事のファイルに登録された仕事を一覧する |

すべての指定は `python3 cronlite.py --help` と `python3 cronlite.py 命令 --help` で確認できます。

終了コード: 0 = 成功 / 1 = 最後まで失敗した仕事がある・エラー / 2 = 指定の間違い

![様子を見る](docs/img/status.png)

### 仕事の状態

![仕事の状態](docs/img/states.svg)

## Python API

| 書き方 | 内容 |
|---|---|
| `@job` / `@job(timeout=600, tries=3)` | 関数を仕事として登録する。登録した関数だけが実行できる |
| `@daily("HH:MM", **job の指定)` | 毎日その時刻を過ぎた最初の実行で動く |
| `@every(分, **job の指定)` | 指定した分ごとに動く |
| `Queue(path)` | DB を開く（なければ作る） |
| `q.add(name, _key=None, _after=0, _tries=None, **args)` | 預けて番号を返す |
| `q.get(id)` | 1件を辞書で返す（なければ `None`） |
| `q.list(state=None, limit=30, name=None)` | 新しい順に一覧する |
| `q.counts()` | 状態ごとの件数 |
| `q.cancel(id)` / `q.retry(id)` | 取消 / もう一度預ける。変わった件数（0 か 1）を返す |
| `q.purge(days, failed=False)` | 古い記録を消して件数を返す |

## 注意点

- 始まるまで、最大で cron の間隔（1分など）だけ待ちます。すぐに結果が必要な処理には向きません。
- 1件ずつ順番に実行します。大量の仕事を並行して処理する用途には、Celery や RQ などが向いています。
- やり直しのときは、同じ処理が最初から動きます。メール送信のように2回動くと困るものは、`tries=1` にするか、済みかどうかを自分で確かめてください。
- 途中で止まった仕事（サーバの再起動など）も、もう一度最初から動きます。
- 預けられるのは、文字・数値・リストなど JSON にできるものだけです。大きなデータは、ファイルに置いて場所だけを渡してください。
- 実行中の仕事は取り消せません。`timeout` を適切に設定してください。
- cron を1分ごとに動かせるかどうかは、サーバ会社の決まりを確認してください。5分ごとでも動きます。
- NFS などのネットワークファイルシステム上では SQLite のロックが正しく働かないことがあります。DB はローカルのディスクに置いてください。

## セキュリティ

- **仕事の DB は、Web で公開されるフォルダの外に置いてください。** 引数・結果・エラーの全文が入ります。
- 新しく作る DB は、持ち主だけが読み書きできる権限（600）で作ります。Web サーバと cron が別のユーザーで動く場合は、権限を調整してください。
- 実行できるのは `@job` を付けた関数だけです。ただし DB に書き込める人は、登録済みの仕事を好きな引数で実行させられます。
- 詳しくは [SECURITY.md](SECURITY.md) をご覧ください。脆弱性の報告もこちらの方法でお願いします。

## 開発

```sh
python -m unittest discover -s tests -v
```

ファイルの配置:

```
cronlite.py          本体（この1ファイルだけで動きます）
examples/            サンプル（仕事のファイル、Web 画面のデモ）
tests/               テスト（標準の unittest）
docs/                GitHub Pages のマニュアル
```

不具合の報告や提案は [Issues](https://github.com/monou-jp/cronlite/issues) へ。プルリクエストの前に [CONTRIBUTING.md](CONTRIBUTING.md) をご覧ください。変更履歴は [CHANGELOG.md](CHANGELOG.md) にあります。

## English

cronlite is a tiny, dependency-free job queue for Python in a single file. Your web app enqueues jobs into a SQLite file, and `cronlite work` — run every minute from cron — executes them one at a time in isolated subprocesses, with timeouts, exponential-backoff retries, de-duplication keys and `@daily` / `@every` timers. No daemon, no Redis: it works on shared hosting. The CLI and messages are in Japanese; see the [manual](https://monou-jp.github.io/cronlite/) for screenshots.

## ライセンス

[BSD 3-Clause License](LICENSE)

制作: [門王](https://monou.jp)
