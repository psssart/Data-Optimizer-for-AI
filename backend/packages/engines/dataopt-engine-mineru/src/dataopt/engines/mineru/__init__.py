"""MinerU (OpenDataLab, Apache-2.0 with additional terms) as a conversion engine.

``options`` holds the profile mapping and imports nothing from MinerU, so it can be
tested without installing the engine. ``engine`` imports MinerU lazily.
"""

from dataopt.engines.mineru.options import MinerUOptions, MinerUSettings, resolve_settings

__all__ = ["MinerUOptions", "MinerUSettings", "resolve_settings"]
