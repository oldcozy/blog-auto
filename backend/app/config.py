from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """모든 설정은 환경변수에서 읽는다.

    기본값은 Docker 없이 직접 실행할 때 쓰는 값이다. 컨테이너에서는 compose와 .env가 덮어쓴다.
    """

    model_config = SettingsConfigDict(extra="ignore")

    database_url: str = "sqlite:///./data/dev.db"
    log_level: str = "INFO"
    upload_dir: str = "./data/uploads"

    # 사진 전처리: 긴 변을 이 픽셀 수 이하로 줄인다
    max_image_px: int = 1600

    # AI 제공자: codex | fake
    ai_provider: str = "codex"
    codex_bin: str = "codex"
    codex_model: str = ""  # 비우면 Codex 기본 모델
    codex_timeout_seconds: int = 300


@lru_cache
def get_settings() -> Settings:
    return Settings()
