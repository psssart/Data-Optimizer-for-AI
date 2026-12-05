"""AI-assisted optimization: optional, local first, and never in place of the conversion.

A task (``tasks``) rewrites prose paragraphs (``paragraphs``) through a configured
language-model provider (``providers``); the runner (``runner``) checks every answer and
stores the result in ``ai/`` next to the raw output, apart from the exported Markdown.
"""

from dataopt.core.ai.paragraphs import Masked, Paragraph, check_rewrite, mask, paragraphs, unmask
from dataopt.core.ai.providers import (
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
    AIInputError,
    AIRecord,
    AIResult,
    ParagraphRecord,
    ParagraphStatus,
    RunStatus,
    read_ai_result,
    run_ai_task,
)
from dataopt.core.ai.tasks import TASKS, AITask, CompressTask, TaskInfo

__all__ = [
    "AI_DIR",
    "AI_NOTE",
    "TASKS",
    "AIInputError",
    "AIRecord",
    "AIResult",
    "AISettings",
    "AITask",
    "Completion",
    "CompressTask",
    "LLMProvider",
    "Masked",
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
    "is_loopback_url",
    "mask",
    "open_provider",
    "paragraphs",
    "provider_statuses",
    "read_ai_result",
    "run_ai_task",
    "unmask",
]
