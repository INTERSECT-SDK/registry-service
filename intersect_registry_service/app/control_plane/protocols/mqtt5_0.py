from ...core.environment import Settings
from . import AbstractProtocolHandler


class Mqtt5ProtocolHandler(AbstractProtocolHandler):
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def initialize_broker(self) -> None:
        """MQTT has no concept of exchanges, so there is nothing to create."""

    def initialize_service_config(self, service_name: str) -> None:
        raise NotImplementedError

    def remove_service_config(self, service_name: str) -> None:
        raise NotImplementedError
