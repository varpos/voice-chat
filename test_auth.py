"""WS 鉴权＋审计验证：起 VOICE_WS_TOKEN=secret 的 server（端口 8767）：
无 token 连接被拒 1008；带 token 被接受；audit.log 落 auth_fail/conn_open 事件。"""
import asyncio
import json
import os
import subprocess
import sys
import urllib.request

import websockets

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
PORT = 8767
AUDIT = os.path.join(HERE, 'audit.log')


async def main():
    if os.path.exists(AUDIT):
        os.remove(AUDIT)
    env = dict(os.environ, VOICE_WS_TOKEN='secret')
    srv = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'server:app', '--port', str(PORT)],
                           cwd=HERE, env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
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

        # 无 token → 1008
        code = None
        try:
            async with websockets.connect(f'ws://127.0.0.1:{PORT}/ws') as ws:
                try:
                    await asyncio.wait_for(ws.recv(), timeout=5)
                except websockets.exceptions.ConnectionClosed as e:
                    code = getattr(e, 'code', None) or ws.close_code
        except Exception:
            code = 'connect-failed'
        ok_notok = code == 1008

        # 带 token → 接受（收到 state 消息）
        ok_tok = False
        async with websockets.connect(f'ws://127.0.0.1:{PORT}/ws?token=secret') as ws:
            try:
                m = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
                ok_tok = m.get('type') == 'state'
            except Exception:
                pass
        await asyncio.sleep(0.3)  # 等 conn_close 审计落盘

        events = []
        if os.path.exists(AUDIT):
            with open(AUDIT, encoding='utf-8') as f:
                events = [json.loads(l).get('event') for l in f if l.strip()]
        ok_audit = 'auth_fail' in events and 'conn_open' in events and 'conn_close' in events
        print('NO_TOKEN', 'PASS' if ok_notok else 'FAIL', f'code={code}')
        print('WITH_TOKEN', 'PASS' if ok_tok else 'FAIL')
        print('AUDIT', 'PASS' if ok_audit else 'FAIL', events)
        print('RESULT', 'ALL_PASS' if ok_notok and ok_tok and ok_audit else 'HAS_FAIL', flush=True)
    finally:
        srv.terminate()
        if os.path.exists(AUDIT):
            os.remove(AUDIT)


asyncio.run(main())