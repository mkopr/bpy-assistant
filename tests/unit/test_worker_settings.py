from app.worker.settings import WorkerSettings
from app.worker.tasks import ingest_chunks


def test_functions_contains_ingest_chunks() -> None:
    assert ingest_chunks in WorkerSettings.functions  # type: ignore[operator]


def test_job_timeout_is_positive() -> None:
    assert WorkerSettings.job_timeout >= 60


def test_max_jobs_is_at_least_one() -> None:
    assert WorkerSettings.max_jobs >= 1


def test_keep_result_is_positive() -> None:
    assert WorkerSettings.keep_result >= 60
