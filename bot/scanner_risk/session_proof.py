"""bot/scanner_risk/session_proof.py — M22 C01 (IP-7): which program and which gateway session sent an order, and are both gone? NOT CONNECTED.

``identify``  is asked by the claim itself, in the sending program, before anything is sent. It writes down facts of the operating system:
              machine, start of the machine, process number AND start of the process, and systemd's number of the running gateway session.
``ended``     is asked at a release, much later and by another program. It MEASURES that this process and this gateway session no longer
              exist. Nobody can state it. Whatever cannot be measured counts as still running.
Limits: a program that sends through a child process would have to be identified there; the scanner does not. Whoever controls the
server as root can deceive every program on it.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from typing import Any, Dict, Tuple

GATEWAY = {"ibkr_paper": "ibgateway.service"}           # for every other scope there is no rule, so nothing can be proven and nothing is released
SETTLED_SEC = 60.0                                      # a gateway that has just started does not show every order yet


class NotProven(ValueError):
    """The message is one of this file's own texts."""


def _text(path: str) -> str:
    try:
        with open(path, encoding="ascii", errors="replace") as f:
            return f.read()
    except FileNotFoundError:
        raise
    except OSError:
        raise NotProven("the operating system does not answer") from None


def _machine() -> str:
    """This installation. Hashed, because the plain number is not meant to be passed on."""
    try:
        v = _text("/etc/machine-id").strip()
    except FileNotFoundError:
        v = ""
    if not re.fullmatch(r"[0-9a-f]{32}", v):
        raise NotProven("this machine has no number")
    return hashlib.sha256(b"algo-trader " + v.encode()).hexdigest()[:32]


def _boot() -> str:
    try:
        v = _text("/proc/sys/kernel/random/boot_id").strip()
    except FileNotFoundError:
        v = ""
    if not re.fullmatch(r"[0-9a-f-]{36}", v):
        raise NotProven("the start of this machine is not known")
    return v


def _space() -> str:
    """Process numbers mean something only within the same space (a container has its own)."""
    try:
        return os.readlink("/proc/self/ns/pid")
    except OSError:
        raise NotProven("the space of the process numbers is not known") from None


def _started(pid: int) -> str:
    """When this process started, in ticks since the start of the machine. FileNotFoundError = there is no such process."""
    fields = _text("/proc/%d/stat" % pid).rpartition(")")[2].split()
    if len(fields) < 20 or not fields[19].isdigit():
        raise NotProven("the start of the process is not known")
    return fields[19]


def _gateway(scope: str) -> Tuple[str, float]:
    """(number of the running gateway session, seconds since it started)"""
    try:
        r = subprocess.run(["systemctl", "show", GATEWAY[scope], "--property=InvocationID", "--property=ActiveState", "--property=ActiveEnterTimestampMonotonic"],
                           capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError):
        raise NotProven("systemd does not answer") from None
    got = dict(line.split("=", 1) for line in r.stdout.splitlines() if "=" in line)
    number, since = got.get("InvocationID", ""), got.get("ActiveEnterTimestampMonotonic", "")
    if r.returncode != 0 or got.get("ActiveState") != "active" or not re.fullmatch(r"[0-9a-f]{32}", number) or not re.fullmatch(r"[1-9][0-9]*", since):
        raise NotProven("the gateway is not running as a service")
    return number, time.clock_gettime(time.CLOCK_MONOTONIC) - int(since) / 1e6


def identify(scope: str) -> str:
    """This process and the gateway session it uses now. Without a gateway of its own a scope gets none, and can then never be released."""
    pid = os.getpid()
    return json.dumps(dict(machine=_machine(), boot=_boot(), space=_space(), pid=pid, started=_started(pid), gateway=_gateway(scope)[0] if scope in GATEWAY else None), sort_keys=True)


def ended(sender: Any, scope: str) -> str:
    """Returns the number of the PRESENT gateway session if process and gateway session of the sender are both gone. Otherwise ``NotProven``."""
    if scope not in GATEWAY:
        raise NotProven("there is no rule for this broker")
    try:
        s: Dict[str, Any] = json.loads(sender)
        machine, boot, space, pid, started, gateway = (s[k] for k in ("machine", "boot", "space", "pid", "started", "gateway"))
    except (TypeError, ValueError, KeyError):
        raise NotProven("the sender was not written down") from None
    if type(pid) is not int or pid < 1 or not all(isinstance(t, str) and t for t in (machine, boot, space, started, gateway)):
        raise NotProven("the sender was not written down")
    if machine != _machine():
        raise NotProven("the order was sent by another machine")
    if boot == _boot():                                 # otherwise the machine was started again, and no process of then exists
        if space != _space():
            raise NotProven("the sender cannot be looked for from here")
        try:
            if _started(pid) == started:
                raise NotProven("the program that sent the order is still running")
        except (FileNotFoundError, ProcessLookupError):
            pass
    number, seconds = _gateway(scope)
    if number == gateway:
        raise NotProven("the gateway session that carried the order is still running")
    if not seconds >= SETTLED_SEC:
        raise NotProven("the new gateway session is too young")
    return number


__all__ = ["GATEWAY", "NotProven", "ended", "identify"]
