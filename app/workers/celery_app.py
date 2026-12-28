import os

from celery import Celery
from celery.schedules import crontab
from celery.signals import beat_init, worker_process_init

from app.core.config import get_settings

settings = get_settings()

# Tenant provisioning (CREATE SCHEMA + tenant migrations) needs the DB owner
# role, so it runs only on the `provisioner` worker, which consumes this queue
# alone and connects as sacco_owner. Every other worker runs as the DML-only
# sacco_app role and consumes the default `celery` queue.
PROVISIONING_QUEUE = "provisioning"

celery_app = Celery(
    "sacco",
    broker=settings.redis_url,  # Redis as broker (rabbitmq for events, redis for tasks)
    include=[
        "app.core.observability.beat",
        "app.core.notifications.beat",
        "app.core.notifications.offboarding_consumer",
        "app.core.search.reconcile",
        "app.core.search.sweep",
        "app.core.outbox.worker",
        "app.core.outbox.retention",
        "app.platform_.provisioning.tasks",
        "app.platform_.billing.beat",
        "app.platform_.billing.consumer",
        "app.platform_.tenants.beat",
        "app.modules.iam.beat",
        "app.modules.iam.reset_links",  # registers the reset-email link builder
        "app.modules.fees.consumer",
        "app.modules.fees.beat",
        "app.modules.credit.beat",
        "app.modules.credit.consumer",
        "app.modules.members.consumer",
        "app.modules.members.receipts",
        "app.modules.reporting.beat",
        "app.modules.exports.beat",
        "app.platform_.security.beat",
        "app.modules.maker_checker.service",
    ],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    task_routes={
        "app.platform_.provisioning.tasks.provision_tenant": {"queue": PROVISIONING_QUEUE},
    },
    beat_schedule={
        "emit-business-metrics-gauges": {
            "task": "app.core.observability.beat.emit_business_metrics_gauges",
            "schedule": 60.0,
        },
        "reconcile-search-indexes": {
            "task": "app.core.search.reconcile.reconcile_search_indexes",
            "schedule": 45.0,
        },
        "sweep-deleted-search-docs": {
            "task": "app.core.search.sweep.sweep_deleted_search_docs",
            "schedule": 24 * 3600.0,
        },
        "consume-member-notification-events": {
            "task": "app.modules.members.consumer.consume_member_notification_events",
            "schedule": 60.0,  # every minute
        },
        "consume-receipt-events": {
            "task": "app.modules.members.receipts.consume_receipt_events",
            "schedule": 60.0,  # every minute
        },
        "consume-billing-notification-events": {
            "task": "app.platform_.billing.consumer.consume_billing_notification_events",
            "schedule": 60.0,  # every minute
        },
        "consume-offboarding-notification-events": {
            "task": (
                "app.core.notifications.offboarding_consumer."
                "consume_offboarding_notification_events"
            ),
            "schedule": 60.0,  # every minute
        },
        "offboarding-cancelled-to-read-only": {
            "task": "app.platform_.tenants.beat.transition_cancelled_to_read_only",
            "schedule": crontab(hour=0, minute=0),  # daily 00:00 UTC
        },
        "offboarding-read-only-to-archived": {
            "task": "app.platform_.tenants.beat.transition_read_only_to_archived",
            "schedule": crontab(hour=0, minute=30),  # daily 00:30 UTC
        },
        "offboarding-archived-to-hard-deleted": {
            "task": "app.platform_.tenants.beat.transition_archived_to_hard_deleted",
            "schedule": crontab(hour=1, minute=0),  # daily 01:00 UTC
        },
        "dispatch-pending-notifications": {
            "task": "app.core.notifications.beat.dispatch_pending_notifications",
            "schedule": 30.0,
        },
        "retry-failed-notifications": {
            "task": "app.core.notifications.beat.retry_failed_notifications",
            "schedule": 300.0,
        },
        "purge-old-notification-events": {
            "task": "app.core.notifications.beat.purge_old_notification_events",
            "schedule": 24 * 3600.0,  # daily
        },
        "relay-platform-outbox": {
            "task": "app.core.outbox.worker.relay_platform_outbox",
            "schedule": 5.0,
        },
        "relay-tenant-outbox": {
            "task": "app.core.outbox.worker.relay_tenant_outbox",
            "schedule": 5.0,
        },
        "purge-outbox-retention": {
            "task": "app.core.outbox.retention.purge_outbox_retention",
            "schedule": 30 * 24 * 3600,  # monthly
        },
        "expire-approval-requests": {
            "task": "app.modules.maker_checker.service.expire_approval_requests",
            "schedule": 3600.0,  # hourly
        },
        "advance-jwt-key-lifecycle": {
            "task": "app.modules.iam.beat.advance_key_lifecycle",
            "schedule": 3600.0,  # hourly
        },
        "rotate-jwt-keys-if-due": {
            "task": "app.modules.iam.beat.rotate_signing_keys_if_due",
            "schedule": 24 * 3600.0,  # daily
        },
        "cleanup-iam-sessions": {
            "task": "app.modules.iam.beat.cleanup_sessions",
            "schedule": 24 * 3600.0,  # daily
        },
        "consume-fee-events": {
            "task": "app.modules.fees.consumer.consume_fee_events",
            "schedule": 60.0,  # every minute
        },
        "consume-credit-events": {
            "task": "app.modules.credit.consumer.consume_credit_events",
            "schedule": 60.0,  # every minute
        },
        "assess-scheduled-fees": {
            "task": "app.modules.fees.beat.assess_scheduled_fees",
            "schedule": 24 * 3600.0,  # daily
        },
        "retry-partial-fee-collections": {
            "task": "app.modules.fees.beat.retry_partial_fee_collections",
            "schedule": 24 * 3600.0,  # daily
        },
        "accrue-reducing-balance-interest": {
            "task": "app.modules.credit.beat.accrue_reducing_balance_interest",
            "schedule": 24 * 3600.0,  # daily
        },
        "mark-loans-in-arrears": {
            "task": "app.modules.credit.beat.mark_loans_in_arrears",
            "schedule": 24 * 3600.0,  # daily
        },
        "reconcile-loan-snapshots": {
            "task": "app.modules.credit.beat.reconcile_loan_snapshots",
            "schedule": 24 * 3600.0,  # daily
        },
        "materialize-trial-balance": {
            "task": "app.modules.reporting.beat.materialize_trial_balance",
            "schedule": 24 * 3600.0,  # daily
        },
        "materialize-loan-portfolio": {
            "task": "app.modules.reporting.beat.materialize_loan_portfolio",
            "schedule": 24 * 3600.0,  # daily
        },
        "materialize-income-statement": {
            "task": "app.modules.reporting.beat.materialize_income_statement",
            "schedule": 24 * 3600.0,  # daily
        },
        "materialize-savings-statement": {
            "task": "app.modules.reporting.beat.materialize_savings_statement",
            "schedule": 24 * 3600.0,  # daily
        },
        "materialize-fee-collection": {
            "task": "app.modules.reporting.beat.materialize_fee_collection",
            "schedule": 24 * 3600.0,  # daily
        },
        "assess-subscription-state": {
            "task": "app.platform_.billing.beat.assess_subscription_state",
            "schedule": 24 * 3600.0,  # daily
        },
        "generate-next-period-invoices": {
            "task": "app.platform_.billing.beat.generate_next_period_invoices",
            "schedule": 24 * 3600.0,  # daily
        },
        "send-invoice-reminders": {
            "task": "app.platform_.billing.beat.send_invoice_reminders",
            "schedule": 24 * 3600.0,  # daily
        },
        "mark-overdue-invoices": {
            "task": "app.platform_.billing.beat.mark_overdue_invoices",
            "schedule": 24 * 3600.0,  # daily
        },
        "exports-process-queue": {
            "task": "app.modules.exports.beat.process_export_queue",
            "schedule": 60.0,  # every minute
        },
        "exports-expire-old": {
            "task": "app.modules.exports.beat.expire_old_exports",
            "schedule": crontab(hour=2, minute=0),  # daily 02:00 UTC
        },
        "scan-dependencies": {
            "task": "app.platform_.security.beat.scan_dependencies",
            "schedule": crontab(hour=3, minute=0),  # daily 03:00 UTC
        },
    },
)


def _init_observability(service: str | None = None) -> None:
    from app.core.observability import configure_observability
    svc = service or ("beat" if os.environ.get("SACCO_BEAT") else "worker")
    configure_observability(service=svc)


@worker_process_init.connect  # type: ignore[misc]
def _on_worker_init(**_: object) -> None:
    _init_observability(service="worker")


@beat_init.connect  # type: ignore[misc]
def _on_beat_init(**_: object) -> None:
    _init_observability(service="beat")
