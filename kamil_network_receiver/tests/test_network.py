from dataclasses import replace
from pathlib import Path
import socket
import sys
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from kamil_network_receiver import NetworkReceiver, ReceiverConfig
from kamil_network_receiver.mock_sender import serve, make_points
from kamil_network_receiver.parser import ACK, SUBSCRIBE, Packet, encode, decode


def wait_until(predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        threading.Event().wait(0.005)
    raise AssertionError("Условие не выполнено за отведённое время")


class NetworkTests(unittest.TestCase):
    def setUp(self):
        self.board = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.board.bind(("127.0.0.1", 0))
        self.board.settimeout(2)
        self.addCleanup(self.board.close)
        self.config = ReceiverConfig(esp_host="127.0.0.1", esp_port=self.board.getsockname()[1],
                                     bind_host="127.0.0.1", local_port=0,
                                     heartbeat_interval=0.1, socket_timeout=0.02)
        self.receiver = NetworkReceiver(self.config)
        self.addCleanup(self.receiver.stop)

    def subscribe(self):
        self.receiver.start()
        data, peer = self.board.recvfrom(100)
        self.assertEqual(data, SUBSCRIBE)
        self.board.sendto(ACK, peer)
        return peer

    def send(self, peer, seq=0, points=((1.25, -0.5, 2.0),), session=123):
        self.board.sendto(encode(Packet(session, seq, 100, 7, 2, True, points)), peer)

    def test_subscription_ack_and_heartbeat(self):
        self.subscribe()
        data, peer = self.board.recvfrom(100)
        self.assertEqual(data, SUBSCRIBE)
        self.board.sendto(ACK, peer)
        wait_until(lambda: self.receiver.stats().acknowledgements == 2)
        self.assertGreaterEqual(self.receiver.stats().subscriptions, 2)

    def test_loopback_known_batch(self):
        peer = self.subscribe()
        points = make_points(0, 20)
        self.send(peer, points=points)
        wait_until(lambda: self.receiver.stats().accepted_packets == 1)
        expected = decode(encode(Packet(123, 0, 100, 7, 2, True, points))).points
        self.assertEqual(self.receiver.get_batch(), list(expected))
        s = self.receiver.stats()
        self.assertEqual((s.board_dropped_points, s.board_send_errors, s.timestamp_us), (7, 2, 100))

    def test_malformed_then_valid_and_foreign(self):
        peer = self.subscribe()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as foreign:
            foreign.sendto(b"bad", peer)
        self.board.sendto(b"", peer)
        self.board.sendto(b"x" * 60000, peer)
        self.send(peer)
        wait_until(lambda: self.receiver.stats().accepted_packets == 1)
        s = self.receiver.stats()
        self.assertEqual((s.parse_errors, s.foreign_datagrams, s.decoded_points), (2, 1, 1))
        self.assertEqual(len(self.receiver.get_batch()), 1)

    def test_duplicates_gaps_late_and_session(self):
        peer = self.subscribe()
        for seq in (0xFFFFFFFE, 0xFFFFFFFF, 0, 3, 3, 2):
            self.send(peer, seq=seq)
        self.send(peer, session=456)
        self.send(peer, seq=4)
        wait_until(lambda: self.receiver.stats().valid_packets == 8)
        s = self.receiver.stats()
        self.assertEqual((s.accepted_packets, s.gaps, s.duplicates, s.late_packets,
                          s.session_changes, s.retired_packets), (5, 2, 1, 1, 1, 1))

    def test_queue_overflow_does_not_stop_network(self):
        self.receiver = NetworkReceiver(replace(self.config, queue_capacity=2))
        self.addCleanup(self.receiver.stop)
        peer = self.subscribe()
        self.send(peer, points=make_points(0, 20))
        self.send(peer, seq=1, points=make_points(0, 20))
        wait_until(lambda: self.receiver.stats().accepted_packets == 2)
        s = self.receiver.stats()
        self.assertEqual((s.queue_size, s.queue_dropped, s.enqueued_points), (2, 38, 2))
        self.assertTrue(s.running)

    def test_idle_stop_bounded_and_port_released(self):
        self.subscribe()
        address = self.receiver.local_address
        started = time.monotonic()
        self.receiver.stop()
        self.assertLess(time.monotonic() - started, 1)
        self.assertFalse(self.receiver.running)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other:
            other.bind(address)

    def test_restart_resets_queue_and_stats(self):
        peer = self.subscribe()
        self.send(peer)
        wait_until(lambda: self.receiver.stats().accepted_packets == 1)
        self.receiver.stop()
        self.receiver.start()
        self.assertEqual(self.receiver.stats().accepted_packets, 0)
        self.assertEqual(self.receiver.get_batch(), [])
        self.send(self.receiver.local_address, seq=0)
        wait_until(lambda: self.receiver.stats().accepted_packets == 1)

    def test_idempotent_lifecycle_and_context_exception(self):
        self.receiver.stop()
        self.receiver.start()
        address = self.receiver.local_address
        self.receiver.start()
        self.assertEqual(self.receiver.local_address, address)
        self.receiver.stop()
        self.receiver.stop()
        with self.assertRaisesRegex(RuntimeError, "consumer"):
            with self.receiver:
                raise RuntimeError("consumer")
        self.assertFalse(self.receiver.running)

    def test_bind_failure_visible_to_caller(self):
        blocked = NetworkReceiver(replace(self.config, local_port=self.board.getsockname()[1]))
        with self.assertRaises(OSError):
            blocked.start()
        self.assertFalse(blocked.running)
        blocked.stop()

    def test_transient_send_and_receive_errors(self):
        real_socket = socket.socket
        class FaultSocket:
            def __init__(self, *args):
                self.inner = real_socket(*args)
                self.send_failed = self.recv_failed = False
            def __getattr__(self, name):
                return getattr(self.inner, name)
            def sendto(self, *args):
                if not self.send_failed:
                    self.send_failed = True
                    raise OSError("temporary send failure")
                return self.inner.sendto(*args)
            def recvfrom(self, *args):
                if not self.recv_failed:
                    self.recv_failed = True
                    raise ConnectionResetError("temporary receive failure")
                return self.inner.recvfrom(*args)
        with patch("kamil_network_receiver.receiver.socket.socket", FaultSocket):
            peer = self.subscribe()
            self.send(peer)
            wait_until(lambda: self.receiver.stats().accepted_packets == 1)
            self.assertEqual(self.receiver.stats().network_errors, 2)
            self.receiver.stop()

    def test_mock_finite_stream_and_coordinates(self):
        errors = []
        sent = []
        stop = threading.Event()
        def sender():
            try:
                sent.append(serve(self.board, stop, packets=30, batch_points=20, packet_hz=100))
            except Exception as exc:
                errors.append(exc)
        thread = threading.Thread(target=sender)
        thread.start()
        try:
            self.receiver.start()
            thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(sent, [30])
            wait_until(lambda: self.receiver.stats().accepted_packets == 30)
            expected = decode(encode(Packet(1, 0, 0, 0, 0, True, make_points(0, 20)))).points * 30
            self.assertEqual(self.receiver.get_batch(1000), list(expected))
            self.assertEqual(self.receiver.stats().parse_errors, 0)
        finally:
            stop.set()
            thread.join(2)

    def test_mock_timeout_without_subscription(self):
        with self.assertRaises(TimeoutError):
            serve(self.board, threading.Event(), wait_timeout=0.05)

    def test_mock_direct_target_and_injected_gaps(self):
        self.receiver.start()
        sent = serve(self.board, threading.Event(), target=self.receiver.local_address,
                     packets=10, drop_every=3, batch_points=1, packet_hz=100)
        self.assertEqual(sent, 7)
        wait_until(lambda: self.receiver.stats().accepted_packets == 7)
        self.assertEqual(self.receiver.stats().gaps, 3)
        self.assertEqual(len(self.receiver.get_batch()), 7)

    def test_stats_snapshot_is_independent(self):
        self.subscribe()
        s = self.receiver.stats()
        s.parse_errors = 999
        self.assertEqual(self.receiver.stats().parse_errors, 0)


if __name__ == "__main__":
    unittest.main()
