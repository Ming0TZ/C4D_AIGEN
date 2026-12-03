import base64
import os
import struct
import tempfile
import unittest
import zlib

from imgstudio import imaging, store

RED, GREEN, BLUE = (255, 0, 0), (0, 255, 0), (0, 0, 255)
# A real 32×18 JPEG of one flat colour.
JPEG_32X18 = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAA0JCgsKCA0LCgsODg0PEyAVExISEyccHhcgLikxMC4pLSwzOko+MzZGNywtQFdBRkxO"
    "UlNSMj5aYVpQYEpRUk//2wBDAQ4ODhMREyYVFSZPNS01T09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09P"
    "T09PT09PT0//wAARCAASACADASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAT/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QA"
    "FQEBAQAAAAAAAAAAAAAAAAAAAAX/xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oADAMBAAIRAxEAPwCEBeRAAAAAAH//2Q==")


def png_bytes(rows):
    """A PNG file from rows of (r, g, b) pixels."""
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + b"".join(bytes(pixel) for pixel in row) for row in rows)
    header = struct.pack(">IIBBBBB", len(rows[0]), len(rows), 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def bands(width, *strips):
    """Rows for horizontal strips of flat colour, top to bottom: (number of rows, colour), …"""
    return [[colour] * width for count, colour in strips for _ in range(count)]


def png_pixels(path):
    """The rows of (r, g, b) pixels in an 8-bit PNG file, read without any image library."""
    with open(path, "rb") as f:
        data = f.read()
    position, packed = 8, b""
    while position < len(data):
        length, tag = struct.unpack(">I4s", data[position:position + 8])
        body = data[position + 8:position + 8 + length]
        if tag == b"IHDR":
            width, height, depth, colour, _compression, _filter, interlace = struct.unpack(">IIBBBBB", body)
        elif tag == b"IDAT":
            packed += body
        position += 12 + length
    assert depth == 8 and colour in (2, 6) and not interlace, (depth, colour, interlace)
    step = 3 if colour == 2 else 4
    raw, stride = zlib.decompress(packed), width * step
    rows, above = [], bytes(stride)
    for y in range(height):
        kind, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            left = line[i - step] if i >= step else 0
            up, corner = above[i], above[i - step] if i >= step else 0
            if kind == 1:
                line[i] = (line[i] + left) & 255
            elif kind == 2:
                line[i] = (line[i] + up) & 255
            elif kind == 3:
                line[i] = (line[i] + (left + up) // 2) & 255
            elif kind == 4:
                guess = left + up - corner
                nearest = min((abs(guess - left), 0, left), (abs(guess - up), 1, up), (abs(guess - corner), 2, corner))
                line[i] = (line[i] + nearest[2]) & 255
        rows.append([tuple(line[x * step:x * step + 3]) for x in range(width)])
        above = line
    return rows


class CropBoxTest(unittest.TestCase):
    def test_a_16_to_9_image_gives_up_equal_strips_at_the_top_and_bottom_for_21_to_9(self):
        self.assertEqual(imaging.crop_box(1376, 768, "21:9"), (0, 89, 1376, 590))
        self.assertEqual(imaging.crop_box(224, 126, "21:9"), (0, 15, 224, 96))

    def test_an_image_wider_than_the_shape_gives_up_its_sides(self):
        self.assertEqual(imaging.crop_box(672, 288, "3:2"), (120, 0, 432, 288))

    def test_an_image_of_that_shape_is_kept_whole(self):
        self.assertEqual(imaging.crop_box(1920, 1080, "16:9"), (0, 0, 1920, 1080))


class CropToRatioTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, data):
        path = os.path.join(self.tmp.name, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def test_a_png_keeps_exactly_its_middle_band(self):
        path = self.write("宽图.png", png_bytes(bands(224, (15, RED), (96, GREEN), (15, BLUE))))
        self.assertEqual(imaging.crop_to_ratio(path, "21:9"), (224, 96))
        rows = png_pixels(path)
        self.assertEqual((len(rows[0]), len(rows)), (224, 96))
        self.assertEqual({pixel for row in rows for pixel in row}, {GREEN})
        self.assertEqual(os.listdir(self.tmp.name), ["宽图.png"])

    def test_a_jpeg_stays_a_jpeg(self):
        path = self.write("a.jpg", JPEG_32X18)
        self.assertEqual(imaging.crop_to_ratio(path, "21:9"), (32, 14))
        self.assertEqual(store.image_size(path), (32, 14))
        self.assertTrue(store.image_complete(path))

    def test_an_image_of_that_shape_is_not_rewritten(self):
        data = png_bytes(bands(42, (18, GREEN)))
        path = self.write("a.png", data)
        self.assertEqual(imaging.crop_to_ratio(path, "21:9"), (42, 18))
        with open(path, "rb") as f:
            self.assertEqual(f.read(), data)

    def test_a_file_that_cannot_be_cropped_is_left_as_it_was(self):
        for name, data in (("broken.png", b"not an image at all"),
                           ("picture.webp", png_bytes(bands(224, (126, GREEN))))):
            path = self.write(name, data)
            with self.assertRaises(imaging.ImagingError):
                imaging.crop_to_ratio(path, "21:9")
            with open(path, "rb") as f:
                self.assertEqual(f.read(), data)
        with self.assertRaises(imaging.ImagingError):
            imaging.crop_to_ratio(os.path.join(self.tmp.name, "missing.png"), "21:9")
        self.assertEqual(sorted(os.listdir(self.tmp.name)), ["broken.png", "picture.webp"])


if __name__ == "__main__":
    unittest.main()
