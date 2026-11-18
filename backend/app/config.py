from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """모든 설정은 환경변수에서 읽는다.

    기본값은 Docker 없이 직접 실행할 때 쓰는 값이다. 컨테이너에서는 compose와 .env가 덮어쓴다.
    """

    model_config = SettingsConfigDict(extra="ignore")

    database_url: str = "sqlite:///./data/dev.db"
    log_level: str = "INFO"
    upload_dir: str = "./data/uploads"
    cover_font_path: str = ""

    app_password: str = ""
    session_secret: str = ""
    session_days: int = Field(default=30, ge=1)
    session_cookie_secure: bool = False
    # 로컬 Orca 연결 전용. 브라우저에는 보내지 않고 비어 있으면 실제 신청 연결을 끈다.
    trial_agent_token: str = Field(default="", repr=False)
    trial_agent_start_timeout_seconds: int = Field(default=120, ge=30, le=600)
    # 슬랙 알림(docs/INFRA.md 0-4). 봇 토큰(xoxb-, chat:write)은 비밀이라 로그·화면에 내지 않는다. 비면 알림을 보내지 않는다
    slack_bot_token: str = Field(default="", repr=False)
    slack_channel_id: str = ""  # 공용 알림 채널(C…)

    @model_validator(mode="after")
    def validate_session_secret(self):
        if self.app_password and len(self.session_secret.encode()) < 32:
            raise ValueError("잠금을 켜려면 SESSION_SECRET을 32바이트 이상으로 설정하세요")
        return self

    # 사진 전처리: 긴 변을 이 픽셀 수 이하로 줄인다
    max_image_px: int = 1600

    # 얼굴 모자이크용 YuNet 모델(ONNX). Docker 이미지에 들어 있다. 파일이 없으면 OpenCV의 Haar cascade로 찾는다
    face_model_path: str = "/opt/models/face_detection_yunet_2023mar.onnx"

    # AI 제공자: codex | fake
    ai_provider: str = "codex"
    codex_bin: str = "codex"
    codex_model: str = ""  # 비우면 Codex 기본 모델
    codex_timeout_seconds: int = 300


@lru_cache
def get_settings() -> Settings:
    return Settings()
