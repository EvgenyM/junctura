"""
Test-suite scaffolding.

Workers read several env vars at module import time (notably
`queues.amqp_connection_manager` does `int(os.getenv("BROKER_PORT"))`,
which crashes when the var is unset). We seed safe placeholders here so
test modules can `import queues.queue_handler` without a live broker
config — the values are never actually used because no test connects to
RabbitMQ.

If a future test does need to talk to a real broker, override these
in that test (monkeypatch.setenv + importlib.reload).
"""
import os

os.environ.setdefault("BROKER", "test-broker")
os.environ.setdefault("BROKER_PORT", "5672")
os.environ.setdefault("BROKER_VHOST", "test")
os.environ.setdefault("BROKER_USER", "test")
os.environ.setdefault("BROKER_PW", "test")
os.environ.setdefault("EXCHANGE_NAME", "test_exchange")
