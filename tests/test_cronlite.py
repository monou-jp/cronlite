import datetime as dt, json, os, subprocess, sys, tempfile, threading, time, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cronlite as C
TOOL = str(Path(C.__file__).resolve())
JOBS = '''import time, os
from cronlite import job, daily, every
@job
def ok(a, b=2): print("出力"); return {"計": a + b}
@job
def ng(): raise ValueError("だめ")
@job(timeout=1)
def slow(): time.sleep(30)
@job
def die(): os._exit(9)
@job
def order(n): open("order.txt", "a").write(str(n))
@job(timeout=60)
def wait2(): time.sleep(2)
'''
class T(unittest.TestCase):
    def setUp(self): self.t = tempfile.TemporaryDirectory(); self.d = Path(self.t.name); (self.d / "jobs.py").write_text(JOBS, encoding="utf-8"); self.db = str(self.d / "q.db"); self.q = C.Queue(self.db)
    def tearDown(self): self.t.cleanup()
    def cmd(self, *a): return [sys.executable, TOOL] + [str(x) for x in a]
    def work(self, *a): r = subprocess.run(self.cmd("work", self.db, self.d / "jobs.py", *a), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=dict(os.environ, PYTHONIOENCODING="utf-8")); return r.returncode, r.stdout.decode("utf-8"), r.stderr.decode("utf-8")
    def test_run(self): i = self.q.add("ok", a=1); self.assertEqual(self.q.get(i)["state"], "wait"); self.assertEqual(self.work(), (0, "", "")); j = self.q.get(i); self.assertEqual((j["state"], j["result"]), ("done", {"計": 3}))
    def test_fail_and_retry(self):
        i = self.q.add("ng", _tries=2); c, o, e = self.work(); self.assertEqual((c, e), (0, "")); j = self.q.get(i); self.assertEqual(j["state"], "wait"); self.assertTrue(50 < j["run_at"] - time.time() < 61)
        with self.q.open() as con: con.execute("update cronlite_jobs set run_at=0")
        c, o, e = self.work(); self.assertEqual(c, 1); self.assertIn("ValueError: だめ", e); self.assertEqual(self.q.get(i)["state"], "fail"); self.assertEqual(self.q.retry(i), 1); self.assertEqual(self.q.get(i)["state"], "wait")
    def test_isolation(self):
        a, b, c, d = self.q.add("slow", _tries=1), self.q.add("die", _tries=1), self.q.add("nai"), self.q.add("ok", a=1); t = time.time(); self.work(); self.assertLess(time.time() - t, 15); self.assertEqual([self.q.get(x)["state"] for x in (a, b, c, d)], ["fail", "fail", "fail", "done"]); self.assertIn("超えた", self.q.get(a)["error"])
    def test_order_and_key(self):
        for n in range(5): self.q.add("order", n=n)
        self.work(); self.assertEqual((self.d / "order.txt").read_text(), "01234"); a = self.q.add("ok", _key="k", a=1); self.assertEqual(self.q.add("ok", _key="k", a=9), a); self.work(); self.assertNotEqual(self.q.add("ok", _key="k", a=1), a); i = self.q.add("ok", _after=99, a=1); self.work(); self.assertEqual(self.q.get(i)["state"], "wait"); self.assertRaises(C.CronliteError, self.q.add, "ok", a=object())
    def test_single_worker(self):
        for _ in range(3): self.q.add("wait2")
        ps = [subprocess.Popen(self.cmd("work", self.db, self.d / "jobs.py", "-v"), stdout=subprocess.PIPE, env=dict(os.environ, PYTHONIOENCODING="utf-8")) for _ in range(3)]; o = [p.communicate()[0].decode("utf-8") for p in ps]; self.assertEqual(sum("ほかの実行" in x for x in o), 2); self.assertTrue(all(j["tries"] == 1 and j["state"] == "done" for j in self.q.list()))
    def test_recover_after_crash(self):
        i = self.q.add("ok", a=1); self.q.next()
        with self.q.open() as con: con.execute("insert into cronlite_meta values('worker','{\"id\":\"x\",\"until\":1}')")
        self.work(); self.assertEqual((self.q.get(i)["state"], self.q.get(i)["tries"]), ("done", 2))
    def test_timers(self):
        C.JOBS.clear(); C.TIMERS.clear()
        try:
            C.daily("02:30")(lambda: 0); C.JOBS["d"] = C.JOBS.pop("<lambda>"); C.TIMERS["d"] = C.TIMERS.pop("<lambda>"); C.JOBS["e"] = C.JOBS["d"]; C.TIMERS["e"] = ("every", 15); n = lambda x: sum(j["name"] == x for j in self.q.list(limit=99))
            def at(s):
                self.q.schedule(dt.datetime.fromisoformat(s))
                with self.q.open() as con: con.execute("update cronlite_jobs set state='done'")
            at("2026-12-23T02:29:00"); self.assertEqual((n("d"), n("e")), (0, 1)); at("2026-12-23T02:30:01"); at("2026-12-23T02:31:01"); at("2026-12-23T23:59:00"); self.assertEqual(n("d"), 1); at("2026-12-24T00:00:00"); self.assertEqual(n("d"), 1); at("2026-12-24T05:00:00"); self.assertEqual(n("d"), 2); self.assertRaises(C.CronliteError, C.daily, "25:00")
        finally: C.JOBS.clear(); C.TIMERS.clear()
    def test_cli(self):
        r = subprocess.run(self.cmd("add", self.db, "ok", '{"a": 5}'), stdout=subprocess.PIPE); self.assertEqual(r.returncode, 0); self.assertEqual(subprocess.run(self.cmd("add", self.db, "ok", "[1]"), stderr=subprocess.DEVNULL).returncode, 1); self.work(); o = subprocess.run(self.cmd("status", self.db), stdout=subprocess.PIPE, env=dict(os.environ, PYTHONIOENCODING="utf-8")).stdout.decode("utf-8"); self.assertIn("完了 1", o); self.assertEqual(self.q.purge(0), 1); self.assertEqual(subprocess.run(self.cmd("status", "/nai.db"), stderr=subprocess.DEVNULL).returncode, 1)
if __name__ == "__main__": unittest.main()
