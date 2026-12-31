"""真人录音评估：eval/human/*.wav 对 eval.py 真值句子跑 CER＋端点断句延迟。
与 TTS 代理基线（CER 0.000）同句源直接可比——真人语音才是真基线。
前置：先跑 recorder.py 录音。用法：.venv/Scripts/python eval_human.py"""
import os
import statistics

import numpy as np

from asr import AsrPipeline, VadGate
from eval import SENTENCES, SAMPLE_RATE, WINDOW, cer, read_wav_16k

HERE = os.path.dirname(os.path.abspath(__file__))
HUMAN = os.path.join(HERE, 'eval', 'human')


def transcribe(samples):
    """整段喂＋尾补 1.5s 静音触发端点检测（sherpa 2.0.4 无 input_finished）。"""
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
    lat = (cur - last_speech) / SAMPLE_RATE if (text and last_speech) else None
    return text, lat


def main():
    cers, lats, failed, skipped = [], [], 0, []
    for i, ref in enumerate(SENTENCES, 1):
        path = os.path.join(HUMAN, f'{i:02d}.wav')
        if not os.path.exists(path):
            skipped.append(i)
            continue
        text, lat = transcribe(read_wav_16k(path))
        e = cer(ref, text or '')
        cers.append(e)
        failed += text is None
        if lat is not None:
            lats.append(lat)
        print(f'  {i:02d} CER={e:.3f} 端点延迟={lat:.2f}s' if lat is not None
              else f'  {i:02d} CER={e:.3f} 端点延迟=n/a')
        print(f'      ref={ref} | hyp={text or "(未断句)"}')
    if cers:
        print(f'  汇总: n={len(cers)} 平均CER={statistics.mean(cers):.3f} 未断句={failed}'
              + (f' 平均端点延迟={statistics.mean(lats):.2f}s' if lats else ''))
    if skipped:
        print(f'  未录: {skipped}（recorder.py --only {",".join(map(str, skipped))} 补录）')
    print('HUMAN_EVAL_DONE')


if __name__ == '__main__':
    main()
