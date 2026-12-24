"""1.1.0 で直した不具合と、追加した機能のテスト"""
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cronlite as C  # noqa: E402

TOOL = str(Path(C.__file__).resolve())
JOBS = '''import subprocess, sys, time
from cronlite import job

@job(tries=1)
def once():
    open("once.txt", "a").write("x")
    raise RuntimeError("一度だけ")

@job
def ok(a=1):
    return a * 2

@job
def boom():
    raise ValueError("ここで失敗")

@job(timeout=1, tries=1)
def spawn():
    # 孫プロセスを起動して自分は待つ。時間切れのとき孫も止まること
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3); open('grandchild.txt', 'w').write('alive')"])
    time.sleep(30)
'''


class Base(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.d = Path(self.t.name)
        (self.d / "jobs.py").write_text(JOBS, encoding="utf-8")
        self.db = str(self.d / "q.db")
        self.q = C.Queue(self.db)

    def tearDown(self):
        self.t.cleanup()

    def cli(self, *a):
        r = subprocess.run([sys.executable, TOOL] + [str(x) for x in a], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        return r.returncode, r.stdout.decode("utf-8"), r.stderr.decode("utf-8")

    def work(self):
        return self.cli("work", self.db, self.d / "jobs.py")


class Fixes(Base):
    def test_tries_from_job_decorator(self):
        # 画面側は jobs.py を読み込まないので、@job(tries=1) は実行する側で反映されなければならない
        i = self.q.add("once")
        code, _, err = self.work()
        self.assertEqual(code, 1)
        self.assertIn("一度だけ", err)
        self.assertEqual(self.q.get(i)["state"], "fail")
        self.assertEqual((self.d / "once.txt").read_text(), "x")

    def test_explicit_tries_wins(self):
        i = self.q.add("once", _tries=2)
        self.work()
        self.assertEqual(self.q.get(i)["state"], "wait")

    def test_traceback_hides_cronlite(self):
        i = self.q.add("boom", _tries=1)
        self.work()
        e = self.q.get(i)["error"]
        self.assertIn("ValueError: ここで失敗", e)
        self.assertNotIn("cronlite.py", e)

    def test_timeout_kills_grandchildren(self):
        i = self.q.add("spawn")
        self.work()
        self.assertEqual(self.q.get(i)["state"], "fail")
        time.sleep(4)
        self.assertFalse((self.d / "grandchild.txt").exists())

    def test_timer_kind_change(self):
        C.JOBS.clear(); C.TIMERS.clear()
        try:
            C.every(5)(lambda: 0)
            C.JOBS["t"] = C.JOBS.pop("<lambda>"); C.TIMERS["t"] = C.TIMERS.pop("<lambda>")
            def at(*a):
                self.q.schedule(dt.datetime(*a))
                with self.q.open() as con:
                    con.execute("update cronlite_jobs set state='done'")
            at(2026, 12, 23, 1, 0)
            C.TIMERS["t"] = ("daily", 2 * 60)                                 # every → daily
            at(2026, 12, 23, 2, 1)
            C.TIMERS["t"] = ("every", 5)                                      # daily → every
            at(2026, 12, 23, 3, 0)
            self.assertEqual(len(self.q.list(name="t", limit=99)), 3)
        finally:
            C.JOBS.clear(); C.TIMERS.clear()

    @unittest.skipIf(os.name == "nt", "POSIX のみ")
    def test_db_is_private(self):
        p = self.d / "new.db"
        C.Queue(p)
        self.assertEqual(p.stat().st_mode & 0o777, 0o600)

    def test_add_rejects_reserved_keys(self):
        self.assertEqual(self.cli("add", self.db, "ok", '{"_key": "x"}')[0], 1)
        self.assertEqual(self.cli("add", self.db, "ok", "not json")[0], 1)

    def test_bad_decorator_args(self):
        self.assertRaises(C.CronliteError, C.job, tries=0)
        self.assertRaises(C.CronliteError, C.job, timeout=-1)
        self.assertRaises(C.CronliteError, C.every, "15")
        self.assertRaises(C.CronliteError, C.daily, "2:3:0")


class Features(Base):
    def test_cancel_and_retry(self):
        i = self.q.add("ok")
        self.assertEqual(self.q.cancel(i), 1)
        self.assertEqual(self.q.cancel(i), 0)
        self.work()
        self.assertEqual(self.q.get(i)["state"], "cancel")
        self.assertEqual(self.q.retry(i), 1)
        self.work()
        self.assertEqual(self.q.get(i)["result"], 2)

    def test_cli_cancel_show_json(self):
        code, out, _ = self.cli("add", self.db, "ok", '{"a": 4}', "--key", "k1", "--after", "3600")
        self.assertEqual(code, 0)
        i = int(out.split()[3])
        self.assertIn("1 番", out)
        self.assertEqual(self.q.get(i)["ukey"], "k1")
        self.assertIn("から", self.cli("status", self.db)[1])
        code, out, _ = self.cli("show", self.db, i, "--json")
        self.assertEqual(json.loads(out)["args"], {"a": 4})
        self.assertEqual(self.cli("cancel", self.db, i)[0], 0)
        self.assertEqual(self.cli("cancel", self.db, i)[0], 1)
        st = json.loads(self.cli("status", self.db, "--json")[1])
        self.assertEqual(st["counts"]["cancel"], 1)
        self.assertEqual(st["jobs"][0]["state"], "cancel")
        self.assertIn("取消", self.cli("show", self.db, i)[1])
        self.assertEqual(self.cli("show", self.db, 999)[0], 1)

    def test_purge_failed(self):
        a, b = self.q.add("boom", _tries=1), self.q.add("ok")
        self.work()
        self.assertEqual(self.q.purge(0), 1)
        self.assertIsNotNone(self.q.get(a))
        self.assertEqual(self.q.purge(0, failed=True), 1)
        self.assertIsNone(self.q.get(a))

    def test_jobs_command(self):
        code, out, _ = self.cli("jobs", self.d / "jobs.py")
        self.assertEqual(code, 0)
        self.assertIn("once", out)
        self.assertIn("tries=1", out)

    def test_max_jobs(self):
        for _ in range(3):
            self.q.add("ok")
        self.cli("work", self.db, self.d / "jobs.py", "--max-jobs", "2")
        self.assertEqual(self.q.counts().get("done"), 2)

    def test_list_filter(self):
        self.q.add("ok"); self.q.add("boom")
        self.assertEqual([j["name"] for j in self.q.list(name="ok")], ["ok"])
        self.assertEqual(self.q.list()[0]["args"], {})


if __name__ == "__main__":
    unittest.main()
