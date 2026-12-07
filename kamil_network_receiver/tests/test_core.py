from dataclasses import replace
from pathlib import Path
import random
import struct
import sys
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from kamil_network_receiver.config import ReceiverConfig
from kamil_network_receiver.parser import Packet, PacketError, decode, encode
from kamil_network_receiver.point_buffer import PointBuffer
from kamil_network_receiver.sequence import SequenceTracker


def packet(seq=0, session=123, points=((1.25, -2.5, 0.0),)):
    return Packet(session, seq, 1234, 7, 2, True, points)


class ParserTests(unittest.TestCase):
    def test_known_wire_bytes(self):
        # Независимый литерал, соответствующий protocol_native.cpp Максима.
        data = bytes.fromhex("4c4452310101010078563412ffffffff00ffffff070000000200000000000000"
                             "0000a03f000020c000000000")
        expected = Packet(0x12345678, 0xFFFFFFFF, 0xFFFFFF00, 7, 2, True, ((1.25, -2.5, 0.0),))
        self.assertEqual(decode(data), expected)
        self.assertEqual(encode(expected), data)

    def test_batch_20_order(self):
        p = packet(points=tuple((float(i), -float(i), i / 4) for i in range(20)))
        self.assertEqual(len(encode(p)), 272)
        self.assertEqual(decode(encode(p)), p)

    def test_random_float32_roundtrip(self):
        rng = random.Random(42)
        for _ in range(200):
            points = tuple(tuple(rng.uniform(-100, 100) for _ in range(3))
                           for _ in range(rng.randint(1, 20)))
            got = decode(encode(packet(points=points)))
            expected = tuple(struct.unpack("<fff", struct.pack("<fff", *p)) for p in points)
            self.assertEqual(got.points, expected)

    def test_empty_and_all_short_headers(self):
        data = encode(packet())
        for length in range(32):
            with self.subTest(length=length), self.assertRaises(PacketError):
                decode(data[:length])

    def test_truncation_and_extra_bytes(self):
        data = encode(packet())
        for bad in (data[:32], data[:-1], data + b"x", data * 2):
            with self.subTest(bad=bad), self.assertRaises(PacketError):
                decode(bad)

    def test_invalid_header_fields(self):
        for offset, value in ((0, 0), (4, 2), (5, 2), (6, 0), (6, 21), (7, 1), (28, 1)):
            bad = bytearray(encode(packet()))
            bad[offset] = value
            with self.subTest(offset=offset), self.assertRaises(PacketError):
                decode(bad)

    def test_nan_inf_any_axis(self):
        for value in (float("nan"), float("inf"), -float("inf")):
            for axis in range(3):
                coords = [0.0] * 3
                coords[axis] = value
                bad = encode(packet())[:32] + struct.pack("<fff", *coords)
                with self.subTest(value=value, axis=axis), self.assertRaises(PacketError):
                    decode(bad)

    def test_real_flag_negative_zero_and_metadata(self):
        p = replace(packet(points=((-0.0, -1.0, 0.0),)), simulated=False)
        self.assertEqual(decode(encode(p)), p)

    def test_encoder_rejects_invalid_values(self):
        bad = [replace(packet(), points=()), replace(packet(), points=((0., 0., 0.),) * 21),
               replace(packet(), points=((1., 2.),)), replace(packet(), sequence=-1),
               replace(packet(), sequence=2**32), replace(packet(), simulated=2),
               replace(packet(), points=((float("nan"), 0., 0.),)),
               replace(packet(), points=((1e300, 0., 0.),))]
        for p in bad:
            with self.subTest(p=p), self.assertRaises(PacketError):
                encode(p)


class SequenceTests(unittest.TestCase):
    def test_wrap_without_gap(self):
        tracker = SequenceTracker()
        for seq in (0xFFFFFFFE, 0xFFFFFFFF, 0, 1):
            self.assertTrue(tracker.observe(1, seq))
        self.assertEqual(tracker.gaps, 0)

    def test_gap_duplicate_and_late_distinct(self):
        t = SequenceTracker()
        self.assertTrue(t.observe(1, 0))
        self.assertTrue(t.observe(1, 3))
        self.assertFalse(t.observe(1, 1))
        self.assertFalse(t.observe(1, 1))
        self.assertFalse(t.observe(1, 3))
        self.assertEqual((t.gaps, t.late, t.duplicates), (2, 1, 2))

    def test_new_session_and_retired_packet(self):
        t = SequenceTracker()
        self.assertTrue(t.observe(1, 50))
        self.assertTrue(t.observe(2, 0))
        self.assertFalse(t.observe(1, 51))
        self.assertEqual((t.restarts, t.retired_packets, t.gaps), (1, 1, 0))

    def test_half_range_is_late(self):
        t = SequenceTracker()
        t.observe(1, 0)
        self.assertFalse(t.observe(1, 0x80000000))
        self.assertEqual(t.gaps, 0)

    def test_history_is_bounded(self):
        t = SequenceTracker(history_size=3)
        for seq in range(10):
            t.observe(1, seq)
        self.assertEqual(len(t._seen), 3)
        self.assertFalse(t.observe(1, 0))
        self.assertEqual(t.late, 1)  # Старый дубликат вне окна не отличим от позднего.


class BufferTests(unittest.TestCase):
    def test_get_batches_and_empty(self):
        b = PointBuffer(10)
        coords = [(float(i), 0., 0.) for i in range(5)]
        self.assertEqual(b.put_batch(coords), 5)
        self.assertEqual(b.get_batch(2), coords[:2])
        self.assertEqual(b.get_batch(10), coords[2:])
        self.assertEqual(b.get_batch(), [])
        self.assertEqual(b.stats().dequeued, 5)

    def test_drop_newest_partial_batch(self):
        b = PointBuffer(2)
        coords = [(float(i), 0., 0.) for i in range(5)]
        self.assertEqual(b.put_batch(coords), 2)
        self.assertEqual(b.stats().dropped, 3)
        self.assertEqual(b.get_batch(), coords[:2])
        self.assertEqual(b.put_batch(coords[2:3]), 1)

    def test_concurrent_producers_consumers(self):
        b = PointBuffer(4000)
        threads = [threading.Thread(target=b.put_batch,
                   args=([(float(i * 1000 + j), 0., 0.) for j in range(1000)],)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(2)
            self.assertFalse(t.is_alive())
        results = []
        lock = threading.Lock()
        def consume():
            while batch := b.get_batch(17):
                with lock:
                    results.extend(batch)
        readers = [threading.Thread(target=consume) for _ in range(3)]
        for t in readers:
            t.start()
        for t in readers:
            t.join(2)
            self.assertFalse(t.is_alive())
        self.assertEqual(len(results), 4000)
        self.assertEqual(len(set(results)), 4000)
        self.assertEqual(b.stats().dropped, 0)

    def test_invalid_capacity_limit(self):
        for n in (0, -1, 1.5, True):
            with self.assertRaises(ValueError):
                PointBuffer(n)
            with self.assertRaises(ValueError):
                PointBuffer().get_batch(n)


class ConfigTests(unittest.TestCase):
    def test_defaults_and_ephemeral_port(self):
        self.assertEqual(ReceiverConfig().esp_port, 4210)
        self.assertEqual(ReceiverConfig(local_port=0).local_port, 0)

    def test_invalid_config(self):
        for kwargs in ({"esp_host": "hostname"}, {"local_port": -1}, {"esp_port": 0},
                       {"queue_capacity": 0}, {"socket_timeout": 10},
                       {"heartbeat_interval": 5}, {"heartbeat_interval": float("nan")},
                       {"socket_buffer_bytes": 100}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                ReceiverConfig(**kwargs)


if __name__ == "__main__":
    unittest.main()
