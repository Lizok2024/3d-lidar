"""Независимые проверки против неизменённых файлов Максима, если они доступны."""
import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from kamil_network_receiver.parser import Packet, decode, encode

ROOT = Path(__file__).resolve().parents[1]
MAXIM = ROOT.parent / "esp32_lidar_udp" / "esp32_lidar_udp"


class CompatibilityTests(unittest.TestCase):
    @unittest.skipUnless((MAXIM / "pc/protocol.py").is_file(), "Нет исходников Максима")
    def test_maxim_python_encoder_decoder(self):
        # exec из прочитанного файла не создаёт __pycache__ в проекте Максима.
        spec = importlib.util.spec_from_file_location("maxim_protocol_reference", MAXIM / "pc/protocol.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        try:
            exec(compile((MAXIM / "pc/protocol.py").read_text(encoding="utf-8"),
                         str(MAXIM / "pc/protocol.py"), "exec"), module.__dict__)
            for count in (1, 5, 20):
                p = Packet(123, 0xFFFFFFFF, 456, 7, 2, True,
                           tuple((i + 0.25, -i - 0.5, i / 4) for i in range(count)))
                other = module.Packet(**vars(p))
                self.assertEqual(decode(module.encode(other)), p)
                self.assertEqual(module.decode(encode(p)), other)
        finally:
            sys.modules.pop(spec.name, None)

    def test_real_cpp_packetizer(self):
        compiler = shutil.which("g++") or shutil.which("clang++")
        if not compiler or not (MAXIM / "tests/protocol_native.cpp").is_file():
            self.skipTest("Нужны C++ компилятор и исходники Максима")
        temp_root = ROOT / "tmp"
        temp_root.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=temp_root) as folder:
            binary = Path(folder) / "protocol_native.exe"
            subprocess.run([compiler, "-std=c++11", "-Wall", "-Wextra", "-Werror",
                            "-I", str(MAXIM / "firmware/include"),
                            str(MAXIM / "tests/protocol_native.cpp"), "-o", str(binary)],
                           check=True, capture_output=True, timeout=60)
            result = subprocess.run([str(binary)], check=True, capture_output=True, text=True, timeout=10)
        data = bytes.fromhex(result.stdout.strip())
        expected = Packet(0x12345678, 0xFFFFFFFF, 0xFFFFFF00, 7, 2, True, ((1.25, -2.5, 0.),))
        self.assertEqual(decode(data), expected)
        self.assertEqual(encode(expected), data)


if __name__ == "__main__":
    unittest.main()
