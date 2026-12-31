"""RAG 集成端到端：喂合成音频「同学，如何启动服务」→ 验证 rag 事件(检索来源)与 LLM 响应。
起独立 server（端口 8767，唤醒词=同学，避开「小皮」同音误识）。"""
import asyncio
import json
import os
import subprocess
import sys
import time
import wave

import numpy as np
import websockets

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
FFMPEG = r'E:/app/ffmpeg-9.0.2-full_build/bin/ffmpeg.exe'
PORT = 8767
TEXT = '同学，如何启动服务'
CHUNK_SAMPLES = 3200  # 200ms @16k


def make_audio():
    from tts import LocalTts
    pcm, sr = LocalTts().synthesize(TEXT)
    tmp = os.path.join(HERE, 'test_rag.tmp.wav')
    with wave.open(tmp, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm)
    out = tmp + '.16k.wav'
    subprocess.run([FFMPEG, '-y', '-loglevel', 'error', '-i', tmp,
                    '-ar', '16000', '-ac', '1', out], check=True)
    os.remove(tmp)
    with wave.open(out, 'rb') as w:
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    os.remove(out)
    # 尾补 1.5s 静音触发识别器端点检测
    return np.concatenate([data, np.zeros(int(1.5 * 16000), np.int16)]).tobytes()


async def main():
    audio = make_audio()
    env = dict(os.environ, VOICE_WAKE_WORDS='同学')
    srv = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'server:app', '--port', str(PORT)],
                           cwd=HERE, env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        import urllib.request
        up = False
        for _ in range(60):
            try:
                urllib.request.urlopen(f'http://127.0.0.1:{PORT}/metrics', timeout=2)
                up = True
                break
            except Exception:
                await asyncio.sleep(1)
        if not up:
            print('RESULT HAS_FAIL server 未启动', flush=True)
            return

        got = {'user_text': None, 'rag_sources': None, 'resp': [], 'tts_end': False}
        async with websockets.connect(f'ws://127.0.0.1:{PORT}/ws') as ws:
            for off in range(0, len(audio), CHUNK_SAMPLES * 2):
                await ws.send(audio[off:off + CHUNK_SAMPLES * 2])
                await asyncio.sleep(0.02)
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline and not got['tts_end']:
                try:
                    msg = await asyncio.wait_for(ws.recv(), timeout=max(0.1, deadline - time.monotonic()))
                except asyncio.TimeoutError:
                    break
                if isinstance(msg, (bytes, bytearray)):
                    continue
                m = json.loads(msg)
                t = m.get('type')
                if t == 'user_text':
                    got['user_text'] = m.get('text')
                elif t == 'rag':
                    got['rag_sources'] = m.get('sources')
                elif t == 'tts_begin':
                    got['resp'].append(m.get('text'))
                elif t == 'tts_end':
                    got['tts_end'] = True

        resp = ''.join(got['resp'])
        ok_rag = bool(got['rag_sources'])
        print('RAG_EVENT', 'PASS' if ok_rag else 'FAIL', 'sources=', got['rag_sources'], flush=True)
        print('user_text=', got['user_text'], flush=True)
        print('resp=', resp[:240], flush=True)
        print('RESULT', 'ALL_PASS' if ok_rag and got['tts_end'] else 'HAS_FAIL', flush=True)
    finally:
        srv.terminate()


asyncio.run(main())