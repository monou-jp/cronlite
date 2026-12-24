"""画面のプログラムから cronlite に仕事を預ける例（標準ライブラリだけで動きます）

    python web_demo.py              # http://127.0.0.1:8000 を開く
    python ../cronlite.py work demo.db jobs.py -v     # 別の画面で。本番では cron から呼ぶ

試すときは、work を何度か手で動かすか、次のように繰り返してください。
    while true; do python ../cronlite.py work demo.db jobs.py -v; sleep 5; done

注意: 動作を試すための例です。本番では、お使いの Web フレームワークから Queue を呼んでください。
"""
import html
import json
import sys
from pathlib import Path
from urllib.parse import parse_qs
from wsgiref.simple_server import make_server

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from cronlite import STATE, Queue  # noqa: E402

q = Queue(HERE / "demo.db")

PAGE = """<!doctype html><html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>cronlite デモ</title><style>
body{{font:15px/1.7 "Noto Sans JP","Yu Gothic UI",Meiryo,sans-serif;margin:0;background:#f3f6f8;color:#1b2a36}}
header{{background:#0b5c7a;color:#fff;padding:1rem 1.5rem}}h1{{margin:0;font-size:1.2rem}}main{{max-width:60rem;margin:1.5rem auto;padding:0 1rem}}
form{{display:flex;gap:.5rem;flex-wrap:wrap;align-items:center;background:#fff;padding:1rem;border-radius:.5rem;border:1px solid #d3dbe2}}
input,select,button{{font:inherit;padding:.35rem .6rem;border:1px solid #b9c6d0;border-radius:.35rem}}button{{background:#0b5c7a;color:#fff;border-color:#0b5c7a;cursor:pointer}}
table{{width:100%;border-collapse:collapse;margin-top:1rem;background:#fff;border:1px solid #d3dbe2}}th,td{{padding:.45rem .7rem;border-bottom:1px solid #e3e9ee;text-align:left;font-size:.92rem}}
th,td:nth-child(-n+3){{white-space:nowrap}}td:last-child{{overflow-wrap:anywhere}}
.s{{display:inline-block;white-space:nowrap;padding:0 .5rem;border-radius:1rem;font-size:.82rem}}.wait{{background:#fff4d6}}.run{{background:#dcecff}}.done{{background:#dcf5e3}}.fail{{background:#fde1e1}}.cancel{{background:#eceff1}}
.c{{color:#526371;font-size:.85rem}}code{{font-family:Consolas,Menlo,monospace}}
</style></head><body><header><h1>cronlite デモ: 帳票づくりを預ける</h1></header><main>
<form method="post" action="/add"><label>仕事 <select name="name"><option value="make_report">make_report（帳票）</option><option value="send_mail">send_mail（メール）</option><option value="flaky">flaky（ときどき失敗）</option></select></label>
<label>月 <input name="month" value="2026-12" size="8"></label><button>預ける</button><span class="c">押すとすぐ戻ります。実行は cron（work）が行います。</span></form>
<p class="c">{counts}　（5秒ごとに更新）</p>
<table><tr><th>番号</th><th>仕事</th><th>状態</th><th>引数</th><th>結果・エラー</th></tr>{rows}</table>
</main><script>setTimeout(function(){{location.reload()}},5000)</script></body></html>"""


def app(environ, start):
    path, method = environ.get("PATH_INFO", "/"), environ["REQUEST_METHOD"]
    if path == "/add" and method == "POST":
        size = int(environ.get("CONTENT_LENGTH") or 0)
        form = {k: v[0] for k, v in parse_qs(environ["wsgi.input"].read(min(size, 10000)).decode("utf-8")).items()}
        name, month = form.get("name", ""), form.get("month", "")[:20]
        if name == "make_report":
            q.add("make_report", month=month, _key="report-" + month)   # 同じ月が待っていれば重ねない
        elif name == "send_mail":
            q.add("send_mail", to="info@example.com", subject=month + " の帳票")
        elif name == "flaky":
            q.add("flaky")
        start("303 See Other", [("Location", "/")])
        return [b""]
    if path == "/api/jobs":                                          # 画面から進み具合を問い合わせる例
        body = json.dumps(q.list(limit=20), ensure_ascii=False).encode("utf-8")
        start("200 OK", [("Content-Type", "application/json; charset=utf-8")])
        return [body]
    if path != "/":
        start("404 Not Found", [("Content-Type", "text/plain")])
        return [b"not found"]
    c = q.counts()
    rows = "".join(
        '<tr><td>%d</td><td><code>%s</code></td><td><span class="s %s">%s</span></td><td><code>%s</code></td><td>%s</td></tr>' % (
            j["id"], html.escape(j["name"]), j["state"], STATE.get(j["state"], j["state"]),
            html.escape(json.dumps(j["args"], ensure_ascii=False)),
            html.escape(json.dumps(j["result"], ensure_ascii=False) if j["result"] is not None
                        else (j["error"] or "").strip().splitlines()[-1:][0] if j["error"] else "")
        ) for j in q.list(limit=20))
    page = PAGE.format(counts="　".join("%s %d" % (v, c.get(k, 0)) for k, v in STATE.items()), rows=rows or '<tr><td colspan="5" class="c">まだありません</td></tr>')
    start("200 OK", [("Content-Type", "text/html; charset=utf-8")])
    return [page.encode("utf-8")]


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    print("http://127.0.0.1:%d を開いてください（Ctrl+C で終了）" % port)
    make_server("127.0.0.1", port, app).serve_forever()
