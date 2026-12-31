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
    # 가게 찾기(이슈 #34): 네이버 개발자센터 "검색" API 키(공식 지역검색). 비우면 [가게 찾기]는 안내만 한다
    naver_search_client_id: str = ""
    naver_search_client_secret: str = Field(default="", repr=False)
    # 가게 찾기의 영업시간·주차·메뉴 AI 찾기에서만 Codex 웹 검색을 켠다(`-c web_search="live"`). 0이면 끄고 검색 없이 답하게 한다(찾은 값 없음)
    store_web_search: bool = True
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

    # 숏폼(AI가 주제를 내는 세로 영상, docs/tasks/shortform-design.md 3-7). 1단계는 새 유료 키 없이 시작한다(12-21 사용자 결정):
    # 그림은 사용자가 올리거나 써봄 글자 카드, 목소리는 파일 올리기. 그림·음성 제공자는 자리만 두고 기본은 none(돈 드는 호출 없음).
    # gemini는 아직 만들지 않았다(키가 생기면 이슈를 따로 낸다). fake는 시험·개발용(파일만 만들고 가짜 값을 ai_usage에 적는다)
    # 그림만 codex가 더 있다(이슈 #90): 로그인한 Codex CLI의 그림 만들기(ChatGPT 구독, 0원). auto(기본)는 AI_PROVIDER=codex이고
    # Codex CLI가 있으면 codex, 아니면 none처럼 꺼짐. none을 적으면 언제나 꺼진다
    shortform_image_provider: Literal["auto", "none", "fake", "gemini", "codex"] = "auto"
    shortform_image_model: str = ""
    shortform_image_timeout_seconds: int = Field(default=420, ge=60, le=1800)  # Codex 그림 한 장(보통 1분 안팎)
    shortform_tts_provider: Literal["none", "fake", "gemini"] = "none"
    shortform_tts_model: str = ""
    # 그림·음성(나중에 영상)을 부를 Gemini API 키. 아직 쓰는 코드가 없다. 로그·화면에 내지 않는다
    gemini_api_key: str = Field(default="", repr=False)
    # 월 상한(원, 앱 전체. ai_usage 합계 + 이번 값이 넘으면 돈 드는 단계가 멈춘다). 0이면 돈 드는 호출을 모두 막는다
    shortform_monthly_budget_krw: int = Field(default=30000, ge=0)
    shortform_usd_krw: float = Field(default=1450.0, gt=0)  # 비용 계산 환율(설계 0절 가정)
    shortform_research_timeout_seconds: int = Field(default=600, ge=60, le=1800)  # 조사(웹 검색 여러 번, 이슈 #2)
    # 숏폼 움직임(이슈 #128, docs/tasks/shortform-motion.md): 한 편에 쓸 시간(분). 넘으면 남은 장면은 입체감·카메라만, 15분 더 넘으면
    # 지금의 확대 방식. 장면 영상 파일은 모두 합쳐 이 크기(MB)까지만 남긴다(넘으면 오래된 것부터 지움, 레시피는 남아 다시 그릴 수 있다)
    shortform_motion_budget_minutes: int = Field(default=45, ge=5, le=240)
    # 움직이는 인형 편(이슈 #179)은 그림으로 대신할 수 없어 멈추는 상한이다. 저화질 초안은 위의 시간, 고화질은 이 시간(분). 프로그램이 실제로 그린 시간만 센다
    shortform_doll_high_minutes: int = Field(default=180, ge=10, le=720)
    shortform_motion_disk_mb: int = Field(default=3000, ge=100)
    # 숏폼이 Claude에게 동시에 묻는 수(이슈 #193, app/shortform/side.py). 1이면 예전처럼 한 번에 하나. 메모리가 모자라면 이보다 적게 묻는다
    shortform_asks: int = Field(default=3, ge=1, le=6)
    # 본보기(이슈 #147, app/ai/examples): on=대본·그림·움직임·소리 지시문에 짧게 끼움, off=끔, 켤 단계만 적기도 됨(script,motion)
    shortform_examples: str = "on"
    # 그림 검수·완성본 검수(이슈 #147): Claude가 그린 그림과 완성본을 보고 고칠 점을 찾는다. off면 보지 않는다
    shortform_check: Literal["on", "off"] = "on"

    # 유튜브 올리기(이슈 #226, app/social). 구글 앱 값은 여기가 아니라 앱 화면에서 받아 암호화해 DB에 둔다.
    # 주소는 시험에서 가짜 서버로 바꾸려고 설정으로 둔다(운영에서는 바꾸지 않는다)
    google_auth_url: str = "https://accounts.google.com/o/oauth2/v2/auth"
    google_token_url: str = "https://oauth2.googleapis.com/token"
    google_revoke_url: str = "https://oauth2.googleapis.com/revoke"
    youtube_api_base: str = "https://www.googleapis.com"
    # 인스타 연결(이슈 #262): 페이스북 로그인 화면과 그래프 API. 위와 같은 까닭으로 설정으로 둔다
    meta_auth_url: str = "https://www.facebook.com/v27.0/dialog/oauth"
    meta_graph_base: str = "https://graph.facebook.com/v27.0"


@lru_cache
def get_settings() -> Settings:
    return Settings()
