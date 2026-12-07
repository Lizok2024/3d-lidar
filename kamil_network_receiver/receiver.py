"""Фоновый UDP-приёмник с подпиской и ограниченной очередью."""
from dataclasses import dataclass, replace
import logging
import socket
import threading
import time

from .config import ReceiverConfig
from .parser import ACK, SUBSCRIBE, PacketError, Point, decode
from .point_buffer import PointBuffer
from .sequence import SequenceTracker

logger = logging.getLogger(__name__)


@dataclass
class ReceiverStats:
    datagrams: int = 0
    bytes_received: int = 0
    foreign_datagrams: int = 0
    acknowledgements: int = 0
    subscriptions: int = 0
    valid_packets: int = 0
    accepted_packets: int = 0
    decoded_points: int = 0
    enqueued_points: int = 0
    parse_errors: int = 0
    network_errors: int = 0
    gaps: int = 0
    duplicates: int = 0
    late_packets: int = 0
    retired_packets: int = 0
    session_changes: int = 0
    queue_size: int = 0
    queue_dropped: int = 0
    dequeued_points: int = 0
    socket_buffer_bytes: int = 0
    session: int | None = None
    sequence: int | None = None
    timestamp_us: int | None = None
    board_dropped_points: int = 0
    board_send_errors: int = 0
    simulated: bool | None = None
    last_data_age: float | None = None
    last_error: str | None = None
    fatal_error: str | None = None
    running: bool = False


class NetworkReceiver:
    """start/stop идемпотентны; новый запуск создаёт пустую очередь и статистику.

    get_batch и stats безопасны в потоках потребителей. Вызывать start/stop
    рекомендуется из управляющего потока. Изменять config после создания нельзя.
    """

    def __init__(self, config: ReceiverConfig | None = None) -> None:
        self._config = config or ReceiverConfig()
        self._buffer = PointBuffer(self.config.queue_capacity)
        self._stop = threading.Event()
        self._lifecycle = threading.Lock()
        self._state = threading.Lock()
        self._thread: threading.Thread | None = None
        self._socket: socket.socket | None = None
        self._stats = ReceiverStats()
        self._tracker = SequenceTracker()
        self._last_data: float | None = None
        self._local_address: tuple[str, int] | None = None

    @property
    def config(self) -> ReceiverConfig:
        return self._config

    @property
    def local_address(self) -> tuple[str, int] | None:
        return self._local_address

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> "NetworkReceiver":
        with self._lifecycle:
            if self.running:
                return self
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                # Не разрешаем двум клиентам незаметно разделить один порт Windows.
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, self.config.socket_buffer_bytes)
                sock.bind((self.config.bind_host, self.config.local_port))
                sock.settimeout(self.config.socket_timeout)
                with self._state:
                    self._buffer = PointBuffer(self.config.queue_capacity)
                    self._stats = ReceiverStats(socket_buffer_bytes=sock.getsockopt(
                        socket.SOL_SOCKET, socket.SO_RCVBUF))
                    self._tracker = SequenceTracker()
                    self._last_data = None
                self._local_address = sock.getsockname()
                self._socket = sock
                self._stop.clear()
                self._thread = threading.Thread(target=self._run, args=(sock,),
                                                name="lidar-udp-receiver", daemon=True)
                self._thread.start()
            except BaseException:
                sock.close()
                self._socket = None
                raise
        logger.info("Приём на %s, подписка на %s:%s", self.local_address,
                    self.config.esp_host, self.config.esp_port)
        return self

    def stop(self) -> None:
        with self._lifecycle:
            self._stop.set()
            if self._thread is not None:
                self._thread.join(timeout=2.0)
                if self._thread.is_alive():
                    raise TimeoutError("Поток приёма не завершился за 2 секунды")
            self._socket = None
        logger.info("Приём остановлен, сокет закрыт")

    def __enter__(self) -> "NetworkReceiver":
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

    def get_batch(self, limit: int = 1000) -> list[Point]:
        with self._state:
            return self._buffer.get_batch(limit)

    def stats(self) -> ReceiverStats:
        with self._state:
            result = replace(self._stats)
            buffer = self._buffer.stats()
            tracker = self._tracker
            result.queue_size, result.queue_dropped = buffer.size, buffer.dropped
            result.enqueued_points, result.dequeued_points = buffer.enqueued, buffer.dequeued
            result.gaps, result.duplicates, result.late_packets = tracker.gaps, tracker.duplicates, tracker.late
            result.retired_packets, result.session_changes = tracker.retired_packets, tracker.restarts
            if self._last_data is not None:
                result.last_data_age = time.monotonic() - self._last_data
            result.running = self.running
            return result

    def _network_error(self, exc: OSError) -> None:
        with self._state:
            self._stats.network_errors += 1
            self._stats.last_error = str(exc)
        # Event.wait прерывается при stop; недоступная сеть не создаёт busy loop.
        self._stop.wait(self.config.socket_timeout)

    def _run(self, sock: socket.socket) -> None:
        board = (self.config.esp_host, self.config.esp_port)
        heartbeat = 0.0
        try:
            while not self._stop.is_set():
                now = time.monotonic()
                if now >= heartbeat:
                    heartbeat = now + self.config.heartbeat_interval
                    try:
                        sock.sendto(SUBSCRIBE, board)
                    except OSError as exc:
                        self._network_error(exc)
                    else:
                        with self._state:
                            self._stats.subscriptions += 1
                if self._stop.is_set():
                    break
                try:
                    sock.settimeout(min(self.config.socket_timeout,
                                        max(0.001, heartbeat - time.monotonic())))
                    data, source = sock.recvfrom(65535)
                except socket.timeout:
                    continue
                except OSError as exc:
                    self._network_error(exc)
                    continue
                with self._state:
                    self._stats.datagrams += 1
                    self._stats.bytes_received += len(data)
                    if source != board:
                        self._stats.foreign_datagrams += 1
                        continue
                    if data == ACK:
                        self._stats.acknowledgements += 1
                        continue
                    try:
                        packet = decode(data)
                    except PacketError as exc:
                        self._stats.parse_errors += 1
                        self._stats.last_error = str(exc)
                        continue
                    self._stats.valid_packets += 1
                    self._stats.decoded_points += len(packet.points)
                    if not self._tracker.observe(packet.session, packet.sequence):
                        continue
                    self._stats.accepted_packets += 1
                    self._buffer.put_batch(packet.points)
                    self._stats.session = packet.session
                    self._stats.sequence = packet.sequence
                    self._stats.timestamp_us = packet.timestamp_us
                    self._stats.board_dropped_points = packet.dropped_points
                    self._stats.board_send_errors = packet.send_errors
                    self._stats.simulated = packet.simulated
                    self._last_data = time.monotonic()
        except Exception as exc:
            with self._state:
                self._stats.fatal_error = f"{type(exc).__name__}: {exc}"
            self._stop.set()
        finally:
            sock.close()
