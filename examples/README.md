# サンプル

| ファイル | 内容 |
|---|---|
| [jobs.py](jobs.py) | 仕事のファイルの例（`@job`・`@daily`・`@every`） |
| [web_demo.py](web_demo.py) | 仕事を預けて進み具合を表示する Web 画面（標準ライブラリだけで動きます） |

## 試し方

このフォルダで実行します。

```sh
python web_demo.py                       # http://127.0.0.1:8000 を開く
```

画面で「預ける」を押してから、別のターミナルで cron の代わりに手で実行します。

```sh
python ../cronlite.py work demo.db jobs.py -v
```

画面は5秒ごとに更新され、状態が「待ち」から「完了」に変わります。何度か続けて試すときは、次のように繰り返すと便利です。

```sh
# Linux / macOS
while true; do python ../cronlite.py work demo.db jobs.py -v; sleep 5; done
```

```powershell
# Windows (PowerShell)
while ($true) { python ..\cronlite.py work demo.db jobs.py -v; Start-Sleep 5 }
```

ほかの命令も試せます。

```sh
python ../cronlite.py jobs jobs.py                                   # 登録された仕事
python ../cronlite.py status demo.db                                 # 様子を見る
python ../cronlite.py show demo.db 1                                 # 1件の詳細
python ../cronlite.py add demo.db make_report '{"month": "2027-01"}' --key report-2027-01
```

作られたファイル（`demo.db`、`output/`）は消してかまいません。

> `web_demo.py` は動作を試すための例です。本番では、お使いの Web フレームワーク（Flask・Django など）から `Queue` を呼んでください。
