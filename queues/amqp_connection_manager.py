import os
import pika

from typing import Optional
from pika.adapters.blocking_connection import BlockingChannel


EXCHANGE_NAME = os.getenv('EXCHANGE_NAME')
BROKER = os.getenv('BROKER')
BROKER_PORT = int(os.getenv("BROKER_PORT"))
BROKER_VHOST = os.getenv("BROKER_VHOST")
BROKER_USER = os.getenv("BROKER_USER")
BROKER_PW = os.getenv("BROKER_PW")


class AMQPConnectionManager:
    def __init__(self,
                 exchange_name: str = EXCHANGE_NAME,
                 broker: str = BROKER,
                 broker_port: int = BROKER_PORT,
                 broker_vhost=BROKER_VHOST,
                 broker_user: str = BROKER_USER,
                 broker_pw: str = BROKER_PW
                 ):
        self.exchange_name = exchange_name
        self.broker = broker
        self.broker_port = broker_port
        self.broker_vhost = broker_vhost
        self.broker_user = broker_user
        self.broker_pw = broker_pw
        self._channel: Optional[BlockingChannel] = None

    def publish_to_queue(self, routing_key: str, message: str) -> None:
        print(
            f"Publish to an exchange: {self.exchange_name} to a queue: "
            f"{self.broker}:{self.broker_port} to {self.broker_vhost} "
            f"as {self.broker_user}, with routing_key: {routing_key}"
        )
        channel = self.get_channel()
        channel.basic_publish(
            exchange=self.exchange_name,
            routing_key=routing_key,
            body=message.encode("utf-8")
        )

    def get_channel(self) -> BlockingChannel:
        """
        Returns the channel that can be used for communicating with RabbitMQ.
        If the connection does not exist or is not open, a new connection will be created and opened
        """
        if not self._channel or not self._channel.is_open:
            credentials = pika.PlainCredentials(self.broker_user, self.broker_pw)
            connection = pika.BlockingConnection(
                pika.ConnectionParameters(
                    self.broker, self.broker_port, self.broker_vhost, credentials
                )
            )
            self._channel = connection.channel()

        return self._channel
