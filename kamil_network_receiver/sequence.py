"""Наблюдение номеров по модулю 2**32; пропуск не равен доказанной потере."""
from collections import deque


class SequenceTracker:
    def __init__(self, history_size: int = 4096) -> None:
        if history_size < 1:
            raise ValueError("history_size должен быть положительным")
        self.session: int | None = None
        self.last: int | None = None
        self.gaps = self.duplicates = self.late = self.restarts = self.retired_packets = 0
        self._history_size = history_size
        self._seen: set[int] = set()
        self._order: deque[int] = deque()
        self._retired: deque[int] = deque(maxlen=16)

    def _remember(self, seq: int) -> None:
        if len(self._order) == self._history_size:
            self._seen.remove(self._order.popleft())
        self._order.append(seq)
        self._seen.add(seq)

    def observe(self, session: int, seq: int) -> bool:
        if session != self.session:
            if session in self._retired:
                self.retired_packets += 1
                return False
            if self.session is not None:
                self._retired.append(self.session)
                self.restarts += 1
            self.session, self.last = session, seq
            self._seen.clear()
            self._order.clear()
            self._remember(seq)
            return True
        if seq in self._seen:
            self.duplicates += 1
            return False
        assert self.last is not None
        delta = (seq - self.last) & 0xFFFFFFFF
        self._remember(seq)
        if delta == 0 or delta >= 0x80000000:
            self.late += 1
            return False
        self.gaps += delta - 1
        self.last = seq
        return True
