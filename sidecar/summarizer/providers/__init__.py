"""Provider package (B1).

``base`` — the ``WebAIProvider`` ABC the batcher programs against.
``generic_chat`` — the selector-driven implementation for the user's site.
"""

from summarizer.providers.base import WebAIProvider

__all__ = ["WebAIProvider"]
