"""Neural text-to-speech for the reader (reader v4, additive).

The reader has always spoken through the WebView's ``speechSynthesis`` (the
OS voices). This package adds a second, better engine: ``edge-tts``, which
drives Microsoft Edge's online read-aloud service. It needs no API key and no
account, but it DOES need a network connection and sends the sentence text to
Microsoft — the Settings panel says so explicitly.

Design rules:

* Import ``edge_tts`` LAZILY. A machine without the package (or a trimmed
  frozen build) must still start the sidecar and serve system-voice metadata;
  it simply reports ``engine: "unavailable"``.
* Synthesize per SENTENCE (the reader's unit). The frontend prefetches the
  next sentences, so per-request latency is hidden.
* Cache every clip on disk keyed by (text, voice, rate). Re-reading a chapter
  costs nothing and the cache is pruned to a byte budget.
* Never write to stdout (the handshake line rule). Errors go to the caller as
  :class:`TtsError`; the frontend falls back to system voices.
"""

from tts.engine import (  # noqa: F401
    DEFAULT_VOICE,
    TtsError,
    list_voices,
    synthesize,
)

__all__ = ["DEFAULT_VOICE", "TtsError", "list_voices", "synthesize"]
