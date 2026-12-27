"""Audit logging service.

Key actions (login, logout, diagnosis, confirm, stock movement, part
edit/delete, forecast refresh) are recorded in the audit_logs table by
calling log_action() from the other services.
"""
import json
from datetime import datetime

from app import db
from app.models import AuditLog


def log_action(user_id, action, entity=None, entity_id=None, details=None, commit=True):
    """Write one row to audit_logs.

    Args:
        user_id: id of the user who did the action (None if nobody is logged in).
        action: short name of the action, e.g. "login" or "stock_movement".
        entity: kind of record affected, e.g. "part" or "diagnosis".
        entity_id: id of the affected record.
        details: extra information; a dict/list is stored as JSON text.
        commit: commit straight away (default). Pass False when the caller
            commits the log together with its own changes in one transaction.

    Returns:
        The new AuditLog row.
    """
    if details is not None and not isinstance(details, str):
        details = json.dumps(details, default=str)

    entry = AuditLog(
        user_id=user_id,
        action=action,
        entity=entity,
        entity_id=entity_id,
        details=details,
    )
    db.session.add(entry)
    if commit:
        db.session.commit()
    return entry


# ---------------------------------------------------------------------------
# Reading the log (/admin/audit)
# ---------------------------------------------------------------------------
def action_names():
    """Every action name that appears in the log, sorted (for the filter list)."""
    return list(db.session.scalars(db.select(AuditLog.action).distinct().order_by(AuditLog.action)))


def search_logs(action="", user_id=None, date_from=None, date_to=None, page=1, per_page=25):
    """Audit rows newest first, optionally filtered. Returns a Pagination object.

    Args:
        action: exact action name, or "" for all.
        user_id: a user's id, 0 for actions with no user (e.g. a failed
            login or a seed/CLI run), or None for everyone.
        date_from, date_to: datetime.date values, both inclusive.
    """
    stmt = db.select(AuditLog).order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
    if action:
        stmt = stmt.where(AuditLog.action == action)
    if user_id == 0:
        stmt = stmt.where(AuditLog.user_id.is_(None))
    elif user_id is not None:
        stmt = stmt.where(AuditLog.user_id == user_id)
    if date_from:
        stmt = stmt.where(AuditLog.created_at >= datetime.combine(date_from, datetime.min.time()))
    if date_to:
        stmt = stmt.where(AuditLog.created_at <= datetime.combine(date_to, datetime.max.time()))
    return db.paginate(stmt, page=page, per_page=per_page, error_out=False)


def details_of(entry):
    """An audit row's details for display: a dict/list if it is JSON, else the text."""
    if not entry.details:
        return None
    try:
        return json.loads(entry.details)
    except ValueError:
        return entry.details
