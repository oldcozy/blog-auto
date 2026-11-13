from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """모든 설정은 환경변수(.env)에서 읽는다."""

    model_config = SettingsConfigDict(extra="ignore")

    # Docker 밖에서 직접 실행할 때의 기본값. 컨테이너에서는 compose가 덮어쓴다.
    database_url: str = "postgresql+psycopg://blog:changeme@localhost:5432/blog"
    log_level: str = "INFO"
    upload_dir: str = "/data/uploads"

    wordpress_url: str = ""
    wordpress_user: str = ""
    wordpress_app_password: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
