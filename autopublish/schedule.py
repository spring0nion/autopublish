"""Publish days, for schedule and veto modes.

The job runs every 30 minutes whatever the mode. In schedule and veto mode
most runs only sync edits; a run publishes (or, in veto mode, picks) only
when a publish time has come that hasn't been handled yet. If the computer
was asleep at that time, the first run after it wakes handles it. Only the
most recent missed time counts: a week away doesn't mean a pile of posts.
"""
from datetime import datetime, timedelta

DAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _weekdays(cfg):
    days = cfg["schedule"]["days"]
    if isinstance(days, str):
        days = [d.strip() for d in days.replace(",", " ").split()]
    out = set()
    for d in days:
        key = str(d).strip().lower()[:3]
        if key == "dai" or key == "eve":   # "daily", "every day"
            return set(range(7))
        if key not in DAY_NAMES:
            raise ValueError(f"schedule.days: don't know the day {d!r}. Use mon, tue, wed, thu, fri, sat, sun.")
        out.add(DAY_NAMES.index(key))
    if not out:
        raise ValueError("schedule.days is empty.")
    return out


def latest_slot(cfg, now=None):
    """The most recent publish time at or before now."""
    now = now or datetime.now()
    hour = int(cfg["schedule"]["hour"])
    days = _weekdays(cfg)
    for back in range(8):
        day = now - timedelta(days=back)
        slot = day.replace(hour=hour, minute=0, second=0, microsecond=0)
        if slot.weekday() in days and slot <= now:
            return slot
    raise AssertionError("no slot in the last week")  # unreachable with a non-empty day set


def next_slot(cfg, now=None):
    """The next publish time after now."""
    now = now or datetime.now()
    hour = int(cfg["schedule"]["hour"])
    days = _weekdays(cfg)
    for ahead in range(8):
        day = now + timedelta(days=ahead)
        slot = day.replace(hour=hour, minute=0, second=0, microsecond=0)
        if slot.weekday() in days and slot > now:
            return slot
    raise AssertionError("no slot in the next week")


def due(cfg, current_state, now=None):
    """The publish time to handle now, or None.

    The very first run in schedule or veto mode just notes the most recent
    publish time and handles nothing, so switching modes on a Thursday
    doesn't publish something straight away for the Wednesday just gone.
    """
    slot = latest_slot(cfg, now)
    last = current_state.get("last_slot")
    if last is None:
        current_state["last_slot"] = slot.isoformat(timespec="seconds")
        return None
    if slot > datetime.fromisoformat(last):
        return slot
    return None


def mark_done(current_state, slot):
    current_state["last_slot"] = slot.isoformat(timespec="seconds")


def describe(cfg):
    """'Wednesdays at 12:00', for messages."""
    days = sorted(_weekdays(cfg))
    names = ["Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays"]
    when = "every day" if len(days) == 7 else ", ".join(names[d] for d in days)
    return f"{when} at {int(cfg['schedule']['hour']):02d}:00"
