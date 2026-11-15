"""AI 초안 생성. 제공자는 AI_PROVIDER 설정으로 고른다."""

from app.ai.base import (
    AIAuthError,
    AIError,
    AIQuotaError,
    CollectionDraft,
    CollectionRequest,
    CollectionStore,
    Draft,
    Memo,
    Provider,
    Ratings,
    Revision,
    StoreInfo,
)
from app.config import get_settings

__all__ = [
    "AIAuthError", "AIError", "AIQuotaError", "CollectionDraft", "CollectionRequest", "CollectionStore",
    "Draft", "Memo", "Provider", "Ratings", "Revision", "StoreInfo", "get_provider",
]


def get_provider() -> Provider:
    name = get_settings().ai_provider
    if name == "codex":
        from app.ai.codex import CodexProvider

        return CodexProvider()
    if name == "fake":
        from app.ai.fake import FakeProvider

        return FakeProvider()
    raise AIError(f"알 수 없는 AI_PROVIDER: {name}")
