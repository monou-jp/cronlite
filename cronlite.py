#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cronlite - 時間のかかる処理を預かり、cron で順番に実行するツール（SQLite、常駐なし）

1. 仕事を書く（jobs.py）
    from cronlite import job, daily
    @job
    def make_report(month): ...
    @daily("02:30")
    def cleanup(): ...

2. 画面のプログラムから預ける
    from cronlite import Queue
    Queue("jobs.db").add("make_report", month="2026-12")

3. cron で1分ごとに動かす
    * * * * * cd ~/app && python3 cronlite.py work jobs.db jobs.py
"""
import argparse
import contextlib
import datetime as dt
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

__version__ = "1.0.0"
SCHEMA = """
CREATE TABLE IF NOT EXISTS cronlite_jobs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, args TEXT NOT NULL, ukey TEXT, state TEXT NOT NULL DEFAULT 'wait',
  run_at REAL NOT NULL, tries INTEGER NOT NULL DEFAULT 0, max_tries INTEGER NOT NULL, added REAL NOT NULL, started REAL, ended REAL, result TEXT, error TEXT);
CREATE INDEX IF NOT EXISTS cronlite_next ON cronlite_jobs(state, run_at, id);
CREATE UNIQUE INDEX IF NOT EXISTS cronlite_ukey ON cronlite_jobs(ukey) WHERE ukey IS NOT NULL AND state IN ('wait','run');
CREATE TABLE IF NOT EXISTS cronlite_meta(k TEXT PRIMARY KEY, v TEXT NOT NULL);
"""
STATE = {"wait": "待ち", "run": "実行中", "done": "完了", "fail": "失敗"}


class CronliteError(Exception):
    pass


# ---------------------------------------------------------------- 仕事の登録
JOBS, TIMERS = {}, {}


def job(fn=None, *, timeout=600, tries=3):
    """@job または @job(timeout=秒, tries=回数)。登録した関数だけが実行できる"""
    def deco(f):
        if f.__name__ in JOBS and JOBS[f.__name__]["fn"].__code__ is not f.__code__:
            raise CronliteError("同じ名前の仕事が2つあります: " + f.__name__)
        JOBS[f.__name__] = {"fn": f, "timeout": timeout, "tries": tries}
        return f
    return deco(fn) if fn else deco


def daily(at, **kw):
    """毎日その時刻を過ぎた最初の実行で動く。@daily("02:30")"""
    try:
        h, m = (int(x) for x in at.split(":"))
        dt.time(h, m)
    except ValueError:
        raise CronliteError('時刻は "02:30" の形で指定してください: %s' % at)
    def deco(f):
        TIMERS[f.__name__] = ("daily", h * 60 + m)
        return job(f, **kw)
    return deco


def every(minutes, **kw):
    """○分ごとに動く。@every(15)"""
    if not minutes >= 1:
        raise CronliteError("every は1分以上で指定してください")
    def deco(f):
        TIMERS[f.__name__] = ("every", minutes)
        return job(f, **kw)
    return deco


# ---------------------------------------------------------------- 預かり所
class Queue:
    def __init__(self, db):
        self.path = str(db)
        with self.open() as con:
            if not con.execute("SELECT 1 FROM sqlite_master WHERE name='cronlite_meta'").fetchone():
                con.executescript(SCHEMA)

    @contextlib.contextmanager
    def open(self):
        con = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        con.row_factory = sqlite3.Row
        try:
            yield con
        finally:
            con.close()

    def add(self, name, *, _key=None, _after=0, _tries=3, **args):
        """仕事を預けて番号を返す。
        _key: 同じ値の仕事が待っている間は、重ねて預からない（番号は先のもの）
        _after: 何秒後から実行してよいか"""
        try:
            data = json.dumps(args, ensure_ascii=False)
        except TypeError as e:
            raise CronliteError("預けられるのは、文字・数値・真偽値・リスト・辞書だけです: %s" % e)
        now = time.time()
        with self.open() as con:
            con.execute("BEGIN IMMEDIATE")
            try:
                if _key is not None:
                    r = con.execute("SELECT id FROM cronlite_jobs WHERE ukey=? AND state IN ('wait','run')", (str(_key),)).fetchone()
                    if r:
                        con.execute("COMMIT")
                        return r[0]
                i = con.execute("INSERT INTO cronlite_jobs(name,args,ukey,run_at,max_tries,added) VALUES(?,?,?,?,?,?)", (name, data, None if _key is None else str(_key), now + _after, max(1, int(_tries)), now)).lastrowid
                con.execute("COMMIT")
                return i
            except BaseException:
                con.execute("ROLLBACK")
                raise

    def get(self, i):
        """画面で進み具合を見せるときに使う。{'state': 'done', 'result': ...}"""
        with self.open() as con:
            r = con.execute("SELECT * FROM cronlite_jobs WHERE id=?", (i,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["args"], d["result"] = json.loads(d["args"]), json.loads(d["result"]) if d["result"] else None
        return d

    def list(self, state=None, limit=30):
        with self.open() as con:
            return [dict(r) for r in con.execute("SELECT * FROM cronlite_jobs %s ORDER BY id DESC LIMIT ?" % ("WHERE state=?" if state else ""), ((state,) if state else ()) + (limit,))]

    def counts(self):
        with self.open() as con:
            return {r[0]: r[1] for r in con.execute("SELECT state, count(*) FROM cronlite_jobs GROUP BY state")}

    def retry(self, i):
        with self.open() as con:
            try:
                return con.execute("UPDATE cronlite_jobs SET state='wait', tries=0, run_at=?, error=NULL WHERE id=? AND state='fail'", (time.time(), i)).rowcount
            except sqlite3.IntegrityError:
                raise CronliteError("同じ仕事が、すでに待っています")

    def purge(self, days):
        with self.open() as con:
            return con.execute("DELETE FROM cronlite_jobs WHERE state='done' AND ended < ?", (time.time() - days * 86400,)).rowcount

    # ---- 実行する側
    @contextlib.contextmanager
    def worker(self):
        """同時に1つだけ動くようにする。取れなければ None"""
        me, ttl = uuid.uuid4().hex, 120
        def take(con):
            now = time.time()
            con.execute("BEGIN IMMEDIATE")
            r = con.execute("SELECT v FROM cronlite_meta WHERE k='worker'").fetchone()
            w = json.loads(r[0]) if r else None
            ok = not w or w["id"] == me or w["until"] < now
            if ok:
                con.execute("INSERT OR REPLACE INTO cronlite_meta VALUES('worker', ?)", (json.dumps({"id": me, "until": now + ttl}),))
            con.execute("COMMIT")
            return ok
        with self.open() as con:
            got = take(con)
        def beat():
            with self.open() as c:
                if not take(c):
                    raise CronliteError("ほかの実行に交代しました")
        try:
            yield beat if got else None
        finally:
            if got:
                with self.open() as con:
                    con.execute("DELETE FROM cronlite_meta WHERE k='worker' AND v LIKE ?", ('%' + me + '%',))

    def recover(self):
        """実行中のまま残っているもの（サーバの再起動など）を戻す。worker を取った後に呼ぶ"""
        with self.open() as con:
            con.execute("UPDATE cronlite_jobs SET state=CASE WHEN tries>=max_tries THEN 'fail' ELSE 'wait' END, ended=?, error='途中で止まりました' WHERE state='run'", (time.time(),))

    def schedule(self, now=None):
        """決まった時刻の仕事を、必要なら預ける"""
        now = now or dt.datetime.now()
        with self.open() as con:
            for name, (kind, v) in TIMERS.items():
                k = "timer:" + name
                r = con.execute("SELECT v FROM cronlite_meta WHERE k=?", (k,)).fetchone()
                if kind == "daily":
                    due = now.hour * 60 + now.minute >= v
                    mark = now.date().isoformat() if due else None
                    if not r and due and now.hour * 60 + now.minute - v > 60:
                        con.execute("INSERT OR IGNORE INTO cronlite_meta VALUES(?,?)", (k, mark))      # 導入した日の、とっくに過ぎた分は動かさない
                        continue
                    if not due or (r and r[0] >= mark):
                        continue
                else:
                    if r and now.timestamp() - float(r[0]) < v * 60 - 5:
                        continue
                    mark = repr(now.timestamp())
                con.execute("INSERT OR REPLACE INTO cronlite_meta VALUES(?,?)", (k, mark))
                self.add(name, _key=k, _tries=JOBS[name]["tries"])

    def next(self):
        with self.open() as con:
            con.execute("BEGIN IMMEDIATE")
            r = con.execute("SELECT * FROM cronlite_jobs WHERE state='wait' AND run_at<=? ORDER BY run_at, id LIMIT 1", (time.time(),)).fetchone()
            if r:
                con.execute("UPDATE cronlite_jobs SET state='run', tries=tries+1, started=?, error=NULL WHERE id=?", (time.time(), r["id"]))
            con.execute("COMMIT")
            return dict(r, tries=r["tries"] + 1) if r else None

    def finish(self, j, result=None, error=None, final=False):
        now = time.time()
        with self.open() as con:
            if error is None:
                con.execute("UPDATE cronlite_jobs SET state='done', ended=?, result=? WHERE id=?", (now, result, j["id"]))
                return "done"
            if final or j["tries"] >= j["max_tries"]:
                con.execute("UPDATE cronlite_jobs SET state='fail', ended=?, error=? WHERE id=?", (now, error, j["id"]))
                return "fail"
            wait = min(3600, 60 * 2 ** (j["tries"] - 1))                 # 1分、2分、4分… と間をあけてやり直す
            con.execute("UPDATE cronlite_jobs SET state='wait', ended=?, error=?, run_at=? WHERE id=?", (now, error, now + wait, j["id"]))
            return "wait"


def load(path):
    p = Path(path).resolve()
    if not p.is_file():
        raise CronliteError("仕事のファイルがありません: %s" % p)
    # コマンドとして動かしたときも、jobs.py が import するものと同じ登録先を使う
    sys.modules.setdefault("cronlite", sys.modules[__name__])
    sys.path.insert(0, str(p.parent))
    spec = importlib.util.spec_from_file_location("cronlite_user_jobs", str(p))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    if not JOBS:
        raise CronliteError("%s に @job を付けた関数がありません" % p.name)


def run_one(q, j, file, beat):
    """1件を別のプロセスで動かす。時間切れや強制終了でも、次の仕事に影響しない"""
    conf = JOBS.get(j["name"])
    if not conf:
        return q.finish(j, error="登録されていない仕事です: %s" % j["name"], final=True), "登録されていない仕事です: %s" % j["name"]
    fd, out = tempfile.mkstemp(prefix="cronlite-")
    os.close(fd)
    try:
        with tempfile.TemporaryFile() as err:
            p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "_run", str(Path(file).resolve()), j["name"], out], stdin=subprocess.PIPE, stdout=err, stderr=subprocess.STDOUT, cwd=str(Path(file).resolve().parent), env=dict({k: v for k, v in os.environ.items() if k != "FORCE_COLOR"}, PYTHONIOENCODING="utf-8", PYTHON_COLORS="0"))
            p.stdin.write(j["args"].encode("utf-8"))
            p.stdin.close()
            end = time.time() + conf["timeout"]
            last = time.time()
            error = None
            while p.poll() is None:
                if time.time() > end:
                    p.kill()
                    p.wait()
                    error = "%d 秒を超えたため止めました" % conf["timeout"]
                    break
                if time.time() - last > 30:
                    last = time.time()
                    beat()
                time.sleep(0.05)
            err.seek(0, 2)
            err.seek(max(0, err.tell() - 4000))
            text = err.read().decode("utf-8", "replace").strip()
        if error is None and p.returncode:
            error = text or "終了コード %d" % p.returncode
        if error is None:
            return q.finish(j, result=Path(out).read_text(encoding="utf-8") or "null"), text
        return q.finish(j, error=error), error
    finally:
        os.remove(out)


def work(a):
    q = Queue(a.db)
    load(a.jobs)
    begin, n, ng = time.time(), 0, 0
    with q.worker() as beat:
        if not beat:
            if a.verbose:
                print("ほかの実行が動いているため、終わります")
            return 0
        q.recover()
        q.schedule()
        while time.time() - begin < a.max_seconds:
            j = q.next()
            if not j:
                break
            beat()
            state, text = run_one(q, j, a.jobs, beat)
            n += 1
            if state == "done":
                if a.verbose:
                    print("[ OK ] %d %s" % (j["id"], j["name"]))
            else:
                ng += state == "fail"
                # 最後まで失敗したときだけ標準エラーに出す。cron のメールで気づける
                if state == "fail" or a.verbose:
                    print("[%s] %d %s（%d 回目）\n%s" % (" NG " if state == "fail" else "注意", j["id"], j["name"], j["tries"], "\n".join("       " + l for l in text.splitlines()[-12:])), file=sys.stderr if state == "fail" else sys.stdout)
    if a.verbose:
        print("%d 件を処理しました" % n)
    return 1 if ng else 0


def when(t):
    return dt.datetime.fromtimestamp(t).strftime("%m/%d %H:%M:%S") if t else "-"


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["_run"]:
        load(argv[1])
        r = JOBS[argv[2]]["fn"](**json.loads(sys.stdin.buffer.read().decode("utf-8")))
        Path(argv[3]).write_text(json.dumps(r, ensure_ascii=False, default=str), encoding="utf-8")
        return 0
    ap = argparse.ArgumentParser(prog="cronlite", description="時間のかかる処理を預かり、cron で順番に実行します")
    ap.add_argument("--version", action="version", version="cronlite " + __version__)
    sub = ap.add_subparsers(dest="cmd", metavar="命令")
    p = sub.add_parser("work", help="待っている仕事を実行する（cron から呼ぶ）")
    p.add_argument("db"); p.add_argument("jobs", help="仕事を書いた .py ファイル")
    p.add_argument("--max-seconds", type=int, default=50, help="この秒数を過ぎたら、新しい仕事を始めない（既定 50）")
    p.add_argument("-v", "--verbose", action="store_true", help="経過を表示する")
    p = sub.add_parser("status", help="様子を見る")
    p.add_argument("db"); p.add_argument("--state", choices=sorted(STATE)); p.add_argument("--limit", type=int, default=15)
    p = sub.add_parser("add", help="コマンドから預ける")
    p.add_argument("db"); p.add_argument("name"); p.add_argument("args", nargs="?", default="{}", help='JSON（例: {"month":"2026-12"}）')
    p = sub.add_parser("retry", help="失敗した仕事を、もう一度預ける")
    p.add_argument("db"); p.add_argument("id", type=int)
    p = sub.add_parser("purge", help="終わった仕事の記録を消す")
    p.add_argument("db"); p.add_argument("--days", type=int, default=30, help="何日より前を消すか（既定 30）")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 2
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(errors="replace")
    try:
        if a.cmd == "work":
            return work(a)
        if a.cmd == "add":
            try:
                args = json.loads(a.args)
                assert isinstance(args, dict) and not any(k.startswith("_") for k in args)
            except (ValueError, AssertionError):
                raise CronliteError('引数は {"month":"2026-12"} のような JSON で指定してください')
            print("[ OK ] %d 番として預かりました" % Queue(a.db).add(a.name, **args))
            return 0
        if not Path(a.db).is_file():
            raise CronliteError("ファイルがありません: %s" % a.db)
        q = Queue(a.db)
        if a.cmd == "retry":
            if not q.retry(a.id):
                raise CronliteError("失敗した仕事の中に、%d 番はありません" % a.id)
            print("[ OK ] もう一度預かりました")
        elif a.cmd == "purge":
            print("[ OK ] %d 件の記録を消しました" % q.purge(a.days))
        else:
            c = q.counts()
            print("　".join("%s %d" % (STATE[k], c.get(k, 0)) for k in ("wait", "run", "done", "fail")) + "\n")
            for j in q.list(a.state, a.limit):
                sec = "%.1f秒" % (j["ended"] - j["started"]) if j["state"] in ("done", "fail") and j["ended"] and j["started"] else ""
                print("%5d  [%s]  %-18s %s  %s %s" % (j["id"], STATE[j["state"]], j["name"], when(j["started"] or j["added"]), j["args"] if j["args"] != "{}" else "", sec))
                if j["error"]:
                    print("         %s" % j["error"].strip().splitlines()[-1][:100])
        return 0
    except CronliteError as e:
        print("[ NG ] %s" % e, file=sys.stderr)
        return 1
    except (sqlite3.Error, OSError) as e:
        print("[ NG ] %s: %s" % (type(e).__name__, e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
