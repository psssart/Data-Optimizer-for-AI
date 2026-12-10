"""The conversion settings each engine offers, and how its profile limits the others.

Each engine has its own choices: only profiles that differ (Marker's Fast and Balanced
are the same mode, so Balanced is not offered), hints that say what a choice does for
that engine, and rules. A rule applies when the settings before it (in ``FIELD_ORDER``)
match, and either limits a field's choices (the rest are disabled, with the rule's
reason) or adds a note to it. The desktop app evaluates the same schema with the same
algorithm (``apps/desktop/src/lib/engineSettings.ts``) to update the form as it changes.

The adapters still accept every profile (CLI, benchmarks): the schema decides what the
application offers and stores, not what an engine can run.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from dataopt.engine_sdk.models import ConversionProfile, ImageMode, OcrMode


class SettingField(StrEnum):
    PROFILE = "profile"
    OCR = "ocr"
    IMAGES = "images"
    DEVICE = "device"


FIELD_ORDER: tuple[SettingField, ...] = (
    SettingField.PROFILE,
    SettingField.OCR,
    SettingField.IMAGES,
    SettingField.DEVICE,
)
"""A rule's ``when`` may only name fields before its own field, or the field itself."""


class EngineConversionSettings(BaseModel):
    """One engine's stored conversion settings."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    profile: ConversionProfile = ConversionProfile.BALANCED
    ocr: OcrMode = OcrMode.AUTO
    images: ImageMode = ImageMode.FILES
    """Pictures in the Markdown: linked image files, placeholders, or left out."""
    device: str = "auto"


class Choice(BaseModel):
    model_config = ConfigDict(frozen=True)

    value: str
    label: str
    hint: str = ""


class SettingRule(BaseModel):
    model_config = ConfigDict(frozen=True)

    field: SettingField
    when: dict[SettingField, list[str]] = {}
    """Applies when every named field has one of the listed values; empty: always."""
    allow: list[str] | None = None
    """The only choices left; ``None`` makes the rule a note."""
    reason: str


class EngineSettingsSchema(BaseModel):
    model_config = ConfigDict(frozen=True)

    profiles: list[Choice]
    ocr: list[Choice]
    images: list[Choice]
    devices: list[Choice]
    defaults: EngineConversionSettings
    rules: list[SettingRule] = []

    def choices(self, field: SettingField) -> list[Choice]:
        return {
            SettingField.PROFILE: self.profiles,
            SettingField.OCR: self.ocr,
            SettingField.IMAGES: self.images,
            SettingField.DEVICE: self.devices,
        }[field]


def normalize(
    schema: EngineSettingsSchema, settings: EngineConversionSettings | None
) -> EngineConversionSettings:
    """The settings with every value the schema allows; others become the default, or the
    first allowed choice when the default is not allowed either."""
    values = (settings or schema.defaults).model_dump(mode="json")
    defaults = schema.defaults.model_dump(mode="json")
    for field in FIELD_ORDER:
        allowed = [c.value for c in schema.choices(field)]
        for rule in schema.rules:
            if rule.field is field and rule.allow is not None and _matches(rule, values):
                allowed = [v for v in allowed if v in rule.allow]
        if values[field] not in allowed:
            values[field] = defaults[field] if defaults[field] in allowed else allowed[0]
    return EngineConversionSettings.model_validate(values)


def _matches(rule: SettingRule, values: dict[str, str]) -> bool:
    return all(values[field] in accepted for field, accepted in rule.when.items())


# --- shared choices -------------------------------------------------------------------

_IMAGE_FILES = Choice(
    value=ImageMode.FILES,
    label="Image files",
    hint="Save the pictures the engine detects and link them; they are copied into a "
    "<name>.assets folder next to each Markdown file.",
)
_IMAGE_PLACEHOLDER = Choice(
    value=ImageMode.PLACEHOLDER,
    label="Placeholders",
    hint="Mark each picture with <!-- image -->; no image files are written.",
)
_IMAGE_OFF = Choice(
    value=ImageMode.OFF,
    label="Leave out",
    hint="No pictures and no image files; captions are kept.",
)
_IMAGES = [_IMAGE_FILES, _IMAGE_PLACEHOLDER, _IMAGE_OFF]

_AUTO_DEVICE = Choice(value="auto", label="Automatic", hint="Uses a GPU when the engine finds one.")
_CPU = Choice(value="cpu", label="CPU")
_CPU_ONLY = [
    Choice(
        value="auto",
        label="Automatic",
        hint="The engine picks its own runtime; this app does not choose its GPU.",
    ),
    Choice(value="cpu", label="CPU", hint="Run on the CPU only."),
]


def _profile(profile: ConversionProfile, label: str, hint: str) -> Choice:
    return Choice(value=profile, label=label, hint=hint)


def _ocr(auto: str, force: str, off: str) -> list[Choice]:
    return [
        Choice(value=OcrMode.AUTO, label="Automatic", hint=auto),
        Choice(value=OcrMode.FORCE, label="Always", hint=force),
        Choice(value=OcrMode.OFF, label="Never", hint=off),
    ]


# --- engines ----------------------------------------------------------------------------

GENERIC_SETTINGS = EngineSettingsSchema(
    profiles=[
        _profile(ConversionProfile.FAST, "Fast", "Prioritize speed."),
        _profile(ConversionProfile.BALANCED, "Balanced", "The engine's recommended defaults."),
        _profile(ConversionProfile.HIGH_ACCURACY, "High accuracy", "Prioritize quality."),
        _profile(ConversionProfile.MATHEMATICS, "Mathematics", "Prioritize formulas."),
    ],
    ocr=_ocr(
        "OCR pages without a usable text layer.",
        "OCR every page, even if it has text.",
        "Use only the embedded text layer.",
    ),
    images=_IMAGES,
    devices=[_AUTO_DEVICE, _CPU],
    defaults=EngineConversionSettings(),
)
"""For engines without their own schema (the testing engine)."""

DOCLING_SETTINGS = EngineSettingsSchema(
    profiles=[
        _profile(
            ConversionProfile.FAST,
            "Fast",
            "Fastest PDF reader and table model. Formulas are not decoded (a placeholder "
            "marks each), code blocks are not recognized.",
        ),
        _profile(
            ConversionProfile.BALANCED,
            "Balanced",
            "More accurate PDF reader and table structure. Formulas are not decoded, code "
            "blocks are not recognized.",
        ),
        _profile(
            ConversionProfile.HIGH_ACCURACY,
            "High accuracy",
            "Balanced, plus formulas as LaTeX and code blocks recognized. Slower.",
        ),
        _profile(
            ConversionProfile.MATHEMATICS,
            "Mathematics",
            "Formulas as LaTeX and accurate tables, without code-block recognition.",
        ),
    ],
    ocr=_ocr(
        "OCR the parts of each page that the text layer does not cover.",
        "OCR every page in full, even where it has text.",
        "Use only the embedded text layer; scanned pages come out empty.",
    ),
    images=_IMAGES,
    devices=[
        _AUTO_DEVICE,
        _CPU,
        Choice(value="cuda", label="CUDA", hint="NVIDIA GPU."),
        Choice(value="mps", label="MPS", hint="Apple Silicon GPU."),
    ],
    defaults=EngineConversionSettings(),
)

MARKER_SETTINGS = EngineSettingsSchema(
    profiles=[
        # Marker's application Balanced and Mathematics are the same modes as Fast and
        # High accuracy, so they are not offered.
        _profile(
            ConversionProfile.FAST,
            "Fast",
            "Marker's fast mode: layout and OCR models on the CPU, no vision-language model.",
        ),
        _profile(
            ConversionProfile.HIGH_ACCURACY,
            "High accuracy",
            "Marker's balanced mode: adds the Surya vision-language model for layout, "
            "tables and formulas as LaTeX. Needs llama-server; without it Marker uses "
            "its fast models instead and warns. Slower.",
        ),
    ],
    ocr=_ocr(
        "OCR pages whose text layer is missing or unusable.",
        "OCR every page, even if it has text.",
        "Use only the embedded text layer: formulas stay plain text, and pictures are "
        "found only on pages with little text.",
    ),
    images=_IMAGES,
    devices=_CPU_ONLY,
    defaults=EngineConversionSettings(profile=ConversionProfile.FAST, images=ImageMode.PLACEHOLDER),
    rules=[
        SettingRule(
            field=SettingField.OCR,
            when={SettingField.PROFILE: [ConversionProfile.HIGH_ACCURACY]},
            allow=[OcrMode.AUTO, OcrMode.FORCE],
            reason="High accuracy runs Marker's OCR pipeline; to use only the text layer, "
            "choose Fast.",
        ),
        SettingRule(
            field=SettingField.IMAGES,
            allow=[ImageMode.PLACEHOLDER, ImageMode.OFF],
            reason="Marker does not support exporting images.",
        ),
    ],
)

MINERU_SETTINGS = EngineSettingsSchema(
    profiles=[
        # High accuracy and Mathematics are both MinerU's standard tier.
        _profile(
            ConversionProfile.FAST,
            "Fast",
            "MinerU's flash tier: layout, and OCR only where needed. No formula or table "
            "models: formulas and tables are kept as images. Text-layer pages need no "
            "models at all.",
        ),
        _profile(
            ConversionProfile.BALANCED,
            "Balanced",
            "MinerU's basic tier: layout, OCR, formula (LaTeX) and table models.",
        ),
        _profile(
            ConversionProfile.HIGH_ACCURACY,
            "High accuracy",
            "MinerU's standard tier: Balanced plus the MinerU2.5 vision-language model for "
            "text, formulas and tables; its most accurate formula recognizer. Slower.",
        ),
    ],
    ocr=_ocr(
        "Decided once for the whole document: every page is OCRed if it looks scanned, "
        "otherwise only the text layer is used. A few scanned pages in a text PDF may "
        "come out empty; choose Always for such files.",
        "OCR every page, even if it has text.",
        "Use only the embedded text layer; scanned pages come out empty.",
    ),
    images=_IMAGES,
    devices=_CPU_ONLY,
    defaults=EngineConversionSettings(),
    rules=[
        SettingRule(
            field=SettingField.OCR,
            when={
                SettingField.PROFILE: [ConversionProfile.HIGH_ACCURACY],
                SettingField.OCR: [OcrMode.OFF],
            },
            reason="The vision-language model still reads page images for layout, "
            "formulas and tables, so Never is not faster with High accuracy.",
        ),
        SettingRule(
            field=SettingField.IMAGES,
            when={SettingField.PROFILE: [ConversionProfile.FAST]},
            reason="Fast keeps formulas and tables as pictures; their image files are "
            "written with every choice here.",
        ),
    ],
)
