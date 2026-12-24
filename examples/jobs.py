"""cronlite の仕事を書いたファイルの例

試し方（このフォルダで）:
    python ../cronlite.py jobs jobs.py                       # 登録された仕事を一覧する
    python ../cronlite.py add demo.db make_report '{"month": "2026-12"}'
    python ../cronlite.py work demo.db jobs.py -v            # 待っている仕事を実行する
    python ../cronlite.py status demo.db                     # 様子を見る
"""
import json
import random
import time
from pathlib import Path

from cronlite import daily, every, job

OUT = Path(__file__).resolve().parent / "output"


@job(timeout=300, tries=3)
def make_report(month):
    """時間のかかる帳票づくりの代わり。結果（ファイルの場所）を返すと、画面から受け取れる"""
    time.sleep(2)
    OUT.mkdir(exist_ok=True)
    path = OUT / ("report-%s.json" % month)
    path.write_text(json.dumps({"month": month, "total": random.randint(100, 999)}), encoding="utf-8")
    return {"file": path.name}


@job(timeout=60, tries=1)
def send_mail(to, subject="お知らせ"):
    """2回送ると困る処理は tries=1 にする。ここでは送ったことにして記録だけ残す"""
    OUT.mkdir(exist_ok=True)
    with open(OUT / "mail.log", "a", encoding="utf-8") as f:
        f.write("%s\t%s\n" % (to, subject))
    return {"sent": to}


@job(tries=4)
def flaky():
    """ときどき失敗する外部サービスの代わり。1分、2分、4分と間をあけてやり直す"""
    if random.random() < 0.5:
        raise ConnectionError("外部サービスに接続できません")
    return "ok"


@daily("02:30")
def cleanup():
    """毎日 02:30 を過ぎた最初の実行で動く"""
    for p in OUT.glob("report-*.json"):
        if time.time() - p.stat().st_mtime > 7 * 86400:
            p.unlink()


@every(15)
def heartbeat():
    """15分ごとに動く"""
    OUT.mkdir(exist_ok=True)
    (OUT / "heartbeat.txt").write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
