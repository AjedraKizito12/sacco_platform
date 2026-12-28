"""Tenant provisioning runs only on the owner-role provisioner worker."""
from __future__ import annotations

from app.workers.celery_app import celery_app


def _queue(task_name: str) -> str:
    route = celery_app.amqp.router.route({}, task_name, args=(), kwargs={})
    queue = route.get("queue")
    return queue if isinstance(queue, str) else queue.name


def test_provisioning_runs_on_its_own_queue() -> None:
    assert _queue("app.platform_.provisioning.tasks.provision_tenant") == "provisioning"


def test_other_tasks_stay_on_the_default_queue() -> None:
    assert _queue("app.core.outbox.worker.relay_tenant_outbox") == "celery"
