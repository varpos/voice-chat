"""多轮上下文验证：同一 bridge 进程内连续多轮，检查历史保留与打断后上下文完整性。

直接驱动 PiBridge（不经 ASR/WS），隔离验证「--no-session 下进程内多轮历史」这一核心问题。
"""
import asyncio
import sys
import time

sys.path.insert(0, 'D:/home/voice-chat')
from pi_bridge import PiBridge

TURNS = [
    ('记住：我的名字叫小德，我最喜欢吃苹果。', None),
    ('我叫什么名字？', '小德'),
    ('我刚才说我最喜欢吃的是什么？', '苹果'),
]


async def collect(bridge, q, out=None):
    buf = ''
    async for d in bridge.ask(q):
        buf += d
    if out is not None:
        out.append(buf)
    return buf


async def main():
    bridge = PiBridge(cwd='D:/home/voice-chat')
    t0 = time.monotonic()
    await bridge.start()
    results = []
    for i, (q, expect) in enumerate(TURNS, 1):
        out = []
        buf = await collect(bridge, q, out)
        hit = (expect in buf) if expect else True
        results.append(hit)
        print(f'T{i} {"PASS" if hit else "FAIL"} {time.monotonic() - t0:.1f}s | {q}', flush=True)
        print(f'   resp: {buf[:80]}', flush=True)

    # 打断后上下文：长回答中途取消（模拟 barge），再验证历史仍在
    task = asyncio.create_task(collect(bridge, '讲一个至少一百字的长故事。'))
    await asyncio.sleep(2)
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, RuntimeError):
        pass
    await bridge.abort_and_drain()
    out = []
    buf = await collect(bridge, '我叫什么名字？', out)
    hit = '小德' in buf
    results.append(hit)
    print(f'ABORT-THEN-ASK {"PASS" if hit else "FAIL"} | resp: {buf[:80]}', flush=True)

    # reset：new_session 后历史应清空（再问名字不应再答小德）
    ok = await bridge.reset()
    buf = await collect(bridge, '我叫什么名字？')
    hit_reset = ok and '小德' not in buf
    results.append(hit_reset)
    print(f'RESET {"PASS" if hit_reset else "FAIL"} | reset_ok={ok} resp: {buf[:80]}', flush=True)

    await bridge.close()
    print(f'RESULT {"ALL_PASS" if all(results) else "HAS_FAIL"} '
          f'total={time.monotonic() - t0:.1f}s', flush=True)


asyncio.run(main())