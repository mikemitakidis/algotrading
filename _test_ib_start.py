"""TEST-ONLY: the start of an IBKR session for invented gateways (bot/ib_session.py). ``silent``: the requests that get no answer."""
from __future__ import annotations


class Answer:
    def __init__(self, given):
        self.given = given

    def done(self):
        return self.given

    def cancelled(self):
        return False

    def exception(self):
        return None


class Start:
    """Mixed into an invented IB. Its ``connect`` calls ``start()``, as the library's asks for the two lists."""
    silent = ()

    def reqPositionsAsync(self):
        return Answer("positions" not in self.silent)

    def reqAccountUpdatesAsync(self, account=""):
        return Answer("account" not in self.silent)

    def start(self):
        self.reqPositionsAsync()
        self.reqAccountUpdatesAsync("")


def opened(ib):
    """A session that somebody else has opened and watched, as the program of the order loop does."""
    from bot.ib_session import StartWatch
    StartWatch(ib)
    ib.start()
    return ib


def answer_start(mock_ib, silent=()):
    """For a Mock in place of the IB: its ``connect`` asks for the two lists, as the library's does."""
    s = Start()
    s.silent = silent
    mock_ib.reqPositionsAsync, mock_ib.reqAccountUpdatesAsync = s.reqPositionsAsync, s.reqAccountUpdatesAsync
    mock_ib.connect.side_effect = lambda *a, **k: Start.start(mock_ib)
