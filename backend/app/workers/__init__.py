"""Background jobs: a Celery app on the existing Redis (ADR 0004).

`celery_app` configures the app, `tasks` defines the jobs (email only, for now), `enqueue`
is how the API queues them. Every task takes `tenant_id` explicitly (ADR 0001 §8).
"""
