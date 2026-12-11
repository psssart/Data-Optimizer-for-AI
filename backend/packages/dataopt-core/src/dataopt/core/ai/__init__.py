"""AI-assisted optimization: optional, local first, and never in place of the conversion.

A task (``tasks``) rewrites prose paragraphs (``paragraphs``) through a configured
language-model provider (``providers``); the runner (``runner``) checks every answer and
stores the result in ``ai/`` next to the raw output, apart from the exported Markdown.
Runs (``runs``) go one at a time in the background; ``export`` saves a result where the
user chooses.
"""

from dataopt.core.ai.export import export_ai_result
from dataopt.core.ai.meaning import MeaningCheck, MeaningVerdict, parse_meaning
from dataopt.core.ai.paragraphs import Masked, Paragraph, check_rewrite, mask, paragraphs, unmask
from dataopt.core.ai.providers import (
    MAX_PROMPT_CHARS,
    AISettings,
    Completion,
    LLMProvider,
    Message,
    OpenAICompatibleProvider,
    ProviderConfig,
    ProviderError,
    ProviderInfo,
    ProviderKind,
    ProviderStatus,
    ScriptedProvider,
    Usage,
    is_loopback_url,
    open_provider,
    provider_statuses,
)
from dataopt.core.ai.runner import (
    AI_DIR,
    AI_NOTE,
    AI_NOTE_MEANING_CHECKED,
    AIInputError,
    AIRecord,
    AIResult,
    ParagraphRecord,
    ParagraphStatus,
    RunStatus,
    read_ai_result,
    run_ai_task,
)
from dataopt.core.ai.runs import AIRun, AIRunConflict, AIRunManager, AIRunNotFound, AIRunState
from dataopt.core.ai.tasks import TASKS, AITask, CompressTask, TaskInfo, configured_task

__all__ = [
    "AI_DIR",
    "AI_NOTE",
    "AI_NOTE_MEANING_CHECKED",
    "MAX_PROMPT_CHARS",
    "TASKS",
    "AIInputError",
    "AIRecord",
    "AIResult",
    "AIRun",
    "AIRunConflict",
    "AIRunManager",
    "AIRunNotFound",
    "AIRunState",
    "AISettings",
    "AITask",
    "Completion",
    "CompressTask",
    "LLMProvider",
    "Masked",
    "MeaningCheck",
    "MeaningVerdict",
    "Message",
    "OpenAICompatibleProvider",
    "Paragraph",
    "ParagraphRecord",
    "ParagraphStatus",
    "ProviderConfig",
    "ProviderError",
    "ProviderInfo",
    "ProviderKind",
    "ProviderStatus",
    "RunStatus",
    "ScriptedProvider",
    "TaskInfo",
    "Usage",
    "check_rewrite",
    "configured_task",
    "export_ai_result",
    "is_loopback_url",
    "mask",
    "open_provider",
    "paragraphs",
    "parse_meaning",
    "provider_statuses",
    "read_ai_result",
    "run_ai_task",
    "unmask",
]
