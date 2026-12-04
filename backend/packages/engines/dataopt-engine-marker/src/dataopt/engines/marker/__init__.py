"""Marker (Datalab, Apache-2.0 code, OpenRAIL-M model weights) as a conversion engine.

``options`` holds the profile mapping and imports nothing from Marker, so it can be
tested without installing the engine. ``engine`` imports Marker lazily.
"""

from dataopt.engines.marker.options import MarkerOptions, MarkerSettings, resolve_settings

__all__ = ["MarkerOptions", "MarkerSettings", "resolve_settings"]
