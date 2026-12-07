"""Консольная диагностика; вывод выполняется только в основном потоке."""
import argparse
from dataclasses import asdict
import json
import logging
import math
from pathlib import Path
import sys
import threading
import time

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from kamil_network_receiver.config import ReceiverConfig
    from kamil_network_receiver.receiver import NetworkReceiver
else:
    from .config import ReceiverConfig
    from .receiver import NetworkReceiver


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Приём LDR1 XYZ (метры) с ESP32")
    parser.add_argument("--esp", default="192.168.4.1", help="IPv4 платы")
    parser.add_argument("--port", type=int, default=4210, help="UDP-порт платы")
    parser.add_argument("--bind", default="0.0.0.0", help="локальный IPv4")
    parser.add_argument("--local-port", type=int, default=4211, help="0: свободный порт")
    parser.add_argument("--queue-capacity", type=int, default=20000)
    parser.add_argument("--socket-buffer", type=int, default=1048576, help="SO_RCVBUF, байт")
    parser.add_argument("--duration", type=float, default=0, help="секунды; 0: до Ctrl+C")
    parser.add_argument("--report-interval", type=float, default=1)
    parser.add_argument("--show-points", action="store_true", help="показывать выборку координат")
    parser.add_argument("--max-print", type=int, default=5, help="строк координат за сводку")
    parser.add_argument("--stats-json", type=Path, help="сохранить итоговую статистику")
    args = parser.parse_args(argv)
    if (not math.isfinite(args.duration) or args.duration < 0 or
            not math.isfinite(args.report_interval) or args.report_interval < 0.1 or args.max_print < 1):
        parser.error("некорректная длительность, интервал или предел вывода")
    try:
        config = ReceiverConfig(esp_host=args.esp, esp_port=args.port, bind_host=args.bind,
                                local_port=args.local_port, queue_capacity=args.queue_capacity,
                                socket_buffer_bytes=args.socket_buffer)
    except ValueError as exc:
        parser.error(str(exc))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    log = logging.getLogger("lidar")
    receiver = NetworkReceiver(config)
    pause = threading.Event()
    preview = []
    started = time.monotonic()
    next_report = started + args.report_interval
    interrupted = False
    try:
        with receiver:
            try:
                while not args.duration or time.monotonic() - started < args.duration:
                    batch = receiver.get_batch(1000)
                    if args.show_points:
                        preview.extend(batch[:max(0, args.max_print - len(preview))])
                    stats = receiver.stats()
                    if not stats.running:
                        raise RuntimeError(stats.fatal_error or "Поток неожиданно остановился")
                    now = time.monotonic()
                    if now >= next_report:
                        next_report = now + args.report_interval
                        log.info("packets=%d points=%d parse_errors=%d queue=%d queue_dropped=%d "
                                 "gaps=%d duplicates=%d late=%d ack=%d net_errors=%d simulated=%s",
                                 stats.accepted_packets, stats.decoded_points, stats.parse_errors,
                                 stats.queue_size, stats.queue_dropped, stats.gaps, stats.duplicates,
                                 stats.late_packets, stats.acknowledgements, stats.network_errors,
                                 stats.simulated)
                        for x, y, z in preview:
                            log.info("X: %.3f | Y: %.3f | Z: %.3f м", x, y, z)
                        preview.clear()
                        if stats.last_data_age is None or stats.last_data_age > 5:
                            log.warning("Нет свежих точек: проверьте Wi-Fi, адрес платы, подписку и датчик")
                        if stats.last_error:
                            log.warning("Последняя зарегистрированная ошибка: %s", stats.last_error)
                    pause.wait(0.01)
            except KeyboardInterrupt:
                interrupted = True
                log.info("Получен Ctrl+C")
        # Забираем остаток после закрытия сокета; консольный клиент является потребителем.
        while receiver.get_batch(1000):
            pass
        result = receiver.stats()
        log.info("Итог: %s", json.dumps(asdict(result), ensure_ascii=False))
        if args.stats_json:
            args.stats_json.write_text(json.dumps(asdict(result), ensure_ascii=False, indent=2),
                                       encoding="utf-8")
        return 0 if interrupted or result.accepted_packets else 2
    except (OSError, RuntimeError, TimeoutError) as exc:
        log.error("Не удалось выполнить приём: %s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
