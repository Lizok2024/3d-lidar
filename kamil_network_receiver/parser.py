"""Бинарный протокол firmware/include/protocol.h Максима (LDR1 v1)."""
from dataclasses import dataclass
import math
import struct

SUBSCRIBE = b"LDRSUB01"
ACK = b"LDRACK01"
HEADER = struct.Struct("<4sBBHIIIIII")
POINT = struct.Struct("<fff")
MAX_POINTS = 20
MAX_PACKET_SIZE = HEADER.size + MAX_POINTS * POINT.size
Point = tuple[float, float, float]


class PacketError(ValueError):
    """Сообщение не соответствует поддерживаемому формату LDR1."""


@dataclass(frozen=True)
class Packet:
    session: int
    sequence: int
    timestamp_us: int
    dropped_points: int
    send_errors: int
    simulated: bool
    points: tuple[Point, ...]


def decode(data: bytes) -> Packet:
    if len(data) < HEADER.size:
        raise PacketError("Неполный заголовок")
    magic, version, flags, count, session, seq, ts, dropped, errors, reserved = HEADER.unpack_from(data)
    if magic != b"LDR1" or version != 1 or flags & ~1 or reserved != 0:
        raise PacketError("Неверная сигнатура, версия, флаги или reserved")
    if not 1 <= count <= MAX_POINTS or len(data) != HEADER.size + count * POINT.size:
        raise PacketError("Неверное число точек или длина UDP-датаграммы")
    points = tuple(POINT.iter_unpack(data[HEADER.size:]))
    if not all(math.isfinite(value) for point in points for value in point):
        raise PacketError("NaN и бесконечность не допускаются")
    return Packet(session, seq, ts, dropped, errors, bool(flags & 1), points)


def encode(packet: Packet) -> bytes:
    """Упаковка для эмулятора, не используется при сетевом приёме."""
    if not 1 <= len(packet.points) <= MAX_POINTS:
        raise PacketError("Требуется от 1 до 20 точек")
    for name in ("session", "sequence", "timestamp_us", "dropped_points", "send_errors"):
        value = getattr(packet, name)
        if type(value) is not int or not 0 <= value <= 0xFFFFFFFF:
            raise PacketError(f"{name} должен быть uint32")
    if type(packet.simulated) is not bool:
        raise PacketError("simulated должен быть bool")
    if not all(len(p) == 3 and all(math.isfinite(v) for v in p) for p in packet.points):
        raise PacketError("Требуются конечные тройки XYZ")
    try:
        header = HEADER.pack(b"LDR1", 1, int(packet.simulated), len(packet.points),
                             packet.session, packet.sequence, packet.timestamp_us,
                             packet.dropped_points, packet.send_errors, 0)
        return header + b"".join(POINT.pack(*p) for p in packet.points)
    except (OverflowError, struct.error) as exc:
        raise PacketError("Значение не представимо в формате пакета") from exc
