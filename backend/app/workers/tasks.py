from app.workers.celery_app import celery_app
from app.workflows.observation.service import process_observation


@celery_app.task(name="wonder.process_observation", bind=True, max_retries=2)
def process_observation_task(self, observation_id: str):
    try:
        return process_observation(observation_id)
    except Exception as exc:
        raise self.retry(exc=exc, countdown=5 * (self.request.retries + 1))
