"""Docling (MIT, IBM Research / LF AI & Data) as a conversion engine.

``options`` holds the profile mapping and imports nothing from Docling, so it can be
tested without installing the engine. ``engine`` imports Docling lazily.
"""

from dataopt.engines.docling.options import DoclingOptions, DoclingSettings, resolve_settings

__all__ = ["DoclingOptions", "DoclingSettings", "resolve_settings"]
