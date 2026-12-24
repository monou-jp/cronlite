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

https://github.com/monou-jp/cronlite  (BSD 3-Clause License)
"""
import argparse
import contextlib
import datetime as dt
import importlib.util
import json
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
import uuid
from pathlib import Path

__version__ = "1.1.0"
__all__ = ["job", "daily", "every", "Queue", "CronliteError"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS cronlite_jobs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, args TEXT NOT NULL, ukey TEXT, state TEXT NOT NULL DEFAULT 'wait',
  run_at REAL NOT NULL, tries INTEGER NOT NULL DEFAULT 0, max_tries INTEGER NOT NULL, added REAL NOT NULL, started REAL, ended REAL, result TEXT, error TEXT);
CREATE INDEX IF NOT EXISTS cronlite_next ON cronlite_jobs(state, run_at, id);
CREATE UNIQUE INDEX IF NOT EXISTS cronlite_ukey ON cronlite_jobs(ukey) WHERE ukey IS NOT NULL AND state IN ('wait','run');
CREATE TABLE IF NOT EXISTS cronlite_meta(k TEXT PRIMARY KEY, v TEXT NOT NULL);
"""
STATE = {"wait": "待ち", "run": "実行中", "done": "完了", "fail": "失敗", "cancel": "取消"}


class CronliteError(Exception):
    pass


# ---------------------------------------------------------------- 仕事の登録
JOBS, TIMERS = {}, {}


def _where(f):
    c = f.__code__
    return c.co_filename, c.co_firstlineno


def job(fn=None, *, timeout=600, tries=3):
    """@job または @job(timeout=秒, tries=回数)。登録した関数だけが実行できる"""
    if not (isinstance(timeout, (int, float)) and timeout > 0):
        raise CronliteError("timeout は 0 より大きい秒数で指定してください")
    if not (isinstance(tries, int) and tries >= 1):
        raise CronliteError("tries は 1 以上の整数で指定してください")

    def deco(f):
        old = JOBS.get(f.__name__)
        if old and _where(old["fn"]) != _where(f):
            raise CronliteError("同じ名前の仕事が2つあります: " + f.__name__)
        JOBS[f.__name__] = {"fn": f, "timeout": timeout, "tries": tries}
        return f
    return deco(fn) if fn else deco


def daily(at, **kw):
    """毎日その時刻を過ぎた最初の実行で動く。@daily("02:30")"""
    try:
        h, m = (int(x) for x in str(at).split(":"))
        dt.time(h, m)
    except ValueError:
        raise CronliteError('時刻は "02:30" の形で指定してください: %s' % at)

    def deco(f):
        TIMERS[f.__name__] = ("daily", h * 60 + m)
        return job(f, **kw)
    return deco


def every(minutes, **kw):
    """○分ごとに動く。@every(15)"""
    if not (isinstance(minutes, (int, float)) and minutes >= 1):
        raise CronliteError("every は1分以上で指定してください")

    def deco(f):
        TIMERS[f.__name__] = ("every", minutes)
        return job(f, **kw)
    return deco


# ---------------------------------------------------------------- 預かり所
def _decode(r):
    d = dict(r)
    d["args"] = json.loads(d["args"])
    d["result"] = json.loads(d["result"]) if d["result"] else None
    return d


class Queue:
    def __init__(self, db):
        self.path = str(db)
        if not os.path.exists(self.path):
            # 預けた内容をほかの利用者から読まれないよう、本人だけが読み書きできる形で作る
            try:
                os.close(os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            except FileExistsError:
                pass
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

    def add(self, name, *, _key=None, _after=0, _tries=None, **args):
        """仕事を預けて番号を返す。
        _key: 同じ値の仕事が待っている間は、重ねて預からない（番号は先のもの）
        _after: 何秒後から実行してよいか
        _tries: 最大の実行回数。省略すると @job(tries=...) の指定に従う"""
        try:
            data = json.dumps(args, ensure_ascii=False)
        except (TypeError, ValueError) as e:
            raise CronliteError("預けられるのは、文字・数値・真偽値・リスト・辞書だけです: %s" % e)
        if _tries is None:
            max_tries = JOBS[name]["tries"] if name in JOBS else 0      # 0 = 実行するときに @job の指定を使う
        else:
            max_tries = max(1, int(_tries))
        now = time.time()
        with self.open() as con:
            con.execute("BEGIN IMMEDIATE")
            try:
                if _key is not None:
                    r = con.execute("SELECT id FROM cronlite_jobs WHERE ukey=? AND state IN ('wait','run')", (str(_key),)).fetchone()
                    if r:
                        con.execute("COMMIT")
                        return r[0]
                i = con.execute("INSERT INTO cronlite_jobs(name,args,ukey,run_at,max_tries,added) VALUES(?,?,?,?,?,?)",
                                (str(name), data, None if _key is None else str(_key), now + float(_after), max_tries, now)).lastrowid
                con.execute("COMMIT")
                return i
            except BaseException:
                con.execute("ROLLBACK")
                raise

    def get(self, i):
        """画面で進み具合を見せるときに使う。{'state': 'done', 'result': ...}"""
        with self.open() as con:
            r = con.execute("SELECT * FROM cronlite_jobs WHERE id=?", (i,)).fetchone()
        return _decode(r) if r else None

    def list(self, state=None, limit=30, name=None):
        """新しい順に返す。state や name で絞り込める"""
        where, params = [], []
        if state:
            where.append("state=?")
            params.append(state)
        if name:
            where.append("name=?")
            params.append(name)
        sql = "SELECT * FROM cronlite_jobs %s ORDER BY id DESC LIMIT ?" % ("WHERE " + " AND ".join(where) if where else "")
        with self.open() as con:
            return [_decode(r) for r in con.execute(sql, params + [int(limit)])]

    def counts(self):
        with self.open() as con:
            return {r[0]: r[1] for r in con.execute("SELECT state, count(*) FROM cronlite_jobs GROUP BY state")}

    def retry(self, i):
        """失敗・取消になった仕事を、もう一度待ちに戻す。戻した件数（0 か 1）を返す"""
        with self.open() as con:
            try:
                return con.execute("UPDATE cronlite_jobs SET state='wait', tries=0, run_at=?, ended=NULL, error=NULL WHERE id=? AND state IN ('fail','cancel')",
                                   (time.time(), i)).rowcount
            except sqlite3.IntegrityError:
                raise CronliteError("同じ仕事が、すでに待っています")

    def cancel(self, i):
        """待っている仕事を取り消す。取り消した件数（0 か 1）を返す。実行中のものは取り消せない"""
        with self.open() as con:
            return con.execute("UPDATE cronlite_jobs SET state='cancel', ended=? WHERE id=? AND state='wait'", (time.time(), i)).rowcount

    def purge(self, days, failed=False):
        """days 日より前に終わった記録を消す。failed=True なら失敗したものも消す"""
        states = ("done", "cancel", "fail") if failed else ("done", "cancel")
        with self.open() as con:
            return con.execute("DELETE FROM cronlite_jobs WHERE state IN (%s) AND ended < ?" % ",".join("?" * len(states)),
                               states + (time.time() - days * 86400,)).rowcount

    # ---- 実行する側
    @contextlib.contextmanager
    def worker(self):
        """同時に1つだけ動くようにする。取れなければ None"""
        me, ttl = uuid.uuid4().hex, 120

        def take(con):
            now = time.time()
            con.execute("BEGIN IMMEDIATE")
            r = con.execute("SELECT v FROM cronlite_meta WHERE k='worker'").fetchone()
            try:
                w = json.loads(r[0]) if r else None
                ok = not w or w["id"] == me or w["until"] < now
            except (ValueError, KeyError, TypeError):
                ok = True                                                    # 壊れた記録は上書きする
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
            con.execute("UPDATE cronlite_jobs SET state=CASE WHEN max_tries>0 AND tries>=max_tries THEN 'fail' ELSE 'wait' END, ended=?, error='途中で止まりました' WHERE state='run'", (time.time(),))

    def schedule(self, now=None):
        """決まった時刻の仕事を、必要なら預ける"""
        now = now or dt.datetime.now()
        with self.open() as con:
            for name, (kind, v) in TIMERS.items():
                k = "timer:" + name
                r = con.execute("SELECT v FROM cronlite_meta WHERE k=?", (k,)).fetchone()
                prev = r[0] if r else None
                if kind == "daily":
                    if prev is not None and not (len(prev) == 10 and prev[4] == "-"):
                        prev = None                                          # every から daily に変えたとき
                    minute = now.hour * 60 + now.minute
                    if minute < v:
                        continue
                    mark = now.date().isoformat()
                    if prev is None and minute - v > 60:
                        con.execute("INSERT OR REPLACE INTO cronlite_meta VALUES(?,?)", (k, mark))  # 導入した日の、とっくに過ぎた分は動かさない
                        continue
                    if prev is not None and prev >= mark:
                        continue
                else:
                    try:
                        last = float(prev) if prev is not None else None
                    except ValueError:
                        last = None                                          # daily から every に変えたとき
                    if last is not None and now.timestamp() - last < v * 60 - 5:
                        continue
                    mark = repr(now.timestamp())
                con.execute("INSERT OR REPLACE INTO cronlite_meta VALUES(?,?)", (k, mark))
                self.add(name, _key=k, _tries=JOBS[name]["tries"] if name in JOBS else None)

    def next(self):
        with self.open() as con:
            con.execute("BEGIN IMMEDIATE")
            r = con.execute("SELECT * FROM cronlite_jobs WHERE state='wait' AND run_at<=? ORDER BY run_at, id LIMIT 1", (time.time(),)).fetchone()
            if r:
                mt = r["max_tries"] or (JOBS[r["name"]]["tries"] if r["name"] in JOBS else 0)
                con.execute("UPDATE cronlite_jobs SET state='run', tries=tries+1, max_tries=?, started=?, ended=NULL, error=NULL WHERE id=?", (mt, time.time(), r["id"]))
            con.execute("COMMIT")
            return dict(r, tries=r["tries"] + 1, max_tries=mt) if r else None

    def finish(self, j, result=None, error=None, final=False):
        now = time.time()
        with self.open() as con:
            if error is None:
                con.execute("UPDATE cronlite_jobs SET state='done', ended=?, result=? WHERE id=?", (now, result, j["id"]))
                return "done"
            if final or j["tries"] >= (j["max_tries"] or JOBS.get(j["name"], {}).get("tries", 1)):
                con.execute("UPDATE cronlite_jobs SET state='fail', ended=?, error=? WHERE id=?", (now, error, j["id"]))
                return "fail"
            wait = min(3600, 60 * 2 ** (j["tries"] - 1))                 # 1分、2分、4分… と間をあけてやり直す
            con.execute("UPDATE cronlite_jobs SET state='wait', ended=?, error=?, run_at=? WHERE id=?", (now, error, now + wait, j["id"]))
            return "wait"


# ---------------------------------------------------------------- 実行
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


def _kill(p):
    """子プロセスと、そこから起動されたプロセスをまとめて止める"""
    if p.poll() is None:
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                os.killpg(p.pid, signal.SIGKILL)
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            p.kill()
        except OSError:
            pass
    p.wait()


def run_one(q, j, file, beat):
    """1件を別のプロセスで動かす。時間切れや強制終了でも、次の仕事に影響しない"""
    conf = JOBS.get(j["name"])
    if not conf:
        msg = "登録されていない仕事です: %s" % j["name"]
        return q.finish(j, error=msg, final=True), msg
    fd, out = tempfile.mkstemp(prefix="cronlite-", suffix=".json")
    os.close(fd)
    try:
        with tempfile.TemporaryFile() as err:
            env = {k: v for k, v in os.environ.items() if k != "FORCE_COLOR"}
            env.update(PYTHONIOENCODING="utf-8", PYTHON_COLORS="0", NO_COLOR="1")
            p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "_run", str(Path(file).resolve()), j["name"], out],
                                 stdin=subprocess.PIPE, stdout=err, stderr=subprocess.STDOUT, cwd=str(Path(file).resolve().parent), env=env,
                                 start_new_session=os.name != "nt")
            error = None
            try:
                try:
                    p.stdin.write(j["args"].encode("utf-8") if isinstance(j["args"], str) else json.dumps(j["args"]).encode("utf-8"))
                    p.stdin.close()
                except (BrokenPipeError, OSError):
                    pass                                                     # 読み込みの前に落ちた。理由は出力に残る
                end = time.time() + conf["timeout"]
                last = time.time()
                while p.poll() is None:
                    if time.time() > end:
                        _kill(p)
                        error = "%s 秒を超えたため止めました" % conf["timeout"]
                        break
                    if time.time() - last > 30:
                        last = time.time()
                        beat()
                    time.sleep(0.05)
            except BaseException:
                # 止められた（Ctrl+C、kill、交代など）。子も止めて、やり直せる形で記録する
                _kill(p)
                q.finish(j, error="実行の途中で中断しました")
                raise
            err.seek(0, 2)
            err.seek(max(0, err.tell() - 4000))
            text = err.read().decode("utf-8", "replace").strip()
        if error is None and p.returncode:
            error = text or "終了コード %d" % p.returncode
        if error is None:
            return q.finish(j, result=Path(out).read_text(encoding="utf-8") or "null"), text
        return q.finish(j, error=error), error
    finally:
        try:
            os.remove(out)
        except OSError:
            pass


def _run_child(argv):
    """別のプロセスの中で、仕事を1件だけ動かす（内部用）"""
    load(argv[0])
    fn = JOBS[argv[1]]["fn"]
    args = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    try:
        r = fn(**args)
    except Exception:
        t, e, tb = sys.exc_info()
        traceback.print_exception(t, e, tb.tb_next or tb)                  # cronlite 自身の行は見せない
        return 1
    Path(argv[2]).write_text(json.dumps(r, ensure_ascii=False, default=str), encoding="utf-8")
    return 0


def work(a):
    q = Queue(a.db)
    load(a.jobs)
    begin, n, ng = time.time(), 0, 0

    def stop(signum, frame):
        raise SystemExit(128 + signum)
    try:
        old = signal.signal(signal.SIGTERM, stop)
    except ValueError:                                                       # メインスレッド以外から呼ばれたとき
        old = None
    try:
        with q.worker() as beat:
            if not beat:
                if a.verbose:
                    print("ほかの実行が動いているため、終わります")
                return 0
            q.recover()
            q.schedule()
            while time.time() - begin < a.max_seconds and (not a.max_jobs or n < a.max_jobs):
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
                        print("[%s] %d %s（%d 回目）\n%s" % (" NG " if state == "fail" else "注意", j["id"], j["name"], j["tries"],
                                                          "\n".join("       " + l for l in text.splitlines()[-12:])),
                              file=sys.stderr if state == "fail" else sys.stdout)
    finally:
        if old is not None:
            signal.signal(signal.SIGTERM, old)
    if a.verbose:
        print("%d 件を処理しました" % n)
    return 1 if ng else 0


# ---------------------------------------------------------------- コマンド
def when(t):
    return dt.datetime.fromtimestamp(t).strftime("%m/%d %H:%M:%S") if t else "-"


def _status(q, a):
    c = q.counts()
    rows = q.list(a.state, a.limit, a.name)
    if a.json:
        print(json.dumps({"counts": {k: c.get(k, 0) for k in STATE}, "jobs": rows}, ensure_ascii=False, indent=2))
        return
    print("　".join("%s %d" % (STATE[k], c.get(k, 0)) for k in STATE) + "\n")
    now = time.time()
    for j in rows:
        sec = "%.1f秒" % (j["ended"] - j["started"]) if j["state"] in ("done", "fail") and j["ended"] and j["started"] else ""
        if j["state"] == "wait" and j["run_at"] > now:
            sec = "（%s から）" % when(j["run_at"])
        args = json.dumps(j["args"], ensure_ascii=False) if j["args"] else ""
        print("%5d  [%s]  %-18s %s  %s %s" % (j["id"], STATE.get(j["state"], j["state"]), j["name"], when(j["started"] or j["added"]), args, sec))
        if j["error"] and j["state"] != "done":
            print("         %s" % j["error"].strip().splitlines()[-1][:100])


def _show(q, a):
    j = q.get(a.id)
    if not j:
        raise CronliteError("%d 番の仕事はありません" % a.id)
    if a.json:
        print(json.dumps(j, ensure_ascii=False, indent=2))
        return
    for label, v in (("番号", j["id"]), ("仕事", j["name"]), ("状態", STATE.get(j["state"], j["state"])),
                     ("引数", json.dumps(j["args"], ensure_ascii=False)), ("重複防止キー", j["ukey"] or "-"),
                     ("実行回数", "%d / %s" % (j["tries"], j["max_tries"] or "@job の指定")),
                     ("預けた", when(j["added"])), ("実行予定", when(j["run_at"])), ("開始", when(j["started"])), ("終了", when(j["ended"])),
                     ("結果", json.dumps(j["result"], ensure_ascii=False) if j["result"] is not None else "-")):
        print("%s: %s" % (label, v))
    if j["error"]:
        print("エラー:\n" + "\n".join("  " + l for l in j["error"].rstrip().splitlines()))


def _jobs(a):
    load(a.jobs)
    for name, c in sorted(JOBS.items()):
        t = TIMERS.get(name)
        when_ = "" if not t else ("毎日 %02d:%02d" % divmod(t[1], 60) if t[0] == "daily" else "%s 分ごと" % t[1])
        print("%-20s timeout=%-6s tries=%-3d %s" % (name, c["timeout"], c["tries"], when_))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["_run"]:
        return _run_child(argv[1:])
    ap = argparse.ArgumentParser(prog="cronlite", description="時間のかかる処理を預かり、cron で順番に実行します")
    ap.add_argument("--version", action="version", version="cronlite " + __version__)
    sub = ap.add_subparsers(dest="cmd", metavar="命令")
    p = sub.add_parser("work", help="待っている仕事を実行する（cron から呼ぶ）")
    p.add_argument("db"); p.add_argument("jobs", help="仕事を書いた .py ファイル")
    p.add_argument("--max-seconds", type=int, default=50, help="この秒数を過ぎたら、新しい仕事を始めない（既定 50）")
    p.add_argument("--max-jobs", type=int, default=0, help="1回に実行する件数の上限（既定 0 = 上限なし）")
    p.add_argument("-v", "--verbose", action="store_true", help="経過を表示する")
    p = sub.add_parser("status", help="様子を見る")
    p.add_argument("db"); p.add_argument("--state", choices=list(STATE), help="この状態だけを見る")
    p.add_argument("--name", help="この仕事だけを見る"); p.add_argument("--limit", type=int, default=15, help="表示する件数（既定 15）")
    p.add_argument("--json", action="store_true", help="JSON で出力する（監視の仕組みと組み合わせるとき）")
    p = sub.add_parser("show", help="1件の詳しい内容（エラーの全文など）を見る")
    p.add_argument("db"); p.add_argument("id", type=int); p.add_argument("--json", action="store_true", help="JSON で出力する")
    p = sub.add_parser("add", help="コマンドから預ける")
    p.add_argument("db"); p.add_argument("name"); p.add_argument("args", nargs="?", default="{}", help='JSON（例: {"month":"2026-12"}）')
    p.add_argument("--key", help="同じキーの仕事が待っていれば、重ねて預からない")
    p.add_argument("--after", type=float, default=0, help="何秒後から実行してよいか")
    p.add_argument("--tries", type=int, help="最大の実行回数（省略すると @job の指定）")
    p = sub.add_parser("retry", help="失敗・取消になった仕事を、もう一度預ける")
    p.add_argument("db"); p.add_argument("id", type=int)
    p = sub.add_parser("cancel", help="待っている仕事を取り消す")
    p.add_argument("db"); p.add_argument("id", type=int)
    p = sub.add_parser("purge", help="終わった仕事の記録を消す")
    p.add_argument("db"); p.add_argument("--days", type=int, default=30, help="何日より前を消すか（既定 30）")
    p.add_argument("--failed", action="store_true", help="失敗した記録も消す")
    p = sub.add_parser("jobs", help="仕事のファイルに登録されている仕事を一覧する")
    p.add_argument("jobs", help="仕事を書いた .py ファイル")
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
        if a.cmd == "jobs":
            _jobs(a)
            return 0
        if a.cmd == "add":
            try:
                args = json.loads(a.args)
            except ValueError:
                args = None
            if not isinstance(args, dict) or any(not isinstance(k, str) or k.startswith("_") for k in args):
                raise CronliteError('引数は {"month":"2026-12"} のような JSON で指定してください（「_」で始まる名前は使えません）')
            print("[ OK ] %d 番として預かりました" % Queue(a.db).add(a.name, _key=a.key, _after=a.after, _tries=a.tries, **args))
            return 0
        if not Path(a.db).is_file():
            raise CronliteError("ファイルがありません: %s" % a.db)
        q = Queue(a.db)
        if a.cmd == "retry":
            if not q.retry(a.id):
                raise CronliteError("失敗・取消の仕事の中に、%d 番はありません" % a.id)
            print("[ OK ] もう一度預かりました")
        elif a.cmd == "cancel":
            if not q.cancel(a.id):
                raise CronliteError("待っている仕事の中に、%d 番はありません" % a.id)
            print("[ OK ] 取り消しました")
        elif a.cmd == "purge":
            print("[ OK ] %d 件の記録を消しました" % q.purge(a.days, a.failed))
        elif a.cmd == "show":
            _show(q, a)
        else:
            _status(q, a)
        return 0
    except CronliteError as e:
        print("[ NG ] %s" % e, file=sys.stderr)
        return 1
    except (sqlite3.Error, OSError) as e:
        print("[ NG ] %s: %s" % (type(e).__name__, e), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
