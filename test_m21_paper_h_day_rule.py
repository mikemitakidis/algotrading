"""test_m21_paper_h_day_rule.py: M21 C-4/B-3/C-5 (RD-11), the rule that decides which paper days count, its evidence and the profit question.

EVIDENCE CLASS: OFFLINE. Records are written with the loop's own journal, the real monitor and the real recorder on a real git
repository; only the answers of systemctl, journalctl and loginctl are given. No broker, no network.
"""
from __future__ import annotations

import ast
import contextlib
import copy
import io
import json
import os
import random
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import _test_isolation  # noqa: E402
_test_isolation.install()

from bot.monitoring.alarms import Monitor  # noqa: E402
from bot.monitoring.checks import ALARM, CRITICAL, OK, WARN, CheckResult  # noqa: E402
from bot.paper_loop_d2.journal import LoopJournal  # noqa: E402
from bot.paper_loop_d2.scheduler import LoopConfig, PaperLearningLoop  # noqa: E402
from tools.operations import daily  # noqa: E402
from tools.operations import day_evidence as E  # noqa: E402
from tools.operations import day_rule as R  # noqa: E402
from tools.operations import market_calendar as C  # noqa: E402
from tools.operations import result_plan as P  # noqa: E402

REPO = Path(__file__).resolve().parent
UTC = timezone.utc
ROW = {"date": "2027-01-20", "open": "09:30", "close": "16:00"}
A, Z = datetime(2027, 1, 20, 14, 30, tzinfo=UTC), datetime(2027, 1, 20, 21, 0, tzinfo=UTC)
PREV = datetime(2027, 1, 19, 21, 0, tzinfo=UTC)
S, OTHER = "a" * 64, "b" * 64
RULE = R.Rule()
CAL, CAL_DIGEST = C.load()
MIN = timedelta(minutes=1)
QUIET = dict(boot="b1", gateway=dict(start="g1", automatic=0), allow=dict(ALLOW_PAPER_LOOP=1, ALLOW_PAPER_MONITOR=2), kill_file="k", timers={t: "5" for t in E.TIMERS},
             policy={"global.kill_switch": False, "ibkr_paper.auto_trading_enabled_until_utc": "x"}, logins=[], sessions=0)


def cycles(row=ROW, reason="no_candidate", outcome="no_entry"):
    return [dict(cycle_key=k, state="DONE", outcome=outcome, reason=reason) for k in R.slots(*R.session(row), 15)]


def records(start=PREV - 10 * MIN, end=Z + 10 * MIN, step=5, **kw):
    t, out = start, []
    while t <= end:
        out.append(dict(dict(at=t, by_service=True, setup=S, altered=False, why="", operation=copy.deepcopy(QUIET)), **copy.deepcopy(kw)))
        t += timedelta(minutes=step)
    return out


def judge(row=ROW, **kw):
    a, z = R.session(row)
    d = dict(rule=RULE, now=Z + timedelta(hours=2), cycles=cycles(row), alarms=[], records=records(a - timedelta(hours=17, minutes=40), z + 10 * MIN), registered=S, before=a - timedelta(hours=17, minutes=30))
    d.update(kw)
    return R.judge_day(row, **d)


class TheCalendar(unittest.TestCase):
    def test_the_published_list_of_2027(self):
        """Typed from the exchange's page (nyse.com/markets/hours-calendars, read on 30 December 2026), not from the file."""
        self.assertEqual(sorted(CAL["closed"]), ["2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24"])
        self.assertEqual(CAL["early_close"], {"2027-11-26": "13:00"})
        days = C.sessions(CAL, date(2027, 1, 1), date(2027, 12, 31))
        self.assertEqual((len(days), days[-1]["date"]), (251, "2027-12-31"))
        self.assertEqual([(r["date"], r["open"]) for r in days if r["close"] != "16:00"], [("2027-11-26", "09:30")])
        self.assertEqual({r["close"] for r in days}, {"16:00", "13:00"})
        from_start = C.sessions(CAL, date(2027, 1, 19), date(2027, 3, 1))
        self.assertEqual((from_start[9]["date"], from_start[19]["date"]), ("2027-02-01", "2027-02-16"))             # the target dates

    def test_the_rules_give_the_published_lists_of_other_years(self):
        """2022, 2026 and 2028 as published by the exchange: New Year's Day on a Saturday, 4 July on a Saturday, Christmas on a Friday, 4 July on a Tuesday."""
        for year, closed, early in (
                (2022, "01-17 02-21 04-15 05-30 06-20 07-04 09-05 11-24 12-26", "11-25"), (2026, "01-01 01-19 02-16 04-03 05-25 06-19 07-03 09-07 11-26 12-25", "11-27 12-24"),
                (2028, "01-17 02-21 04-14 05-29 06-19 07-04 09-04 11-23 12-25", "07-03 11-24")):
            got = C.exchange_days(year)
            self.assertEqual((sorted(got[0]), sorted(got[1])), (["%d-%s" % (year, d) for d in closed.split()], ["%d-%s" % (year, d) for d in early.split()]))
        with self.assertRaises(ValueError):
            C.exchange_days(2021)

    def test_an_unusable_calendar_is_refused(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "c.json"

            def bad(change, raw=None):
                c = json.loads(C.FILE.read_text())
                if change:
                    change(c)
                f.write_text(raw or json.dumps(c))
                with self.assertRaises(ValueError):
                    C.load(f)
            for ch in (lambda c: c["closed"].update({"2027-01-23": "Saturday"}), lambda c: c["closed"].update({"2028-01-17": "outside"}), lambda c: c["closed"].update({"2027-11-26": "x"}), lambda c: c["closed"].update({"2027-02-03": " "}),
                       lambda c: c["early_close"].update({"2027-02-03": "17:00"}), lambda c: c["early_close"].update({"2027-02-03": "09:00"}), lambda c: c.pop("closed"), lambda c: c.update(first="2027-12-31", last="2027-01-01"), lambda c: c.update(close="09:00"),
                       lambda c: c.update(closed=[]), lambda c: c["closed"].update({"2027-01-21": "invented"}), lambda c: c["closed"].pop("2027-02-15"), lambda c: c["closed"].update({"20270203": "x"})):
                bad(ch)
            bad(None, C.FILE.read_text().replace('"2027-01-18"', '"2027-01-01"'))                                   # one day named twice
            f.write_text(C.FILE.read_text().replace("2027-01-18", "2027-01-19"))
            with self.assertRaisesRegex(ValueError, "differs from the exchange's rules on 2027-01-18, 2027-01-19"):
                C.load(f)
            f.write_text(C.FILE.read_text().replace("Labor", "Labour"))
            self.assertNotEqual(C.load(f)[1], CAL_DIGEST)
        for a, z in ((date(2026, 12, 31), date(2027, 1, 5)), (date(2027, 12, 1), date(2028, 1, 3))):
            with self.assertRaises(ValueError):
                C.sessions(CAL, a, z)


class OneDay(unittest.TestCase):
    def no(self, r, *words, verdict=R.FAILS):
        self.assertEqual(r["verdict"], verdict, r)
        for w in words:
            self.assertIn(w, "; ".join(r["reasons"]))

    def test_a_normal_day_counts(self):
        self.assertEqual(judge(), dict(day="2027-01-20", verdict=R.QUALIFIES, reasons=[], changed=False, halted=False, loss_limit=False, unattended=True, touched=[]))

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
        for reason in ("no_candidate", "max_open_trades", "daily_entry_cap", "entry_drift:AAA:0.0300", "price_outside_bracket:AAA", "notional_cap:9.00>5.00", "risk:risk_authority_block:broker_open_positions_exceeded",
                       "risk:risk_authority_block:spread_too_wide,global_capital_cap_exceeded"):
            self.assertEqual(judge(cycles=cycles(reason=reason))["verdict"], R.QUALIFIES, reason)
        self.assertEqual(judge(cycles=cycles(reason=None, outcome="entry_submitted"))["verdict"], R.QUALIFIES)
        for reason in ("d0_blocked:expired", "d1_blocked:closed", "kill_switch_active", "quote_delayed", "quote_stale:90s", "equity_unavailable", "broker_state_unavailable", "journal_needs_review",
                       "candidate_provider_error:X", "internal_error", "risk:risk_refresh_block:pnl_refresh_rc_1", "risk:risk_refresh_block:spread_too_wide", "risk:risk_authority_block:exposure_unknown", "risk:risk_authority_block:broker_auto_disabled",
                       "risk:risk_authority_block:broker_open_positions_exceeded,exposure_stale", "risk:risk_authority_block:unspecified", "risk:risk_authority_error:X", "risk:", "risk_gate_error:X", "never seen before", "", None,
                       "risk_halt_unknown:currency", "short_entry_not_bounded", "risk:risk_limits_not_signed:signature", "kill_switch_active_after_risk", "d1_blocked_after_risk:market_closed", "risk:risk_limits_not_set:ibkr.max_daily_loss", "risk:market_state_block_after_refresh:market_session_ended"):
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
        self.assertEqual({x for x in found if x in R.NORMAL}, {"no_candidate", "max_open_trades", "daily_entry_cap", "notional_cap", "entry_drift"})
        self.assertEqual(sorted(x for x in found if x not in R.NORMAL), ["%s_blocked", "%s_error", "ack_order_ref_mismatch", "broker_rejected", "broker_state_unavailable", "candidate_provider_error", "central_unknown",
            "duplicate_or_symbol_busy", "equity_below_minimum", "equity_unavailable", "exits_not_proven", "journal_needs_review", "kill_switch_active",
            "kill_switch_error", "ledger_audit_unavailable", "maintenance_incomplete", "risk", "risk_gate_error", "short_entry_not_bounded", "submit_outcome_unknown",
            "unattributed_open_orders", "unresolved_pending_submit", "withdrawal_pending"])
        returned = {}                                                             # A50: reasons that two helpers hand to block() or reject()
        for f in ast.walk(ast.parse((REPO / "bot/paper_loop_d2/scheduler.py").read_text())):
            if isinstance(f, ast.FunctionDef) and f.name == "_changed_meanwhile":
                returned[f.name] = {c.value.split(":")[0] for x in ast.walk(f) if isinstance(x, ast.Return) and x.value is not None for c in ast.walk(x.value) if isinstance(c, ast.Constant) and isinstance(c.value, str)}
        self.assertEqual(returned, {"_changed_meanwhile": {"kill_switch_active_after_risk", "kill_switch_error_after_risk", "%s_error_after_risk", "%s_blocked_after_risk"}})
        self.assertFalse({x for v in returned.values() for x in v if x in R.NORMAL})
        self.assertFalse({x for v in returned.values() for x in v} & set(R.BEFORE_THE_CLOCK))      # each of them comes after the exchange's clock
        self.assertIn('"entry_drift:%s:%.4f"', (REPO / "bot/paper_loop_d2/scheduler.py").read_text())
        from bot.risk_authority.engine import REASON_CODES
        self.assertLessEqual(set(R.RISK_LIMITS), set(REASON_CODES))
        self.assertLessEqual(set(R.DAILY_LOSS), set(REASON_CODES))
        self.assertEqual({c for c in REASON_CODES if c.endswith(("_exceeded", "_hit"))} - set(R.RISK_LIMITS) - set(R.DAILY_LOSS), {R.STOPPED_M14})
        import inspect
        from bot.paper_loop_d2 import risk_halt
        kinds = {c.value.split(":")[0] for c in ast.walk(ast.parse(inspect.getsource(risk_halt.look))) if isinstance(c, ast.Constant) and str(c.value).startswith("risk_halt")}
        self.assertEqual(kinds, {R.STOPPED, "risk_halt_unknown"})
        self.assertLessEqual(kinds, set(R.BEFORE_THE_CLOCK))

    def test_a_dead_monitor_proves_nothing(self):
        self.no(judge(records=[]), "monitor is not proven")
        r = records()
        for lost in ((A - 30 * MIN, A + MIN), (A + 120 * MIN, A + 136 * MIN), (Z - MIN, Z + 60 * MIN)):
            d = judge(records=[x for x in r if not lost[0] <= x["at"] <= lost[1]])
            self.no(d, "monitor is not proven")
        self.assertEqual(judge(records=records(step=15))["verdict"], R.QUALIFIES)
        self.no(judge(records=records(A + timedelta(days=1), Z + timedelta(days=1))), "monitor is not proven")
        for flag in (False, None, 1):                                                                               # written by hand: no proof of a monitor run
            self.no(judge(records=records(by_service=flag)), "monitor is not proven")

    def test_a_changed_or_unproven_system(self):
        for at in (PREV + 60 * MIN, A - 5 * MIN, A + 60 * MIN, Z + 5 * MIN):
            r = records()
            next(x for x in r if x["at"] == at)["setup"] = OTHER                                                    # one record is enough, also at night and also if changed back
            d = judge(records=r)
            self.no(d, "the system was changed")
            self.assertTrue(d["changed"])
        r = [x for x in records() if not A + 60 * MIN < x["at"] < A + 120 * MIN]
        next(x for x in r if x["at"] == A + 60 * MIN)["setup"] = OTHER
        self.assertTrue(judge(records=r)["changed"])                                                                 # a gap does not hide it
        r = records()
        next(x for x in r if x["at"] == A + 60 * MIN).update(setup=None, why="it was changed on disk but not loaded")
        self.no(judge(records=r), "not proven (it was changed", verdict=R.UNKNOWN)
        self.assertFalse(judge(records=r)["changed"])
        for at in (PREV + 60 * MIN, A + 60 * MIN):                                                                   # edited program files: known to be another system
            r = records()
            next(x for x in r if x["at"] == at).update(setup=None, altered=True, why="2 file(s) are not those of the commit")
            self.no(judge(records=r), "the system was changed")
            self.assertTrue(judge(records=r)["changed"])
        r = records()
        next(x for x in r if x["at"] == PREV + 60 * MIN).update(setup=None, why="x")
        self.assertEqual(judge(records=r)["verdict"], R.QUALIFIES)
        r[0]["setup"] = OTHER                                                                                        # before the previous close: judged with the day before
        self.assertFalse(judge(records=r)["changed"])

    def test_critical_alarms(self):
        def al(raised, closed=None, sev="CRITICAL"):
            return [dict(check_name="gateway", severity=sev, raised_at_utc=raised.isoformat(), closed_at_utc=closed and closed.isoformat())]
        for a in (al(A), al(Z), al(A - timedelta(days=3)), al(A - timedelta(days=1), A), al(A + timedelta(hours=1), A + timedelta(hours=1, minutes=5))):
            self.no(judge(alarms=a), "critical alarm: gateway")
        for a in (al(A, sev="WARN"), al(Z + timedelta(seconds=1)), al(A - timedelta(days=1), A - timedelta(seconds=1))):
            self.assertEqual(judge(alarms=a)["verdict"], R.QUALIFIES)
        self.no(judge(alarms=[dict(al(A)[0], raised_at_utc="2027-01-20T15:00:00")]), "alarms cannot be read", verdict=R.UNKNOWN)

    def test_what_cannot_be_read_does_not_count(self):
        for kw, why in ((dict(cycles=None), "journal"), (dict(alarms=None), "alarms"), (dict(records=None), "evidence"), (dict(now=Z - timedelta(seconds=1)), "not over")):
            self.no(judge(**kw), why, verdict=R.UNKNOWN)
        self.assertFalse(judge(records=None)["unattended"])
        self.no(judge(cycles=None, alarms=None, records=[]), "monitor is not proven", "journal")                     # a known fault stays a fault

    def test_the_result_of_the_trades_plays_no_part(self):
        import inspect
        self.assertNotRegex(inspect.getsource(R.judge_day) + inspect.getsource(R.judge_run) + inspect.getsource(R.touched), r"pnl|profit|realized|r_multiple")


class Unattended(unittest.TestCase):
    """The day still counts for the 20, but not for the 10 in a row."""
    def day(self, at, change, new_week=False, only=False, **kw):
        r = records()
        for x in r:
            if x["at"] == at if only else x["at"] >= at:
                change(x["operation"])
        d = judge(records=r, new_week=new_week, **kw)
        self.assertEqual(d["verdict"], R.QUALIFIES, d)
        return d["touched"]

    def test_manual_work_is_seen_day_and_night(self):
        for at in (PREV + 60 * MIN, A + 60 * MIN):
            for change, why in ((lambda o: o.update(boot="b2"), "restarted"), (lambda o: o["gateway"].update(start="g2"), "gateway was started by hand"), (lambda o: o["timers"].update({E.TIMERS[0]: "9"}), "timer"),
                                (lambda o: o["allow"].update(ALLOW_PAPER_LOOP=7), "allow-file"), (lambda o: o.update(kill_file="k2"), "kill switch"), (lambda o: o["policy"].update({"global.kill_switch": True}), "kill switch")):
                got = self.day(at, change)
                self.assertEqual(len(got), 1, got)
                self.assertIn(why, got[0])

    def test_what_is_allowed(self):
        until = lambda o: o["policy"].update({"ibkr_paper.auto_trading_enabled_until_utc": "y"})                       # noqa: E731
        self.assertEqual(self.day(A - 5 * MIN, until), [])                                                            # the daily authorisation, before the session
        self.assertEqual(self.day(A + 5 * MIN, until), ["the authorisation was changed during the session"])
        self.assertEqual(self.day(A + 60 * MIN, lambda o: o["gateway"].update(start="g2", automatic=1)), [])          # it recovered by itself
        g = lambda o: o["gateway"].update(start="g2")                                                                  # noqa: E731
        self.assertEqual(self.day(PREV + 60 * MIN, g, new_week=True), [])                                             # the weekly login
        self.assertEqual(self.day(A + 60 * MIN, g, new_week=True), ["the gateway was started by hand"])
        r = records()
        for x in r:
            x["operation"]["gateway"] = dict(start="g%d" % sum(x["at"] >= t for t in (PREV + 60 * MIN, PREV + 120 * MIN)), automatic=0)
        self.assertEqual(judge(records=r, new_week=True)["touched"], ["the gateway was started by hand more than once"])

    def test_logins(self):
        for at, hit in ((A - MIN, False), (A, True), (A + 61 * MIN, True), (Z, True), (Z + MIN, False), (PREV + 60 * MIN, False)):
            rec = min(x["at"] for x in records() if x["at"] >= at)
            got = self.day(rec, lambda o: o["logins"].append(at.isoformat()), only=True)
            self.assertEqual(got, ["somebody was logged in during the session"] if hit else [], at)
        self.assertEqual(self.day(A + 60 * MIN, lambda o: o.update(sessions=1), only=True), ["somebody was logged in during the session"])
        self.assertEqual(self.day(A - 10 * MIN, lambda o: o.update(sessions=1), only=True), [])

    def test_what_cannot_be_read_is_never_unattended(self):
        for k in QUIET:
            for at in (PREV + 60 * MIN, A + 60 * MIN):
                got = self.day(at, lambda o: o.update({k: None}), only=True)
                self.assertIn("not readable: " + k, got)
        d = judge(records=records(A - 10 * MIN))
        self.assertEqual((d["verdict"], d["unattended"]), (R.QUALIFIES, False))                                       # the night is missing
        self.assertTrue(judge(records=records(A - 10 * MIN), before=None)["unattended"])                              # the first day has no night before it


class TheRun(unittest.TestCase):
    def days(self, text):
        """q = qualifies, t = qualifies but was touched, f = does not, u = unknown, c = changed system, h = trading was stopped by a permanent limit"""
        m = dict(q=(R.QUALIFIES, False, True), t=(R.QUALIFIES, False, False), f=(R.FAILS, False, True), u=(R.UNKNOWN, False, True), c=(R.FAILS, True, True), h=(R.FAILS, False, True))
        return [dict(day=str(i), verdict=m[x][0], reasons=[], changed=m[x][1], halted=x == "h", unattended=m[x][2], closed=1) for i, x in enumerate(text)]

    def test_both_counts(self):
        for text, total, row, ok in (("q" * 20, 20, 20, True), ("q" * 19, 19, 19, False), ("q" * 9 + "f" + "q" * 9 + "f" + "q" * 9, 27, 9, False), ("q" * 10 + "f" * 5 + "q" * 5 + "u" + "q" * 5, 20, 10, True),
                                     ("q" * 9 + "u" + "q" * 11, 20, 11, True), ("q" * 19 + "c", 0, 0, False), ("q" * 19 + "c" + "q" * 19, 19, 19, False), ("c" + "q" * 20, 20, 20, True), ("", 0, 0, False),
                                     ("q" * 9 + "t" + "q" * 9 + "t", 20, 9, False), ("t" * 10 + "q" * 10, 20, 10, True), ("t" * 25, 25, 0, False),
                                     ("q" * 19 + "h" + "q", 1, 1, False), ("q" * 20 + "h", 0, 0, False), ("h" * 3 + "q" * 20, 20, 20, True)):
            r = R.judge_run(self.days(text), RULE, 0)
            self.assertEqual((r["qualifying"], r["in_a_row"], r["reached"]), (total, row, ok), text)

    def test_days_without_trades_are_not_enough(self):
        """20 perfect days in which the loop never found a candidate (for example because the minimum score is too high)."""
        for n, ok in ((0, False), (4, False), (5, True)):
            d = [dict(x, closed=int(k < n)) for k, x in enumerate(self.days("q" * 20))]
            r = R.judge_run(d, RULE, 0)
            self.assertEqual((r["reached"], r["closed"]), (ok, n))
        d = [dict(x, closed=5 * (k == 0)) for k, x in enumerate(self.days("qc" + "q" * 20))]
        for lost in ("qh", "hq"):                                                                                             # nor those from before or during a stop
            e = [dict(x, closed=5 * (x["halted"] or k == 0)) for k, x in enumerate(self.days(lost + "q" * 20))]
            self.assertEqual(R.judge_run(e, RULE, 0)["closed"], 0, lost)
        self.assertEqual((R.judge_run(d, RULE, 0)["closed"], R.judge_run(d, RULE, 0)["reached"]), (0, False))                  # trades of the old system do not count
        o = dict(state="CLOSED", entry_fill_price=1.0, exit_fill_price=1.0, entry_filled_at_utc="2027-01-20T15:00:00+00:00", exit_filled_at_utc="2027-01-21T00:30:00+00:00")
        self.assertTrue(R.completed(o, "2027-01-20"))                                                                         # New York date
        for bad in (dict(state="OPEN"), dict(state="NEEDS_REVIEW"), dict(entry_fill_price=None), dict(exit_fill_price=None), dict(entry_filled_at_utc=None), dict(exit_filled_at_utc=None), dict(exit_filled_at_utc="2027-01-21T06:00:00+00:00")):
            self.assertFalse(R.completed(dict(o, **bad), "2027-01-20"), bad)

    def test_an_open_review_leaves_everything_open(self):
        for n in (1, None):
            r = R.judge_run(self.days("q" * 20), RULE, n)
            self.assertEqual((r["reached"], bool(r["note"])), (False, True))


class TheDaysToJudge(unittest.TestCase):
    START, NOW = date(2027, 1, 19), datetime(2027, 1, 25, 23, 0, tzinfo=UTC)
    HOLIDAY = dict(ROW, date="2027-02-15")
    TECHNICAL = ("d0_blocked:expired", "quote_stale:90s", "risk:risk_refresh_block:pnl_refresh_rc_1", "d1_blocked:market_closed", "d1_blocked:market_status_source_unavailable", "kill_switch_active", "equity_unavailable", "candidate_provider_error:X", None)

    def go(self, cs=(), cal=CAL, now=NOW):
        return [r["date"] for r in R.check_calendar(cal, self.START, now, cs)]

    def test_every_weekday_that_is_no_holiday_is_judged(self):
        self.assertEqual(self.go(), ["2027-01-19", "2027-01-20", "2027-01-21", "2027-01-22", "2027-01-25"])
        self.assertEqual(self.go(now=datetime(2027, 1, 25, 14, 29, tzinfo=UTC))[-1], "2027-01-22")
        self.assertEqual(self.go(cycles(dict(ROW, date="2027-01-18"), "no_candidate")), self.go())                             # before the start: not our question

    def test_a_wrong_closed_entry_cannot_hide_a_day_whatever_the_scans_say(self):
        """The reviewer's case (PR #49 at 508c7a7): a failed trading day, wrongly listed as closed, whose scans all stopped for technical reasons."""
        c = copy.deepcopy(CAL)
        c["closed"]["2027-01-21"] = "wrong entry"
        wrong = dict(ROW, date="2027-01-21")
        for cs in [cycles(wrong, r) for r in self.TECHNICAL] + [[], None, cycles(wrong)[:1], [dict(x, state="INTERRUPTED", outcome=None, reason=None) for x in cycles(wrong)]]:
            with self.assertRaisesRegex(ValueError, "2027-01-21"):
                self.go(cs, cal=c)

    def test_other_wrong_calendars(self):
        for change in (lambda c: c["closed"].pop("2027-02-15"), lambda c: c["early_close"].update({"2027-01-21": "13:00"}), lambda c: c["early_close"].pop("2027-11-26"), lambda c: c["early_close"].update({"2027-11-26": "14:00"}),
                       lambda c: c.update(close="13:00"), lambda c: c.update(open="10:30"), lambda c: c.update(first="2027-01-04"), lambda c: c.update(last="2027-12-30"), lambda c: c.update(last="2028-12-31")):
            c = copy.deepcopy(CAL)
            change(c)
            with self.assertRaises(ValueError):
                self.go(cal=c)

    def test_a_real_holiday_with_traces_of_an_open_market_stops_everything(self):
        """If the exchange opened on a day that its own rules call a holiday, the rules have changed: nothing may be judged."""
        now = datetime(2027, 2, 16, 23, 0, tzinfo=UTC)
        clean = self.go(now=now)
        self.assertNotIn("2027-02-15", clean)
        for r in ("d0_blocked:expired", "d1_blocked:market_closed", "d1_blocked:market_status_source_unavailable", "d1_error:X", "d0_error:X", "kill_switch_active", "kill_switch_error:X", "journal_needs_review", "unresolved_pending_submit", "maintenance_incomplete", "internal_error", None, ""):
            self.assertEqual(self.go(cycles(self.HOLIDAY, r), now=now), clean, r)
        for r in ("no_candidate", "max_open_trades", "quote_stale:90s", "quote_delayed", "risk:risk_refresh_block:x", "equity_unavailable", "broker_state_unavailable", "candidate_provider_error:X", "entry_drift:A:0.03", "a new reason"):
            with self.assertRaisesRegex(ValueError, "closed on 2027-02-15, but the market was open"):
                self.go(cycles(self.HOLIDAY, "d0_blocked:expired")[1:] + cycles(self.HOLIDAY, r)[:1], now=now)
        with self.assertRaisesRegex(ValueError, "but the market was open"):
            self.go(cycles(self.HOLIDAY, None, outcome="entry_submitted")[:1], now=now)

    def test_which_reasons_come_before_the_exchanges_clock(self):
        """Read from the loop's own source: everything that is checked after the gate "d1" proves that the clock said "open"."""
        src = (REPO / "bot/paper_loop_d2/scheduler.py").read_text()
        body = src[src.index("    def _entry(self"):]
        gate = body.index('(("d0", self.d0_gate), ("d1", self.d1_gate))')
        import re
        before = {x.split(":")[0] for x in re.findall(r'block\("([^"]+)"', body[:gate])}
        after = {x.split(":")[0] for x in re.findall(r'(?:block|reject|return)\(?\s*"([a-z_0-9]+)', body[gate + 200:])}
        self.assertEqual(before | {"d0_blocked", "d0_error", "d1_blocked", "d1_error", "internal_error"}, set(R.BEFORE_THE_CLOCK) - {"risk_halt", "risk_halt_unknown"})
        self.assertLess(body.index("self._stopped()"), gate)                                            # its two reasons come from risk_halt.look
        self.assertFalse(after & set(R.BEFORE_THE_CLOCK) - {"internal_error"}, after)
        self.assertGreater(len(after), 8)


class Machine:
    """A real git checkout and the answers of the three system programs."""
    def __init__(self, t: Path):
        self.t, self.repo, self.data, self.state = t, t / "repo", t / "repo/data", t / "state"
        self.data.mkdir(parents=True)
        self.state.mkdir()
        self.gateway = t / "ibc"
        self.gateway.mkdir()
        (self.gateway / "config.paper.ini").write_text("IbPassword=very-secret-value\n")
        (self.gateway / "start_ibgateway.sh").write_text("#!/bin/bash\n")
        self.units_dir = t / "units"
        self.units_dir.mkdir()
        for u in E.UNITS:
            (self.units_dir / u).write_text("[Unit]\nDescription=%s\n" % u)
        self.unit = {u: dict(Id=u, LoadState="loaded", FragmentPath=str(self.units_dir / u), DropInPaths="", NeedDaemonReload="no", UnitFileState="static", InvocationID="i1", NRestarts="0", ActiveEnterTimestampMonotonic="5") for u in E.UNITS}
        self.journal, self.logged, self.sessions, self.fail = ["something"], [], {}, ()
        (self.repo / "bot").mkdir()
        (self.repo / "bot/a.py").write_text("x = 1\n")
        (self.repo / "run.sh").write_text("echo\n")
        os.chmod(self.repo / "run.sh", 0o755)
        (self.repo / ".gitignore").write_text("data/\n.env\nvenv/\n*_backup.py\n")
        (self.repo / ".env").write_text("SECRET=very-secret-value\n")
        os.symlink("a.py", self.repo / "bot/link.py")
        self.git("init", "-q")
        self.git("add", ".gitignore", "bot", "run.sh")
        self.git("commit", "-q", "-m", "x")
        with contextlib.closing(sqlite3.connect(self.data / "signals.db")) as c, c:
            c.execute("CREATE TABLE portfolio_risk_state (key TEXT PRIMARY KEY, value TEXT)")
        self.policy = {"version": 1, "global": dict(auto_trading_enabled=True, auto_trading_enabled_until_utc="t1", max_auto_trading_capital=5.0, kill_switch=False),
                       "ibkr_paper": dict(auto_trading_enabled=True, auto_trading_enabled_until_utc="t1", kill_switch=False), "ibkr": dict(max_daily_loss=2000.0, kill_switch=False)}
        self.save()
        (self.data / "kill_switch.json").write_text('{"active": false}')

    def save(self):
        with contextlib.closing(sqlite3.connect(self.data / "signals.db")) as c, c:
            c.execute("INSERT OR REPLACE INTO portfolio_risk_state VALUES ('broker_allocation_policy', ?)", (json.dumps(self.policy),))

    def git(self, *a):
        subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(self.repo), *a], check=True, capture_output=True)

    def run(self, argv):
        if argv[0] in self.fail:
            raise subprocess.CalledProcessError(1, argv)
        if argv[0] == "git":
            return E.run(argv)
        if argv[0] == "systemctl":
            return "\n\n".join("\n".join("%s=%s" % x for x in self.unit[u].items()) for u in argv[4:]) + "\n"
        if argv[0] == "journalctl":
            if "json" in argv:
                a, z = (float(argv[argv.index(k) + 1][1:]) for k in ("--since", "--until"))
                return "".join(json.dumps({"MESSAGE": m, "__REALTIME_TIMESTAMP": str(int(t.timestamp() * 1e6))}) + "\n" for t, m in self.logged if a <= t.timestamp() <= z)
            return "\n".join(self.journal)
        if argv[:2] == ["loginctl", "list-sessions"]:
            return "".join("%s 0 root\n" % k for k in self.sessions)
        if argv[:2] == ["loginctl", "show-session"]:
            return "Service=%s\nState=%s\n" % self.sessions[argv[2]]
        raise AssertionError(argv)

    def take(self, now=A, key=b"k" * 32):
        return E.take(self.repo, self.data, self.state, now, key, now - 5 * MIN, True, self.run, self.gateway)

    def record(self, now, by_service=True):
        return E.record(self.repo, self.data, self.state, now, by_service, self.run, self.gateway)


class TheRecorder(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.m = Machine(Path(t.name))

    def test_a_clean_system_gives_the_same_digest_again(self):
        a, b = self.m.take(), self.m.take(A + 5 * MIN)
        self.assertRegex(a["setup"] or a["why"], r"^[0-9a-f]{64}$")
        self.assertEqual(a["setup"], b["setup"])
        self.assertEqual([k for k, v in a["operation"].items() if v is None], [])
        self.assertEqual(sorted(a["parts"]["settings"]), [".env", "config.paper.ini", "start_ibgateway.sh"])
        self.assertEqual(E.GATEWAY_DIR, Path("/opt/ibc"))

    def not_proven(self, why):
        r = self.m.take()
        self.assertIsNone(r["setup"])
        self.assertIn(why, r["why"])
        self.assertEqual(r["altered"], "are not those of the commit" in why or why not in ("packages", "not loaded", "not installed", "is missing", "cannot be read"))

    def test_every_way_to_change_the_program_is_seen(self):
        repo = self.m.repo
        f = repo / "bot/a.py"

        def undo():
            self.m.git("update-index", "--no-assume-unchanged", "bot/a.py")
            self.m.git("update-index", "--no-skip-worktree", "bot/a.py")
            self.m.git("reset", "-q", "--hard")
        f.write_text("x = 2\n")
        self.not_proven("1 file(s) are not those of the commit: bot/a.py")
        for flag in ("--assume-unchanged", "--skip-worktree"):                                                          # git status is silent now
            self.m.git("update-index", flag, "bot/a.py")
            self.assertEqual(subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True).stdout, "")
            self.not_proven("bot/a.py")
            undo()
            f.write_text("x = 2\n")
        self.m.git("add", "bot/a.py")
        self.not_proven("bot/a.py")                                                                                     # staged only
        undo()
        f.unlink()
        self.not_proven("bot/a.py")
        os.symlink("/dev/null", f)
        self.not_proven("bot/a.py")
        f.unlink()
        undo()
        os.chmod(repo / "run.sh", 0o644)
        self.not_proven("run.sh")
        undo()
        (repo / "bot/link.py").unlink()
        os.symlink("other.py", repo / "bot/link.py")
        self.not_proven("bot/link.py")
        undo()
        for extra in ("json.py", "bot/old_backup.py", "data/x.py", "bot/evil.so", "bot/a.pyc", "x.pth"):                   # also ignored ones: Python would import them
            (repo / extra).write_text("")
            self.not_proven(extra)
            (repo / extra).unlink()
        os.symlink("/tmp", repo / "requests")
        self.not_proven("requests")
        (repo / "requests").unlink()
        for fine in ("notes.txt", "data/x.csv"):
            (repo / fine).write_text("")
        (repo / "venv").mkdir()
        (repo / "venv/z.py").write_text("")
        first = self.m.take()["setup"]
        self.assertTrue(first)
        f.write_text("x = 3\n")
        self.m.git("add", "bot/a.py")
        self.m.git("commit", "-q", "-m", "y")
        self.assertNotIn(self.m.take()["setup"], (None, first))

    def test_every_setting_is_part_of_the_system_and_none_is_written_down(self):
        base = self.m.take()["setup"]
        seen = {base}
        (self.m.repo / ".env").write_text("SECRET=another\n")
        seen.add(self.m.take()["setup"])
        self.m.policy["ibkr"]["max_daily_loss"] = 2.0
        self.m.save()
        seen.add(self.m.take()["setup"])
        u = self.m.unit["algo-paper-loop.service"]
        Path(u["FragmentPath"]).write_text("[Unit]\nDescription=other\n")
        seen.add(self.m.take()["setup"])
        drop = self.m.units_dir / "x.conf"
        drop.write_text("[Service]\nEnvironment=A=1\n")
        u["DropInPaths"] = str(drop)
        seen.add(self.m.take()["setup"])
        drop.write_text("[Service]\nEnvironment=A=2\n")
        seen.add(self.m.take()["setup"])
        (self.m.gateway / "config.paper.ini").write_text("TradingMode=live\n")
        seen.add(self.m.take()["setup"])
        self.assertEqual(len(seen), 7)
        self.assertNotIn(None, seen)
        text = E.canonical(self.m.take()) + "".join(p.read_bytes().decode("latin1") for p in [self.m.data / "day_evidence.db"] if self.m.record(A))
        for secret in ("SECRET", "very-secret", "another"):
            self.assertNotIn(secret, text)
        import hashlib
        self.assertNotIn(hashlib.sha256((self.m.repo / ".env").read_bytes()).hexdigest(), text)                          # a plain digest of a short secret can be guessed
        self.assertNotEqual(self.m.take(key=b"1" * 32)["setup"], self.m.take(key=b"2" * 32)["setup"])

    def test_the_installed_packages_are_part_of_the_system(self):
        class D:
            def __init__(self, record, meta="m"):
                self.f = dict(RECORD=record, METADATA=meta)

            def read_text(self, n):
                return self.f[n]
        real, seen = E.metadata.distributions, []
        self.addCleanup(setattr, E.metadata, "distributions", real)
        for dists in ([D("a-1.0/x,sha256=1"), D("b")], [D("b"), D("a-1.0/x,sha256=1")], [D("a-1.1/x,sha256=1"), D("b")], [D("b")], [D("b"), D("a-1.0/x,sha256=2")], [D("b"), D(None, "a 1.0")]):
            E.metadata.distributions = lambda d=dists: iter(d)
            seen.append(self.m.take()["setup"])
        self.assertEqual((seen[0], len(set(seen)), None in seen), (seen[1], 5, False))
        for dists in ([], [D("b"), D(None, None)]):
            E.metadata.distributions = lambda d=dists: iter(d)
            self.not_proven("packages")

    def test_the_daily_authorisation_and_the_kill_switch_are_not_part_of_the_system(self):
        a = self.m.take()
        for lane in ("global", "ibkr_paper"):
            self.m.policy[lane].update(auto_trading_enabled=False, auto_trading_enabled_until_utc="t2", kill_switch=True)
        self.m.policy["ibkr"]["kill_switch"] = True
        self.m.save()
        b = self.m.take()
        self.assertEqual(a["setup"], b["setup"])
        self.assertEqual(sum(a["operation"]["policy"][k] != v for k, v in b["operation"]["policy"].items()), 7)
        seen = set()
        for on in (False, True):                                                                                         # LIVE is never "daily authorisation"
            self.m.policy["ibkr_live"] = dict(auto_trading_enabled=on)
            self.m.save()
            seen.add(self.m.take()["setup"])
        self.assertEqual(len(seen | {a["setup"], None}), 4)

    def test_units_that_are_not_what_they_seem(self):
        u = self.m.unit["algo-paper-loop.timer"]
        for k, v, why in (("NeedDaemonReload", "yes", "not loaded"), ("LoadState", "not-found", "not installed"), ("FragmentPath", "", "not installed"), ("FragmentPath", "/nowhere/x", "is missing"), ("DropInPaths", "/nowhere/y", "is missing"), ("Id", "other", "cannot be read")):
            old, u[k] = u[k], v
            self.not_proven(why)
            u[k] = old
        self.assertTrue(self.m.take()["setup"])

    def test_programs_that_fail(self):
        for prog, dead in (("systemctl", {"gateway", "timers"}), ("journalctl", {"logins"}), ("loginctl", {"sessions"}), ("git", set())):
            self.m.fail = (prog,)
            r = self.m.take()
            self.assertEqual({k for k, v in r["operation"].items() if v is None}, dead, prog)
            self.assertEqual(r["setup"] is None, prog in ("systemctl", "git"))
        self.m.fail = ()
        (self.m.data / "signals.db").unlink()
        (self.m.data / "kill_switch.json").unlink()
        r = self.m.take()
        self.assertEqual((r["setup"], r["operation"]["policy"], r["operation"]["kill_file"]), (None, None, None))
        self.assertFalse((self.m.data / "signals.db").exists())

    def test_logins_are_counted_without_names(self):
        self.m.logged = [(A - 6 * MIN, "Accepted publickey for root from 192.0.2.7 port 1"), (A - 4 * MIN, "Accepted publickey for root from 192.0.2.7 port 1"), (A - 3 * MIN, "Failed password for root from 192.0.2.8"),
                         (A - 2 * MIN, list(b"Accepted password for m\xff from 192.0.2.9"))]
        self.m.sessions = {"1": ("sshd", "active"), "2": ("cron", "active"), "3": ("sshd", "closing"), "4": ("login", "online"), "5": ("systemd-user", "active")}
        o = self.m.take()["operation"]
        self.assertEqual((o["logins"], o["sessions"]), ([(A - 4 * MIN).isoformat(), (A - 2 * MIN).isoformat()], 2))
        self.assertNotIn("192.0.2", json.dumps(o))
        self.m.journal = []                                                                                               # an empty system log proves nothing
        self.assertIsNone(self.m.take()["operation"]["logins"])
        self.m.sessions = {"6": ("", "active")}
        self.assertEqual(self.m.take()["operation"]["sessions"], 1)                                                       # unknown kind: counts

    def test_nothing_between_two_records_is_lost(self):
        self.m.record(A)
        self.m.logged = [(A + 2 * MIN, "Accepted publickey for x")]
        self.assertEqual(self.m.record(A + 60 * MIN)["operation"]["logins"], [(A + 2 * MIN).isoformat()])                   # a late record looks back to the last one
        self.assertEqual(self.m.record(A + 65 * MIN)["operation"]["logins"], [])
        with self.assertRaises(ValueError):
            self.m.record(A + 60 * MIN)                                                                                   # the clock went back: no record, but the old ones stay usable
        self.assertEqual(len(E.read(self.m.data / "day_evidence.db")[0]), 3)

    def test_the_chain(self):
        db = self.m.data / "day_evidence.db"
        self.assertIsNone(E.read(db))
        self.assertFalse(db.exists())
        for k in range(4):
            self.m.record(A + 5 * k * MIN)
        self.assertEqual(oct(db.stat().st_mode & 0o777), "0o600")
        recs, end = E.read(db)
        self.assertEqual((len(recs), len({r["setup"] for r in recs}), recs[0]["at"]), (4, 1, A))
        good = db.read_bytes()
        for sql in ("UPDATE day_evidence SET body=replace(body, 'b1', 'b2') || ' ' WHERE seq=2", "DELETE FROM day_evidence WHERE seq=2", "DELETE FROM day_evidence WHERE seq=1", "UPDATE day_evidence SET seq=9 WHERE seq=4", "UPDATE day_evidence SET chain='x' WHERE seq=4",
                    "UPDATE day_evidence SET body='{}' WHERE seq=4", "DROP TABLE day_evidence"):
            with contextlib.closing(sqlite3.connect(db)) as c, c:
                c.execute(sql)
            self.assertIsNone(E.read(db), sql)
            db.write_bytes(good)
        with contextlib.closing(sqlite3.connect(db)) as c, c:                                                             # one record replaced, its own hash made to fit
            first = c.execute("SELECT chain FROM day_evidence WHERE seq=1").fetchone()[0]
            body = c.execute("SELECT body FROM day_evidence WHERE seq=2").fetchone()[0].replace("b1", "b2") + " "
            c.execute("UPDATE day_evidence SET body=?, chain=? WHERE seq=2", (body, E.link(first, body)))
        self.assertIsNone(E.read(db))
        db.write_bytes(good)
        with contextlib.closing(sqlite3.connect(db)) as c, c:
            c.execute("DELETE FROM day_evidence WHERE seq=4")
        self.assertNotEqual(E.read(db)[1], end)                                                                           # cutting the end shows only against a published chain end
        db.write_bytes(b"not a database")
        self.assertIsNone(E.read(db))

    def test_the_program_on_this_machine(self):
        """The real program with the real system commands of this machine, which has no such services: it must say so and write nothing."""
        with tempfile.TemporaryDirectory() as t:
            p = subprocess.run([os.sys.executable, "-I", "-B", str(REPO / "tools/operations/day_evidence.py"), "show", "--data", t], capture_output=True, text=True, timeout=120)
            self.assertEqual((p.returncode, os.listdir(t)), (1, []), p.stderr)
            self.assertIn("SETUP NOT PROVEN", p.stdout)
            env = dict(os.environ, INVOCATION_ID="x")
            p = subprocess.run([os.sys.executable, "-I", "-B", str(REPO / "tools/operations/day_evidence.py"), "record", "--data", t], capture_output=True, text=True, timeout=120, env=env)
            self.assertEqual((p.returncode, E.read(Path(t) / "day_evidence.db")[0][0]["by_service"]), (1, True), p.stderr)


def risk_halt_reason():
    """The word the loop really writes for a stop, from its own code."""
    from bot.paper_loop_d2 import risk_halt
    with contextlib.closing(sqlite3.connect(":memory:")) as c:
        c.row_factory = sqlite3.Row
        c.executescript(risk_halt.SCHEMA + "CREATE TABLE paper_equity_snapshots (account, data_source, net_liquidation, currency, as_of_utc);")
        risk_halt.add(c, risk_halt.HALT, at_utc="t", account="a", data_source="simulated", why="w")
        return risk_halt.look(c, account="a", data_source="simulated", limit=0.1)["blocked"].split(":")[0]


class TheProgram(unittest.TestCase):
    """register -> three days of records -> judge, all through the real files."""
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.m = Machine(Path(t.name))
        self.data = self.m.data
        self.m.logged = [(datetime(2027, 1, 10, tzinfo=UTC), "Accepted publickey for x")]
        self.j = LoopJournal(str(self.data / "paper_lifecycles.db"))
        self.now = A
        self.mon = Monitor(str(self.data / "monitor_alarms.db"), clock=lambda: self.now)
        self.mon.evaluate([CheckResult("gateway", OK, CRITICAL, "fine")])
        self.before = datetime(2027, 1, 19, 13, 0, tzinfo=UTC)

    def go(self, *a, now=datetime(2027, 1, 21, 22, 30, tzinfo=UTC)):
        o = io.StringIO()
        with contextlib.redirect_stdout(o):
            rc = R.main([*a, "--data", str(self.data)], now=now, run=self.m.run)
        return rc, o.getvalue()

    def register(self):
        self.m.record(self.before)
        rc, o = self.go("register", "--start", "2027-01-19", now=self.before + MIN)
        self.assertEqual(rc, 0, o)
        return json.loads(o)

    def signed_limit(self, dollars, at="2027-01-19T12:00:00+00:00"):
        from bot.paper_loop_d2 import limits as L
        with contextlib.closing(sqlite3.connect(self.data / "signals.db")) as c, c:
            c.executescript(L.SCHEMA)
            c.execute("INSERT INTO risk_limit_changes (changed_at_utc, database, policy_before_sha256, before_json, after_json, approval_number, approval_text, approval_signature) VALUES (?,'d','none','{}',?,?,'','')",
                      (at, json.dumps({"ibkr.max_daily_loss": dollars}), "n" + at))

    def account_loss(self, day, worst=0.0, at="20:45", scope="ibkr_paper"):
        """What M14 has on record for the whole account (bot.risk_authority.ingest, with m14_drawdown.patch.txt)."""
        with contextlib.closing(sqlite3.connect(self.data / "signals.db")) as c, c:
            c.execute("CREATE TABLE IF NOT EXISTS daily_state_per_broker (date TEXT, broker_scope TEXT, lifecycle_json TEXT, PRIMARY KEY (date, broker_scope))")
            c.execute("INSERT OR REPLACE INTO daily_state_per_broker VALUES (?,?,?)", (day, scope, json.dumps({"worst_daily_loss_usd": worst, "worst_daily_loss_as_of_utc": "%sT%s:10+00:00" % (day, at)})))

    def live(self, change=lambda t: None):
        self.signed_limit(1000.0, at="2027-01-18T12:00:00+00:00")
        for day in (19, 20, 21):
            self.account_loss("2027-01-%d" % day)
        for r in C.sessions(CAL, date(2027, 1, 19), date(2027, 1, 21)):
            for c in cycles(r):
                at = datetime.fromisoformat(c["cycle_key"][5:-1] + ":07+00:00")
                self.assertTrue(self.j.begin_cycle(c["cycle_key"], 1, at))
                self.j.finish_cycle(c["cycle_key"], "no_entry", "no_candidate", {}, at)
        t = self.before + 15 * MIN
        while t <= datetime(2027, 1, 21, 21, 15, tzinfo=UTC):
            change(t)
            self.m.record(t)
            t += 15 * MIN

    def test_three_days(self):
        reg = self.register()
        self.live()
        with contextlib.closing(sqlite3.connect(self.data / "paper_lifecycles.db")) as c, c:
            c.execute("INSERT INTO loop_orders (client_ref, cycle_key, symbol, direction, qty, state, data_source, planned_at_utc, updated_at_utc, entry_fill_price, exit_fill_price, exit_filled_at_utc, entry_filled_at_utc, entry_fees, exit_fees)"
                      " VALUES ('r','k','A','long',1,'CLOSED','ibkr_paper','x','x',10.0,9.0,'2027-01-20T16:00:00+00:00','2027-01-20T15:00:00+00:00',1.0,1.0)")
        self.signed_limit(100.0)
        before = {p: p.read_bytes() for p in self.data.iterdir()}
        rc, o = self.go("judge")
        self.assertEqual((rc, o.count("  QUALIFIES         unattended\n")), (1, 3), o)
        self.assertIn("qualifying days: 3 of 20; unattended days in a row: 3 now, longest 3 of 10; completed trades: 1 of at least 5. NOT YET", o)
        self.assertIn("profit question: 1 of 200 trades entered", o)
        self.assertIn("registration %s, first day 2027-01-19" % reg["digest"], o)
        self.assertIn("end of the evidence chain: %s" % E.read(self.data / "day_evidence.db")[1], o)
        self.assertEqual({p: p.read_bytes() for p in self.data.iterdir()}, before)                                         # read-only
        self.now = datetime(2027, 1, 20, 15, 0, tzinfo=UTC)
        self.mon.evaluate([CheckResult("gateway", ALARM, CRITICAL, "down"), CheckResult("disk_space", ALARM, WARN, "x")])
        o = self.go("judge")[1]
        self.assertRegex(o, r"2027-01-20  DOES NOT QUALIFY  critical alarm: gateway\n2027-01-21  DOES NOT QUALIFY  critical alarm")
        s = daily.counts(self.data, datetime(2027, 1, 21, 22, 30, tzinfo=UTC))
        self.assertIn("qualifying days: 1 of 20", s)
        for name, why in (("paper_lifecycles.db", "journal"), ("monitor_alarms.db", "alarms"), ("day_evidence.db", "evidence")):
            old = (self.data / name).read_bytes()
            (self.data / name).unlink()
            rc, o = self.go("judge")
            self.assertEqual((rc, "  QUALIFIES" in o, why in o, (self.data / name).exists()), (1, False, True, False), o)
            (self.data / name).write_bytes(old)

    def test_a_permanent_stop_in_the_middle(self):
        """R56-8: only the journal's own record says it here; the scans of the day look normal."""
        from bot.paper_loop_d2 import risk_halt
        self.assertEqual(self.register()["stopped"], [risk_halt_reason(), "drawdown_throttle_hit"])
        self.live()
        with self.j._tx() as c:
            risk_halt.add(c, risk_halt.HALT, at_utc="2027-01-20T16:00:07+00:00", account="DU1", data_source="ibkr_paper", why="drawdown_0.1000")
        o = self.go("judge")[1]
        self.assertRegex(o, r"2027-01-19  QUALIFIES         unattended\n2027-01-20  DOES NOT QUALIFY  trading was stopped by a permanent risk limit\n2027-01-21  DOES NOT QUALIFY  trading was stopped by a permanent risk limit")
        self.assertIn("qualifying days: 0 of 20; unattended days in a row: 0 now, longest 0 of 10", o)                                     # and none until the operator has ended it
        with self.j._tx() as c:
            c.execute("DROP TABLE loop_risk_events")
        self.assertIn("the record of permanent stops cannot be read", self.go("judge")[1])

    def test_a_change_and_a_visit_in_the_middle(self):
        self.register()

        def change(t):
            if t == datetime(2027, 1, 20, 3, 0, tzinfo=UTC):
                (self.m.repo / ".env").write_text("SECRET=another\n")
            if t == datetime(2027, 1, 20, 4, 0, tzinfo=UTC):
                (self.m.repo / ".env").write_text("SECRET=very-secret-value\n")                                            # changed back before anybody looked
            if t == datetime(2027, 1, 21, 16, 0, tzinfo=UTC):
                self.m.logged.append((t - MIN, "Accepted publickey for x"))
        self.live(change)
        o = self.go("judge")[1]
        self.assertRegex(o, r"2027-01-19  QUALIFIES         unattended\n2027-01-20  DOES NOT QUALIFY  the system was changed\n2027-01-21  QUALIFIES         attended: somebody was logged in")
        self.assertIn("qualifying days: 1 of 20; unattended days in a row: 0 now, longest 0 of 10; completed trades: 0", o)

    def test_the_registration_covers_every_number_and_is_checked_again(self):
        parts = dict(commit="c")
        base = R.registration(RULE, P.Plan(), parts, CAL_DIGEST, date(2027, 1, 19))
        seen = {base["digest"], R.registration(RULE, P.Plan(), dict(commit="d"), CAL_DIGEST, date(2027, 1, 19))["digest"], R.registration(RULE, P.Plan(), parts, "x", date(2027, 1, 19))["digest"],
                R.registration(RULE, P.Plan(), parts, CAL_DIGEST, date(2027, 1, 20))["digest"]}
        from dataclasses import replace
        for k, v in vars(RULE).items():
            seen.add(R.registration(replace(RULE, **{k: v + 1}), P.Plan(), parts, CAL_DIGEST, date(2027, 1, 19))["digest"])
        for k, v in vars(P.Plan()).items():
            seen.add(R.registration(RULE, replace(P.Plan(), **{k: v + 1}), parts, CAL_DIGEST, date(2027, 1, 19))["digest"])
        self.assertEqual(len(seen), 4 + len(vars(RULE)) + len(vars(P.Plan())))
        self.assertEqual(base["before_the_clock"], list(R.BEFORE_THE_CLOCK))
        self.register()
        f = self.data / R.REGISTRATION
        self.assertEqual(oct(f.stat().st_mode & 0o777), "0o600")
        good = f.read_text()
        for a, b in (('"max_missing_slots": 1', '"max_missing_slots": 9'), ('"first_day": "2027-01-19"', '"first_day": "2027-01-20"'), ('"commit": "', '"commit": "0'), ('"trades": 200', '"trades": 20')):
            self.assertIn(a, good)
            f.write_text(good.replace(a, b))
            rc, o = self.go("judge")
            self.assertEqual((rc, "altered" in o), (2, True), o)
            self.assertIn("UNKNOWN (the registration", daily.counts(self.data, A))
        f.unlink()
        self.assertEqual((self.go("judge")[0], daily.counts(self.data, A)), (2, ""))

    def test_a_registration_that_would_prove_nothing_is_refused(self):
        t = self.before

        def no(why, start="2027-01-19", now=t + MIN):
            rc, o = self.go("register", "--start", start, now=now)
            self.assertEqual((rc, why in o, (self.data / R.REGISTRATION).exists()), (2, True, False), o)
        no("no fresh record")
        self.m.record(t - 30 * MIN)
        no("no fresh record")
        self.m.record(t - 5 * MIN, by_service=False)
        no("no fresh record")
        (self.m.repo / "x.py").write_text("")
        self.m.record(t - 4 * MIN)
        no("not proven: 1 file(s)")
        (self.m.repo / "x.py").unlink()
        self.m.fail = ("loginctl",)
        self.m.record(t - 3 * MIN)
        self.m.fail = ()
        no("cannot be read: sessions")
        self.m.record(t)
        logged, self.m.logged = self.m.logged, []
        no("the login log proves nothing")
        self.m.logged = logged
        no("must be a trading day", start="2027-01-18")
        no("must be a trading day", start="2027-01-23")
        no("calendar ends too early", start="2027-11-01")
        no("COULD NOT", start="soon")
        self.m.record(datetime(2027, 1, 19, 14, 29, tzinfo=UTC))
        no("must be a trading day that has not begun", now=datetime(2027, 1, 19, 14, 30, tzinfo=UTC))
        self.assertEqual(self.go("register", "--start", "2027-01-20", now=datetime(2027, 1, 19, 14, 30, tzinfo=UTC))[0], 0)
        self.assertEqual(self.go("register", "--start", "2027-01-21", now=datetime(2027, 1, 19, 14, 30, tzinfo=UTC)), (2, "REFUSED: a registration exists already\n"))

    def test_a_trade_that_needs_review(self):
        self.register()
        with contextlib.closing(sqlite3.connect(self.data / "paper_lifecycles.db")) as c, c:
            c.execute("INSERT INTO loop_orders (client_ref, cycle_key, symbol, direction, qty, state, data_source, planned_at_utc, updated_at_utc) VALUES ('r','k','A','long',1,'NEEDS_REVIEW','ibkr_paper','x','x')")
        self.assertIn("NOT YET: trades that need review", self.go("judge")[1])

    def test_a_failed_day_cannot_be_hidden_through_the_program(self):
        """Three days, the second fails for technical reasons only. A calendar that calls it closed must stop the count, not improve it."""
        self.register()
        self.live()
        with contextlib.closing(sqlite3.connect(self.data / "paper_lifecycles.db")) as c, c:
            c.execute("UPDATE loop_cycles SET reason='d0_blocked:expired' WHERE cycle_key LIKE 'slot:2027-01-20%'")
        rc, o = self.go("judge")
        self.assertRegex(o, r"2027-01-20  DOES NOT QUALIFY  26 scans could not trade \(d0_blocked\)")
        self.assertIn("qualifying days: 2 of 20; unattended days in a row: 1 now, longest 1 of 10", o)
        (self.data / "unscheduled_closures.json").write_text(json.dumps([dict(date="2027-01-20", reason="x", source="https://www.nyse.com/x")]))     # nobody can declare a day closed afterwards
        self.assertEqual(self.go("judge")[1], o)

    def test_a_wrong_calendar_cannot_even_be_registered(self):
        wrong = self.m.t / "wrong.json"
        wrong.write_text(C.FILE.read_text().replace('"closed": {', '"closed": {"2027-01-20": "wrong entry",'))
        self.m.record(self.before)
        real = C.load
        self.addCleanup(setattr, C, "load", real)
        C.load = lambda path=wrong: real(path)
        rc, o = self.go("register", "--start", "2027-01-19", now=self.before + MIN)
        self.assertEqual((rc, "2027-01-20" in o or "not proven" in o, (self.data / R.REGISTRATION).exists()), (2, True, False), o)

    def test_no_broker_no_network(self):
        for f in ("day_rule", "day_evidence", "market_calendar", "result_plan"):
            src = (REPO / ("tools/operations/%s.py" % f)).read_text()
            names = {a.name for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Import) for a in n.names} | {n.module for n in ast.walk(ast.parse(src)) if isinstance(n, ast.ImportFrom)}
            self.assertFalse(names & {"socket", "requests", "urllib", "urllib.request", "http.client", "ib_insync"} or any(n.startswith("bot") for n in names - ({"bot.paper_loop_d2"} if f == "day_rule" else set())), names)
        src = (REPO / "tools/operations/day_evidence.py").read_text()
        self.assertEqual(sorted({a.elts[0].value for a in ast.walk(ast.parse(src)) if isinstance(a, ast.List) and a.elts and isinstance(a.elts[0], ast.Constant) and a.elts[0].value in ("git", "systemctl", "journalctl", "loginctl", "ssh", "curl", "rm")}),
                         ["git", "journalctl", "loginctl", "systemctl"])
        self.assertNotRegex(src, r'"(start|stop|restart|enable|disable|daemon-reload|kill|checkout|reset|clean|fetch|pull)"')


def order(k, r, when, entry=100.0, stop=96.0, **kw):
    """One closed trade with a gross result of r times the risk."""
    return dict(dict(client_ref="t%04d" % k, state="CLOSED", direction="long", qty=1, entry_fill_price=entry, stop_loss=stop, exit_fill_price=entry + r * (entry - stop), entry_filled_at_utc=when.isoformat(),
                     entry_fees=1.0, exit_fees=1.0), **kw)


class TheProfitQuestion(unittest.TestCase):
    PLAN, OPEN, NOW = P.Plan(), datetime(2027, 1, 19, 14, 30, tzinfo=UTC), datetime(2027, 12, 1, tzinfo=UTC)

    def trades(self, n=200, good=0.55, seed=1, win=1.5, per_week=12, **kw):
        g = random.Random(seed)
        return [order(k, win if g.random() < good else -1.0, self.OPEN + timedelta(days=7 * (k // per_week), hours=k % per_week), **kw) for k in range(n)]

    def ask(self, orders, now=NOW):
        return P.evaluate(orders, self.PLAN, self.OPEN, now)

    def test_costs_are_those_of_a_normal_position_not_of_one_share(self):
        """One share of $100: the broker takes 1% per order. With a stop 4% away that alone is half of the risk."""
        r = P.trade_r(order(1, 1.0, self.OPEN), self.PLAN)
        self.assertAlmostEqual(r["gross"], 1.0)
        self.assertAlmostEqual(r["observed"], 1.0 - 2.0 / 4.0)
        self.assertAlmostEqual(r["modelled"], 1.0 - ((0.02 + 0.05) + (0.02 + 0.052)) / 4.0)                                     # 50 shares, $1 per order, 0.05% slippage
        self.assertAlmostEqual(P.order_cost(5.0, 1000, self.PLAN), 0.005 + 0.0025)
        self.assertAlmostEqual(P.order_cost(100.0, 1, self.PLAN), 1.0 + 0.05)
        self.assertAlmostEqual(P.order_cost(10.0, 1, self.PLAN), 0.10 + 0.005)                                              # at most 1% of the value
        s = P.trade_r(order(1, 0, self.OPEN, entry=100, stop=104, exit_fill_price=96, direction="short"), self.PLAN)
        self.assertAlmostEqual(s["gross"], 1.0)

    def test_what_is_no_provable_result(self):
        g = order(1, 1.0, self.OPEN)
        for bad in (dict(state="OPEN"), dict(state="NEEDS_REVIEW"), dict(exit_fill_price=None), dict(stop_loss=None), dict(stop_loss=100.0), dict(stop_loss=101.0), dict(direction="?"), dict(qty=0), dict(exit_fill_price=float("nan")), dict(entry_fill_price=-1)):
            self.assertIsNone(P.trade_r(dict(g, **bad), self.PLAN), bad)
        self.assertNotIn("observed", P.trade_r(dict(g, exit_fees=None), self.PLAN))

    def test_no_interim_result(self):
        t = self.trades()
        for orders, said in ((t[:199], "199 of 200 trades entered"), (t[:-1] + [dict(t[-1], state="OPEN", exit_fill_price=None)], "1 of the 200 trades are not settled")):
            r = self.ask(orders, now=self.OPEN + timedelta(days=7 * 16 + 5))
            self.assertEqual(r, dict(status="NOT YET", text=said))
        self.assertEqual(self.ask(None)["status"], "UNKNOWN")
        self.assertEqual(self.ask(t[:-1] + [dict(t[-1], entry_filled_at_utc="yesterday")])["status"], "UNKNOWN")

    def test_the_first_200_entered_and_no_others(self):
        t = self.trades()
        base = self.ask(t)
        late = [order(900 + k, 5.0, self.OPEN + timedelta(days=200)) for k in range(50)]
        early = [order(800, 5.0, self.OPEN - timedelta(seconds=1))]
        never = [dict(order(801, 0, self.OPEN), entry_filled_at_utc=None, state="REJECTED")]
        mixed = late + t[::-1] + early + never
        self.assertEqual(self.ask(mixed), base)
        open_one = dict(t[5], state="OPEN", exit_fill_price=None)                                                           # cannot be replaced by a later winner
        r = self.ask(late + t[:5] + [open_one] + t[6:])
        self.assertEqual((r["unclear"], r["status"] in P.FINAL[:2]), (1, True))

    def test_the_answer(self):
        yes, no, zero = self.ask(self.trades(good=0.60)), self.ask(self.trades(good=0.42)), self.ask(self.trades(good=0.20))
        self.assertEqual((yes["status"], no["status"], zero["status"]), (P.ABOVE, P.NOT_SHOWN, P.NOT_SHOWN))
        self.assertGreater(yes["modelled"]["lower"], 0)
        self.assertLess(yes["observed"]["mean_r"], yes["modelled"]["mean"])                                                                   # one share hides the result
        t = self.trades(good=0.60)
        for n, status in ((10, None), (11, "NO ANSWER")):
            r = self.ask([dict(x, state="NEEDS_REVIEW") if k < n else x for k, x in enumerate(t)])
            self.assertEqual(r["status"] if status else r["unclear"], status or 10)
        worse = self.ask([dict(x, state="NEEDS_REVIEW") if k < 10 else x for k, x in enumerate(t)])
        rest = [P.trade_r(x, self.PLAN)["modelled"] for x in t[10:]]
        self.assertAlmostEqual(worse["modelled"]["mean"], (sum(rest) - 1.5 * 10) / 200)
        self.assertAlmostEqual(yes["modelled"]["mean"], sum(P.trade_r(x, self.PLAN)["modelled"] for x in t) / 200)
        self.assertLess(yes["modelled"]["mean"], yes["before_costs"])
        self.assertEqual(self.ask(self.trades(per_week=20))["status"], "NO ANSWER")                                          # 10 weeks

    def test_modelled_and_observed_costs_are_never_mixed(self):
        """The answer may not be read as a result of $5,000 orders: none was placed."""
        self.assertNotIn("YES", " ".join(P.FINAL))
        t = [dict(x, entry_ref_price=x["entry_fill_price"] / 1.001) for x in self.trades(good=0.60)]
        r = self.ask(t)
        self.assertEqual(r["status"], "ABOVE ZERO (MODELLED COSTS)")
        self.assertIn("with MODELLED costs of a 5000 dollar order. No such order was placed", r["text"])
        self.assertRegex(r["details"][0], r"^observed with one share, all fees as charged: average -?0\.\d{3} R \(200 of 200 trades, fees \$400\.00 in total\)$")
        self.assertEqual(r["details"][1], "observed entry price against the price at the decision: 0.100% worse (200 trades)")
        self.assertEqual(r["details"][2], "not measured: fills and market impact at 5000 dollars")
        self.assertEqual((r["observed"]["fees_usd"], r["observed"]["trades_with_fees"]), (400.0, 200))
        for changed in ([dict(x, entry_fees=50.0) for x in t], [dict(x, entry_ref_price=50.0) for x in t]):                    # observed costs never enter the modelled number
            self.assertEqual(self.ask(changed)["modelled"], r["modelled"])
        u = self.ask([dict(x, exit_fees=None, entry_ref_price=None) for x in t])
        self.assertEqual((u["modelled"], u["observed"]["mean_r"], u["observed"]["fees_usd"], u["observed"]["entry_worse_by"]), (r["modelled"], None, None, None))
        self.assertIn("unknown (0 of 200 trades, fees unknown", u["details"][0])                                              # never zero
        part = self.ask([dict(x, exit_fees=None) if k < 50 else x for k, x in enumerate(t)])
        self.assertIn("(150 of 200 trades", part["details"][0])
        s = P.trade_r(order(1, 0, self.OPEN, entry=100, stop=104, exit_fill_price=96, direction="short", entry_ref_price=101.0), self.PLAN)
        self.assertGreater(s["entry_worse_by"], 0)                                                                             # a short sold too cheaply

    def test_trades_of_one_week_are_not_independent(self):
        import numpy as np
        from scipy import stats
        v = [0.1, 0.5, -0.2, 0.9, 0.3, -0.4]
        r = P.lower_limit(v, range(6), 0.95)
        self.assertAlmostEqual(r["lower"], float(np.mean(v) - stats.t.ppf(0.95, 5) * stats.sem(v)))
        together = P.lower_limit([1.0] * 10 + [-0.5] * 10 + [0.8] * 10 + [-0.4] * 10, [0] * 10 + [1] * 10 + [2] * 10 + [3] * 10, 0.95)
        apart = P.lower_limit([1.0] * 10 + [-0.5] * 10 + [0.8] * 10 + [-0.4] * 10, range(40), 0.95)
        self.assertGreater(together["se"], 3 * apart["se"])
        opposite = P.lower_limit([1.0, -1.0] * 20, [k // 2 for k in range(40)], 0.95)
        self.assertGreater(opposite["se"], 0.1)                                                                              # a lucky pattern never makes the error smaller
        with self.assertRaises(ValueError):
            P.lower_limit([1.0, 2.0], [1, 1], 0.95)

    def test_how_often_it_is_wrong(self):
        """No real advantage, results like -1 R or +1.5 R, and weeks in which everything moves together: "yes" at most about 1 time in 20."""
        import numpy as np
        g, hits = np.random.default_rng(7), 0
        weeks = [k // 12 for k in range(200)]
        for _ in range(1500):
            p = np.clip(0.4 + 0.12 * g.standard_normal(17), 0.02, 0.98)
            v = np.where(g.random(200) < p[weeks], 1.5, -1.0)
            hits += P.lower_limit(v.tolist(), weeks, 0.95)["lower"] > 0
        self.assertLess(hits / 1500, 0.07)
        self.assertGreater(hits / 1500, 0.015)

    def test_one_answer_only(self):
        with tempfile.TemporaryDirectory() as t:
            f, d = Path(t) / "r.json", "d" * 64
            self.assertEqual(P.answer_once(dict(status="NOT YET", text="x"), d, f, self.NOW)["status"], "NOT YET")
            self.assertFalse(f.exists())
            first = P.answer_once(self.ask(self.trades(good=0.42)), d, f, self.NOW)
            self.assertEqual(P.answer_once(self.ask(self.trades(good=0.9)), d, f, self.NOW), first)
            self.assertEqual(first["status"], "NOT SHOWN")
            with self.assertRaises(ValueError):
                P.answer_once(first, "e" * 64, f, self.NOW)

    def test_it_fits_the_research_ledger_which_allows_one_evaluation(self):
        from research.integrity import paper_question as Q
        from research.integrity import prereg as I
        from research.integrity.ledger import Hypothesis, Ledger, LedgerError
        reg = R.registration(RULE, P.Plan(), dict(commit="c"), CAL_DIGEST, date(2027, 1, 19))
        led = Ledger()
        h = led.register_hypothesis(Hypothesis(Q.FAMILY, "s", "m", "f", "e", "a"))
        p = Q.preregistration(reg, self.OPEN, h)
        self.assertEqual((p.min_effective_n, p.threshold, p.spec_digest, "commit c" in p.analysis_plan, '"order_usd": 5000.0' in p.analysis_plan), (200, 0.0, reg["digest"], True, True))
        self.assertNotEqual(p.digest, Q.preregistration(R.registration(RULE, P.Plan(trades=201), dict(commit="c"), CAL_DIGEST, date(2027, 1, 19)), self.OPEN, h).digest)
        with self.assertRaises(ValueError):
            Q.preregistration(reg, self.OPEN.replace(tzinfo=None))
        d = I.register(led, p)
        kw = dict(value=0.1, effective_n=200, data_first_ts_utc=self.OPEN.isoformat(), data_digest="x")
        self.assertFalse(I.evaluate_once(led, d, **kw).passed)                                                                # without an independent time stamp it can never pass
        with self.assertRaises(LedgerError):
            I.evaluate_once(led, d, **kw)


if __name__ == "__main__":
    unittest.main()
