"""Настройки клиента. IP платы и локальный адрес имеют разные назначения."""
from dataclasses import dataclass
from ipaddress import IPv4Address
import math


@dataclass(frozen=True)
class ReceiverConfig:
    esp_host: str = "192.168.4.1"
    esp_port: int = 4210
    bind_host: str = "0.0.0.0"
    local_port: int = 4211
    queue_capacity: int = 20000
    socket_buffer_bytes: int = 1024 * 1024
    socket_timeout: float = 0.1
    heartbeat_interval: float = 1.0

    def __post_init__(self) -> None:
        IPv4Address(self.esp_host)
        IPv4Address(self.bind_host)
        for name, minimum, maximum in (("esp_port", 1, 65535), ("local_port", 0, 65535),
                                        ("queue_capacity", 1, 10000000),
                                        ("socket_buffer_bytes", 272, 2**31 - 1)):
            value = getattr(self, name)
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError(f"{name}: требуется целое число {minimum}..{maximum}")
        for name, minimum, maximum in (("socket_timeout", 0.01, 1.0),
                                        ("heartbeat_interval", 0.05, 4.0)):
            value = getattr(self, name)
            if not math.isfinite(value) or not minimum <= value <= maximum:
                raise ValueError(f"{name}: требуется число {minimum}..{maximum}")
