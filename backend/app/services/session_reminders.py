import logging
"""Study-session reminders and missed-session detection.

Used both by the notifications endpoint (when a student has the app open) and by
a scheduled job, so reminders and "missed" flags no longer depend on the student
keeping the app open.
"""
from datetime import timedelta, datetime

from app.extensions import db
from app.models import ScheduleEntry
from app.services.notifications import notify
from app.utils.time_utils import local_now

REMINDER_WINDOW_SECONDS = 30 * 60


def _window_over(entry, now):
    """A session is missed only once its WHOLE window has passed, so a late starter is not locked out."""
    if entry.scheduled_date < now.date():
        return True
    if entry.scheduled_date > now.date() or not entry.scheduled_start_time:
        return False
    end = datetime.combine(entry.scheduled_date, entry.scheduled_start_time) + timedelta(minutes=int(entry.duration_minutes or 0))
    return now >= end


def process_entries(entries, now=None, replan_users=None):
    """Mark missed sessions and send due reminders. Returns (missed, reminded). Caller commits.

    A missed session gets status "Missed" (before, only a notification was sent, so the missed-session
    signal used by priority and risk was always zero). Users who missed something are added to
    `replan_users` so their plan can be rebuilt around what is left."""
    now = now or local_now()          # session times are naive local times
    missed_count = reminded = 0
    for entry in entries:
        session_dt = datetime.combine(entry.scheduled_date, entry.scheduled_start_time) if entry.scheduled_start_time else None
        if entry.status == "Pending" and _window_over(entry, now):
            entry.status = "Missed"
            if replan_users is not None:
                replan_users.add(entry.user_id)
            if not entry.missed_notified:
                entry.missed_notified = True
                missed_count += 1
                notify(entry.user_id, f"You missed your {entry.topic.topic_name} study session. Open your timetable to reschedule your focus.",
                       "session_missed", email_event_key=f"session-missed-{entry.id}")
            continue
        if session_dt and entry.status == "Pending":
            delta = (session_dt - now).total_seconds()
            if 0 <= delta <= REMINDER_WINDOW_SECONDS and not entry.reminder_notified:
                entry.reminder_notified = True
                reminded += 1
                notify(entry.user_id, f"Your {entry.topic.topic_name} study session starts in about {max(1, int(delta // 60))} minute(s).",
                       "session_reminder", email_event_key=f"session-reminder-{entry.id}")
    return missed_count, reminded


def replan_schedules(user_ids):
    """Rebuild each user's plan around what is left. Never raises: a failed re-plan must not break the job."""
    done = 0
    for uid in user_ids or ():
        try:
            from app.routes.schedule import regenerate_schedule_for_user
            from app.models import User
            user = db.session.get(User, uid)
            if user is not None:
                regenerate_schedule_for_user(user)
                db.session.commit()
                done += 1
        except Exception:
            db.session.rollback()
            logging.getLogger(__name__).exception("re-plan after missed session failed for user %s", uid)
    return done


def process_all_pending(now=None):
    """Scheduled job: every user's pending sessions around today."""
    from datetime import timedelta
    now = now or local_now()
    entries = (ScheduleEntry.query.filter(ScheduleEntry.status == "Pending",
                                          ScheduleEntry.scheduled_date >= now.date() - timedelta(days=2),
                                          ScheduleEntry.scheduled_date <= now.date() + timedelta(days=1)).all())
    replan = set()
    missed, reminded = process_entries(entries, now, replan_users=replan)
    db.session.commit()
    replanned = replan_schedules(replan)
    return {"checked": len(entries), "missed": missed, "reminded": reminded, "replanned": replanned}
