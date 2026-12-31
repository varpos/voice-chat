"""Pi RPC 桥：起 pi --mode rpc --no-session 子进程，发 prompt，流式收文本 delta 至 agent_settled。"""
import asyncio
import json
import os

PI_CLI = os.environ.get(
    'VOICE_PI_CLI',
    r'C:/Users/dos/.pi/agent/install/releases/1.12.0/node_modules/@earendil-works/pi-coding-agent/dist/cli.js')
NODE = os.environ.get('VOICE_NODE', r'C:/Program Files/nodejs/node.exe')
MODEL = os.environ.get('VOICE_PI_MODEL')  # 外部可配置 LLM：models.json provider + 此 env
PROVIDER = os.environ.get('VOICE_PI_PROVIDER')
HERE = os.path.dirname(os.path.abspath(__file__))
PERSONA = os.path.join(HERE, 'voice-persona.txt')


class PiBridge:
    def __init__(self, cwd='D:/home', thinking='off'):
        self.cwd = cwd
        self.thinking = thinking
        self.proc = None
        self._n = 0
        self._events = asyncio.Queue()

    async def start(self):
        # 纯净会话 agent：人设系统提示词 + 无工具/扩展/技能/MCP/上下文文件，杜绝 agent 口吻
        args = [NODE, PI_CLI, '--mode', 'rpc', '--no-session',
                '--system-prompt', PERSONA,
                '-nt', '-ne', '-ns', '--no-mcp', '-nc']
        if MODEL:
            args += ['--model', MODEL]
            if PROVIDER:
                args += ['--provider', PROVIDER]
        self.proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            cwd=self.cwd)
        asyncio.create_task(self._read_loop())
        await self._send({'type': 'set_thinking_level', 'level': self.thinking})

    async def _read_loop(self):
        while True:
            line = await self.proc.stdout.readline()
            if not line:
                break
            s = line.decode('utf-8', 'replace').strip()
            if not s:
                continue
            try:
                await self._events.put(json.loads(s))
            except json.JSONDecodeError:
                pass

    async def _send(self, obj):
        self.proc.stdin.write((json.dumps(obj, ensure_ascii=False) + '\n').encode('utf-8'))
        await self.proc.stdin.drain()

    async def ask(self, text):
        """yield 流式文本 delta；agent_settled 结束本轮。"""
        self._n += 1
        rid = f'voice-{self._n}'
        await self._send({'id': rid, 'type': 'prompt', 'message': text})
        while True:
            rec = await self._events.get()
            t = rec.get('type')
            if t == 'message_update':
                e = rec.get('assistantMessageEvent') or {}
                if e.get('type') == 'text_delta' and e.get('delta'):
                    yield e['delta']
            elif t == 'response' and rec.get('id') == rid:
                if not rec.get('success', True):
                    raise RuntimeError(f'prompt 被拒: {rec.get("data") or rec}')
            elif t == 'agent_settled':
                break

    async def abort(self):
        await self._send({'type': 'abort'})

    async def reset(self):
        """new_session：进程内历史原地清空（语音指令「重新开始」），进程与模型加载保留。"""
        await self._send({'type': 'new_session'})
        while True:
            rec = await self._events.get()
            if rec.get('type') == 'response' and rec.get('command') == 'new_session':
                return bool(rec.get('success'))

    async def abort_and_drain(self):
        """abort 后清掉被取消轮的残留事件（message_update 无 rid 过滤，残留会污染下一轮）。
        以 agent_settled 或 3s 静默为止。"""
        try:
            await self._send({'type': 'abort'})
        except Exception:
            return
        while True:
            try:
                rec = await asyncio.wait_for(self._events.get(), timeout=3)
            except asyncio.TimeoutError:
                return
            if rec.get('type') == 'agent_settled':
                return

    async def close(self):
        if self.proc and self.proc.returncode is None:
            self.proc.terminate()
            await self.proc.wait()