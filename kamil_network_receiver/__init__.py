"""Приём координат LDR1 без внешних зависимостей."""
from .config import ReceiverConfig
from .receiver import NetworkReceiver, ReceiverStats

__all__ = ["NetworkReceiver", "ReceiverConfig", "ReceiverStats"]
