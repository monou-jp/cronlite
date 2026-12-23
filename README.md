# cronlite

> 時間のかかる処理を預かり、cron で順番に実行するツール

[![License: BSD 3-Clause](https://img.shields.io/badge/License-BSD%203--Clause-blue.svg)](LICENSE) ![Python 3.7+](https://img.shields.io/badge/Python-3.7%2B-blue.svg) ![依存](https://img.shields.io/badge/dependencies-none-green.svg) ![1ファイル](https://img.shields.io/badge/single--file-yes-green.svg)

帳票の作成やメールの送信を画面の中で行うと、待たされたうえに時間切れになります。cronlite は、処理をいったん預かり、cron で順番に実行します。常駐するプログラムが要らないので、共有サーバでも使えます。

![待っている仕事を実行する](docs/img/work.png)

画像つきのマニュアル: [https://monou-jp.github.io/cronlite/](https://monou-jp.github.io/cronlite/)

## こんなときに

- PDF の作成や集計に時間がかかり、画面が時間切れになる
- 共有サーバなので、常駐するプログラムを動かせない
- 毎晩の処理が失敗しても、気づくのが遅れる
- 外部サービスへの送信に失敗したとき、自動でやり直したい

## 使い方の流れ

![使い方の流れ](docs/img/flow.svg)

## 用意するもの

- Python 3.7 以上
- `cronlite.py` の1ファイル（追加のライブラリは不要）

```
curl -O https://raw.githubusercontent.com/monou-jp/cronlite/main/cronlite.py
```

コマンドとして入れることもできます。入れたあとは `cronlite` だけで呼び出せます。

```
python -m pip install git+https://github.com/monou-jp/cronlite
```

## 機能

| 機能 | 内容 |
|---|---|
| 待たせない | 画面は預けた番号を返すだけ。進み具合は後から確認できる |
| 重ならない | 前の実行が終わっていなければ、次は始めない |
| 影響を広げない | 1件ずつ別のプロセスで動かす。固まっても強制終了しても、次の仕事は動く |
| やり直し | 1分、2分、4分と間をあけて再実行。最後まで失敗したものだけを知らせる |
| 決まった時刻の処理 | @daily("02:30") や @every(15) を付けるだけ |
| 二重に預からない | 同じ仕事が待っていれば、重ねて預からない |
| 再起動しても残る | 待っている仕事は SQLite に入っているので消えない |

## コマンド

| コマンド | 内容 |
|---|---|
| `python3 cronlite.py work jobs.db jobs.py` | 待っている仕事を実行する（cron から呼ぶ） |
| `python3 cronlite.py work jobs.db jobs.py -v` | 経過を表示しながら実行する |
| `python3 cronlite.py status jobs.db` | 待ち・完了・失敗の様子を見る |
| `python3 cronlite.py add jobs.db make_report '{"month": "2026-12"}'` | コマンドから預ける |
| `python3 cronlite.py retry jobs.db 12` | 失敗した仕事を、もう一度預ける |
| `python3 cronlite.py purge jobs.db --days 30` | 古い完了の記録を消す |

すべての指定は `python cronlite.py --help` で確認できます。

## 画面の例

### 様子を見る

![様子を見る](docs/img/status.png)

## 使い方

1つ目に、仕事を `jobs.py` に書きます。

```python
from cronlite import job, daily

@job(timeout=300, tries=3)
def make_report(month):
    ...
    return {"file": "report-%s.pdf" % month}     # 結果も残せる

@daily("02:30")
def cleanup():
    ...
```

2つ目に、画面のプログラムから預けます。

```python
from cronlite import Queue

q = Queue("/home/you/private/jobs.db")
number = q.add("make_report", month="2026-12", _key="report-2026-12")   # _key が同じなら重ねて預からない
q.get(number)["state"]                           # wait / run / done / fail
```

3つ目に、cron に登録します。

```
* * * * * cd ~/app && python3 cronlite.py work ~/private/jobs.db jobs.py
```

失敗が続いた仕事だけがエラーとして出力されるので、cron のメール通知で気づけます。

## 注意点

- 始まるまで、最大で cron の間隔（1分など）だけ待ちます。すぐに結果が必要な処理には向きません。
- やり直しのときは、同じ処理が最初から動きます。メール送信のように2回動くと困るものは、`tries=1` にするか、済みかどうかを自分で確かめてください。
- 途中で止まった仕事（サーバの再起動など）も、もう一度最初から動きます。
- 預けられるのは、文字・数値・リストなど JSON にできるものだけです。大きなデータは、ファイルに置いて場所だけを渡してください。
- cron を1分ごとに動かせるかどうかは、サーバ会社の決まりを確認してください。5分ごとでも動きます。
- 仕事の DB は、Web で公開されるフォルダの外に置いてください。

## 終了コード

0 = 成功 / 1 = 最後まで失敗した仕事がある / 2 = 指定の間違い

## テスト

```
python -m unittest discover -s tests
```

## ライセンス

[BSD 3-Clause License](LICENSE)

制作: [門王](https://monou.jp)
