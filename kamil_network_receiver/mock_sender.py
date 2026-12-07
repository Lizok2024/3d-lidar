"""Эмулятор LDR1: подписка как на ESP32 или прямая отправка на заданный адрес."""
import argparse
import math
from pathlib import Path
import secrets
import socket
import sys
import threading
import time

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from kamil_network_receiver.parser import ACK, SUBSCRIBE, Packet, Point, encode
else:
    from .parser import ACK, SUBSCRIBE, Packet, Point, encode

KNOWN_POINTS: tuple[Point, ...] = ((1.25, -0.5, 2.0), (0.0, 0.0, 0.0),
                                   (-2.5, 3.125, -1.0), (0.1, -0.2, 0.3))


def make_points(start: int, count: int) -> tuple[Point, ...]:
    return tuple(KNOWN_POINTS[i % len(KNOWN_POINTS)] for i in range(start, start + count))


def serve(sock: socket.socket, stop: threading.Event, *, packet_hz: float = 100,
          batch_points: int = 5, packets: int = 100, session: int = 12345,
          start_sequence: int = 0, target: tuple[str, int] | None = None,
          wait_timeout: float = 10.0, drop_every: int = 0) -> int:
    """Возвращает число отправленных датаграмм; packets=0 означает до stop.

    При drop_every счётчик sequence увеличивается и для намеренно пропущенных
    отправок. packets ограничивает число попыток, а не доставленных сообщений.
    """
    if (not math.isfinite(packet_hz) or packet_hz <= 0 or not 1 <= batch_points <= 20
            or packets < 0 or drop_every < 0 or not math.isfinite(wait_timeout) or wait_timeout <= 0
            or not 0 <= session <= 0xFFFFFFFF or not 0 <= start_sequence <= 0xFFFFFFFF):
        raise ValueError("Некорректные параметры эмулятора")
    started = time.monotonic()
    peer = target
    peer_at = started
    next_send = started
    attempts = sent = index = 0
    while not stop.is_set() and (packets == 0 or attempts < packets):
        now = time.monotonic()
        active = peer is not None and (target is not None or now - peer_at < 5)
        if not active and now - peer_at >= wait_timeout:
            raise TimeoutError("Не получена действующая подписка")
        if active and now >= next_send:
            packet = Packet(session, (start_sequence + attempts) & 0xFFFFFFFF,
                            int((now - started) * 1e6) & 0xFFFFFFFF, 0, 0, True,
                            make_points(index, batch_points))
            index += batch_points
            attempts += 1
            if not drop_every or attempts % drop_every:
                sock.sendto(encode(packet), peer)
                sent += 1
            # Сохраняем расписание при округлении таймаутов Windows. После
            # долгой паузы не пытаемся отправить весь накопленный долг.
            next_send = max(next_send + 1 / packet_hz, now)
            continue
        timeout = min(0.05, max(0.001, next_send - now)) if active else 0.05
        sock.settimeout(timeout)
        try:
            data, source = sock.recvfrom(65535)
        except (socket.timeout, ConnectionResetError):
            continue
        now = time.monotonic()
        if target is None and data == SUBSCRIBE and (peer is None or source == peer or now - peer_at >= 5):
            peer, peer_at = source, now
            sock.sendto(ACK, peer)
    return sent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1", help="адрес сокета эмулятора")
    parser.add_argument("--port", type=int, default=4210)
    parser.add_argument("--target", help="прямая отправка без подписки (IPv4 получателя)")
    parser.add_argument("--target-port", type=int, default=4211)
    parser.add_argument("--packet-hz", type=float, default=100)
    parser.add_argument("--batch-points", type=int, default=5)
    parser.add_argument("--packets", type=int, default=100, help="0: до Ctrl+C")
    parser.add_argument("--session", type=int, default=None)
    parser.add_argument("--start-sequence", type=int, default=0)
    parser.add_argument("--wait-timeout", type=float, default=10)
    parser.add_argument("--drop-every", type=int, default=0)
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535 or not 1 <= args.target_port <= 65535:
        parser.error("Некорректный порт")
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind((args.host, args.port))
            print(f"Эмулятор {sock.getsockname()}; ожидание подписки или прямая отправка", flush=True)
            count = serve(sock, threading.Event(), packet_hz=args.packet_hz,
                          batch_points=args.batch_points, packets=args.packets,
                          session=secrets.randbits(32) if args.session is None else args.session,
                          start_sequence=args.start_sequence,
                          target=(args.target, args.target_port) if args.target else None,
                          wait_timeout=args.wait_timeout, drop_every=args.drop_every)
            print(f"Отправлено UDP-пакетов: {count}", flush=True)
        return 0
    except KeyboardInterrupt:
        return 0
    except (ValueError, OSError) as exc:
        parser.exit(1, f"Ошибка эмулятора: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
