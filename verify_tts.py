"""TTS 客观自检：ASR 回环 CER + 波形统计（用户远程桌面无法试听，用机器验证）。

方法：LocalTts 合成 → 存 wav 供事后试听 → ffmpeg 转 16k → 项目 AsrPipeline 转写
→ 与原文比对算 CER。
"""
import os
import re
import subprocess
import time
import wave

import numpy as np

from asr import AsrPipeline
from tts import LocalTts

FFMPEG = 'E:/app/ffmpeg-9.0.2-full_build/bin/ffmpeg.exe'
HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, 'samples')

SENTENCES = [
    '你好，我是本地语音助手，很高兴为你服务。',
    '今天天气不错，我们下午三点出去走走吧。',
    '请先打开设置，然后连接蓝牙设备。',
]


def norm(s):
    return re.sub(r'[^0-9a-zA-Z\u4e00-\u9fff]', '', s)


def cer(ref, hyp):
    r, h = norm(ref), norm(hyp)
    if not r:
        return 0.0
    dp = list(range(len(h) + 1))
    for i, rc in enumerate(r, 1):
        prev = dp[0]
        dp[0] = i
        for j, hc in enumerate(h, 1):
            cur = dp[j]
            dp[j] = min(dp[j] + 1, dp[j - 1] + 1, prev + (rc != hc))
            prev = cur
    return dp[len(h)] / len(r)


def to_wav(path, pcm16, sr):
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm16)


def ffmpeg_to(path, args):
    out = path + '.tmp.wav'
    subprocess.run([FFMPEG, '-y', '-loglevel', 'error', '-i', path, *args, out], check=True)
    with wave.open(out, 'rb') as w:
        raw = w.readframes(w.getnframes())
    os.remove(out)
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def transcribe(pipe, samples):
    """喂完整句 + 静音 padding 触发端点检测取整句（2.0.4 无 input_finished）。"""
    text = pipe.feed(samples)
    for _ in range(5):
        if text:
            break
        text = pipe.feed(np.zeros(16000, dtype=np.float32))
    if not text:
        text = pipe.rec.get_result_all(pipe.stream).text.strip()
        pipe.rec.reset(pipe.stream)
    return text


def main():
    os.makedirs(SAMPLES, exist_ok=True)
    tts = LocalTts()
    pipe = AsrPipeline()
    print('=== 本地 melo-tts ===', flush=True)
    cers = []
    for i, s in enumerate(SENTENCES, 1):
        t0 = time.monotonic()
        pcm, sr = tts.synthesize(s)
        synth_s = time.monotonic() - t0
        path = os.path.join(SAMPLES, f'local-{i:02d}.wav')
        to_wav(path, pcm, sr)
        x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        dur = len(x) / sr
        rms = float(np.sqrt(np.mean(x ** 2)))
        peak = float(np.max(np.abs(x)))
        hyp = transcribe(pipe, ffmpeg_to(path, ['-ar', '16000', '-ac', '1']))
        c = cer(s, hyp)
        cers.append(c)
        print(f'[{i}] CER={c:.0%} dur={dur:.2f}s synth={synth_s:.2f}s '
              f'rms={20 * np.log10(rms + 1e-9):.1f}dB peak={peak:.2f}', flush=True)
        print(f'  ref: {s}', flush=True)
        print(f'  hyp: {hyp}', flush=True)
    print(f'AVG CER(本地)={sum(cers) / len(cers):.1%}', flush=True)


if __name__ == '__main__':
    main()