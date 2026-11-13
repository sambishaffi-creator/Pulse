"""Study-session reminders and missed-session detection.

Used both by the notifications endpoint (when a student has the app open) and by
a scheduled job, so reminders and "missed" flags no longer depend on the student
keeping the app open.
"""
from datetime import datetime

from app.extensions import db
from app.models import ScheduleEntry
from app.services.notifications import notify
from app.utils.time_utils import local_now

REMINDER_WINDOW_SECONDS = 30 * 60


def process_entries(entries, now=None):
    """Mark missed sessions and send due reminders. Returns (missed, reminded). Caller commits."""
    now = now or local_now()          # session times are naive local times
    today = now.date()
    missed_count = reminded = 0
    for entry in entries:
        session_dt = datetime.combine(entry.scheduled_date, entry.scheduled_start_time) if entry.scheduled_start_time else None
        missed = entry.scheduled_date < today or (session_dt is not None and session_dt <= now)
        if missed and not entry.missed_notified:
            entry.missed_notified = True
            missed_count += 1
            notify(entry.user_id, f"You missed your {entry.topic.topic_name} study session. Open your timetable to reschedule your focus.",
                   "session_missed", email_event_key=f"session-missed-{entry.id}")
            continue
        if session_dt:
            delta = (session_dt - now).total_seconds()
            if 0 <= delta <= REMINDER_WINDOW_SECONDS and not entry.reminder_notified:
                entry.reminder_notified = True
                reminded += 1
                notify(entry.user_id, f"Your {entry.topic.topic_name} study session starts in about {max(1, int(delta // 60))} minute(s).",
                       "session_reminder", email_event_key=f"session-reminder-{entry.id}")
    return missed_count, reminded


def process_all_pending(now=None):
    """Scheduled job: every user's pending sessions around today."""
    from datetime import timedelta
    now = now or local_now()
    entries = (ScheduleEntry.query.filter(ScheduleEntry.status == "Pending",
                                          ScheduleEntry.scheduled_date >= now.date() - timedelta(days=2),
                                          ScheduleEntry.scheduled_date <= now.date() + timedelta(days=1)).all())
    missed, reminded = process_entries(entries, now)
    db.session.commit()
    return {"checked": len(entries), "missed": missed, "reminded": reminded}
