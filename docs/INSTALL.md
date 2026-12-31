# 安装

## 环境要求

- Python ≥ 3.10（实测 3.13）
- Node.js ≥ 22.19（仅用于跑 Pi RPC 桥）
- 浏览器（Chrome/Edge）+ 麦克风：localhost 属安全上下文，无需 HTTPS 即可 getUserMedia
- 可选：ffmpeg（仅 eval.py 转音频用）；外网（edge-tts 合成与评估）

## 1. Python 依赖

```bash
cd voice-chat
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt   # Windows
# Linux/macOS: .venv/bin/python -m pip install -r requirements.txt
```

## 2. 模型（不入库，共约 500MB）

`models/` 目录结构（文件名须与 asr.py 一致）：

```
models/
├── sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20/
│   ├── tokens.txt
│   ├── encoder-epoch-99-avg-1.int8.onnx
│   ├── decoder-epoch-99-avg-1.onnx
│   └── joiner-epoch-99-avg-1.int8.onnx
└── silero_vad.onnx
```

**流式 zipformer 双语（中英，~487MB）**，二选一：

- GitHub：`https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20.tar.bz2`（解压后目录名即上）
- HuggingFace（国内镜像 hf-mirror.com）：`csukuangfj/sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20`

**silero VAD（~2MB）**：

```bash
curl -SL -o models/silero_vad.onnx \
  https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/data/silero_vad.onnx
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

## 4. 常见问题

| 现象 | 排查 |
|---|---|
| 端口被占 | 换 `--port` |
| 浏览器无麦克风 | 检查站点权限；必须经 localhost/127.0.0.1 访问 |
| ASR 不出字 | models/ 下文件名与 asr.py 的 MODEL_SUBDIR 是否一致 |
| 桥启动失败 | VOICE_PI_CLI / VOICE_NODE 路径是否存在；`node cli.js --help` 能否跑 |
