# 문장별 생성 + 후보 3개 중 Whisper로 가장 정확한 것 고르기, 속도 원래대로, 자연스러운 쉼
import sys, os, re, time, subprocess
sys.path.insert(0, '/work/CosyVoice'); sys.path.insert(0, '/work/CosyVoice/third_party/Matcha-TTS')
import torch, torchaudio, whisper
from cosyvoice.cli.cosyvoice import CosyVoice2, CosyVoice3
SENTS = ["성수에서 한 시간씩 줄 선다는 돈까스집, 아세요?",
         "저도 궁금해서 직접 가봤는데요.",
         "주문은 간단해요.",
         "등심이랑 안심 하나씩 시키면 끝이에요.",
         "등심을 한입 먹어보니까, 겉은 진짜 바삭하고 속은 육즙이 꽉 차 있었고요.",
         "안심은, 와, 이건 거의 입에서 녹는 수준이에요.",
         "가격은 만 이천 원.",
         "웨이팅은 각오하고 가세요!"]
PROMPT_TEXT = "안녕하세요, 오늘도 맛있는 곳 하나 소개해 드릴게요."
N = 3
W = whisper.load_model('small')
def hangul(s): return re.sub(r'[^가-힣]', '', s)
def cer(a, b):
    a, b = hangul(a), hangul(b)
    d = list(range(len(b)+1))
    for i, ca in enumerate(a, 1):
        p, d[0] = d[0], i
        for j, cb in enumerate(b, 1):
            p, d[j] = d[j], min(d[j]+1, d[j-1]+1, p+(ca != cb))
    return d[len(b)] / max(len(a), 1)
def trim(w, sr):
    e = w.abs().squeeze(0); th = e.max()*0.02
    idx = (e > th).nonzero()
    if len(idx) == 0: return w
    s = max(int(idx[0])-int(0.03*sr), 0); t = min(int(idx[-1])+int(0.06*sr), w.shape[1])
    return w[:, s:t]
def cat(gen): return torch.cat([o['tts_speech'] for o in gen], dim=1)
def best(model, sr, fn, text, tag):
    cands = []
    for k in range(N):
        torch.manual_seed(1000*k + len(text))
        w = trim(cat(fn(text)), sr)
        torchaudio.save('/tmp/c.wav', w, sr)
        hyp = W.transcribe('/tmp/c.wav', language='ko')['text']
        c = cer(text, hyp); cands.append((c, w, hyp))
    cands.sort(key=lambda x: x[0])
    c, w, hyp = cands[0]
    print(f'  [{tag}] cer={c:.2f} (후보 {[round(x[0],2) for x in cands]}) | {hyp.strip()}', flush=True)
    return w
def build(name, model, fn):
    sr = model.sample_rate; parts = []
    for s in SENTS:
        parts.append(best(model, sr, fn, s, name))
        gap = 0.22 if s.endswith(',') else 0.32
        parts.append(torch.zeros(1, int(gap*sr)))
    w = torch.cat(parts[:-1], dim=1)
    p = f'/out/{name}.wav'; torchaudio.save(p, w, sr)
    subprocess.run(['ffmpeg','-v','quiet','-y','-i',p,'-af','loudnorm=I=-14:TP=-1.5','-ar','44100',f'/out/v3_{name}.mp3'])
    n = len(hangul(''.join(SENTS))); d = w.shape[1]/sr
    print(f'{name}: {d:.1f}s, {n/d:.1f} syl/s', flush=True)

# 1) CosyVoice2: 깨끗한 목소리 견본 하나 만들고(밝은 말투) 그걸로 문장별 생성
v2 = CosyVoice2('/work/models/CosyVoice2-0.5B-hf')
if not os.path.exists('/out/_prompt2.wav'):
    cands = []
    for k in range(4):
        torch.manual_seed(k)
        w = trim(cat(v2.inference_instruct2(PROMPT_TEXT, '用活泼、亲切的语气说<|endofprompt|>', '/out/_prompt.wav', stream=False)), v2.sample_rate)
        torchaudio.save('/tmp/p.wav', w, v2.sample_rate)
        cands.append((cer(PROMPT_TEXT, W.transcribe('/tmp/p.wav', language='ko')['text']), w))
    cands.sort(key=lambda x: x[0]); torchaudio.save('/out/_prompt2.wav', cands[0][1], v2.sample_rate)
    print('prompt2 cer', cands[0][0], flush=True)
t = time.time()
build('G_cv2', v2, lambda s: v2.inference_zero_shot(s, PROMPT_TEXT, '/out/_prompt2.wav', stream=False))
print('G time', time.time()-t, flush=True)
del v2; torch.cuda.empty_cache()
# 2) CosyVoice3 (최신)
v3 = CosyVoice3('/work/models/CosyVoice3-hf')
t = time.time()
build('H_cv3', v3, lambda s: v3.inference_zero_shot(s, 'You are a helpful assistant.<|endofprompt|>' + PROMPT_TEXT, '/out/_prompt2.wav', stream=False))
print('H time', time.time()-t, flush=True)
print('all done', flush=True)
