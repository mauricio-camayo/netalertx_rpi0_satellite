#!/usr/bin/env python3
"""
One-off generator: decode a Meteocons Adafruit GFXfont header (a 24 pt
conversion of Alessio Atzeni's Meteocons, meteocons24pt7b.h) into 1-bit PNGs
under ../icons/, so status_screen.py can paste them without any C parsing
at runtime.

Usage:  python3 gen_meteocons_png.py path/to/meteocons24pt7b.h
"""

import os
import re
import sys

from PIL import Image

# icon name -> Meteocons char (Q has 1 drop -> drizzle, R has 3 -> rain)
ICONS = {
    "clear_day": "B", "clear_night": "C",
    "partly_day": "H",
    "cloudy": "Y", "fog": "M", "drizzle": "Q", "rain": "R",
    "snow": "W", "storm": "P", "na": ")",
}


def main():
    src = open(sys.argv[1]).read()
    bitmap_txt = src[src.index("Bitmaps[]"):src.index("};")]
    bitmap = [int(b, 16) for b in re.findall(r"0x([0-9A-Fa-f]{2})", bitmap_txt)]
    glyphs_txt = src[src.index("Glyphs[]"):]
    glyphs = [tuple(int(v) for v in m) for m in
              re.findall(r"\{\s*(-?\d+),\s*(-?\d+),\s*(-?\d+),\s*(-?\d+),\s*(-?\d+),\s*(-?\d+)\s*\}", glyphs_txt)]
    out_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "icons")
    for name, ch in ICONS.items():
        offset, w, h, _adv, _xo, _yo = glyphs[ord(ch) - 0x20]
        img = Image.new("1", (w, h), 255)
        bit = 0
        for y in range(h):
            for x in range(w):
                byte = bitmap[offset + bit // 8]
                if byte & (0x80 >> (bit % 8)):
                    img.putpixel((x, y), 0)
                bit += 1
        img.save(os.path.join(out_dir, f"{name}.png"))
        print(name, w, h)


if __name__ == "__main__":
    main()
