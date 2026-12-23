"""그림 한 장의 깊이(0=멀리, 1=가까이). Depth Anything V2 Small(Apache-2.0)을 ONNX Runtime **CPU**로 돌린다.

GPU(DirectML)를 쓰지 않는 까닭: 그림마다 한 번뿐이라 몇 초면 되고, 그래픽이 둘인 노트북에서 장치를 고르는 일과
그래픽 메모리 다툼이 없다. 모델이 메모리를 몇백 MB 쓰므로 따로 띄운 프로세스에서 돌리고 끝나면 바로 내린다:
    python -m motion.depth <그림> <결과.npy> --model <모델.onnx>
"""

import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

MODEL_INFO = Path(__file__).with_name("model.json")
SIDE = 518  # 짧은 변(14의 배수). 메인이 도로 편에서 확인한 크기. 392로 줄이면 메모리 약 580 → 350MB
THREADS = 3


def model_info():
    return json.loads(MODEL_INFO.read_text(encoding="utf-8"))


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def input_size(width, height, side=SIDE):
    """그림 비율을 지키며 짧은 변을 side로, 두 변 모두 14의 배수로."""
    scale = side / min(width, height)
    return tuple(max(14, int(round(v * scale / 14)) * 14) for v in (width, height))


def compute(image, model, side=SIDE):
    import cv2
    import numpy as np
    import onnxruntime as ort
    ort.set_default_logger_severity(3)
    options = ort.SessionOptions()
    options.intra_op_num_threads = THREADS
    options.inter_op_num_threads = 1
    options.enable_cpu_mem_arena = False  # 쓴 만큼만 잡고 바로 돌려준다
    options.enable_mem_pattern = False
    session = ort.InferenceSession(str(model), options, providers=["CPUExecutionProvider"])
    h, w = image.shape[:2]
    small = cv2.resize(image, input_size(w, h, side), interpolation=cv2.INTER_AREA)
    x = cv2.cvtColor(small, cv2.COLOR_BGR2RGB).astype(np.float32) / 255
    x = ((x - np.float32([.485, .456, .406])) / np.float32([.229, .224, .225])).transpose(2, 0, 1)[None]
    out = np.asarray(session.run(None, {session.get_inputs()[0].name: x})[0], np.float32).squeeze()
    if out.ndim != 2 or not np.isfinite(out).all():
        raise RuntimeError(f"깊이 모델의 답이 이상해요(모양 {out.shape})")
    low, high = np.percentile(out, (.5, 99.5))
    return np.clip((out - low) / max(float(high - low), 1e-6), 0, 1).astype(np.float16)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("image")
    parser.add_argument("out")
    parser.add_argument("--model", required=True)
    parser.add_argument("--side", type=int, default=SIDE)
    args = parser.parse_args()
    import cv2
    import numpy as np
    image = cv2.imdecode(np.fromfile(args.image, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise SystemExit("그림을 읽지 못했어요")
    from motion import system
    print(json.dumps({"watch": system.me()}), flush=True)
    started = time.time()
    result = compute(image, args.model, args.side)
    temp = Path(args.out + ".part.npy")
    np.save(temp, result)
    temp.replace(args.out)
    print(json.dumps({"seconds": round(time.time() - started, 2), "shape": list(result.shape)}))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
