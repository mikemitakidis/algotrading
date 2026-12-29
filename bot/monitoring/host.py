"""M21 A14 — disk space and backup age as monitoring checks (pure functions, no I/O)."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Optional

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


def check_backup(newest_created_utc: Any, now: datetime) -> CheckResult:
    """``newest_created_utc``: the time in the newest finished backup's record (a backup is finished only after it was
    verified), or None."""
    t = _parse(newest_created_utc)
    if t is None:
        return CheckResult("backup_age", UNKNOWN, WARN, "no finished backup found")
    if t - now > MAX_CLOCK_LEAD:
        return CheckResult("backup_age", UNKNOWN, WARN, "the newest backup is dated in the future")
    text = "newest backup %.1f h old" % ((now - t).total_seconds() / 3600)
    if now - t > BACKUP_CRITICAL:
        return CheckResult("backup_age", ALARM, CRITICAL, text)
    if now - t > BACKUP_WARN:
        return CheckResult("backup_age", ALARM, WARN, text)
    return CheckResult("backup_age", OK, WARN, text)


__all__ = ["check_disk", "check_backup", "DISK_WARN", "DISK_CRITICAL", "BACKUP_WARN", "BACKUP_CRITICAL"]
