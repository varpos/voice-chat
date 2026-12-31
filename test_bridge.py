"""桥接冒烟测试：系统 Python 即可跑（纯 stdlib）。"""
import asyncio
import sys

sys.path.insert(0, 'D:/home/voice-chat')
from pi_bridge import PiBridge


async def main():
    b = PiBridge(cwd='D:/home')
    await b.start()
    out = []
    async for d in b.ask('用五个字以内回答：你好吗？'):
        out.append(d)
    print('DELTA_COUNT', len(out))
    print('TEXT', ''.join(out)[:200])
    await b.close()
    print('SMOKE_OK')


asyncio.run(main())