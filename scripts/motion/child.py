"""장면 하나를 그리고 끝나는 프로세스: python -m motion.child <일.json>

부모(motion.runner)와는 표준 출력의 JSON 한 줄씩으로만 말한다: {"started":..} {"done":n,"total":N} {"ok":true,..} {"ok":false,"code","detail"}.
"""

import json
import sys
import time


def say(**record):
    sys.stdout.write(json.dumps(record, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main(path):
    with open(path, encoding="utf-8") as f:
        job = json.load(f)
    try:
        import numpy as np
        from motion import engine, system
    except Exception as exc:  # 패키지·그래픽 DLL을 못 읽음(설치가 깨짐)
        say(ok=False, code="engine", detail=f"그리는 도구를 불러오지 못했어요: {type(exc).__name__}: {exc}"[:600])
        return 1
    try:
        say(watch=system.me())
        system.lower_priority()
        last = [0.0]

        def progress(done, total):
            now = time.monotonic()
            if done == total or now - last[0] > 1:
                last[0] = now
                say(done=done, total=total)

        def started(extra):
            say(started=True, **extra)
        size = job["seconds"], job["width"], job["height"], job["fps"], job["kind"]
        if job.get("blocks"):  # 그림 없이 장면 설명만으로 그리는 블록 장면
            from motion.blocks import draw
            info = draw.render(job["blocks"], *size, out=job["out"], limit=job.get("limit"), progress=progress, started=started,
                               quality=job.get("quality"), seed=job.get("seed") or 0, rested=lambda seconds: say(rested=seconds))
        else:
            depth = np.load(job["depth"]) if job.get("depth") else None
            info = engine.render(job["image"], job["recipe"], *size, out=job["out"], depth=depth, limit=job.get("limit"), progress=progress,
                                 after=job.get("after"), closeup=bool(job.get("closeup")), started=started)
    except engine.RenderError as exc:
        say(ok=False, code=exc.code, detail=str(exc))
        return 1
    except MemoryError:
        say(ok=False, code="memory", detail="메모리가 모자라요")
        return 1
    except Exception as exc:  # 부모가 까닭을 앱에 전할 수 있게 한 줄로
        say(ok=False, code="engine", detail=f"{type(exc).__name__}: {exc}"[:600])
        return 1
    say(ok=True, renderer=info.renderer, frames=info.frames, seconds=info.seconds, fps=info.fps, recipe_hash=info.recipe_hash,
        warnings=info.warnings, prepare=info.prepare, draw=info.draw)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1]))
