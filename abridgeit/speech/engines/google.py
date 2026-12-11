"""Google Cloud Text-to-Speech: Chirp 3 HD voices, and Gemini 2.5 Flash TTS (online, paid).

Talks to the REST API directly (no Google client library), with an API key from
credentials ("google"). One Google Cloud project with the Text-to-Speech API enabled
covers both models.
"""

import base64
import io
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from .. import credentials, usage
from ..dictionary import pronouncer_for
from ..model import SAMPLE_RATE
from ..settings import TtsSettings
from .base import SpeakerBase, prepare_text
from .registry import Voice

API = "https://texttospeech.googleapis.com/v1"
ATTEMPTS = 5
TIMEOUT = 120                       # seconds per request
VOICES_MAX_AGE = 7 * 24 * 3600      # seconds before the cached voice list is fetched again
_CACHE_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".cache") / "AbridgeIt" / "speech"
_VOICES_FILE = _CACHE_DIR / "google_voices.json"
_voices: list[dict] | None = None

CHIRP_DEFAULT = "en-US-Chirp3-HD-Charon"
GEMINI_MODEL = "gemini-2.5-flash-tts"


class GoogleError(RuntimeError):
    pass


def _key() -> str:
    key = credentials.get("google")
    if not key:
        raise GoogleError("No Google API key: add one in Settings → Accounts")
    return key


def _request(path: str, body: dict | None = None, key: str = "", timeout: float = TIMEOUT) -> dict:
    """One call to the API. Raises GoogleError with Google's own message for errors that
    retrying won't fix; urllib errors for ones that it might."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"{API}/{path}", data=data, method="POST" if data else "GET",
                                 headers={"X-Goog-Api-Key": key or _key(),
                                          "Content-Type": "application/json; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code in (408, 429) or e.code >= 500:
            raise
        try:
            message = json.loads(e.read())["error"]["message"]
        except Exception:
            message = e.reason
        raise GoogleError(f"Google said ({e.code}): {message}") from None


def check_key(key: str) -> str:
    """Try a key by listing voices. A short description of the result; raises GoogleError."""
    voices = _request("voices", key=key.strip(), timeout=20).get("voices", [])
    chirp = sum("Chirp3-HD" in v["name"] for v in voices)
    return f"The key works: {len(voices)} voices, {chirp} of them Chirp 3 HD."


def _all_voices(refresh: bool = False) -> list[dict]:
    """Google's voice list, cached on disk for a week (an out-of-date copy if it can't be fetched)."""
    global _voices
    if _voices is not None and not refresh:
        return _voices
    fresh = _VOICES_FILE.exists() and time.time() - _VOICES_FILE.stat().st_mtime < VOICES_MAX_AGE
    if fresh and not refresh:
        _voices = json.loads(_VOICES_FILE.read_text(encoding="utf-8"))
        return _voices
    try:
        voices = _request("voices", timeout=20).get("voices", [])
    except Exception:
        if _VOICES_FILE.exists():
            _voices = json.loads(_VOICES_FILE.read_text(encoding="utf-8"))
            return _voices
        raise
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _VOICES_FILE.write_text(json.dumps(voices, indent=1), encoding="utf-8")
    _voices = voices
    return voices


def chirp_voices(refresh: bool = False) -> list[Voice]:
    out = []
    for v in _all_voices(refresh):
        if "Chirp3-HD" not in v["name"]:
            continue
        name = v["name"].rsplit("-", 1)[-1]
        gender = {"MALE": "Male", "FEMALE": "Female"}.get(v.get("ssmlGender", ""), "")
        out.append(Voice(v["name"], name, v["languageCodes"][0], gender))
    return sorted(out, key=lambda v: (v.locale, v.name))


def voice_locale(voice: str) -> str:
    """'en-US-Chirp3-HD-Charon' -> 'en-US'."""
    return "-".join(voice.split("-")[:2])


def voice_name(voice: str) -> str:
    """'en-US-Chirp3-HD-Charon' -> 'Charon'."""
    return voice.rsplit("-", 1)[-1]


# ── Splitting text into requests ─────────────────────────────────────────────

def _size(text: str) -> int:
    return len(text.encode("utf-8"))


def _pieces(text: str, limit: int, pattern: str) -> list[str]:
    """text split after matches of pattern, packed into pieces of at most limit bytes."""
    parts = [p for p in re.split(pattern, text) if p.strip()]
    out, current = [], ""
    for p in parts:
        joined = f"{current} {p.strip()}".strip()
        if current and _size(joined) > limit:
            out.append(current)
            current = p.strip()
        else:
            current = joined
    if current:
        out.append(current)
    return out


def split_text(text: str, limit: int) -> list[str]:
    """Pieces of at most limit bytes, split between sentences, then clauses, then words."""
    if _size(text) <= limit:
        return [text]
    out = []
    for sentence in _pieces(text, limit, r"(?<=[.!?…])\s+"):
        if _size(sentence) <= limit:
            out.append(sentence)
            continue
        for clause in _pieces(sentence, limit, r"(?<=[,;:—])\s+"):
            out += [clause] if _size(clause) <= limit else _pieces(clause, limit, r"\s+")
    return out


def _decode(wav: bytes) -> np.ndarray:
    import soundfile as sf
    audio, rate = sf.read(io.BytesIO(wav), dtype="float32")
    if rate != SAMPLE_RATE:
        raise GoogleError(f"Google sent {rate} Hz audio, expected {SAMPLE_RATE}")
    return audio if audio.ndim == 1 else audio.mean(axis=1)


# ── The speakers ─────────────────────────────────────────────────────────────

class GoogleSpeaker(SpeakerBase):
    batch_size = 4            # paragraphs requested at once
    max_bytes = 4500          # the API takes up to 5000 bytes of text per request
    label = "Google"
    engine_id = ""            # its id in engines.REGISTRY, for the monthly tally

    pronunciations = "respell"      # how it takes phoneme entries (dictionary.Pronouncer)

    def __init__(self, settings: TtsSettings, options: dict):
        self.s = settings
        self.options = options
        self.key = _key()
        self.pronouncer = pronouncer_for(settings, self.pronunciations)
        self.characters = 0   # sent so far, for the log
        self._no_custom = False   # set if Google turns down the phoneme entries

    def _text(self, text: str) -> str:
        text = prepare_text(text)
        return self.pronouncer.respell(text) if self.pronouncer else text

    def phonemes(self, text: str) -> str:
        raise NotImplementedError("Google voices don't expose phonemes")

    def speak(self, text: str) -> np.ndarray:
        return self.speak_many([text])[0]

    def speak_many(self, texts: list[str]) -> list[np.ndarray]:
        if len(texts) == 1:
            return [self._speak_one(texts[0])]
        with ThreadPoolExecutor(self.batch_size) as pool:
            return list(pool.map(self._speak_one, texts))

    def _speak_one(self, text: str) -> np.ndarray:
        text = self._text(text)
        if not any(c.isalnum() for c in text):
            return np.zeros(0, dtype=np.float32)
        return np.concatenate([self._synthesize(piece) for piece in split_text(text, self.max_bytes)])

    def _body(self, text: str) -> dict:
        raise NotImplementedError

    def _synthesize(self, text: str) -> np.ndarray:
        for attempt in range(1, ATTEMPTS + 1):
            try:
                reply = _request("text:synthesize", self._body(text), self.key)
                self.characters += len(text)
                usage.record(self.engine_id, len(text))      # the month's tally, for the price question
                return _decode(base64.b64decode(reply["audioContent"]))
            except GoogleError as e:
                # A sentence too long for the voice: say it in smaller pieces
                if "too long" in str(e).lower() and _size(text) > 200:
                    print(f"  {self.label}: {e} – splitting it up")
                    return np.concatenate([self._synthesize(p) for p in split_text(text, max(200, _size(text) // 3))])
                raise
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                if attempt == ATTEMPTS:
                    raise GoogleError(f"{self.label} failed {ATTEMPTS} times (is the internet connection up?): "
                                      f"{e}") from e
                wait = 2 ** attempt
                print(f"  {self.label}: {e} – retrying in {wait}s")
                time.sleep(wait)


def google_ipa(ipa: str) -> str:
    """IPA in the forms Google takes: it turns down "ɜɹ" (but takes "ɝ", the same sound) and "iə" as in
    /lɪˈniəs/ (but takes "iːə"). The dictionaries keep standard IPA."""
    ipa = re.sub(r"ɜː?[ɹr]", "ɝ", ipa)
    return re.sub(r"i(?=ə)", "iː", ipa)


class ChirpSpeaker(GoogleSpeaker):
    label = "Chirp 3 HD"
    engine_id = "google-chirp"
    pronunciations = "ipa"
    _local = threading.local()      # entries Google turned down for the text being said (per thread)

    def _body(self, text: str) -> dict:
        voice = self.options.get("voice") or CHIRP_DEFAULT
        body = {"input": {"text": text},
                "voice": {"languageCode": voice_locale(voice), "name": voice},
                "audioConfig": {"audioEncoding": "LINEAR16", "sampleRateHertz": SAMPLE_RATE,
                                "speakingRate": self.s.speed}}
        # Phoneme dictionary entries, as Google's custom pronunciations (IPA) for the words in this text
        found = self.pronouncer.ipa_in(text) if self.pronouncer and not self._no_custom else []
        skip = getattr(self._local, "skip", ())
        found = [(p, google_ipa(ipa)) for p, ipa in found if p.lower() not in skip]
        if found:
            body["input"]["customPronunciations"] = {"pronunciations": [
                {"phrase": phrase, "phoneticEncoding": "PHONETIC_ENCODING_IPA", "pronunciation": ipa}
                for phrase, ipa in found]}
        return body

    def _synthesize(self, text: str) -> np.ndarray:
        self._local.skip = set()
        try:
            for _ in range(5):
                try:
                    return super()._synthesize(text)
                except GoogleError as e:
                    # Entries Google calls invalid: say the text without just those, keeping the rest
                    m = re.search(r"pronunciation phrases are invalid: (.+?)\. Please", str(e))
                    bad = {p.strip().lower() for p in m.group(1).split(",")} if m else set()
                    if not bad or bad <= self._local.skip:
                        raise
                    print(f"  {self.label}: Google won't take the entries for {', '.join(sorted(bad))} – "
                          f"saying those words without them")
                    self._local.skip |= bad
            return super()._synthesize(text)
        except GoogleError as e:
            # A pronunciation Google won't take: say the text without the dictionary's phonemes
            if "pronunciation" not in str(e).lower() or self._no_custom:
                raise
            found = ", ".join(f"{p} /{ipa}/" for p, ipa in self.pronouncer.ipa_in(text))
            print(f"  {self.label}: {e}\n  (the phoneme entries here: {found}) – saying it without them")
            self._no_custom = True
            try:
                return super()._synthesize(text)
            finally:
                self._no_custom = False


class GeminiSpeaker(GoogleSpeaker):
    label = "Gemini TTS"
    engine_id = "google-gemini"
    batch_size = 2
    max_bytes = 3500          # Gemini takes up to 4000 bytes of text (and as much again of prompt)

    def _body(self, text: str) -> dict:
        voice = self.options.get("voice") or CHIRP_DEFAULT
        body = {"input": {"text": text},
                "voice": {"languageCode": voice_locale(voice), "name": voice_name(voice),
                          "modelName": GEMINI_MODEL},
                "audioConfig": {"audioEncoding": "LINEAR16", "sampleRateHertz": SAMPLE_RATE}}
        prompt = (self.options.get("prompt") or "").strip()
        if prompt:
            body["input"]["prompt"] = prompt
        return body

    def _synthesize(self, text: str) -> np.ndarray:
        # Gemini sometimes stops early: retry once when the audio is far shorter than the text
        audio = super()._synthesize(text)
        words = len(text.split())
        if words >= 8 and len(audio) / SAMPLE_RATE < words / 6:     # under ~6 words a second is normal
            print(f"  {self.label}: the audio looks cut short – trying again")
            again = super()._synthesize(text)
            audio = again if len(again) > len(audio) else audio
        return audio
