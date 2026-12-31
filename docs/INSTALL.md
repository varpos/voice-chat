# 安装

## 环境要求

- Python ≥ 3.10（实测 3.13）
- Node.js ≥ 22.19（仅用于跑 Pi RPC 桥）
- 浏览器（Chrome/Edge）+ 麦克风：localhost 属安全上下文，无需 HTTPS 即可 getUserMedia
- 可选：ffmpeg（仅 eval.py 转音频用）；运行时零外网依赖（模型全本地）

## 一键引导（推荐）

```bash
cd voice-chat
python bootstrap.py            # venv + 依赖 + 模型（~660MB，幂等；GitHub 直连失败自动切 gh-proxy）
.venv/Scripts/python -m uvicorn server:app --host 127.0.0.1 --port 8765
```

`--models-only` 只模型；`--proxy` 强制 gh-proxy 前缀。下方为手动分步说明。

## 1. Python 依赖

```bash
cd voice-chat
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt   # Windows
# Linux/macOS: .venv/bin/python -m pip install -r requirements.txt
```

## 2. 模型（不入库，共约 685MB）

`models/` 目录结构（文件名须与 asr.py / tts.py 一致）：

```
models/
├── sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20/
│   ├── tokens.txt
│   ├── encoder-epoch-99-avg-1.int8.onnx
│   ├── decoder-epoch-99-avg-1.onnx
│   └── joiner-epoch-99-avg-1.int8.onnx
├── vits-melo-tts-zh_en/
│   ├── model.onnx（~170MB，下载后校验大小防 LFS 指针）
│   ├── tokens.txt
│   ├── lexicon.txt
│   └── dict/
├── silero_vad.onnx
└── bge-small-zh-v1.5/
    ├── model_quantized.onnx（~24MB，int8 量化）
    └── tokenizer.json
```

**流式 zipformer 双语（中英，~487MB）**，二选一：

- GitHub：`https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20.tar.bz2`（解压后目录名即上）
- HuggingFace（国内镜像 hf-mirror.com）：`csukuangfj/sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20`

**silero VAD（~2MB）**：

```bash
curl -SL -o models/silero_vad.onnx \
  https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/data/silero_vad.onnx
```

**melo-tts 中英（~163MB，TTS）**：

```bash
cd models
curl -fL -o vits-melo-tts-zh_en.tar.bz2 \
  https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/vits-melo-tts-zh_en.tar.bz2
tar xjf vits-melo-tts-zh_en.tar.bz2 && rm vits-melo-tts-zh_en.tar.bz2
# 校验：model.onnx 应 ~170MB（曾出现 LFS 指针 133B，下载后必须查大小）
```

GitHub 慢时 URL 加 `https://gh-proxy.org/` 前缀。

**bge-small-zh-v1.5 嵌入（~24MB，RAG 用，hf-mirror）**：

```bash
mkdir -p models/bge-small-zh-v1.5 && cd models/bge-small-zh-v1.5
curl -fL -o model_quantized.onnx https://hf-mirror.com/Xenova/bge-small-zh-v1.5/resolve/main/onnx/model_quantized.onnx
curl -fL -o tokenizer.json https://hf-mirror.com/Xenova/bge-small-zh-v1.5/resolve/main/tokenizer.json
```

## 3. Pi CLI（对话大脑）

语音链路通过 Pi RPC 子进程接 Pi agent，需先装 Pi（Node ≥ 22.19）：

```bash
npm install -g --ignore-scripts @earendil-works/pi-coding-agent
```

然后设环境变量（pi_bridge.py 读取，默认值是 Windows 本机路径，跨机器必须显式设置）：

- `VOICE_PI_CLI`：cli.js 绝对路径，如 `<npm 全局目录>/node_modules/@earendil-works/pi-coding-agent/dist/cli.js`
- `VOICE_NODE`：node 可执行文件绝对路径

Pi 本身需配置好模型 provider（如本地 OpenAI 兼容端点）。

### 配置 LLM 端点（外部可配置 URL）

Pi 通过 agent dir 的 `models.json`（默认 `~/.pi/agent/`，`--agent-dir` 可改）识别 OpenAI 兼容端点：

```json
{
  "providers": {
    "my-llm": {
      "baseUrl": "http://host:12345/v1",
      "api": "openai-completions",
      "apiKey": "dummy",
      "models": [{ "id": "模型名" }]
    }
  }
}
```

再用环境变量指定（pi_bridge.py 读取）：`VOICE_PI_MODEL=模型名`、`VOICE_PI_PROVIDER=my-llm`。apiKey 支持 `$ENV名` 插值。不设则用 Pi 现有默认 provider 配置。

## 4. Docker 部署（产物，未验证）

> 部署两轨（用户决策 2026-12-31）：docker 容器（本节）／目标机器直装（上文一键引导）。
> 本机无 Docker，以下产物未构建验证；实机部署待目标机就绪。

```bash
cp .env.example .env   # 填外部 LLM 端点等参数
docker compose up -d --build
```

- `Dockerfile`：python:3.13-slim＋Node 22＋Pi CLI；`entrypoint.sh` 模型自下载（models/ 卷挂载免重复下载）→ env 生成 models.json → uvicorn
- provider 外部可配置 URL 端点：`VOICE_LLM_BASE_URL` / `VOICE_LLM_MODEL` / `VOICE_LLM_API_KEY`（其余参数见 `.env.example`）

## 5. 常见问题

| 现象 | 排查 |
|---|---|
| 端口被占 | 换 `--port` |
| 浏览器无麦克风 | 检查站点权限；必须经 localhost/127.0.0.1 访问 |
| ASR 不出字 | models/ 下文件名与 asr.py 的 MODEL_SUBDIR 是否一致 |
| 桥启动失败 | VOICE_PI_CLI / VOICE_NODE 路径是否存在；`node cli.js --help` 能否跑 |
