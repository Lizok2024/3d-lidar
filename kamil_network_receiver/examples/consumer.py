"""Пример подключения обработчика Полины/Димы без реализации их алгоритмов."""
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from kamil_network_receiver import NetworkReceiver, ReceiverConfig
from kamil_network_receiver.parser import Point


def consume(points: list[Point]) -> None:
    # Замените тело вызовом вашего обработчика. Здесь только демонстрация API.
    print(f"Обработчик получил {len(points)} точек; первая: {points[0]}")


def main() -> None:
    config = ReceiverConfig(esp_host="127.0.0.1")  # Для платы: 192.168.4.1
    try:
        with NetworkReceiver(config) as receiver:
            while receiver.running:
                points = receiver.get_batch(500)
                if points:
                    consume(points)
                time.sleep(0.1)
            if receiver.stats().fatal_error:
                raise RuntimeError(receiver.stats().fatal_error)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
