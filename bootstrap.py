"""一键引导：venv + 依赖 + 模型自动下载（幂等，大小校验防 LFS 指针）。

用法：
  python bootstrap.py               # 全量：venv + pip + 模型
  python bootstrap.py --models-only # 只模型（容器 entrypoint 用，venv/pip 已由镜像备好）
  python bootstrap.py --proxy       # 强制 gh-proxy 前缀（GitHub 直连失败时）

下载策略：GitHub 直连优先，失败自动切 gh-proxy 前缀；HF 走 hf-mirror 直连；
tar.bz2 解包后按最小体积校验（曾出现 model.int8.onnx 是 133B LFS 指针的坑）。
"""
import argparse
import os
import subprocess
import sys
import tarfile
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
VENV_PY = os.path.join(HERE, '.venv',
                       'Scripts/python.exe' if os.name == 'nt' else 'bin/python')
MODELS = os.path.join(HERE, 'models')
GH_PROXY = 'https://gh-proxy.org/'

# (解压后目录名, tarball URL, 校验 [(相对路径, 最小字节)])
ARCHIVES = [
    ('sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20',
     'https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/'
     'sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20.tar.bz2',
     [('encoder-epoch-99-avg-1.int8.onnx', 1_000_000),
      ('decoder-epoch-99-avg-1.onnx', 1_000_000),
      ('joiner-epoch-99-avg-1.int8.onnx', 1_000_000),
      ('tokens.txt', 1_000)]),
    ('vits-melo-tts-zh_en',
     'https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/'
     'vits-melo-tts-zh_en.tar.bz2',
     [('model.onnx', 100_000_000),
      ('tokens.txt', 300),
      ('lexicon.txt', 1_000_000)]),
]
# 单文件下载 (模型内相对路径, URL, 最小校验字节)；阈值仅需 >LFS 指针(~133B) 且勿高于真实体积
SINGLE_FILES = [
    ('silero_vad.onnx',
     'https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/'
     'data/silero_vad.onnx',
     300_000),  # 旧版 643KB 曾被误判重下；300KB 足以防 133B LFS 指针
    ('bge-small-zh-v1.5/model_quantized.onnx',
     'https://hf-mirror.com/Xenova/bge-small-zh-v1.5/resolve/main/'
     'onnx/model_quantized.onnx',
     1_000_000),  # 真实 ~24MB
    ('bge-small-zh-v1.5/tokenizer.json',
     'https://hf-mirror.com/Xenova/bge-small-zh-v1.5/resolve/main/'
     'tokenizer.json',
     100_000),  # 真实 ~439KB
]


def verify(base, checks):
    for rel, min_size in checks:
        p = os.path.join(base, rel)
        if not os.path.exists(p) or os.path.getsize(p) < min_size:
            return False
    return True


def candidate_urls(url, force_proxy):
    if force_proxy:
        return [GH_PROXY + url]
    if url.startswith('https://github.com/'):
        return [url, GH_PROXY + url]
    return [url]


def download(url, dest, force_proxy=False):
    last_err = None
    shown = 0
    for u in candidate_urls(url, force_proxy):
        try:
            req = urllib.request.Request(u, headers={'User-Agent': 'voice-chat-bootstrap'})
            total = 0
            with urllib.request.urlopen(req, timeout=60) as r, open(dest, 'wb') as f:
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
                    total += len(chunk)
                    if total - shown >= (10 << 20):
                        shown = total
                        print(f'    {total >> 20}MB...', flush=True)
            return
        except Exception as e:
            last_err = e
            print(f'    失败 {type(e).__name__}: {e} → 换源重试', flush=True)
    raise RuntimeError(f'所有下载源失败: {last_err}')


def ensure_env():
    if not os.path.exists(VENV_PY):
        print('[venv] 创建 .venv ...', flush=True)
        subprocess.run([sys.executable, '-m', 'venv', os.path.join(HERE, '.venv')], check=True)
    print('[pip] 安装依赖 ...', flush=True)
    subprocess.run([VENV_PY, '-m', 'pip', 'install', '-r',
                    os.path.join(HERE, 'requirements.txt')], check=True)


def fetch_archive(name, url, checks, force_proxy):
    base = os.path.join(MODELS, name)
    tarball = os.path.join(MODELS, name + '.tar.bz2')
    for attempt in (1, 2):
        if verify(base, checks):
            return
        if not os.path.exists(tarball):
            print(f'[下载] {name} ...', flush=True)
            download(url, tarball + '.part', force_proxy)
            os.replace(tarball + '.part', tarball)
        print(f'[解包] {name} ...', flush=True)
        with tarfile.open(tarball) as t:
            t.extractall(MODELS)
        os.remove(tarball)
        if verify(base, checks):
            print(f'[OK] {name}', flush=True)
            return
        print(f'[WARN] {name} 校验失败，删除 tarball 重试', flush=True)
    sys.exit(f'[FAIL] {name} 校验未通过（体积异常，疑似 LFS 指针或下载损坏）')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--models-only', action='store_true')
    ap.add_argument('--proxy', action='store_true', help='强制 gh-proxy 前缀')
    args = ap.parse_args()

    if not args.models_only:
        ensure_env()
    os.makedirs(MODELS, exist_ok=True)

    for name, url, checks in ARCHIVES:
        if verify(os.path.join(MODELS, name), checks):
            print(f'[skip] {name} 已存在且体积正常', flush=True)
        else:
            fetch_archive(name, url, checks, args.proxy)

    for rel, url, min_size in SINGLE_FILES:
        dest = os.path.join(MODELS, rel)
        if os.path.exists(dest) and os.path.getsize(dest) >= min_size:
            print(f'[skip] {rel}', flush=True)
            continue
        print(f'[下载] {rel} ...', flush=True)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        download(url, dest + '.part', args.proxy)
        os.replace(dest + '.part', dest)
        if os.path.getsize(dest) < min_size:
            sys.exit(f'[FAIL] {rel} 体积异常')
        print(f'[OK] {rel}', flush=True)

    print('BOOTSTRAP_DONE', flush=True)


if __name__ == '__main__':
    main()