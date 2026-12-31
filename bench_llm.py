"""实测 vl-local (127.0.0.1:12345) 推理吞吐：TTFT + decode tok/s，供语音链路延迟预算用。"""
import json, time, urllib.request, urllib.error

BASE = 'http://127.0.0.1:12345/v1'
MODEL = 'Qwen4-35B-A3B'

def one(label, messages, max_tokens):
    body = {'model': MODEL, 'messages': messages, 'max_tokens': max_tokens,
            'stream': True, 'temperature': 0.7, 'enable_thinking': False}
    req = urllib.request.Request(BASE + '/chat/completions',
                                 data=json.dumps(body).encode(),
                                 headers={'Content-Type': 'application/json'})
    t0 = time.time(); ttf = None; chars = 0; usage = None; reason = ''
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            for raw in r:
                line = raw.decode('utf-8', 'replace').strip()
                if not line.startswith('data:'):
                    continue
                data = line[5:].strip()
                if data == '[DONE]':
                    break
                try:
                    j = json.loads(data)
                except Exception:
                    continue
                if j.get('usage'):
                    usage = j['usage']
                ch = (j.get('choices') or [{}])[0]
                c = (ch.get('delta') or {}).get('content')
                if c:
                    if ttf is None:
                        ttf = time.time()
                    chars += len(c)
    except urllib.error.HTTPError as e:
        reason = f'HTTP {e.code}: {e.read()[:200]!r}'
    t1 = time.time()
    if reason:
        print(f'[{label}] FAIL {reason}')
        return
    ctok = (usage or {}).get('completion_tokens')
    ptok = (usage or {}).get('prompt_tokens')
    decode = (ctok / (t1 - ttf)) if (ctok and ttf and t1 > ttf) else None
    print(f'[{label}] prompt_tok={ptok} completion_tok={ctok} '
          f'TTFT={ttf - t0:.2f}s total={t1 - t0:.2f}s '
          f'decode={decode:.1f} tok/s' if decode else f'[{label}] 无输出')

try:
    with urllib.request.urlopen(BASE + '/models', timeout=10) as r:
        print('健康检查 OK:', json.load(r)['data'][0]['id'])
except Exception as e:
    print('健康检查失败:', e)

short = [{'role': 'user', 'content': '用一句话介绍杭州。'}]
one('短-1', short, 80)
one('短-2(热)', short, 80)
mid = [{'role': 'user', 'content':
        '语音助手场景：用户刚说了一句话被识别成文字，你要口语化地回应，控制在三句话以内。用户说：帮我把下周的会议都列一下，顺便看看有没有冲突。' * 3}]
one('中', mid, 150)