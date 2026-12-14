from functools import lru_cache
from typing import Literal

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
    # Cloudflare Tunnel 뒤(서버 노트북, docs/INFRA.md 0-3)에서만 true. Cloudflare가 붙이는 Cf-Connecting-Ip를
    # 접속자 IP로 믿고(로그인 제한), 그 헤더가 있는 요청(=바깥에서 터널로 온 요청)은 연결기 경로를 막고
    # 변경 요청의 Origin이 PUBLIC_BASE_URL과 같은지 본다. 터널 없이 켜도 헤더가 없으면 예전과 같다
    trust_cf_connecting_ip: bool = False
    # FastAPI 기본 문서(/docs, /redoc, /openapi.json). 서버에서는 false
    api_docs: bool = True
    # 로컬 Orca 연결 전용. 브라우저에는 보내지 않고 비어 있으면 실제 신청 연결을 끈다.
    trial_agent_token: str = Field(default="", repr=False)
    trial_agent_start_timeout_seconds: int = Field(default=120, ge=30, le=600)
    # 웹에서 Aside로 체험단 실제 신청. 2026-11-25 무신사 신청이 앱 전용이 돼 기본은 꺼짐(인계 기록 17-6).
    # 무신사가 웹 신청을 되돌리면 true로 다시 켠다(코드는 그대로 둠)
    trial_web_apply: bool = False
    # 체험단 잠시 멈춤(2026-12-03 사용자 결정, app/trials/pause.py). 무신사 보안 확인이 강해져 고르기·결과 확인·로그인 확인·
    # 신청을 모두 쉰다. 기본은 켬(push만으로 운영이 멈춘다). 다시 켜려면 서버 .env에 TRIALS_PAUSED=false를 넣고 재시작
    trials_paused: bool = True
    # 가게 찾기(이슈 #34, #40): NAVER API HUB(네이버 클라우드) 지역 검색 키. 비우면 [가게 찾기]는 안내만 한다
    naver_search_client_id: str = ""
    naver_search_client_secret: str = Field(default="", repr=False)
    # 가게 찾기의 영업시간·주차·메뉴 AI 찾기에서만 Codex 웹 검색을 켠다(`-c web_search="live"`). 0이면 끄고 검색 없이 답하게 한다(찾은 값 없음)
    store_web_search: bool = True
    # 가게 찾기 하루 네이버 호출 상한(한국 날짜 기준, 메모리 셈이라 재시작하면 0부터). 0이면 막지 않는다. 지금은 한시적 무료라 나중에 종량제가 될 수 있어 둔다
    store_lookup_daily_max: int = 200
    # 알림(docs/INFRA.md 0-4, app/notify.py). Gmail SMTP + 앱 비밀번호가 기본. 비밀값은 로그·화면에 내지 않는다
    notify_email_user: str = ""  # 보내는 Gmail 주소
    notify_email_app_password: str = Field(default="", repr=False)
    notify_email_to: str = ""  # 공용 알림 받는 주소(쉼표로 여러 개). 비면 보내는 주소로
    notify_email_host: str = "smtp.gmail.com"
    notify_email_port: int = 465
    # 알림 메일에 넣을 앱 주소(예: https://ahn.tail3c793c.ts.net). 비면 링크 없이 보낸다
    public_base_url: str = ""
    # 슬랙(선택): 봇 토큰(xoxb-, chat:write)과 공용 채널. 메일 설정이 없을 때만 쓴다
    slack_bot_token: str = Field(default="", repr=False)
    slack_channel_id: str = ""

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

    # 클립(docs/tasks/clips.md). 대본은 Claude Code CLI(app/ai/claude_code.py), 영상은 ffmpeg.
    # 로그인 토큰: Claude Team 계정 PC에서 `claude setup-token`으로 만들어 서버 .env에 직접 넣는다. 로그·화면에 내지 않는다
    claude_code_oauth_token: str = Field(default="", repr=False)
    claude_bin: str = "claude"
    # 대본 모델. 클립 3단계(2026-12-04)부터 opus: 요약이 아니라 기획·말맛이 중요하고 하루 몇 번뿐. 한도가 빠듯하면 sonnet·haiku로
    clip_claude_model: str = "opus"
    clip_claude_timeout_seconds: int = Field(default=300, ge=30, le=900)  # opus + 기획 3개를 먼저 쓰므로 180에서 늘림
    ffmpeg_bin: str = "ffmpeg"
    clip_render_timeout_seconds: int = Field(default=600, ge=60, le=3600)
    clip_music_max_files: int = Field(default=20, ge=1, le=200)  # 계정마다 올릴 수 있는 음악 수
    clip_music_max_mb: int = Field(default=15, ge=1, le=100)  # 음악 파일 하나의 크기 상한
    # 목소리 맞추기(faster-whisper, CPU). base는 최대 약 420MB, small은 약 620MB(워커 1GB에 빠듯, 2026-12-06 실측)
    clip_whisper_model: Literal["tiny", "base", "small"] = "base"
    # 모델 파일을 처음 쓸 때 받아 둘 곳. 비우면 업로드 볼륨의 models/whisper(컨테이너를 새로 만들어도 남는다)
    clip_whisper_dir: str = ""
    clip_voice_timeout_seconds: int = Field(default=600, ge=60, le=3600)  # 소리 뽑기 + 인식(첫 사용은 모델 받기 포함)


@lru_cache
def get_settings() -> Settings:
    return Settings()
