"""Method B: easyaligner (wav2vec2 CTC forced alignment of the known EPUB text).

    uv run python method_ea.py intro [model]
"""
from __future__ import annotations

import re
import sys
import time

from common import OUT, chapter_text, clip, save, _number_words

DEFAULT_MODEL = "facebook/wav2vec2-base-960h"


def normalizer(text: str):
    """easyaligner's default normalizer plus English numbers and dashes, keeping the span map."""
    from easyaligner.text.normalization import SpanMapNormalizer
    n = SpanMapNormalizer(text)
    n.transform(r"(\d),(\d)", r"\1\2")
    n.transform(r"%", " percent")
    n.transform(r"[-–—/]", " ")
    n.transform(r"\d+(?:st|nd|rd|th|s)?\b", lambda m: " " + _number_words(m.group()) + " ")
    n.transform(r"[’‘]", "'")
    n.transform(r"\S+", lambda m: m.group().lower())
    n.transform(r"[^\w\s']", "")
    n.transform(r"(?<!\w)'|'(?!\w)", "")
    n.transform(r"\s+", " ")
    n.transform(r"^\s+|\s+$", "")
    mapping = n.get_token_map()
    return [m["normalized_token"] for m in mapping], mapping


def run(name: str, model_name: str):
    import torch
    from transformers import AutoModelForCTC, Wav2Vec2Processor
    from easyaligner.data.datamodel import SpeechSegment
    from easyaligner.pipelines import pipeline
    from easyaligner.vad.silero import load_vad_model

    torch.set_num_threads(8)
    wav, _ = clip(name)
    dur = wav.stat().st_size / 32000
    text, sents = chapter_text(name)
    # easyaligner silently stops at a segment that starts with punctuation ("—sam altman", "“Hi"),
    # so each span starts at its first letter/digit.
    spans = []
    for s in sents:
        m = re.search(r"\w", s.text)
        spans.append((s.start + (m.start() if m else 0), s.end))
    speech = SpeechSegment(speech_id=0, start=0.0, end=dur, text=text, text_spans=spans)

    t0 = time.time()
    model = AutoModelForCTC.from_pretrained(model_name).eval()
    processor = Wav2Vec2Processor.from_pretrained(model_name)
    vad = load_vad_model()
    tag = model_name.split("/")[-1]
    result = pipeline(
        vad_model=vad, emissions_model=model, processor=processor,
        audio_paths=[wav.name], audio_dir=str(OUT), speeches=[[speech]],
        text_normalizer_fn=normalizer, start_wildcard=True, end_wildcard=True,
        num_workers_files=1, num_workers_features=1, batch_size_features=4,
        return_alignments=True, save_emissions=True, delete_emissions=False,
        output_vad_dir=str(OUT / f"ea-{tag}" / "vad"),
        output_emissions_dir=str(OUT / f"ea-{tag}" / "emissions"),
        output_alignments_dir=str(OUT / f"ea-{tag}" / "alignments"),
        device="cpu",
    )
    secs = time.time() - t0

    segs = [a for speeches in result for a in speeches]
    rows = []
    for s, a in zip(sents, segs):
        rows.append({"id": s.id, "para": s.para, "text": s.text, "start": a.start, "end": a.end,
                     "score": a.score, "seg_text": a.text[:60]})
    if len(segs) != len(sents):
        print(f"WARNING: {len(segs)} aligned segments for {len(sents)} sentences")
    path = save(name, f"ea-{tag}", rows, {"seconds": secs, "audio_seconds": dur})
    print(f"{name} easyaligner {tag}: {secs:.0f}s for {dur:.0f}s audio ({dur / secs:.1f}x realtime) -> {path.name}")


if __name__ == "__main__":
    run(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else DEFAULT_MODEL)
