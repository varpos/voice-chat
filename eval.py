"""一键评估：ASR CER + 端点断句延迟 + LLM TTFT P50/P95 + VAD 误触发率。

音频：20 句固定中文，缺失时用 edge-tts 合成并缓存 eval/audios/。
诚实标注：TTS 合成音频 = 代理指标，非真人语音（真人测试需另行采集）。
依赖：edge-tts 需外网；ffmpeg 转 16k wav；LLM 段复用 vl-local（127.0.0.1:12345，同 bench_llm.py）。
用法：cd D:/home/voice-chat && .venv/Scripts/python eval.py
"""
import asyncio
import json
import os
import statistics
import subprocess
import time
import urllib.error
import urllib.request
import wave

import edge_tts
import numpy as np

from asr import AsrPipeline, VadGate

HERE = os.path.dirname(os.path.abspath(__file__))
AUDIOS = os.path.join(HERE, 'eval', 'audios')
VOICE = 'zh-CN-XiaoxiaoNeural'
FFMPEG = r'E:/app/ffmpeg-9.0.2-full_build/bin/ffmpeg.exe'
SAMPLE_RATE = 16000
WINDOW = 512
LLM_BASE = 'http://127.0.0.1:12345/v1'
LLM_MODEL = 'Qwen4-35B-A3B'

SENTENCES = [
    '今天天气怎么样',
    '帮我讲个笑话吧',
    '明天北京到上海的高铁还有哪些车次',
    '用一句话介绍西湖',
    '一二三四五六七八九十',
    '晚上吃什么好呢',
    '给我推荐三本科幻小说',
    '今年春节是几月几号',
    '帮我算一下一百二十乘以三十五',
    '你觉得人为什么要睡觉',
    '明天会下雨吗',
    '说一首李白的诗',
    '怎么快速学会做饭',
    '我的快递到哪了',
    '地球到月球有多远',
    '给我列五个减肥的方法',
    '今天星期几',
    '写一首关于秋天的小诗',
    '杭州有什么好玩的地方',
    '谢谢，再见',
]

LLM_PROMPTS = [
    '用一句话介绍杭州。',
    '讲个短笑话。',
    '用户问：明天会下雨吗。口语化回应，两三句内。',
    '用户说：给我讲个故事。口语化回应。',
    '用户问：地球到月球多远。口语化回应。',
    '用户说：谢谢再见。口语化回应。',
    '用三句话解释什么是AI。',
    '用户问：怎么减肥。口语化回应。',
    '说一个冷知识。',
    '用户说：推荐本书。口语化回应。',
]

PUNCT_CHARS = ' \t,!.?;:\\\'"()-[]，。！？、；：“”‘’…《》（）「」【】'
_PUNCT_TABLE = {ord(c): None for c in PUNCT_CHARS}


def norm(s):
    return s.translate(_PUNCT_TABLE)


def cer(ref, hyp):
    """字符级 CER（纯 Python Levenshtein，不引新依赖）；空 ref 记 0。"""
    r, h = norm(ref), norm(hyp)
    if not r:
        return 0.0
    n = len(h)
    prev = list(range(n + 1))
    for i in range(1, len(r) + 1):
        cur = [i] + [0] * n
        for j in range(1, n + 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1,
                         prev[j - 1] + (r[i - 1] != h[j - 1]))
        prev = cur
    return prev[n] / len(r)


def read_wav_16k(path):
    with wave.open(path, 'rb') as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2), path
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0


async def synth_one(i, text):
    mp3 = os.path.join(AUDIOS, f'{i:02d}.mp3')
    wav = os.path.join(AUDIOS, f'{i:02d}.wav')
    buf = bytearray()
    async for chunk in edge_tts.Communicate(text, VOICE).stream():
        if chunk['type'] == 'audio':
            buf.extend(chunk['data'])
    with open(mp3, 'wb') as f:
        f.write(buf)
    subprocess.run([FFMPEG, '-y', '-loglevel', 'error', '-i', mp3,
                    '-ar', '16000', '-ac', '1', '-c:a', 'pcm_s16le', wav], check=True)
    os.remove(mp3)


async def synth_missing(missing):
    for i in missing:
        await synth_one(i, SENTENCES[i - 1])
        print(f'  合成 {i:02d}.wav')


def run_asr_eval():
    """逐句：CER + 端点断句延迟（最后一段 VAD 语音结束 → 识别器出整句的采样数换算）。"""
    cers, latencies, failed = [], [], 0
    for i, ref in enumerate(SENTENCES, 1):
        samples = read_wav_16k(os.path.join(AUDIOS, f'{i:02d}.wav'))
        # edge-tts 尾部静音不足以触发端点检测，统一补 1.5s
        samples = np.concatenate([samples, np.zeros(int(1.5 * SAMPLE_RATE), np.float32)])
        p, gate = AsrPipeline(), VadGate()
        text, last_speech, cur = None, None, 0
        for off in range(0, len(samples) - WINDOW + 1, WINDOW):
            chunk = samples[off:off + WINDOW]
            cur = off + WINDOW
            if gate.is_speech(chunk.tolist()):
                last_speech = cur
            t = p.feed(chunk.tolist())
            if t:
                text = t
                break
        e = cer(ref, text or '')
        cers.append(e)
        if text is None:
            failed += 1
        lat = (cur - last_speech) / SAMPLE_RATE if (text and last_speech) else None
        if lat is not None:
            latencies.append(lat)
        print(f'  {i:02d} CER={e:.3f} 端点延迟={lat:.2f}s' if lat is not None
              else f'  {i:02d} CER={e:.3f} 端点延迟=n/a')
        print(f'      ref={ref} | hyp={text or "(未断句)"}')
    print(f'  汇总: 平均CER={statistics.mean(cers):.3f} 未断句={failed}/{len(SENTENCES)} '
          f'平均端点延迟={statistics.mean(latencies):.2f}s' if latencies else '  无延迟数据')
    return cers, latencies, failed


def llm_ttft(prompt):
    body = {'model': LLM_MODEL, 'messages': [{'role': 'user', 'content': prompt}],
            'max_tokens': 80, 'stream': True, 'temperature': 0.7, 'enable_thinking': False}
    req = urllib.request.Request(LLM_BASE + '/chat/completions',
                                 data=json.dumps(body).encode(),
                                 headers={'Content-Type': 'application/json'})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=120) as r:
        for raw in r:
            line = raw.decode('utf-8', 'replace').strip()
            if not line.startswith('data:'):
                continue
            data = line[5:].strip()
            if data == '[DONE]':
                break
            try:
                j = json.loads(data)
            except json.JSONDecodeError:
                continue
            if (j.get('choices') or [{}])[0].get('delta', {}).get('content'):
                return time.time() - t0
    return None


def run_llm_eval():
    try:
        with urllib.request.urlopen(LLM_BASE + '/models', timeout=10) as r:
            json.load(r)
    except Exception as e:
        print(f'  vl-local 不可达（{e}），跳过')
        return []
    ttfts = []
    for p in LLM_PROMPTS:
        t = llm_ttft(p)
        if t is not None:
            ttfts.append(t)
        print(f'  TTFT={t:.2f}s | {p}' if t is not None else f'  FAIL | {p}')
    if ttfts:
        print(f'  汇总: n={len(ttfts)} P50={pct(ttfts, 50):.2f}s P95={pct(ttfts, 95):.2f}s '
              f'min={min(ttfts):.2f}s max={max(ttfts):.2f}s')
    return ttfts


def run_vad_eval():
    """误触发率：静音/白噪声段喂 VadGate，统计被误判为语音的窗口；阳性对照确认真语音能触发。"""
    rng = np.random.default_rng(42)
    n = 3 * SAMPLE_RATE
    for name, sig in [('静音', np.zeros(n, np.float32)),
                      ('白噪声(RMS 0.01)', rng.normal(0, 0.01, n).astype(np.float32))]:
        gate = VadGate()
        flagged = total = 0
        for off in range(0, n - WINDOW + 1, WINDOW):
            total += 1
            if gate.is_speech(sig[off:off + WINDOW].tolist()):
                flagged += 1
        print(f'  {name}: 误触发 {flagged}/{total} 窗口 ({flagged / total:.1%})')
    gate = VadGate()
    speech = read_wav_16k(os.path.join(AUDIOS, '01.wav'))[:2 * SAMPLE_RATE]
    hit = any(gate.is_speech(speech[off:off + WINDOW].tolist())
              for off in range(0, len(speech) - WINDOW + 1, WINDOW))
    print(f'  阳性对照(01.wav 前 2s): {"OK 触发" if hit else "FAIL 未触发"}')


def pct(xs, p):
    xs = sorted(xs)
    k = (len(xs) - 1) * p / 100
    f = int(k)
    c = min(f + 1, len(xs) - 1)
    return xs[f] + (xs[c] - xs[f]) * (k - f)


def main():
    os.makedirs(AUDIOS, exist_ok=True)
    missing = [i for i in range(1, len(SENTENCES) + 1)
               if not os.path.exists(os.path.join(AUDIOS, f'{i:02d}.wav'))]
    if missing:
        print(f'== 合成音频（edge-tts，TTS 代理指标）：{len(missing)} 句 ==')
        asyncio.run(synth_missing(missing))
    print('== ASR：CER + 端点断句延迟 ==')
    run_asr_eval()
    print('== LLM：TTFT（vl-local，关 thinking）==')
    run_llm_eval()
    print('== VAD：误触发率 ==')
    run_vad_eval()
    print('EVAL_DONE')


if __name__ == '__main__':
    main()
