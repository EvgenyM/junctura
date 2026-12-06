"""
Result queue consumer — subscribes to RabbitMQ `results` and `results.e` queues.

After PR 3 the pipeline ships status via HTTP PATCH to the Django API while
running; by the time a worker publishes to `results`, every Job row is
already in its terminal state. This consumer only has to flip
ContentItem.processing_status to completed/failed and emit the
in-app notification. Job-level persistence is no longer its responsibility.
"""
import json
import logging

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

import pika
from pika import spec
from pika.adapters.blocking_connection import BlockingChannel

from core.models import (
    ContentItem, Job, JobStatus, Notification, NotificationChannel,
    NotificationType, ProcessingStatus,
)

logger = logging.getLogger("junctura.consume_results")


class Command(BaseCommand):
    help = "Consume results from RabbitMQ and persist to the database"

    def handle(self, *args, **options):
        credentials = pika.PlainCredentials(settings.BROKER_USER, settings.BROKER_PW)
        params = pika.ConnectionParameters(
            host=settings.BROKER,
            port=settings.BROKER_PORT,
            virtual_host=settings.BROKER_VHOST,
            credentials=credentials,
            heartbeat=600,
        )
        connection = pika.BlockingConnection(params)
        channel = connection.channel()

        channel.exchange_declare(
            exchange=settings.EXCHANGE_NAME, exchange_type="topic",
        )

        channel.queue_declare(queue="results", exclusive=False, auto_delete=True)
        channel.queue_bind(
            exchange=settings.EXCHANGE_NAME,
            queue="results",
            routing_key="results",
        )

        channel.queue_declare(
            queue="results_errors", exclusive=False, auto_delete=True,
        )
        channel.queue_bind(
            exchange=settings.EXCHANGE_NAME,
            queue="results_errors",
            routing_key="results.e",
        )

        channel.basic_qos(prefetch_count=1)
        channel.basic_consume(
            queue="results", auto_ack=False,
            on_message_callback=self._on_success,
        )
        channel.basic_consume(
            queue="results_errors", auto_ack=False,
            on_message_callback=self._on_error,
        )

        self.stdout.write("Result consumer started. Waiting for messages...")
        channel.start_consuming()

    def _on_success(
        self, channel: BlockingChannel, method: spec.Basic.Deliver,
        properties: spec.BasicProperties, body: bytes,
    ):
        try:
            msg = json.loads(body.decode("utf-8"))
            self._process_success(msg)
        except Exception:
            logger.exception("Failed to process success message")
        finally:
            channel.basic_ack(delivery_tag=method.delivery_tag)

    def _on_error(
        self, channel: BlockingChannel, method: spec.Basic.Deliver,
        properties: spec.BasicProperties, body: bytes,
    ):
        try:
            msg = json.loads(body.decode("utf-8"))
            self._process_error(msg)
        except Exception:
            logger.exception("Failed to process error message")
        finally:
            channel.basic_ack(delivery_tag=method.delivery_tag)

    def _resolve_item(self, msg: dict) -> ContentItem | None:
        content_id = msg.get("content_id") or ""
        if content_id:
            return ContentItem.objects.filter(content_id=content_id).first()
        url = msg.get("source_url") or msg.get("message_media_url") or ""
        if not url:
            logger.warning("Result message has no content_id or url: %s", msg)
            return None
        cid = ContentItem.compute_content_id(url)
        return ContentItem.objects.filter(content_id=cid).first()

    def _process_success(self, msg: dict):
        item = self._resolve_item(msg)
        if item is None:
            return

        item.processing_status = ProcessingStatus.COMPLETED
        item.save(update_fields=["processing_status"])

        Notification.objects.create(
            notification_type=NotificationType.PROCESSING_COMPLETE,
            channel=NotificationChannel.IN_APP,
            title=f"Processing complete: {item.title or item.content_id}",
            body=f"All pipeline stages finished for {item.source_url or item.content_id}",
            content_item=item,
        )
        logger.info("Processed success for %s", item.content_id)

    def _process_error(self, msg: dict):
        item = self._resolve_item(msg)
        if item is None:
            return

        stage = msg.get("stage") or ""
        error_detail = (msg.get("error") or "")[:500]

        # Defensive: if the worker could not PATCH before dying, mark the
        # named Job row failed ourselves.
        if stage:
            now = timezone.now()
            Job.objects.filter(content_item=item, stage=stage).update(
                status=JobStatus.FAILED,
                finished_at=now,
                error=error_detail or "Reported via results.e",
            )

        item.processing_status = ProcessingStatus.FAILED
        item.save(update_fields=["processing_status"])

        Notification.objects.create(
            notification_type=NotificationType.ALERT,
            channel=NotificationChannel.IN_APP,
            title=f"Processing failed: {item.title or item.content_id}",
            body=f"Failed at stage '{stage}': {error_detail}",
            content_item=item,
        )
        logger.info("Processed error for %s (failed at %s)", item.content_id, stage)
