# voice-chat · 浏览器里与本地 LLM 全双工语音对话

说话 → VAD 断句 → 流式 ASR → Pi RPC → 按句流式 TTS 朗读。支持 barge-in 随时打断、唤醒词门控。

**全链路零付费 API**：LLM / ASR / VAD 全部本地推理，TTS 用免费 edge-tts（升级路径：本地 TTS）。私有化部署叙事：单台消费级显卡（RTX 5060 Ti 16G + RTX 4060 8G）跑通完整语音对话系统。

> 作品集案例 #1：从分析、选型、实现到实测验收全程文档化，见 [PLAN.md](PLAN.md)。

文档：[安装](docs/INSTALL.md) ｜ [使用](docs/USAGE.md) ｜ [评估](docs/EVAL.md)

## 要解决的问题

| 难点 | 解法 |
|---|---|
| AEC（回声消除）是全双工最难点，纯 Windows Python 做极难 | 前端放浏览器，getUserMedia 自带 AEC |
| Pi agent 无内置语音能力，需自建语音链路 | Python 音频服务桥接：RPC 子进程管 JSONL，免写 Node 服务 |
| 首声延迟必须 < 5s | 关 thinking + 按句切流式 TTS + 首句按逗号细切抢第一声 |
| agent 工具口吻不适合朗读 | 纯净会话启动：人设系统提示词 + 无工具/扩展/技能/MCP/上下文文件 |

## 架构

```
浏览器网页 (getUserMedia + WebAudio；浏览器自带 AEC)
  ⇅ WebSocket：上行 PCM 16kHz 音频块，下行 TTS 音频/控制消息
Python 音频服务 (FastAPI + websockets)
  ├─ 端点断句（识别器自带端点检测）
  ├─ 流式 ASR（sherpa-onnx 流式 zipformer 双语，CPU 实时）
  ├─ VAD（silero）——只做「用户在说话」的 barge-in 触发器，不做断句
  ├─ Pi RPC 桥（子进程 JSONL：prompt 入、text delta + agent_settled 出）
  └─ 流式 TTS（回复按句切 → edge-tts 合成 → 推流）
```

## 关键权衡与踩坑

- **浏览器白给 AEC**：全双工最难的是回声消除，与其在 Python 里造轮子，不如把采集端放浏览器—— getUserMedia 约束免费拿到 AEC。
- **RPC 免 Node**：Pi 的 SDK 是 TS 内嵌方案；选 `pi --mode rpc --no-session` 子进程直接管 stdin/stdout JSONL，Python 单语言闭环。
- **语音链路必须关 thinking**：模型默认思考档会显著拉高 TTFT，RPC 启动后立刻 `set_thinking_level: off`。
- **断句用识别器端点检测，VAD 只管打断**：M1 实测 silero VAD 断句会弹空段，不可用；端点参数 rule2_min_trailing_silence 试过 0.7 会句中误切（「昨天是 MONDAY」+「TODAY」被切成两句），回退默认值。
- **barge-in 三件套**：取消响应任务 + `abort_and_drain()`（abort 后清残留事件——message_update 无 rid 过滤，残留会污染下一轮）+ 通知前端停播。防误触：TTS 开始后 0.3s 宽限 + 响应开始 1.2s 免疫期。
- **唤醒词门控**：「小皮」未命中发 ignored 提示不响应；barge-in 不受唤醒限制。

## 实测指标（bench_llm.py，vl-local Qwen4-35B-A3B，NVFP4，关 thinking）

| 指标 | 实测 |
|---|---|
| 短 prompt TTFT | 冷 3.2s / 热 1.6s |
| decode | 58–109 tok/s（热态约 100） |
| 端到端首声 | ASR 端点(~0.5s) + TTFT(1.6–3.2s) + TTS 首句(~0.3s) ≈ **2.5–4s**，满足 < 5s 验收 |

一键评估（eval.py，2026-12-31 实测；音频集为 edge-tts 合成 20 句，TTS 合成＝代理指标非真人语音）：

| 指标 | 实测 |
|---|---|
| ASR CER | 0.000（20 句全对，未断句 0/20；逐句喂入，尾部补 1.5s 静音触发端点） |
| 端点断句延迟（语音结束→出整句） | 平均 0.80s（0.64–1.02s） |
| LLM TTFT（vl-local，关 thinking，prompt cache 热态） | P50 0.14s / P95 0.41s（n=10；首条 0.59s） |
| VAD 误触发率 | 静音 0/93 窗口、白噪声(RMS 0.01) 0/93；阳性对照 OK |

## 快速开始

```bash
cd D:/home/voice-chat
.venv/Scripts/python -m venv .venv        # 首次
.venv/Scripts/python -m pip install -r requirements.txt
# models/ 需本地放置（不入库）：
#   sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20/（流式 zipformer 双语）
#   silero_vad.onnx
.venv/Scripts/python -m uvicorn server:app --host 127.0.0.1 --port 8765
# 打开 http://127.0.0.1:8765 → 点「开始」允许麦克风 → 说「小皮，…」
```

依赖：fastapi / uvicorn / websockets / sherpa-onnx / edge-tts / numpy；edge-tts 需外网；eval.py 另需 ffmpeg（mp3→16k wav）。

## 文件结构

| 文件 | 职责 |
|---|---|
| server.py | WS 管线：端点断句 → RPC → 按句 TTS；barge-in + 唤醒门控 |
| asr.py | AsrPipeline（流式 zipformer + 端点断句）、VadGate（silero，512 窗口缓冲） |
| pi_bridge.py | Pi RPC 桥：纯净会话启动、流式 delta、abort_and_drain |
| index.html | 前端：采集/播放/状态提示 |
| voice-persona.txt | 人设系统提示词（口语化、两三句、无 markdown、不编造） |
| eval.py | 一键评估（见上） |
| test_asr.py / test_bridge.py / bench_llm.py | 冒烟测试 / 推理吞吐实测 |
| docs/ | 安装 / 使用 / 评估文档 |

## 已知问题

- 模型偶尔编日期（人设已约束「不知道就直说」，属模型波动）。
- edge-tts 依赖微软在线服务（非官方接口），需本地 TTS 兜底方案。
- 噪声鲁棒性未系统测试，出问题再调 VAD threshold。
