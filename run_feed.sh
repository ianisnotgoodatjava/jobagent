#!/bin/bash
# Fired by launchd every 30 minutes (jobfeed.plist.example): reads the
# LinkedIn and Handshake job-alert mail and pushes the best new postings to
# your phone through ntfy, with the startup job boards' new roles beside them
# (--startups). Light on purpose -- one Gmail search and one sheet read, and
# the startup boards only every six hours from their cache -- so it can run
# this often beside the heavy pass in run_auto.sh.
HERE="$(cd "$(dirname "$0")" && pwd)" || exit 1
PYTHON="${JOBAGENT_PYTHON:-$HERE/venv/bin/python}"
cd "${JOBAGENT_HOME:-$HERE}" || exit 1
mkdir -p logs
LOG="logs/feed-$(date +%Y-%m-%d).log"
# Quiet hours: nothing is worth a buzz between midnight and 07:00. The
# postings wait in the alert mail and go out on the first run after.
HOUR=$(date +%H)
if [ "$HOUR" -lt 7 ]; then exit 0; fi
{
  "$PYTHON" -u "$HERE/cli.py" job-feed --startups
  echo
} >> "$LOG" 2>&1
ls -1t logs/feed-*.log 2>/dev/null | tail -n +8 | xargs -I {} rm -f {}
