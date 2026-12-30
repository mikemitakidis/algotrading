"""test_m21_paper_h_day_rule.py: M21 C-4/B-3 (RD-11), the rule that decides which paper days count.

EVIDENCE CLASS: OFFLINE. Records are written with the loop's own journal and the real monitor, then judged.
"""
from __future__ import annotations

import ast
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import _test_isolation  # noqa: E402
_test_isolation.install()

from bot.monitoring.alarms import Monitor  # noqa: E402
from bot.monitoring.checks import ALARM, CRITICAL, OK, WARN, CheckResult  # noqa: E402
from bot.paper_loop_d2.journal import LoopJournal  # noqa: E402
from bot.paper_loop_d2.scheduler import LoopConfig, PaperLearningLoop  # noqa: E402
from tools.operations import day_rule as R  # noqa: E402

REPO = Path(__file__).resolve().parent
UTC = timezone.utc
ROW = {"date": "2027-01-20", "open": "09:30", "close": "16:00"}
A, Z = datetime(2027, 1, 20, 14, 30, tzinfo=UTC), datetime(2027, 1, 20, 21, 0, tzinfo=UTC)
S, OTHER = "a" * 64, "b" * 64
RULE = R.Rule()


def cycles(row=ROW, reason="no_candidate", outcome="no_entry"):
    return [dict(cycle_key=k, state="DONE", outcome=outcome, reason=reason) for k in R.slots(*R.session(row), 15)]


def runs(a=A, z=Z, step=5):
    t, out = a - timedelta(minutes=10), []
    while t <= z + timedelta(minutes=10):
        out.append(t)
        t += timedelta(minutes=step)
    return out


def judge(row=ROW, **kw):
    d = dict(rule=RULE, now=Z + timedelta(hours=2), cycles=cycles(row), alarms=[], monitor_runs=runs(*R.session(row)), setup=S, registered=S)
    d.update(kw)
    return R.judge_day(row, **d)


class OneDay(unittest.TestCase):
    def no(self, r, *words, verdict=R.FAILS):
        self.assertEqual(r["verdict"], verdict, r)
        for w in words:
            self.assertIn(w, "; ".join(r["reasons"]))

    def test_a_normal_day_counts(self):
        self.assertEqual(judge(), dict(day="2027-01-20", verdict=R.QUALIFIES, reasons=[], changed=False))

    def test_the_slots_are_those_of_the_loop_in_winter_summer_and_on_half_days(self):
        loop = PaperLearningLoop.__new__(PaperLearningLoop)
        loop.config = LoopConfig()
        for row, n, first, last in ((ROW, 26, "2027-01-20T14:30Z", "2027-01-20T20:45Z"), ({"date": "2027-07-14", "open": "09:30", "close": "16:00"}, 26, "2027-07-14T13:30Z", "2027-07-14T19:45Z"),
                                    ({"date": "2027-11-26", "open": "09:30", "close": "13:00"}, 14, "2027-11-26T14:30Z", "2027-11-26T17:45Z")):
            a, z = R.session(row)
            got = R.slots(a, z, 15)
            self.assertEqual((len(got), got[0], got[-1]), (n, "slot:" + first, "slot:" + last))
            self.assertEqual(got, [loop.cycle_key(a + timedelta(minutes=15 * k, seconds=7)) for k in range(n)])
            self.assertEqual(judge(row, now=z)["verdict"], R.QUALIFIES)
        for bad in ({"date": "2027-01-20", "open": "16:00", "close": "09:30"}, {"date": "x", "open": "09:30", "close": "16:00"}):
            with self.assertRaises(ValueError):
                R.session(bad)

    def test_scans_that_did_not_run(self):
        c = cycles()
        self.assertEqual(judge(cycles=c[1:])["verdict"], R.QUALIFIES)
        self.no(judge(cycles=c[2:]), "2 of 26 scans did not run")
        self.no(judge(cycles=[]), "26 of 26")
        self.no(judge(cycles=[dict(x, cycle_key=x["cycle_key"].replace("-20T", "-19T")) for x in c]), "26 of 26")       # another day's scans

    def test_an_interrupted_or_unfinished_scan(self):
        for st in ("INTERRUPTED", "RUNNING", "?"):
            c = cycles()
            c[5] = dict(c[5], state=st)
            self.no(judge(cycles=c), "1 scan(s) interrupted")

    def test_normal_and_technical_reasons(self):
        for reason in ("no_candidate", "max_open_trades", "daily_entry_cap", "entry_drift:AAA:0.0300", "price_outside_bracket:AAA", "notional_cap:9.00>5.00", "risk:risk_authority_block:drawdown_throttle_hit",
                       "risk:risk_authority_block:spread_too_wide,global_capital_cap_exceeded"):
            self.assertEqual(judge(cycles=cycles(reason=reason))["verdict"], R.QUALIFIES, reason)
        self.assertEqual(judge(cycles=cycles(reason=None, outcome="entry_submitted"))["verdict"], R.QUALIFIES)
        for reason in ("d0_blocked:expired", "d1_blocked:closed", "kill_switch_active", "quote_delayed", "quote_stale:90s", "equity_unavailable", "broker_state_unavailable", "journal_needs_review",
                       "candidate_provider_error:X", "internal_error", "risk:risk_refresh_block:pnl_refresh_rc_1", "risk:risk_refresh_block:spread_too_wide", "risk:risk_authority_block:exposure_unknown", "risk:risk_authority_block:broker_auto_disabled",
                       "risk:risk_authority_block:drawdown_throttle_hit,exposure_stale", "risk:risk_authority_block:unspecified", "risk:risk_authority_error:X", "risk:", "risk_gate_error:X", "never seen before", "", None):
            c = cycles()
            for k in range(3):
                c[k] = dict(c[k], reason=reason)
            self.no(judge(cycles=c), "3 scans could not trade")
            self.assertEqual(judge(cycles=c[:2] + cycles()[2:])["verdict"], R.QUALIFIES, reason)

    def test_every_reason_in_the_loops_source_was_classified(self):
        """A new reason in the scheduler is technical until somebody decides; this test makes the decision visible."""
        found = set()
        for n in ast.walk(ast.parse((REPO / "bot/paper_loop_d2/scheduler.py").read_text())):
            if isinstance(n, ast.Call) and getattr(n.func, "id", "") in ("block", "reject") and n.args:
                a = n.args[0]
                a = a.left if isinstance(a, ast.BinOp) else a
                if isinstance(a, ast.Constant):
                    found.add(a.value.split(":")[0])
        self.assertEqual({x for x in found if x in R.NORMAL}, {"no_candidate", "max_open_trades", "daily_entry_cap", "notional_cap"})
        self.assertEqual(sorted(x for x in found if x not in R.NORMAL), ["%s_blocked", "%s_error", "ack_order_ref_mismatch", "broker_rejected", "broker_state_unavailable", "candidate_provider_error",
            "duplicate_or_symbol_busy", "equity_below_minimum", "equity_unavailable", "journal_needs_review", "kill_switch_active",
            "kill_switch_error", "ledger_audit_unavailable", "maintenance_incomplete", "risk", "risk_gate_error", "submit_outcome_unknown",
            "unattributed_open_orders", "unresolved_pending_submit"])
        self.assertIn('"entry_drift:%s:%.4f"', (REPO / "bot/paper_loop_d2/scheduler.py").read_text())
        from bot.risk_authority.engine import REASON_CODES
        self.assertLessEqual(set(R.RISK_LIMITS), set(REASON_CODES))
        self.assertEqual({c for c in REASON_CODES if c.endswith(("_exceeded", "_hit"))} - set(R.RISK_LIMITS), set())

    def test_a_dead_monitor_proves_nothing(self):
        self.no(judge(monitor_runs=[]), "monitor is not proven")
        for lost in ((A - timedelta(minutes=30), A + timedelta(minutes=1)), (A + timedelta(hours=2), A + timedelta(hours=2, minutes=16)), (Z - timedelta(minutes=1), Z + timedelta(hours=1))):
            self.no(judge(monitor_runs=[t for t in runs() if not lost[0] <= t <= lost[1]]), "monitor is not proven")
        self.assertEqual(judge(monitor_runs=runs(step=15))["verdict"], R.QUALIFIES)
        self.no(judge(monitor_runs=[t + timedelta(days=1) for t in runs()]), "monitor is not proven")

    def test_critical_alarms(self):
        def al(raised, closed=None, sev="CRITICAL"):
            return [dict(check_name="gateway", severity=sev, raised_at_utc=raised.isoformat(), closed_at_utc=closed and closed.isoformat())]
        for a in (al(A), al(Z), al(A - timedelta(days=3)), al(A - timedelta(days=1), A), al(A + timedelta(hours=1), A + timedelta(hours=1, minutes=5))):
            self.no(judge(alarms=a), "critical alarm: gateway")
        for a in (al(A, sev="WARN"), al(Z + timedelta(seconds=1)), al(A - timedelta(days=1), A - timedelta(seconds=1))):
            self.assertEqual(judge(alarms=a)["verdict"], R.QUALIFIES)
        self.no(judge(alarms=[dict(al(A)[0], raised_at_utc="2027-01-20T15:00:00")]), "alarms cannot be read", verdict=R.UNKNOWN)

    def test_what_cannot_be_read_does_not_count(self):
        for kw, why in ((dict(cycles=None), "journal"), (dict(alarms=None), "alarms"), (dict(monitor_runs=None), "monitor's log"), (dict(setup=None), "not recorded"), (dict(now=Z - timedelta(seconds=1)), "not over")):
            self.no(judge(**kw), why, verdict=R.UNKNOWN)
        self.no(judge(cycles=None, alarms=None, monitor_runs=[]), "monitor is not proven", "journal")                 # a known fault stays a fault

    def test_the_result_of_the_trades_plays_no_part(self):
        import inspect
        self.assertNotRegex(inspect.getsource(R.judge_day) + inspect.getsource(R.judge_run), r"pnl|profit|realized|r_multiple")


class TheRun(unittest.TestCase):
    def days(self, text):
        """q = qualifies, f = does not, u = unknown, c = changed system"""
        m = dict(q=(R.QUALIFIES, False), f=(R.FAILS, False), u=(R.UNKNOWN, False), c=(R.FAILS, True))
        return [dict(day=str(i), verdict=m[x][0], reasons=[], changed=m[x][1]) for i, x in enumerate(text)]

    def test_both_counts(self):
        for text, total, row, ok in (("q" * 20, 20, 20, True), ("q" * 19, 19, 19, False), ("q" * 9 + "f" + "q" * 9 + "f" + "q" * 9, 27, 9, False), ("q" * 10 + "f" * 5 + "q" * 5 + "u" + "q" * 5, 20, 10, True),
                                     ("q" * 9 + "u" + "q" * 11, 20, 11, True), ("q" * 19 + "c", 0, 0, False), ("q" * 19 + "c" + "q" * 19, 19, 19, False), ("c" + "q" * 20, 20, 20, True), ("", 0, 0, False)):
            r = R.judge_run(self.days(text), RULE, 0)
            self.assertEqual((r["qualifying"], r["in_a_row"], r["reached"]), (total, row, ok), text)

    def test_an_open_review_leaves_everything_open(self):
        for n in (1, None):
            r = R.judge_run(self.days("q" * 20), RULE, n)
            self.assertEqual((r["reached"], bool(r["note"])), (False, True))

    def test_the_registration_covers_every_number(self):
        base = R.registration(RULE, S, date(2027, 1, 19))["digest"]
        self.assertEqual(base, R.registration(R.Rule(), S, date(2027, 1, 19))["digest"])
        seen = {base, R.registration(RULE, OTHER, date(2027, 1, 19))["digest"], R.registration(RULE, S, date(2027, 1, 20))["digest"]}
        for k, v in vars(RULE).items():
            seen.add(R.registration(replace(RULE, **{k: v + "x" if isinstance(v, str) else v + 1}), S, date(2027, 1, 19))["digest"])
        self.assertEqual(len(seen), 3 + len(vars(RULE)))
        for bad in ("", "x", S.upper(), S + "a"):
            with self.assertRaises(ValueError):
                R.registration(RULE, bad, date(2027, 1, 19))


class TheProgram(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.t = Path(t.name)
        (self.t / "data").mkdir()
        self.j = LoopJournal(str(self.t / "data/paper_lifecycles.db"))
        self.now = A
        self.mon = Monitor(str(self.t / "data/monitor_alarms.db"), clock=lambda: self.now)
        self.mon.evaluate([CheckResult("gateway", OK, CRITICAL, "fine")])
        self.rows = [{"date": d, "open": "09:30", "close": "16:00"} for d in ("2027-01-15", "2027-01-19", "2027-01-20", "2027-01-21", "2027-01-22")]
        log = []
        for r in self.rows[1:4]:
            a, z = R.session(r)
            for c in cycles(r):
                at = datetime.fromisoformat(c["cycle_key"][5:-1] + ":07+00:00")
                self.assertTrue(self.j.begin_cycle(c["cycle_key"], 1, at))
                self.j.finish_cycle(c["cycle_key"], "no_entry", "no_candidate", {}, at)
            log += ["%s,123 INFO tools.monitoring.run_checks run done: 0 transitions, 0 open alarms" % t.strftime("%Y-%m-%d %H:%M:%S") for t in runs(a, z)]
        (self.t / "m.log").write_text("\n".join(log) + "\nnoise\n")
        self.setups = {r["date"]: S for r in self.rows}

    def go(self, *a, now=datetime(2027, 1, 21, 22, 30, tzinfo=UTC)):
        (self.t / "cal.json").write_text(json.dumps(self.rows))
        (self.t / "setups.json").write_text(json.dumps(self.setups))
        o = io.StringIO()
        with redirect_stdout(o):
            rc = R.main(["judge", "--setup", S, "--start", "2027-01-19", "--data", str(self.t / "data"), "--monitor-log", str(self.t / "m.log"), "--calendar", str(self.t / "cal.json"),
                         "--setups", str(self.t / "setups.json"), *a], now=now)
        return rc, o.getvalue()

    def test_real_records(self):
        rc, o = self.go()
        self.assertEqual((rc, o.count("  QUALIFIES"), "2027-01-15" in o, "2027-01-22" in o), (1, 3, False, False), o)
        self.assertIn("qualifying days: 3 of 20; longest run without a break: 3 of 10. NOT YET", o)
        self.now = datetime(2027, 1, 20, 15, 0, tzinfo=UTC)
        self.mon.evaluate([CheckResult("gateway", ALARM, CRITICAL, "down"), CheckResult("disk_space", ALARM, WARN, "x")])
        rc, o = self.go()
        self.assertRegex(o, r"2027-01-20  DOES NOT QUALIFY  critical alarm: gateway\n")
        self.assertIn("critical alarm", o.split("2027-01-21")[1])                                              # still open the next day
        self.setups["2027-01-20"] = OTHER
        self.assertIn("the system was changed", self.go()[1])
        del self.setups["2027-01-21"]
        self.assertRegex(self.go()[1], r"2027-01-21  \w.*the running system was not recorded")

    def test_a_trade_that_needs_review(self):
        with sqlite3.connect(self.t / "data/paper_lifecycles.db") as c:
            c.execute("INSERT INTO loop_orders (client_ref, cycle_key, symbol, direction, qty, state, data_source, planned_at_utc, updated_at_utc) VALUES ('r','k','A','long',1,'NEEDS_REVIEW','ibkr_paper','x','x')")
        self.assertIn("NOT YET: trades that need review", self.go()[1])

    def test_missing_or_damaged_inputs(self):
        before = {p: p.read_bytes() for p in (self.t / "data").iterdir()}
        self.go()
        self.assertEqual({p: p.read_bytes() for p in (self.t / "data").iterdir()}, before)                       # read-only
        for name, why in (("data/paper_lifecycles.db", "journal"), ("data/monitor_alarms.db", "alarms"), ("m.log", "monitor's log")):
            old = (self.t / name).read_bytes()
            (self.t / name).unlink()
            rc, o = self.go()
            self.assertEqual((rc, o.count("  UNKNOWN"), why in o), (1, 3, True), o)
            self.assertFalse((self.t / name).exists())
            (self.t / name).write_bytes(old)
        self.rows.append(self.rows[2])
        self.assertEqual(self.go()[0], 2)
        self.rows[-1] = {"date": "2027-01-20"}
        self.assertEqual(self.go()[0], 2)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(R.main(["judge", "--setup", S, "--start", "2027-01-19"]), 2)

    def test_register(self):
        o = io.StringIO()
        with redirect_stdout(o):
            self.assertEqual(R.main(["register", "--setup", S, "--start", "2027-01-19"]), 0)
        self.assertEqual(json.loads(o.getvalue()), json.loads(json.dumps(R.registration(RULE, S, date(2027, 1, 19)))))

    def test_no_broker_no_network_no_writing(self):
        src = (REPO / "tools/operations/day_rule.py").read_text()
        names = {a.name for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Import) for a in n.names} | {n.module for n in ast.walk(ast.parse(src)) if isinstance(n, ast.ImportFrom)}
        self.assertLessEqual(names, {"__future__", "argparse", "hashlib", "json", "re", "sqlite3", "sys", "dataclasses", "datetime", "pathlib", "typing", "zoneinfo"})
        self.assertNotRegex(src, r"write_text|write_bytes|open\(|INSERT|UPDATE |DELETE")


if __name__ == "__main__":
    unittest.main()
