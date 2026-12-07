"""Ограниченная очередь: новые точки при переполнении отбрасываются."""
from collections.abc import Iterable
from dataclasses import dataclass
from queue import Queue, Empty, Full
from threading import Lock

from .parser import Point


@dataclass(frozen=True)
class BufferStats:
    size: int
    capacity: int
    enqueued: int
    dequeued: int
    dropped: int


class PointBuffer:
    def __init__(self, capacity: int = 20000) -> None:
        if type(capacity) is not int or capacity <= 0:
            raise ValueError("capacity должен быть положительным целым числом")
        self._queue: Queue[Point] = Queue(maxsize=capacity)
        self._lock = Lock()
        self._enqueued = self._dequeued = self._dropped = 0

    def put_batch(self, points: Iterable[Point]) -> int:
        """Неблокирующая запись. Возвращает число помещённых точек."""
        accepted = 0
        with self._lock:
            for point in points:
                try:
                    self._queue.put_nowait(point)
                except Full:
                    self._dropped += 1
                else:
                    accepted += 1
            self._enqueued += accepted
        return accepted

    def get_batch(self, limit: int = 1000) -> list[Point]:
        """Забрать до limit точек без ожидания новых данных."""
        if type(limit) is not int or limit <= 0:
            raise ValueError("limit должен быть положительным целым числом")
        result = []
        with self._lock:
            for _ in range(limit):
                try:
                    result.append(self._queue.get_nowait())
                except Empty:
                    break
                self._queue.task_done()
            self._dequeued += len(result)
        return result

    def stats(self) -> BufferStats:
        with self._lock:
            return BufferStats(self._queue.qsize(), self._queue.maxsize,
                               self._enqueued, self._dequeued, self._dropped)
