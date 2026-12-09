"""The draft a turn starts from, and the message that asks for the first one."""

from app.contracts.editdoc import (
    BackgroundSettings,
    CaptionSettings,
    Clip,
    CursorSettings,
    EditDoc,
    Effects,
    VoiceSettings,
)
from app.contracts.preferences import CleanupPrefs, Preferences


def seed_doc(prefs: Preferences, segments: list[tuple[str, float, float]]) -> EditDoc:
    """One clip per active segment, with this recording's caption and style snapshot."""
    return EditDoc(
        clips=[Clip(id=seg_id, src=(start, end)) for seg_id, start, end in segments if end > start],
        voice=VoiceSettings(mode="original"),
        captions=CaptionSettings(enabled=prefs.captions.enabled, style=prefs.captions.style),
        effects=Effects(
            cursor=CursorSettings(highlight=prefs.style.cursor_highlight),
            background=BackgroundSettings(enabled=prefs.style.background),
        ),
    )


def draft_prompt(intent: str | None, cleanup: CleanupPrefs) -> str:
    enabled = [name for name in ("pauses", "filler", "retakes", "slow_parts") if getattr(cleanup, name)]
    flags = ", ".join(enabled) if enabled else "none"
    return f"Make the first draft of this recording. Intent: {intent or 'unspecified'}. Cleanup: {flags}."
