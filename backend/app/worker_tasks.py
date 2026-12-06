"""Celery worker entry points for durable, distributed presentation jobs."""
from .celery_app import celery_app

if celery_app is None:
    raise RuntimeError("Install backend requirements to run the GammaAI Celery worker")


@celery_app.task(
    bind=True,
    name="gammaai.generate_presentation",
    max_retries=2,
    default_retry_delay=5,
    acks_late=True,
)
def generate_presentation(self, job_id: str):
    from .main import run_generation

    try:
        return run_generation(job_id, propagate_errors=True)
    except Exception as exc:
        if self.request.retries >= self.max_retries:
            raise
        from .database import SessionLocal
        from .models import GenerationJob

        with SessionLocal() as db:
            job = db.get(GenerationJob, job_id)
            if job and not job.cancel_requested:
                job.status = "queued"
                job.stage = "Retry scheduled"
                job.error = None
                db.commit()
        raise self.retry(exc=exc, countdown=2 ** (self.request.retries + 1))
