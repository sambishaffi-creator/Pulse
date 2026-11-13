"""Run slow work in a background thread of the web process.

Why: on a host with no separate worker (Render's free plan), processing an upload inside the upload request
takes longer than the browser is willing to wait, so the student saw an error even though the upload worked.
This lets the upload request answer at once while the work continues here.

Honest limits: if the server restarts mid-job the job stops (the stage checkpoints are kept, the student can
upload again), and several big jobs at once are queued so the small server is not overloaded. A real worker
(Celery + Redis) is still the right setup for real traffic.
"""
import logging
import threading

from app.extensions import db

logger = logging.getLogger(__name__)

_slots = threading.BoundedSemaphore(2)       # at most two uploads are processed at the same time


def start_upload_processing(app, upload_id):
    def run():
        with _slots:
            with app.app_context():
                try:
                    from app.tasks import process_pdf_upload_task
                    process_pdf_upload_task.apply(args=[upload_id])
                except Exception:                                   # the task records its own failures
                    logger.exception("[background] processing thread for upload %s crashed", upload_id)
                finally:
                    db.session.remove()

    thread = threading.Thread(target=run, name=f"upload-{upload_id}", daemon=True)
    thread.start()
    return thread
