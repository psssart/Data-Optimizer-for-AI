"""Optimization layer: modes that turn the raw Markdown into the exported Markdown.

Conversion and optimization are separate: modes read the stored raw output and never
change it (``dataopt.core.optimize.optimizer``).
"""

from dataopt.core.optimize.lossless import RULES as LOSSLESS_RULES
from dataopt.core.optimize.lossless import LosslessFormatter
from dataopt.core.optimize.models import (
    Change,
    OptimizationMode,
    OptimizationRecord,
    OptimizationSummary,
    Verification,
    VerificationStatus,
)
from dataopt.core.optimize.optimizer import (
    OPTIMIZATION_JSON,
    OPTIMIZED_MARKDOWN,
    OPTIMIZERS,
    OptimizeInputError,
    Optimizer,
    clear_optimization,
    optimize_markdown,
    optimize_raw_dir,
    read_optimization,
    read_optimized,
    verify,
)

__all__ = [
    "LOSSLESS_RULES",
    "OPTIMIZATION_JSON",
    "OPTIMIZED_MARKDOWN",
    "OPTIMIZERS",
    "Change",
    "LosslessFormatter",
    "OptimizationMode",
    "OptimizationRecord",
    "OptimizationSummary",
    "OptimizeInputError",
    "Optimizer",
    "Verification",
    "VerificationStatus",
    "clear_optimization",
    "optimize_markdown",
    "optimize_raw_dir",
    "read_optimization",
    "read_optimized",
    "verify",
]
