"""Phase 7: the outputs folder, and the help guide's links."""
from __future__ import annotations

import re
from pathlib import Path

from abridgeit.settings import Settings


def test_outputs_folder_is_where_audiobooks_and_samples_go(tmp_path):
    out, last = tmp_path / "out", tmp_path / "last"
    out.mkdir()
    last.mkdir()
    s = Settings()
    assert s.audiobook_base(tmp_path) == tmp_path and s.samples_base() == ""
    s.audiobook_dir = str(last)
    assert s.audiobook_base(tmp_path) == last                    # where the last one went
    s.outputs_folder = str(out)
    assert s.audiobook_base(tmp_path) == out
    assert Path(s.samples_base()) == out / "samples"
    s.samples_folder = str(last)
    assert s.samples_base() == str(last)                          # where the last sample went
    s.outputs_folder = str(tmp_path / "gone")
    assert s.audiobook_base(tmp_path) == last


def test_every_contents_link_has_a_section():
    from abridgeit.gui import help as guide
    links = set(re.findall(r'href="#(\w+)"', guide.GUIDE_HTML))
    names = set(re.findall(r'name="(\w+)"', guide.GUIDE_HTML))
    assert links and links <= names
    assert "<style>" in guide.html("Sand")
