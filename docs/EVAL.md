# 评估

## 一键评估

```bash
cd voice-chat
.venv/Scripts/python eval.py
```

依赖：本地 melo-tts（models/vits-melo-tts-zh_en）、ffmpeg（44.1k→16k wav，路径在 eval.py 的 FFMPEG 常量）；LLM 段需 vl-local 可达（默认 `http://127.0.0.1:12345/v1`，改 eval.py 的 LLM_BASE / LLM_MODEL 常量指向其他 OpenAI 兼容端点）。

## 评什么

| 段 | 指标 | 方法 |
|---|---|---|
| ASR | CER + 端点断句延迟 | 20 句固定中文逐句喂入；CER 用纯 Python Levenshtein（剥标点后字符级）；延迟＝最后一段 VAD 语音结束 → 识别器出整句 |
| LLM | TTFT P50/P95 | 复用 bench_llm.py 的流式请求法，关 thinking，n=10 条口语化短 prompt |
| VAD | 误触发率 | 静音 / 白噪声(RMS 0.01) 各 3s 喂 VadGate 统计误判窗口；阳性对照＝01.wav 前 2s 须触发 |

## 音频集（诚实声明）

`eval/audios/01–20.wav` 入库保证评估可复现。当前缓存为 edge-tts（zh-CN-XiaoxiaoNeural）时代产物（2026-12-31 基线）；TTS 引擎已切本地 melo-tts，缺失音频自动用 melo 重合成（保留旧缓存可作跨引擎对照）。**TTS 合成＝代理指标，非真人语音**；真人评估请自行录音替换后重跑。

注意：喂 ASR 前每句尾部补 1.5s 静音——合成音频尾部静音不足以触发识别器端点检测（不补则全部「未断句」）。

## 基线（2026-12-31 实测）

| 指标 | 数值 |
|---|---|
| ASR CER | 0.000（20/20 全对，未断句 0） |
| 端点断句延迟 | 平均 0.80s（0.64–1.02s） |
| LLM TTFT | P50 0.14s / P95 0.41s（prompt cache 热态；首条 0.59s） |
| VAD 误触发 | 静音 0/93、白噪声 0/93；阳性对照 OK |

## 扩展

- 改 eval.py 的 `SENTENCES` 常量即可换句集（缺失音频自动合成缓存）
- `LLM_PROMPTS` 可换成更贴近真实语音场景的 prompt
- 延迟口径说明：离线喂入的端点延迟反映「端点规则+尾解码」开销，与实时链路口径一致（均从语音结束起算）
