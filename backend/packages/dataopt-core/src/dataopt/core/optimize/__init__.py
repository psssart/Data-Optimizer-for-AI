"""Optimization layer: modes that turn the raw Markdown into the exported Markdown.

Conversion and optimization are separate: modes read the stored raw output and never
change it (``dataopt.core.optimize.optimizer``).
"""

from dataopt.core.optimize.lossless import RULES as LOSSLESS_RULES
from dataopt.core.optimize.lossless import LosslessFormatter
from dataopt.core.optimize.models import (
    Change,
    ChangeEffect,
    Flag,
    OptimizationMode,
    OptimizationRecord,
    OptimizationSummary,
    OptimizeInput,
    OptimizeResult,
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
from dataopt.core.optimize.rules import FLAGS as RULE_FLAGS
from dataopt.core.optimize.rules import RULES as RULE_BASED_RULES
from dataopt.core.optimize.rules import RuleBasedOptimizer

__all__ = [
    "LOSSLESS_RULES",
    "OPTIMIZATION_JSON",
    "OPTIMIZED_MARKDOWN",
    "OPTIMIZERS",
    "RULE_BASED_RULES",
    "RULE_FLAGS",
    "Change",
    "ChangeEffect",
    "Flag",
    "LosslessFormatter",
    "OptimizationMode",
    "OptimizationRecord",
    "OptimizationSummary",
    "OptimizeInput",
    "OptimizeInputError",
    "OptimizeResult",
    "Optimizer",
    "RuleBasedOptimizer",
    "Verification",
    "VerificationStatus",
    "clear_optimization",
    "optimize_markdown",
    "optimize_raw_dir",
    "read_optimization",
    "read_optimized",
    "verify",
]
