# 实时语音对话 · 分析与计划

> 状态：进行中 ｜ 更新：2026-12-30

## 目标

在浏览器里与 Pi agent 全双工语音对话：说话 → VAD 断句 → 流式 ASR → Pi RPC → 流式 TTS 朗读，支持 barge-in 打断。

## 现状盘点（已核实事实）

- 系统：Win11 Pro Build 26300；RTX 5060 Ti 16G + RTX 4060 8G；i5-12600KF；32G RAM（开工时空闲 4.1G）
- 模型：Qwen4-35B-A3B，provider vl-local = `http://127.0.0.1:12345/v1`（OpenAI 兼容），context 159744，支持流式 usage
- Pi 1.12.0：RPC 模式可用（`pi --mode rpc --no-session`，stdin/stdout JSONL，`agent_settled` 标记一轮结束）；SDK 为 TS 内嵌方案，本项目选 RPC 避免 Node 服务
- Pi 无内置语音能力（docs/examples 已查无）

## 架构

```
浏览器网页 (getUserMedia + WebAudio；浏览器自带 AEC)
  ⇅ WebSocket：上行 PCM 16kHz 音频块，下行 TTS 音频/控制消息
Python 音频服务 (FastAPI + websockets)
  ├─ VAD 断句（silero-vad 或 webrtcvad）
  ├─ 流式 ASR（sherpa-onnx 流式中文模型，CPU 可实时）
  ├─ Pi RPC 桥（子进程 JSONL：prompt 入、text delta + agent_settled 出）
  └─ 流式 TTS（我的回复按句切 → 合成 → 推流）
```

## 选型理由

| 项 | 选择 | 理由 |
|---|---|---|
| 前端 | 浏览器网页 | AEC 是全双工最难点，浏览器免费给；纯 Windows Python 做 AEC 极难 |
| ASR | sherpa-onnx 流式 | pip 可装、中文强、CPU 实时、支持流式 |
| TTS | MVP edge-tts；升级本地 | edge-tts 免费中文音质好（依赖外网）；备选 sherpa-onnx/CosyVoice |
| 桥接 | Pi RPC 子进程 | 免写 Node 服务，Python 直接管 JSONL |

## 延迟预算

bench_llm.py 实测（2026-12-30，NVFP4 量化，enable_thinking=False）：

| 指标 | 实测 |
|---|---|
| 短 prompt TTFT | 冷 3.2s / 热 1.6s |
| 中 prompt(149 tok) TTFT | 9.8s（单次离群，疑服务忙或推理干扰，待复测） |
| decode | 58–109 tok/s（热态约 100） |

端到端首声 ≈ ASR 端点(~0.5s) + LLM TTFT(热态 1.6–3.2s) + TTS 首句(~0.3s) ≈ **2.5–4s**，满足 M1 <5s 验收。
语音链路必须关 thinking（当前默认 max 会显著加大 TTFT）。

## 阶段与验收

- **M1 MVP**：按键/VAD 断句 + 流式 ASR + RPC 桥 + 按句 TTS + 浏览器页面。验收：中文问答可用，首声 < 5s（以实测预算校准）
- **M2 全双工**：持续监听 + barge-in 打断 + 端点调优。验收：说话即停我的朗读，误触发可接受
- **M3 打磨**：唤醒词、噪声鲁棒、延迟压缩、音色。开放迭代

## 风险

1. LLM 推理速度是主要瓶颈（实测后定）
2. edge-tts 依赖微软在线服务（非官方接口），需本地 TTS 兜底
3. VAD 打断误触发需多轮实测调优
4. 思考模式（当前 max）会显著拖慢响应，语音链路应关thinking或降档

## M2 设计落地（2026-12-30）

- 断句不变：识别器端点检测；silero VAD 只作「用户是否在说话」的 barge 触发器（M1 已证 VAD 断句弹空段不可用）
- 服务并发：接收循环常驻，响应跑 asyncio 任务；响应期间 VAD 命中 → barge：cancel 任务 + `bridge.abort_and_drain()`（清残留事件防污染下轮，message_update 无 rid 过滤）+ 发 `barge` 消息
- 前端收 `barge` → 停当前 mp3、清播放队列、回 listening
- 防误触：浏览器 AEC（getUserMedia 约束）+ TTS 开始后 0.3s 宽限期 + silero min_speech 0.25s；threshold=0.5 待实测调

## M3 打磨（2026-12-31）

- 人设：pi_bridge 用 `--system-prompt voice-persona.txt` + `-nt -ne -ns --no-mcp -nc` 起纯净会话 agent（无工具/扩展/技能/MCP/上下文文件），治本 agent 口吻独白
- 端点调优：rule2_min_trailing_silence 试过 0.7 → 句中停顿误切（「昨天是 MONDAY」+「TODAY」），回退默认；延迟已在验收线内不再压
- 音色：列 zh-CN 候选边听边选
- 唤醒词：「小皮」门控（WAKE_WORDS 常量可改），未唤醒发 ignored 前端提示；barge 不受限。已验证

## 完成总结（2026-12-31）

- 状态：M1/M2/M3 全部完成，用户实测确认；收尾时服务已停
- 启动：`cd D:/home/voice-chat && .venv/Scripts/python -m uvicorn server:app --host 127.0.0.1 --port 8765` → http://127.0.0.1:8765
- 用法：点「开始」允许麦克风；说「小皮，…」应答；它说话时随时可插停；页面显示「未唤醒，忽略」即没带唤醒词
- 文件：server.py（WS 管线+barge-in+唤醒门控）/ asr.py（端点断句+VadGate）/ pi_bridge.py（RPC 桥+人设启动）/ index.html（前端）/ voice-persona.txt（人设）/ test_asr.py / bench_llm.py / requirements.txt / PLAN.md
- 关键参数：VOICE=zh-CN-XiaoxiaoNeural；WAKE_WORDS=['小皮']；BARGE_COOLDOWN=1.2s；BARGE_GRACE=0.3s；端点 rule2 保持默认（0.7 会句中误切）
- 已知小病：模型偶尔编日期（人设已约束，属模型波动）；噪声鲁棒出问题再调
- 依赖：.venv（腾讯源，依赖全装）；edge-tts 需外网；models/ 已本地（流式 zipformer 双语 + silero VAD）