"""Encode the supplied logo for Tk/Windows; requires Pillow only when regenerating.

The original logo.png is kept byte-for-byte. No cropping, recoloring or new artwork.
Run with: py -3.12 scripts/generate_brand_assets.py
"""
from pathlib import Path

from PIL import Image

ASSETS = Path(__file__).resolve().parents[1] / "yt_downloader" / "assets"
ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def main() -> None:
    with Image.open(ASSETS / "logo.png") as original:
        artwork = original.convert("RGBA")
        for size in (32, 48, 256):
            artwork.resize((size, size), Image.Resampling.LANCZOS).save(ASSETS / f"logo-{size}.png")
        artwork.save(ASSETS / "app.ico", sizes=[(size, size) for size in ICO_SIZES])


if __name__ == "__main__":
    main()
