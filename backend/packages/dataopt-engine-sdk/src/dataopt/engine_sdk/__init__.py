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
from dataopt.engine_sdk.images import (
    IMAGE_PLACEHOLDER,
    image_links,
    replace_image_links,
    rewrite_image_links,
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
    ImageMode,
    OcrMode,
    PageRange,
    source_format_of,
)

__all__ = [
    "IMAGE_PLACEHOLDER",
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
    "ImageMode",
    "LogLevel",
    "OcrMode",
    "PageRange",
    "TaskContext",
    "download_with_retries",
    "image_links",
    "models_dir",
    "replace_image_links",
    "rewrite_image_links",
    "source_format_of",
]
