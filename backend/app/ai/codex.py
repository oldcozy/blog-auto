"""Codex CLI를 비대화형으로 실행해 초안을 받는다.

ChatGPT 계정으로 로그인한 Codex CLI가 설치되어 있어야 한다 (`codex login`).
사용량은 그 계정의 Codex 한도에서 차감된다.
"""

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from app.ai.base import AIError, Draft, Memo, Revision, build_prompt, build_revise_prompt
from app.config import get_settings

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "body": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "photo_captions": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["title", "body", "tags", "photo_captions"],
    "additionalProperties": False,
}


class CodexProvider:
    def generate(self, memo: Memo, photos: list[Path], style_samples: list[str]) -> Draft:
        return self._run(build_prompt(memo, len(photos), style_samples), photos)

    def revise(self, memo: Memo, photos: list[Path], style_samples: list[str], request: Revision) -> Draft:
        # 부분 수정은 사진을 다시 볼 필요가 적어 첨부하지 않는다(사용량 절약)
        attached = photos if request.whole else []
        return self._run(build_revise_prompt(memo, len(photos), style_samples, request, len(attached) > 0), attached)

    def _run(self, prompt: str, photos: list[Path]) -> Draft:
        settings = get_settings()
        exe = shutil.which(settings.codex_bin)
        if exe is None:
            raise AIError("Codex CLI를 찾을 수 없습니다. 설치와 로그인(codex login)을 확인하세요.")

        with tempfile.TemporaryDirectory() as tmp:
            schema_path = Path(tmp) / "schema.json"
            out_path = Path(tmp) / "out.json"
            schema_path.write_text(json.dumps(OUTPUT_SCHEMA), encoding="utf-8")

            # 읽기 전용 샌드박스 + 빈 임시 폴더에서 실행해 Codex가 파일을 건드리지 못하게 한다.
            cmd = [exe, "exec", "--skip-git-repo-check", "--ephemeral", "-s", "read-only", "--color", "never"]
            if settings.codex_model:
                cmd += ["-m", settings.codex_model]
            for photo in photos:
                cmd += ["-i", str(photo.resolve())]
            # -i 는 여러 값을 받으므로 반드시 다른 옵션을 사이에 두고 지시문(-: 표준 입력)을 마지막에 둔다.
            cmd += ["--output-schema", str(schema_path), "-o", str(out_path), "-"]

            try:
                proc = subprocess.run(
                    cmd,
                    input=prompt,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=settings.codex_timeout_seconds,
                    cwd=tmp,
                )
            except subprocess.TimeoutExpired:
                raise AIError(f"Codex가 {settings.codex_timeout_seconds}초 안에 끝나지 않았습니다.")

            if proc.returncode != 0:
                tail = (proc.stderr or proc.stdout or "").strip()[-500:]
                raise AIError(f"Codex 실행 실패(코드 {proc.returncode}): {tail}")

            try:
                data = json.loads(out_path.read_text(encoding="utf-8"))
                return Draft(
                    title=str(data["title"]).strip(),
                    body=str(data["body"]).strip(),
                    tags=[str(tag).strip().lstrip("#") for tag in data["tags"] if str(tag).strip()],
                    captions=[str(caption).strip() for caption in data["photo_captions"]],
                )
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise AIError(f"Codex 결과를 읽을 수 없습니다: {exc}")
