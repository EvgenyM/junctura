"""Notifications — alerts and reminders."""
from typing import Optional
from uuid import UUID

from django.shortcuts import get_object_or_404
from ninja import Query, Router

from ..models import Notification
from ..schemas import (
    NotificationCreateRequest, NotificationResponse, NotificationUpdateRequest,
)

router = Router()


def _notification_response(n: Notification) -> NotificationResponse:
    return NotificationResponse(
        id=n.id, notification_type=n.notification_type, channel=n.channel,
        title=n.title, body=n.body, is_read=n.is_read,
        scheduled_at=n.scheduled_at, sent_at=n.sent_at,
        created_at=n.created_at,
    )


@router.get("", response=list[NotificationResponse])
def list_notifications(
    request,
    notification_type: Optional[str] = None,
    is_read: Optional[bool] = None,
    limit: int = Query(50, ge=1, le=200),
):
    qs = Notification.objects.all()
    if notification_type:
        qs = qs.filter(notification_type=notification_type)
    if is_read is not None:
        qs = qs.filter(is_read=is_read)
    qs = qs.order_by("is_read", "-created_at")
    return [_notification_response(n) for n in qs[:limit]]


@router.post("", response=NotificationResponse)
def create_notification(request, payload: NotificationCreateRequest):
    n = Notification.objects.create(**payload.dict())
    return _notification_response(n)


@router.patch("/{notification_id}", response=NotificationResponse)
def update_notification(
    request, notification_id: UUID, payload: NotificationUpdateRequest,
):
    n = get_object_or_404(Notification, id=notification_id)
    if payload.is_read is not None:
        n.is_read = payload.is_read
        n.save(update_fields=["is_read"])
    return _notification_response(n)
