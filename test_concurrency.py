"""并发工程验证：2 个 WS 客户端同时说话（喂本地 TTS 合成音频），验证各自拿到响应；
连接满时新连接被拒（1013）。起独立 server（VOICE_MAX_CONNECTIONS=2，端口 8766）。"""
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
PORT = 8766
TEXT = '同学，今天星期几'  # 测试用唤醒词：小皮会被 ASR 写成同音异体字（屁），同学更稳
CHUNK_SAMPLES = 3200  # 200ms @16k


def make_audio():
    from tts import LocalTts
    pcm, sr = LocalTts().synthesize(TEXT)
    tmp = os.path.join(HERE, 'test_concurrency.tmp.wav')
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
    return np.concatenate([data, np.zeros(int(1.5 * 16000), np.int16)]).tobytes()  # 尾静音触发端点


async def client(name, audio, results):
    async with websockets.connect(f'ws://127.0.0.1:{PORT}/ws') as ws:
        got = {'user_text': None, 'tts_end': False, 'ignored': None}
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
            if m.get('type') == 'user_text':
                got['user_text'] = m.get('text')
            elif m.get('type') == 'ignored':
                got['ignored'] = m.get('text')
            elif m.get('type') == 'tts_end':
                got['tts_end'] = True
        results[name] = got


async def main():
    audio = make_audio()
    env = dict(os.environ, VOICE_MAX_CONNECTIONS='2', VOICE_WAKE_WORDS='同学')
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
            print('RESULT HAS_FAIL server 未启动')
            return

        results = {}
        t0 = time.monotonic()
        await asyncio.gather(client('A', audio, results), client('B', audio, results))
        ok_ab = len(results) == 2 and all(r.get('tts_end') and r.get('user_text') for r in results.values())
        print('CONCURRENT', 'PASS' if ok_ab else 'FAIL', f'{time.monotonic() - t0:.1f}s')
        for k, v in results.items():
            print(f'  {k}: user_text={v.get("user_text")!r} tts_end={v.get("tts_end")}')

        # 满员拒绝：占满 2 个连接后，第 3 个应被 1013 拒
        ws1 = await websockets.connect(f'ws://127.0.0.1:{PORT}/ws')
        ws2 = await websockets.connect(f'ws://127.0.0.1:{PORT}/ws')
        await asyncio.sleep(0.5)
        rejected, code = False, None
        try:
            ws3 = await websockets.connect(f'ws://127.0.0.1:{PORT}/ws')
            try:
                await asyncio.wait_for(ws3.recv(), timeout=5)
            except websockets.exceptions.ConnectionClosed as e:
                code = getattr(e, 'code', None) or ws3.close_code
            except asyncio.TimeoutError:
                code = ws3.close_code
            rejected = code == 1013
            await ws3.close()
        except Exception:
            rejected, code = True, 'connect-failed'
        print('REJECT', 'PASS' if rejected else 'FAIL', f'close_code={code}')
        await ws1.close()
        await ws2.close()
        print('RESULT', 'ALL_PASS' if ok_ab and rejected else 'HAS_FAIL', flush=True)
    finally:
        srv.terminate()


asyncio.run(main())