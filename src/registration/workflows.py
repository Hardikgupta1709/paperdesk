"""Authoritative finite-state policies and request admission controls."""
from __future__ import annotations

from collections import defaultdict, deque
from enum import Enum
from threading import BoundedSemaphore, Lock
from time import monotonic


class TransitionError(ValueError):
    """A requested transition is not valid in the current state."""


class TextState(str, Enum):
    def __str__(self):
        return self.value


class ReviewState(TextState):
    PENDING = "pending"
    RESUBMITTED = "resubmitted"
    NEEDS_CHANGES = "needs_changes"
    APPROVED = "approved"
    REJECTED = "rejected"


class EventState(TextState):
    DRAFT = "draft"
    OPEN = "open"
    CLOSED = "closed"
    COMPLETED = "completed"
    ARCHIVED = "archived"


class PaymentState(TextState):
    NOT_REQUIRED = "not_required"
    AWAITING_RECEIPT = "awaiting_receipt"
    RECEIPT_RECEIVED = "receipt_received"
    AWAITING_VERIFICATION = "awaiting_verification"
    VERIFIED = "verified"
    VERIFICATION_FAILED = "verification_failed"


class ExportState(TextState):
    NOT_EXPORTED = "not_exported"
    EXPORTING = "exporting"
    PARTIAL = "partially_exported"
    EXPORTED = "exported"
    FAILED = "failed"
    OUT_OF_SYNC = "out_of_sync"


REVIEW_TRANSITIONS = {
    "pending": {"approved", "needs_changes", "rejected"},
    "resubmitted": {"approved", "needs_changes", "rejected"},
    "needs_changes": set(), "approved": set(), "rejected": set(),
}
EVENT_TRANSITIONS = {
    "draft": {"open", "archived"}, "open": {"closed"},
    "closed": {"open", "completed", "archived"},
    "completed": {"archived"}, "archived": set(),
}
EXPORT_TRANSITIONS = {
    "not_exported": {"exporting"}, "exporting": {"exported", "partially_exported", "failed", "out_of_sync"},
    "exported": {"out_of_sync", "exporting"}, "partially_exported": {"exporting"},
    "failed": {"exporting"}, "out_of_sync": {"exporting"},
}


def check_export(current,target):
    if target not in EXPORT_TRANSITIONS[current]:
        raise TransitionError(f"Cannot move a cloud export from {current} to {target}.")


def check_correction(current):
    if current != "needs_changes":
        raise TransitionError("Corrections are allowed only when requested by the organizer.")


PAYMENT_TRANSITIONS = {
    "not_required": set(), "awaiting_receipt": {"receipt_received"},
    "receipt_received": {"awaiting_verification"},
    "awaiting_verification": {"verified", "verification_failed"},
    "verified": {"awaiting_verification"},
    "verification_failed": {"awaiting_verification", "verified"},
}


def allowed_review(status, paid=False, payment="not_required"):
    targets=REVIEW_TRANSITIONS[status].copy()
    if paid and payment!="verified":targets.discard("approved")
    return sorted(targets)


def allowed_event(status):
    return sorted(EVENT_TRANSITIONS[status])


def allowed_payment(status, review_status):
    return [] if review_status in ("approved", "rejected") else sorted(PAYMENT_TRANSITIONS[status] & {"awaiting_verification", "verified", "verification_failed"})


def check_review(current, target, action, note, paid, payment):
    if action == "reopen":
        if current not in ("approved", "rejected", "needs_changes") or target != "pending" or not note:
            raise TransitionError("Reopening requires a completed decision, Pending review as the target, and a reason.")
    elif action == "note":
        if target != current or not note:
            raise TransitionError("A note update must retain the current status and include a note.")
    elif action == "decide":
        if target not in REVIEW_TRANSITIONS[current]:
            raise TransitionError(f"Cannot move from {current} to {target}. Reopen explicitly if needed.")
        if target in ("needs_changes", "rejected") and not note:
            raise TransitionError("A review note is required for this decision.")
    else:
        raise TransitionError("Unknown review action.")
    if target == "approved" and action != "note" and paid and payment != "verified":
        raise TransitionError("Verify the payment against official records before approving this registration.")


class SlidingWindowLimiter:
    """Per-process READY/RATE_LIMITED admission; state expires with the window."""
    def __init__(self, rules, max_keys=10000, clock=monotonic):
        self.rules, self.max_keys, self.clock = rules, max_keys, clock
        self.hits = defaultdict(deque)
        self.lock = Lock()

    def admit(self, client, path):
        if path not in self.rules:
            return "ready", 0
        limit, period = self.rules[path]
        key, now = (client, path), self.clock()
        with self.lock:
            if len(self.hits) >= self.max_keys and key not in self.hits:
                for k in list(self.hits):
                    if not self.hits[k] or now-self.hits[k][-1] >= self.rules[k[1]][1]:
                        del self.hits[k]
                if len(self.hits) >= self.max_keys:
                    return "busy", 1
            history = self.hits[key]
            while history and now-history[0] >= period:
                history.popleft()
            if len(history) >= limit:
                return "rate_limited", max(1, int(period-(now-history[0]))+1)
            history.append(now)
            return "ready", 0


class ExtractionGate:
    """IDLE/PROCESSING resource permits; a permit is always returned."""
    def __init__(self, capacity=2):
        self.slots = BoundedSemaphore(capacity)

    def acquire(self):
        return self.slots.acquire(blocking=False)

    def release(self):
        self.slots.release()
