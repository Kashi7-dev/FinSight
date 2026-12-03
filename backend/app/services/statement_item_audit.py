from sqlalchemy.orm import Session

from app.models.statement_item import StatementItem
from app.models.statement_item_audit import StatementItemAudit
from app.models.user import User
from app.schemas.statement_item import StatementItemResponse


def item_snapshot(item: StatementItem) -> dict:
    return StatementItemResponse.model_validate(item).model_dump(mode="json")


def record_item_change(
    db: Session, item: StatementItem, user: User, action: str, before: dict,
) -> None:
    db.add(StatementItemAudit(
        statement_item_id=item.id, user_id=user.id, action=action,
        before=before, after=item_snapshot(item),
    ))
