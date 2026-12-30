"""M21 A14 — disk space, and age and completeness of the backups, as monitoring checks (pure functions, no I/O)."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, List, Mapping, Optional

from bot.monitoring.checks import ALARM, CRITICAL, MAX_CLOCK_LEAD, OK, UNKNOWN, WARN, CheckResult, _parse

GIB = 1024 ** 3
DISK_WARN, DISK_CRITICAL = 5 * GIB, 2 * GIB
BACKUP_WARN, BACKUP_CRITICAL = timedelta(hours=26), timedelta(hours=50)     # one or two daily backups missed


def check_disk(free_bytes: Optional[int]) -> CheckResult:
    if not isinstance(free_bytes, int) or isinstance(free_bytes, bool) or free_bytes < 0:
        return CheckResult("disk_space", UNKNOWN, CRITICAL, "free disk space could not be read")
    text = "%.1f GiB free" % (free_bytes / GIB)
    if free_bytes < DISK_CRITICAL:
        return CheckResult("disk_space", ALARM, CRITICAL, text)
    if free_bytes < DISK_WARN:
        return CheckResult("disk_space", ALARM, WARN, text)
    return CheckResult("disk_space", OK, WARN, text)


def check_backups(state: Optional[Mapping[str, Any]], now: datetime) -> List[CheckResult]:
    """``state``: tools.operations.backup.status(), or None if the folder could not be read. Two separate questions:
      backup_complete  has the NEWEST backup lost anything that the earlier ones held?
      backup_age       how old is the newest COMPLETE backup?"""
    state = state or {}
    missing, found = state.get("missing"), state.get("found") is True
    if isinstance(missing, Mapping) and found:
        lost = "; ".join("%s: %s" % x for x in sorted(missing.items()))
        whole = CheckResult("backup_complete", ALARM if lost else OK, CRITICAL, "INCOMPLETE: %s" % lost if lost else "nothing is missing from the newest backup")
    else:
        whole = CheckResult("backup_complete", UNKNOWN, CRITICAL, "the newest backup's record or files cannot be read" if found else "no finished backup found")
    t = _parse(state.get("complete_utc"))

    def age(status: str, severity: str, text: str) -> List[CheckResult]:
        return [whole, CheckResult("backup_age", status, severity, text)]
    if t is None:
        return age(UNKNOWN, WARN, "no complete backup found")
    if t - now > MAX_CLOCK_LEAD:
        return age(UNKNOWN, WARN, "the newest complete backup is dated in the future")
    text = "newest complete backup %.1f h old" % ((now - t).total_seconds() / 3600)
    if now - t > BACKUP_CRITICAL:
        return age(ALARM, CRITICAL, text)
    if now - t > BACKUP_WARN:
        return age(ALARM, WARN, text)
    return age(OK, WARN, text)


__all__ = ["check_disk", "check_backups", "DISK_WARN", "DISK_CRITICAL", "BACKUP_WARN", "BACKUP_CRITICAL"]
