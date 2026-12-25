"""Read `pgbackrest info --output=json` on stdin; print the backup to take now: full, diff or nothing.

One backup per UTC day after 02:00, full on Sundays. What was already taken comes from the
repository, so a restarted sidecar does not back up again (an extra full would expire an older week).
"""

import json
import sys
from datetime import UTC, datetime


def due(info: list, now: datetime) -> str:
    if not info:  # the repository could not be read: try again later rather than guess
        return ""
    backups = info[0].get("backup", [])
    if not backups:
        return "full"
    start = now.replace(hour=2, minute=0, second=0, microsecond=0)
    if now < start:
        return ""
    sunday = now.isoweekday() == 7
    for backup in backups:
        if backup["timestamp"]["stop"] >= start.timestamp() and (
            not sunday or backup["type"] == "full"
        ):
            return ""
    return "full" if sunday else "diff"


if __name__ == "__main__":
    print(due(json.load(sys.stdin), datetime.now(UTC)))
