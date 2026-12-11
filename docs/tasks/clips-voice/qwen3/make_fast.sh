#!/bin/sh
# 쇼츠 속도 미리 듣기: 서버 워커와 같은 이미지의 ffmpeg로 1.3배(atempo, 음 높이 그대로)
cd "$1" || exit 1
docker run --rm -v "$PWD":/w -w /w --entrypoint sh blog-auto-backend:latest -c '
for f in *.wav; do case "$f" in *.fast.wav) continue;; esac
  ffmpeg -loglevel error -y -i "$f" -filter:a atempo=1.3 "${f%.wav}.fast.wav"; done; ls *.fast.wav | wc -l'
