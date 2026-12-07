"""Choose the default engine for the user once the first one becomes usable."""

from __future__ import annotations

import threading
from pathlib import Path

from dataopt.core.engines.manager import EngineManager
from dataopt.core.settings import load_settings, save_settings

_lock = threading.Lock()


def adopt_as_default_engine(
    manager: EngineManager, engine_id: str, settings_path: Path | None = None
) -> bool:
    """Make ``engine_id`` the default engine when there is no usable default yet.

    The current default is kept when it is installed, even if it cannot run right now: that
    was the user's choice. Only a missing, unknown or uninstalled default is replaced, and
    only by an engine whose worker reports it can run. Returns whether the settings changed.
    """
    with _lock:
        settings = load_settings(settings_path)
        current = settings.conversion.engine
        if current == engine_id:
            return False
        if current is not None and current in manager.specs and manager.locate(current):
            return False
        if not manager.status(engine_id).available:
            return False
        conversion = settings.conversion.model_copy(
            update={
                "engine": engine_id,
                "fallback_engines": [
                    e for e in settings.conversion.fallback_engines if e != engine_id
                ],
            }
        )
        save_settings(settings.model_copy(update={"conversion": conversion}), settings_path)
        return True


def forget_engine(
    manager: EngineManager, engine_id: str, settings_path: Path | None = None
) -> bool:
    """After ``engine_id`` was deleted: drop it from the fallbacks and, if it was the
    default, make the first other installed engine the default (or none).

    Returns whether the default engine changed.
    """
    with _lock:
        settings = load_settings(settings_path)
        conversion = settings.conversion
        fallbacks = [e for e in conversion.fallback_engines if e != engine_id]
        engine = conversion.engine
        if engine == engine_id:
            engine = next(
                (
                    spec.id
                    for spec in manager.specs.values()
                    if spec.id != engine_id and not spec.testing and manager.locate(spec.id)
                ),
                None,
            )
            fallbacks = [e for e in fallbacks if e != engine]
        if engine == conversion.engine and fallbacks == conversion.fallback_engines:
            return False
        conversion = conversion.model_copy(update={"engine": engine, "fallback_engines": fallbacks})
        save_settings(settings.model_copy(update={"conversion": conversion}), settings_path)
        return engine != settings.conversion.engine
