"""Pre-record preferences (docs/design/stepwise-editor.md §13).

Shared by the preferences domain (the per-user row) and videos (the snapshot stored on each recording).
Defaults here are what GET returns when the user has no row yet.
"""

from pydantic import Field

from app.contracts.editdoc import CaptionStyle, VoiceMode
from app.contracts.model import ApiModel


class VoicePrefs(ApiModel):
    mode: VoiceMode = "ai"
    voice_id: str = Field(default="coral", min_length=1, max_length=64)


class CleanupPrefs(ApiModel):
    """Categories the agent may clean up. A disabled flag means the agent leaves that category alone."""

    pauses: bool = True
    filler: bool = True
    retakes: bool = True
    slow_parts: bool = True


class CaptionPrefs(ApiModel):
    enabled: bool = True
    style: CaptionStyle = "box"


class StylePrefs(ApiModel):
    zoom: bool = True
    cursor_highlight: bool = True
    background: bool = False


class Preferences(ApiModel):
    voice: VoicePrefs = Field(default_factory=VoicePrefs)
    cleanup: CleanupPrefs = Field(default_factory=CleanupPrefs)
    captions: CaptionPrefs = Field(default_factory=CaptionPrefs)
    style: StylePrefs = Field(default_factory=StylePrefs)
