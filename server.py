"""M2 音频服务：WS 收 PCM16/16k → 端点断句 → 流式 ASR → Pi RPC → 按句 TTS 回推。
M2 全双工：接收循环常驻；响应为任务；VAD(silero) 检测到用户在响应期间说话 → barge：
取消旧任务 + abort 桥 + 通知前端停播。断句仍由识别器端点检测负责，VAD 只做打断触发。"""
import asyncio
import os
import re
import time

import edge_tts
import numpy as np
from fastapi import FastAPI, WebSocket
from fastapi.responses import HTMLResponse

from asr import AsrPipeline, VadGate
from pi_bridge import PiBridge

HERE = os.path.dirname(os.path.abspath(__file__))
VOICE = 'zh-CN-XiaoxiaoNeural'
SENT_SPLIT = re.compile(r'(?<=[。！？!?；;])')
WAKE_WORDS = ['小皮']  # 唤醒词，可改/加别名
BARGE_GRACE = 0.3  # TTS 开始后这段时间内忽略 VAD，防自身回声误触发
BARGE_COOLDOWN = 1.2  # 响应开始后这段时间内不打断，防用户自己话音尾巴误触

app = FastAPI()


def strip_wake(text):
    """含唤醒词则去词返回提问，否则返回 None（未唤醒）。"""
    for w in WAKE_WORDS:
        if w in text:
            return text.replace(w, '', 1).lstrip('，。！？!?、,.；;：: ')
    return None


@app.get('/')
async def index():
    with open(os.path.join(HERE, 'index.html'), encoding='utf-8') as f:
        return HTMLResponse(f.read())


async def push_tts(ws, sentence, tts_since):
    sentence = sentence.strip()
    if not sentence:
        return
    audio = bytearray()
    async for chunk in edge_tts.Communicate(sentence, VOICE).stream():
        if chunk['type'] == 'audio':
            audio.extend(chunk['data'])
    await ws.send_json({'type': 'tts_begin', 'text': sentence})
    tts_since['v'] = time.monotonic()
    await ws.send_bytes(bytes(audio))
    await ws.send_json({'type': 'tts_end'})


@app.websocket('/ws')
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    asr = AsrPipeline()
    vad = VadGate()
    bridge = PiBridge(cwd=HERE, thinking='off')
    await bridge.start()
    turn = {'task': None, 'immune_until': 0.0}
    tts_since = {'v': 0.0}

    async def respond(text):
        t0 = time.monotonic()
        first_tts = []

        async def emit(p):
            if not first_tts:
                first_tts.append(time.monotonic() - t0)
            await push_tts(ws, p, tts_since)

        await ws.send_json({'type': 'user_text', 'text': text})
        await ws.send_json({'type': 'state', 'state': 'thinking'})
        buf = ''
        first = True
        async for delta in bridge.ask(text):
            buf += delta
            parts = SENT_SPLIT.split(buf)
            if first:
                if len(parts) > 1:
                    first = False  # 首句已真结束，后续不再细切
                else:
                    head = parts[0]
                    if len(head) >= 15:  # 首句够长才按逗号细切，加速第一声
                        idx = max(head.rfind('，'), head.rfind('、'))
                        if idx > 0:
                            parts = [head[:idx + 1], head[idx + 1:]]
            for p in parts[:-1]:
                await emit(p)
            buf = parts[-1]
        await emit(buf)
        ttft = first_tts[0] if first_tts else -1
        print(f'TIMING to_first_tts={ttft:.2f}s total={time.monotonic() - t0:.2f}s', flush=True)
        await ws.send_json({'type': 'state', 'state': 'listening'})

    async def barge():
        task = turn['task']
        turn['task'] = None
        if task and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, RuntimeError):
                pass
        await bridge.abort_and_drain()
        await ws.send_json({'type': 'barge'})
        await ws.send_json({'type': 'state', 'state': 'listening'})

    await ws.send_json({'type': 'state', 'state': 'listening'})
    try:
        while True:
            data = await ws.receive_bytes()
            samples = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
            fl = samples.tolist()
            if vad.is_speech(fl):
                now = time.monotonic()
                active = turn['task'] and not turn['task'].done()
                if active and now >= turn['immune_until'] and now - tts_since['v'] >= BARGE_GRACE:
                    await barge()
            text = asr.feed(fl)
            if text:
                q = strip_wake(text)
                if q is None:
                    await ws.send_json({'type': 'ignored', 'text': text})
                    continue
                if turn['task'] and not turn['task'].done():
                    await barge()
                turn['task'] = asyncio.create_task(respond(q))
                turn['immune_until'] = time.monotonic() + BARGE_COOLDOWN
    finally:
        if turn['task'] and not turn['task'].done():
            turn['task'].cancel()
        await bridge.close()