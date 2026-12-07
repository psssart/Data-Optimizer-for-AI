"""Interface, document model and worker protocol for conversion engines.

Depends only on pydantic, so it can be installed into every engine's environment.
"""

from dataopt.engine_sdk.engine import (
    ConversionCancelled,
    ConversionContext,
    ConversionEngine,
    EngineError,
    ErrorCode,
    LogLevel,
    TaskContext,
    download_with_retries,
    models_dir,
)
from dataopt.engine_sdk.models import (
    Asset,
    BBox,
    Block,
    BlockType,
    Capabilities,
    ConversionProfile,
    ConvertedDocument,
    ConvertOptions,
    ConvertRequest,
    EngineInfo,
    EngineWarning,
    OcrMode,
    PageRange,
)

__all__ = [
    "Asset",
    "BBox",
    "Block",
    "BlockType",
    "Capabilities",
    "ConversionCancelled",
    "ConversionContext",
    "ConversionEngine",
    "ConversionProfile",
    "ConvertOptions",
    "ConvertRequest",
    "ConvertedDocument",
    "EngineError",
    "EngineInfo",
    "EngineWarning",
    "ErrorCode",
    "LogLevel",
    "OcrMode",
    "PageRange",
    "TaskContext",
    "download_with_retries",
    "models_dir",
]
