"""Remembers every verdict you have overruled, so it can never be re-derived.

The scanners infer status from email wording. When they get it wrong you say
so, and the row is fixed — but the next scan reads the same mail, draws the
same wrong conclusion, and overwrites the fix. That happened repeatedly:
Wenley's rejection email closed four different rows across four runs, and the
same coffee-chat notes re-flagged Fenmoor and Roston Belworth as interviews after
they had already been corrected.

The fix is not a better classifier. It is memory. A correction recorded here
is a hard override: scanners must consult `locked()` before writing, and skip
the row if the column is locked.

Rows are keyed by *content*, not row number. Row numbers shift every time the
sheet is sorted or a duplicate is removed, so a number-keyed lock would drift
onto an unrelated application within a day.

The same records double as labelled training data — see `training_examples()`.
"""

from jobagent.core import app_identity
import datetime
from jobagent.core import storage


STORE = storage.location("corrections")

_cache: dict | None = None


def row_key(company: str, position: str) -> str:
    """Stable identity for an application, independent of its row number.

    Delegates to app_identity so this agrees with every other module's idea
    of the same application. It previously kept the position verbatim, which
    meant a lock saved while the title still carried "Job ID# 2025" stopped
    matching once `fix_positions` cleaned the title — and the scanner then
    re-applied the status the user had corrected.
    """
    return app_identity.key(company, position)


def _load() -> dict:
    # Scan loops call locked()/is_locked() once per row, which otherwise
    # re-reads and re-parses this file from disk every time. Cached for the
    # life of the process; _save() keeps it in sync with what's written.
    global _cache
    if _cache is None:
        _cache = storage.read(STORE, {}) or {}
    return _cache


def _change(fn) -> None:
    """Applies `fn(data)` to the file as it is on disk now, under the lock.

    Not to the copy cached at the start of the run: a correction recorded by
    one process while another was scanning used to vanish when the scanner
    saved its older copy on top of it.
    """
    global _cache

    def apply(current):
        data = current or {}
        fn(data)
        return data

    _cache = storage.update(STORE, apply, {}, indent=1, sort_keys=True)


def record(company: str, position: str, column: str, value: str,
           reason: str = "", source: str = "you", applied: str = "") -> None:
    """Locks `column` for this application at `value`.

    Pass `applied` whenever the row is to hand: the same company and title can
    be two applications months apart, and a lock keyed without the date
    governs both of them.
    """
    key = (app_identity.dated_key(company, position, applied) if applied
           else row_key(company, position))

    def lock(data):
        entry = data.setdefault(key, {"company": company, "position": position,
                                      "locks": {}})
        entry["company"], entry["position"] = company, position
        entry.setdefault("locks", {})[column] = {
            "value": value,
            "reason": reason,
            "source": source,
            "date": datetime.date.today().isoformat(),
        }

    _change(lock)


def unlock(company: str, position: str, column: str | None = None,
           applied: str = "") -> bool:
    """Drops a lock — for when the lock itself was recorded against the wrong row."""
    dropped = False

    def drop(data):
        nonlocal dropped
        key = (app_identity.dated_key(company, position, applied) if applied
               else row_key(company, position))
        if key not in data and applied:
            key = row_key(company, position)
        entry = data.get(key)
        if not entry:
            return
        if column is None:
            data.pop(key)
        else:
            entry.get("locks", {}).pop(column, None)
            if not entry.get("locks"):
                data.pop(key)
        dropped = True

    _change(drop)
    return dropped


def locked(row: dict, column: str) -> str | None:
    """The value you fixed this column to, or None if it was never corrected.

    A lock recorded against this row's own applied date wins; otherwise the
    undated key still answers, so locks written before dates were recorded
    keep working.
    """
    data = _load()
    applied = row.get("Applied Draes") or row.get("Applied Date") or ""
    entry = None
    if applied:
        entry = data.get(app_identity.dated_key(row.get("Company", ""),
                                                row.get("Position", ""), applied))
    if entry is None:
        entry = app_identity.lookup(data, row.get("Company", ""),
                                    row.get("Position", ""))
    if not entry:
        return None
    lock = entry.get("locks", {}).get(column)
    return lock["value"] if lock else None


def is_locked(row: dict, column: str) -> bool:
    return locked(row, column) is not None


def all_locks() -> dict:
    return _load()


def training_examples(column: str = "Status") -> list[tuple[str, str, str]]:
    """(company, position, corrected value) — labels straight from your fixes.

    These are worth more than the weak labels the models train on today, since
    they come from someone who actually knows the outcome. Small, though: a
    few dozen rows, so treat them as a high-confidence supplement rather than
    a training set on their own.
    """
    out = []
    for entry in _load().values():
        lock = entry.get("locks", {}).get(column)
        if lock:
            out.append((entry["company"], entry["position"], lock["value"]))
    return out
