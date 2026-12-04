"""Deterministic engine for tests. Reads the PDF text layer; no OCR, no models."""

from dataopt.engines.fake.engine import AltFakeEngine, FakeEngine, FakeOptions

__all__ = ["AltFakeEngine", "FakeEngine", "FakeOptions"]
