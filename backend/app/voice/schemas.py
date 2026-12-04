"""Voice catalog models."""

from app.contracts.model import ApiModel


class VoiceOption(ApiModel):
    id: str
    label: str
    hint: str
    sample_url: str
    # Words per second, measured once from the sample (scripts/make_voice_samples.py); the plan estimates a
    # line's length as words / wps until its real audio exists.
    wps: float


class VoiceCatalog(ApiModel):
    default_voice_id: str
    voices: list[VoiceOption]
