"""Draw a text CAPTCHA as a PNG image, in pure Python (no Pillow). Used by the local defended shop.

    text, png_bytes = make_captcha()          # e.g. "K7PXR4", b"\\x89PNG..."

Only easy-to-read characters are used (no 0/O, no 1/I). Each letter is a 5x7 pixel font, scaled, slanted and moved
up or down at random, on a noisy background with a few lines through it: easy for a human (or a vision model), hard
for a simple program that compares pixels.
"""
import random
import struct
import zlib

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
FONT = {
    "A": ".###.|#...#|#...#|#####|#...#|#...#|#...#", "B": "####.|#...#|#...#|####.|#...#|#...#|####.",
    "C": ".###.|#...#|#....|#....|#....|#...#|.###.", "D": "####.|#...#|#...#|#...#|#...#|#...#|####.",
    "E": "#####|#....|#....|####.|#....|#....|#####", "F": "#####|#....|#....|####.|#....|#....|#....",
    "G": ".###.|#...#|#....|#.###|#...#|#...#|.####", "H": "#...#|#...#|#...#|#####|#...#|#...#|#...#",
    "J": "..###|...#.|...#.|...#.|...#.|#..#.|.##..", "K": "#...#|#..#.|#.#..|##...|#.#..|#..#.|#...#",
    "L": "#....|#....|#....|#....|#....|#....|#####", "M": "#...#|##.##|#.#.#|#.#.#|#...#|#...#|#...#",
    "N": "#...#|#...#|##..#|#.#.#|#..##|#...#|#...#", "P": "####.|#...#|#...#|####.|#....|#....|#....",
    "Q": ".###.|#...#|#...#|#...#|#.#.#|#..#.|.##.#", "R": "####.|#...#|#...#|####.|#.#..|#..#.|#...#",
    "S": ".####|#....|#....|.###.|....#|....#|####.", "T": "#####|..#..|..#..|..#..|..#..|..#..|..#..",
    "U": "#...#|#...#|#...#|#...#|#...#|#...#|.###.", "V": "#...#|#...#|#...#|#...#|#...#|.#.#.|..#..",
    "W": "#...#|#...#|#...#|#.#.#|#.#.#|#.#.#|.#.#.", "X": "#...#|#...#|.#.#.|..#..|.#.#.|#...#|#...#",
    "Y": "#...#|#...#|.#.#.|..#..|..#..|..#..|..#..", "Z": "#####|....#|...#.|..#..|.#...|#....|#####",
    "2": ".###.|#...#|....#|...#.|..#..|.#...|#####", "3": "#####|...#.|..#..|...#.|....#|#...#|.###.",
    "4": "...#.|..##.|.#.#.|#..#.|#####|...#.|...#.", "5": "#####|#....|####.|....#|....#|#...#|.###.",
    "6": "..##.|.#...|#....|####.|#...#|#...#|.###.", "7": "#####|....#|...#.|..#..|.#...|.#...|.#...",
    "8": ".###.|#...#|#...#|.###.|#...#|#...#|.###.", "9": ".###.|#...#|#...#|.####|....#|...#.|.##..",
}
WIDTH, HEIGHT = 260, 80


def _png(pixels, width, height):
    """RGB pixels (a list of rows of (r, g, b)) -> the bytes of a PNG file."""
    raw = b"".join(b"\x00" + bytes(channel for pixel in row for channel in pixel) for row in pixels)

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def _line(pixels, x0, y0, x1, y1, color):
    steps = max(abs(x1 - x0), abs(y1 - y0), 1)
    for i in range(steps + 1):
        x, y = round(x0 + (x1 - x0) * i / steps), round(y0 + (y1 - y0) * i / steps)
        for dy in (0, 1):
            if 0 <= x < WIDTH and 0 <= y + dy < HEIGHT:
                pixels[y + dy][x] = color


def make_captcha(length=6, rng=None):
    """Return (text, png_bytes)."""
    rng = rng or random.Random()
    text = "".join(rng.choice(ALPHABET) for _ in range(length))
    pixels = [[(235 + rng.randint(-12, 12),) * 3 for _ in range(WIDTH)] for _ in range(HEIGHT)]
    x = 12
    for char in text:
        scale = rng.choice((4, 5))
        slant = rng.uniform(-0.35, 0.35)
        top = rng.randint(6, HEIGHT - 7 * scale - 6)
        color = (rng.randint(20, 90), rng.randint(20, 90), rng.randint(60, 140))
        for fy, row in enumerate(FONT[char].split("|")):
            for fx, cell in enumerate(row):
                if cell != "#":
                    continue
                shift = round((3 - fy) * scale * slant)
                for py in range(scale):
                    for px in range(scale):
                        X, Y = x + fx * scale + px + shift, top + fy * scale + py
                        if 0 <= X < WIDTH and 0 <= Y < HEIGHT:
                            pixels[Y][X] = color
        x += 5 * scale + rng.randint(10, 14)
    for _ in range(5):                                       # lines through the text
        color = (rng.randint(60, 160),) * 3
        _line(pixels, rng.randint(0, WIDTH // 3), rng.randint(0, HEIGHT), rng.randint(2 * WIDTH // 3, WIDTH),
              rng.randint(0, HEIGHT), color)
    for _ in range(700):                                     # dots
        pixels[rng.randrange(HEIGHT)][rng.randrange(WIDTH)] = (rng.randint(80, 200),) * 3
    return text, _png(pixels, WIDTH, HEIGHT)


if __name__ == "__main__":
    from pathlib import Path
    answer, png = make_captcha()
    Path("captcha_example.png").write_bytes(png)
    print("captcha_example.png written, answer:", answer)
