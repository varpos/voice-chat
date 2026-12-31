"""M2 音频服务：WS 收 PCM16/16k → 端点断句 → 流式 ASR → Pi RPC → 按句 TTS 回推。
M2 全双工：接收循环常驻；响应为任务；VAD(silero) 检测到用户在响应期间说话 → barge：
取消旧任务 + abort 桥 + 通知前端停播。断句仍由识别器端点检测负责，VAD 只做打断触发。"""
import asyncio
import io
import json
import os
import re
import time
import wave

import numpy as np
from fastapi import FastAPI, WebSocket
from fastapi.responses import HTMLResponse, JSONResponse

from asr import AsrRecognizer, VadGate
from pi_bridge import PiBridge
from tts import LocalTts
import rag

HERE = os.path.dirname(os.path.abspath(__file__))


def _load_dotenv():
    """同目录 .env 载入 os.environ（已有环境变量优先）；本地与容器双轨配置单一信源。"""
    p = os.path.join(HERE, '.env')
    if not os.path.exists(p):
        return
    with open(p, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, _, v = line.partition('=')
                os.environ.setdefault(k.strip(), re.split(r'\s+#', v.strip(), 1)[0].strip())  # 剥离行内注释（仅空白+#）


_load_dotenv()

SENT_SPLIT = re.compile(r'(?<=[。！？!?；;])')
WAKE_WORDS = [w for w in os.environ.get('VOICE_WAKE_WORDS', '小皮').split(',') if w.strip()]  # 逗号分隔；空＝免唤醒词
RESET_PHRASES = ['重新开始', '重置会话']  # 命中即清空会话历史（免唤醒词，子串匹配）
BARGE_GRACE = 0.3  # TTS 开始后这段时间内忽略 VAD，防自身回声误触发
BARGE_COOLDOWN = 1.2  # 响应开始后这段时间内不打断，防用户自己话音尾巴误触
WS_TOKEN = os.environ.get('VOICE_WS_TOKEN', '')  # 设则 WS 要求 ?token= 匹配；本地部署可留空
AUDIT_LOG = os.path.join(HERE, 'audit.log')
RAG_ENABLED = os.environ.get('RAG_ENABLED', '1') == '1'
RAG_TOP_K = int(os.environ.get('RAG_TOP_K', '4'))
RAG_INJECT_CHARS = int(os.environ.get('RAG_INJECT_CHARS', '2000'))
REBUILD_PHRASES = ['重建知识库', '重建知识', '更新知识库']  # 命中即后台重建索引（免唤醒词）

app = FastAPI()
tts_engine = LocalTts()  # 启动时加载模型（~2.4s），CPU 实时合成
asr_recognizer = AsrRecognizer()  # ASR 权重全进程一份，连接各取独立会话
MAX_CONNECTIONS = int(os.environ.get('VOICE_MAX_CONNECTIONS', '4'))
_stats = {'active': 0, 'total': 0, 'utterances': 0, 'barge': 0, 'tts': 0, 'tts_seconds': 0.0}


def audit(**kw):
    """审计日志 JSONL：连接/鉴权/断句/打断/重置等会话级事件（同步追加，量小）。"""
    rec = {'ts': time.strftime('%Y-%m-%dT%H:%M:%S'), **kw}
    with open(AUDIT_LOG, 'a', encoding='utf-8') as f:
        f.write(json.dumps(rec, ensure_ascii=False) + '\n')


def _rebuild_kb():
    try:
        n = rag.build_index()
        audit(event='rag_rebuild', chunks=n)
        print(f'RAG rebuild: {n} chunks', flush=True)
    except Exception as e:
        audit(event='rag_rebuild_error', err=str(e))
        print(f'RAG rebuild failed: {e}', flush=True)


def strip_wake(text):
    """免唤醒词（WAKE_WORDS 空）直接放行；含唤醒词则去词返回提问；否则 None（未唤醒）。"""
    if not WAKE_WORDS:
        return text
    for w in WAKE_WORDS:
        if w in text:
            return text.replace(w, '', 1).lstrip('，。！？!?、,.；;：: ')
    return None


@app.get('/')
async def index():
    with open(os.path.join(HERE, 'index.html'), encoding='utf-8') as f:
        return HTMLResponse(f.read())


@app.get('/metrics')
async def metrics():
    return JSONResponse(_stats)


@app.on_event('startup')
async def _rag_startup_build():
    if RAG_ENABLED and not (os.path.exists(rag.VECTORS) and os.path.exists(rag.CHUNKS)):
        import threading
        threading.Thread(target=_rebuild_kb, daemon=True).start()


def pcm_to_wav(pcm, sr):
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm)
    return buf.getvalue()


async def push_tts(ws, sentence, tts_since):
    sentence = sentence.strip()
    if not sentence:
        return
    loop = asyncio.get_running_loop()
    t0 = time.monotonic()
    pcm, sr = await loop.run_in_executor(None, tts_engine.synthesize, sentence)
    _stats['tts'] += 1
    _stats['tts_seconds'] += time.monotonic() - t0
    audio = pcm_to_wav(pcm, sr)
    await ws.send_json({'type': 'tts_begin', 'text': sentence})
    tts_since['v'] = time.monotonic()
    await ws.send_bytes(audio)
    await ws.send_json({'type': 'tts_end'})


@app.websocket('/ws')
async def ws_endpoint(ws: WebSocket):
    if _stats['active'] >= MAX_CONNECTIONS:
        await ws.accept()
        await ws.close(code=1013, reason='server busy')
        return
    if WS_TOKEN and ws.query_params.get('token') != WS_TOKEN:
        audit(event='auth_fail', remote=str(ws.client))
        await ws.accept()
        await ws.close(code=1008, reason='unauthorized')
        return
    await ws.accept()
    _stats['active'] += 1
    _stats['total'] += 1
    t_open = time.monotonic()
    audit(event='conn_open', remote=str(ws.client), active=_stats['active'])
    sess = asr_recognizer.new_session()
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
        prompt = text
        if RAG_ENABLED:
            hits = await asyncio.get_running_loop().run_in_executor(None, rag.retrieve, text, RAG_TOP_K)
            if hits:
                ctx = '\n---\n'.join(h['text'] for h in hits)[:RAG_INJECT_CHARS]
                prompt = f'【知识库参考】\n{ctx}\n\n【用户问题】\n{text}'
                audit(event='rag', query=text, sources=sorted({h['source'] for h in hits}), chars=len(ctx))
                await ws.send_json({'type': 'rag', 'sources': [h['source'] for h in hits]})
        buf = ''
        first = True
        async for delta in bridge.ask(prompt):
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
        _stats['barge'] += 1
        audit(event='barge')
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
            text = sess.feed(fl)
            if text:
                _stats['utterances'] += 1
                audit(event='utterance', text=text)
                norm = re.sub(r'[\u3000-\u303f\uff00-\uffef\s]', '', text)
                if any(p in norm for p in RESET_PHRASES):
                    if turn['task'] and not turn['task'].done():
                        await barge()
                    ok = await bridge.reset()
                    audit(event='reset', ok=ok)
                    await ws.send_json({'type': 'user_text', 'text': text})
                    await push_tts(ws, '好的，我们重新开始。' if ok else '会话重置失败，请刷新页面。', tts_since)
                    await ws.send_json({'type': 'state', 'state': 'listening'})
                    continue
                if any(p in norm for p in REBUILD_PHRASES):
                    if turn['task'] and not turn['task'].done():
                        await barge()
                    asyncio.create_task(asyncio.to_thread(_rebuild_kb))
                    await ws.send_json({'type': 'user_text', 'text': text})
                    await push_tts(ws, '好的，正在后台重建知识库。', tts_since)
                    await ws.send_json({'type': 'state', 'state': 'listening'})
                    continue
                q = strip_wake(text)
                if q is None:
                    await ws.send_json({'type': 'ignored', 'text': text})
                    continue
                if turn['task'] and not turn['task'].done():
                    await barge()
                turn['task'] = asyncio.create_task(respond(q))
                turn['immune_until'] = time.monotonic() + BARGE_COOLDOWN
    finally:
        _stats['active'] -= 1
        audit(event='conn_close', duration_s=round(time.monotonic() - t_open, 1))
        print(f"CONN close total={_stats['total']} active={_stats['active']}", flush=True)
        if turn['task'] and not turn['task'].done():
            turn['task'].cancel()
        await bridge.close()