"""The reading font reaches the summary and Notes pages as named: unquoted, Qt read "Sitka Text" as "Sitka 65"."""
from __future__ import annotations


def test_the_page_style_names_the_font_as_chosen():
    from PySide6.QtGui import QTextDocument
    from PySide6.QtWidgets import QApplication
    from abridgeit.gui import theme as th
    from abridgeit.gui.reading_options import FONTS
    app = QApplication.instance() or QApplication([])
    for name in [n for group in FONTS for n in group] + ["Sitka Text"]:
        d = QTextDocument()
        d.setHtml(f"<html><body style='font-family:{th.css_family(name)}; font-size:12pt'><p>Hi</p></body></html>")
        assert d.begin().begin().fragment().charFormat().fontFamilies() == [name]
    assert th.css_family("Odd'Name\"<x>") == '"Odd&#39;Namex"'
    app.processEvents()
