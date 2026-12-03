import os
import struct
import subprocess
import sys
import time
import unittest

from imgstudio import winclip


def dib(header_size, bits, compression, colors_used=0, width=4, height=2, pixels=b""):
    header = struct.pack("<IiiHHIIiiII", header_size, width, height, 1, bits, compression, len(pixels), 0, 0,
                         colors_used, 0)
    return header + b"\x00" * (header_size - 40), pixels


class DibToBmpTest(unittest.TestCase):
    def offset(self, data):
        self.assertEqual(data[:2], b"BM")
        size, _r1, _r2, offset = struct.unpack_from("<IHHI", data, 2)
        self.assertEqual(size, len(data))
        return offset

    def test_24_bit_rgb(self):
        head, _ = dib(40, 24, 0)
        self.assertEqual(self.offset(winclip.dib_to_bmp_bytes(head + b"\x01" * 24)), 54)

    def test_32_bit_bitfields_from_the_picture_viewer(self):
        head, _ = dib(40, 32, 3)
        masks = struct.pack("<III", 0xFF0000, 0xFF00, 0xFF)
        self.assertEqual(self.offset(winclip.dib_to_bmp_bytes(head + masks + b"\x02" * 32)), 66)

    def test_v5_header_keeps_masks_inside(self):
        head, _ = dib(124, 32, 3)
        self.assertEqual(self.offset(winclip.dib_to_bmp_bytes(head + b"\x03" * 32)), 138)

    def test_8_bit_palette(self):
        head, _ = dib(40, 8, 0)
        self.assertEqual(self.offset(winclip.dib_to_bmp_bytes(head + b"\x00" * 1024 + b"\x04" * 8)), 54 + 1024)

    def test_bmp_file_back_to_dib_drops_padding_gap(self):
        head, _ = dib(40, 24, 0)
        pixels = bytes(range(24))
        gap = b"\xee" * 10
        bmp = b"BM" + struct.pack("<IHHI", 14 + 40 + 10 + 24, 0, 0, 14 + 40 + 10) + head + gap + pixels
        self.assertEqual(winclip.bmp_bytes_to_dib(bmp), head + pixels)

    def test_round_trip(self):
        head, _ = dib(40, 32, 3)
        packed = head + struct.pack("<III", 0xFF0000, 0xFF00, 0xFF) + bytes(range(32))
        self.assertEqual(winclip.bmp_bytes_to_dib(winclip.dib_to_bmp_bytes(packed)), packed)

    def test_incomplete_data_is_not_an_image(self):
        head, _ = dib(40, 24, 0)
        for broken in (b"", head[:4], head[:20]):
            with self.assertRaises(ValueError):
                winclip.dib_to_bmp_bytes(broken)
        with self.assertRaises(ValueError):
            winclip.bmp_bytes_to_dib(b"BM\x00\x00")

    def test_a_header_that_claims_more_than_there_is_is_not_an_image(self):
        with self.assertRaises(ValueError):
            winclip.dib_to_bmp_bytes(struct.pack("<I", 0xFFFFFFF0) + b"\x00" * 60)
        head, _ = dib(40, 8, 0)
        with self.assertRaises(ValueError):  # an 8-bit image without its palette
            winclip.dib_to_bmp_bytes(head + b"\x04" * 8)


@unittest.skipUnless(os.environ.get("AISTUDIO_CLIPBOARD_TESTS") == "1", "touches the real clipboard")
class LiveClipboardTest(unittest.TestCase):
    def test_a_single_attempt_gives_up_at_once_while_another_program_holds_the_clipboard(self):
        hold = ("import ctypes, sys, time\nu = ctypes.WinDLL('user32')\nassert u.OpenClipboard(None)\n"
                "print('held', flush=True)\ntime.sleep(1.0)\nu.CloseClipboard()\n")
        holder = subprocess.Popen([sys.executable, "-c", hold], stdout=subprocess.PIPE)
        try:
            self.assertEqual(holder.stdout.readline().strip(), b"held")
            started = time.perf_counter()
            with self.assertRaises(winclip.ClipboardError):
                winclip.read(winclip.CF_UNICODETEXT, attempts=1)
            self.assertLess(time.perf_counter() - started, 0.1)
        finally:
            holder.wait(5)
            holder.stdout.close()

    def test_backup_write_restore(self):
        saved = winclip.backup()
        try:
            text = "AIImageStudio 剪贴板测试".encode("utf-16-le") + b"\x00\x00"
            before = winclip.sequence_number()
            winclip.write([(winclip.CF_UNICODETEXT, text)])
            self.assertNotEqual(winclip.sequence_number(), before)
            self.assertEqual(winclip.read(winclip.CF_UNICODETEXT)[:len(text)], text)
            head, _ = dib(40, 24, 0, width=1, height=1)
            winclip.write([(winclip.CF_DIB, head + b"\x10\x20\x30\x00")])
            self.assertEqual(winclip.read_dib()[:40], head)
        finally:
            winclip.write(saved)


if __name__ == "__main__":
    unittest.main()
