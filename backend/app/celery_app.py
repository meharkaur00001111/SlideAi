"""Optional Celery app. The API remains usable without Celery or Redis."""
import os

try:
    from celery import Celery
except ImportError:  # Local development can use the SQL-backed thread worker.
    celery_app = None
else:
    celery_app = Celery(
        "gammaai",
        broker=os.getenv("REDIS_URL", "redis://localhost:6379/0"),
        backend=os.getenv("CELERY_RESULT_BACKEND", os.getenv("REDIS_URL", "redis://localhost:6379/0")),
        include=["app.worker_tasks"],
    )
    celery_app.conf.update(
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        task_soft_time_limit=int(os.getenv("GENERATION_SOFT_TIMEOUT_SECONDS", "840")),
        task_time_limit=int(os.getenv("GENERATION_TIMEOUT_SECONDS", "900")),
        task_routes={"gammaai.generate_presentation": {"queue": "presentations"}},
    )


def enqueue_generation(job_id: str) -> str:
    """Return the selected worker mode; `auto` safely falls back to local."""
    mode = os.getenv("JOB_QUEUE_MODE", "local").strip().lower()
    if mode not in {"local", "auto", "celery"}:
        raise ValueError("JOB_QUEUE_MODE must be local, auto, or celery")
    if mode == "local":
        return "local"
    try:
        if celery_app is None:
            raise RuntimeError("Celery is not installed")
        celery_app.send_task("gammaai.generate_presentation", args=[job_id], queue="presentations")
        return "celery"
    except Exception as exc:
        if mode == "celery":
            raise RuntimeError("The configured Celery/Redis queue is unavailable") from exc
        return "local"
