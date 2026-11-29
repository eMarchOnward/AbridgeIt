"""Cover thumbnails: embedded art, then an image beside the audio, then the EPUB's cover."""
from __future__ import annotations

import shutil
import subprocess
import zipfile

import pytest

from abridgeit import covers
from abridgeit.library import Book

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


def _png(path, colour="red", size="400x600"):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color={colour}:s={size}",
                    "-frames:v", "1", str(path)], check=True)
    return path


def _mp3(path, art=None):
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=duration=1"]
    if art:
        cmd += ["-i", str(art), "-map", "0:a", "-map", "1:v", "-c:v", "mjpeg", "-disposition:v", "attached_pic"]
    subprocess.run(cmd + [str(path)], check=True)
    return path


def _epub_with_cover(path, image: bytes):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml",
                   '<container><rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>')
        z.writestr("OEBPS/content.opf",
                   '<package><manifest><item id="c" href="images/front.png" media-type="image/png" '
                   'properties="cover-image"/></manifest></package>')
        z.writestr("OEBPS/images/front.png", image)
    return path


def _thumb_size(path):
    from PySide6.QtGui import QImage
    img = QImage(str(path))
    return img.width(), img.height()


def test_cover_sources_in_order(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    art = _png(tmp_path / "art.png", "blue", "600x600")

    # 1. embedded art wins
    book = Book(tmp_path / "A", audio_files=[_mp3(src / "a.mp3", art)])
    book.folder.mkdir()
    assert covers.cover(book) is not None and _thumb_size(covers.cover(book)) == (240, 240)

    # 2. an image beside the audio (a name saying cover beats a bigger other image)
    plain = tmp_path / "plain"
    plain.mkdir()
    _png(plain / "big.png", "green", "900x900")
    _png(plain / "cover.png", "red", "300x450")
    book = Book(tmp_path / "B", audio_files=[_mp3(plain / "b.mp3")])
    book.folder.mkdir()
    assert _thumb_size(covers.cover(book)) == (160, 240)          # the portrait cover.png, scaled
    assert "cover.png" in (book.store.root / "cover.json").read_text(encoding="utf-8")

    # 3. the EPUB's cover when the audio has none
    bare = tmp_path / "bare"
    bare.mkdir()
    epub = _epub_with_cover(tmp_path / "book.epub", _png(tmp_path / "e.png", "yellow", "200x300").read_bytes())
    book = Book(tmp_path / "C", epub=epub, audio_files=[_mp3(bare / "c.mp3")])
    book.folder.mkdir()
    assert _thumb_size(covers.cover(book)) == (160, 240)          # the EPUB's portrait cover, scaled

    # nothing anywhere: no cover, and it isn't searched for again until the files change
    book = Book(tmp_path / "D", audio_files=[_mp3(bare / "d.mp3")])
    book.folder.mkdir()
    assert covers.cover(book) is None
    _png(bare / "folder.jpg")
    assert covers.cover(book) is not None                         # a new image in the folder is noticed
