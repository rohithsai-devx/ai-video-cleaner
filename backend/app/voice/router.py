"""Voice routes. The catalog is static configuration, so it is served for real."""

from fastapi import APIRouter

from app.auth import CurrentUser
from app.shared.config import VOICES, get_settings
from app.voice.schemas import VoiceCatalog, VoiceOption

router = APIRouter(tags=["voice"])


@router.get("/voices")
async def list_voices(user_id: CurrentUser) -> VoiceCatalog:
    return VoiceCatalog(
        default_voice_id=get_settings().openai_speech_voice,
        voices=[
            VoiceOption(
                id=v["id"], label=v["label"], hint=v["hint"], sample_url=v["sample_path"], wps=v["wps"]
            )
            for v in VOICES
        ],
    )
