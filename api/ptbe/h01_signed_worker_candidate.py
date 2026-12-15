"""Isolated worker entry that has no unsigned delivery fallback."""

from .h01_delivery_candidate import deliver


def deliver_signed(database, delivery_id, envelope, provider, verifier, *, now, worker_id,
                   retry_delay_seconds=0, clock=None):
    if verifier is None or not hasattr(provider, "send_signed"):
        return "receipt_unavailable"
    return deliver(database, delivery_id, envelope, provider, now=now,
                   worker_id=worker_id, require_signed=True, receipt_verifier=verifier,
                   retry_delay_seconds=retry_delay_seconds, clock=clock)
