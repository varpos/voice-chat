"""ASR 冒烟：test_wavs/0.wav(16k) 喂 AsrPipeline，验证 VAD+识别链路。"""
import sys
import wave

import numpy as np

sys.path.insert(0, 'D:/home/voice-chat')
from asr import AsrPipeline

WAV = 'D:/home/voice-chat/models/sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20/test_wavs/0.wav'


def read_wav_16k(path):
    w = wave.open(path, 'rb')
    info = (w.getframerate(), w.getnchannels(), w.getsampwidth())
    if info != (16000, 1, 2):
        print(f'WARN 非预期格式 {info}，仅 0-3.wav 应满足 16k/mono/16bit')
    data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    w.close()
    return data


p = AsrPipeline()
samples = read_wav_16k(WAV)
print(f'AUDIO {len(samples) / 16000:.1f}s')
found = False
for i in range(0, len(samples), 512):
    t = p.feed(samples[i:i + 512].tolist())
    if t:
        print('FINAL:', t)
        found = True
if not found:
    print('WARN 未产生识别文本（VAD 未触发或识别为空）')
print('ASR_SMOKE_DONE')