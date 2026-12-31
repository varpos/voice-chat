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

## M4 本地 TTS 调研（2026-12-31，Tier1-1）

目标：替换 edge-tts 外网依赖，私有化闭环。两条路线对比：

| 维度 | sherpa-onnx（VITS/MeloTTS） | CosyVoice2-0.5B |
|---|---|---|
| 音质 | 一般（社区反馈偏生硬；melo-tts 相对好） | 好（LLM-based，自然度/韵律优） |
| 速度 | 快，CPU 实时（RTF<1，Pi4 实测） | 较慢（自回归 LLM），需 GPU |
| 资源 | 模型 163MB，CPU 即可，不占显存 | ~1.6GB 显存（BF16），依赖重（torch） |
| 流式 | 支持（generate 边合成边播） | 支持（bi-streaming，延迟低至 150ms） |
| 语言 | 中英（melo-tts-zh_en）/ 纯中（baker） | 中英法西日韩意俄 9 语，zero-shot |
| 许可 | Apache-2.0 | Apache-2.0（可商用） |
| 下载源 | GitHub releases `tts-models`（gh-proxy 可达）；HF space | HF `FunAudioLLM/CosyVoice2-0.5B`（hf-mirror 可达） |

**兼容性核实**：sherpa-onnx 2.0.4（2026-12-09）PyPI 有 Windows x64 cp313 wheel，Python 3.13 ✓；项目 ASR 已用 sherpa-onnx，技术栈一致。

**踩坑预警**：`vits-melo-tts-zh_en.tar.bz2` 曾出现 model.int8.onnx 是 133 字节 Git LFS 指针而非模型（PR#4572，2026-12-22 已修）；下载后须校验文件大小，防拿到 LFS 指针。

**推荐**：Tier1 先用 sherpa-onnx `vits-melo-tts-zh_en`（快、轻、闭环、与 ASR 同栈），保首声延迟；音质不满意再升 CosyVoice2（Tier3，占显存、依赖重）。候选音色模型另备 `matcha-icefall-zh-baker`（纯中）对比试听。

**实施记录（2026-12-31）**：`tts.py` LocalTts（OfflineTts＋melo-tts，峰值归一化 0.95——原始输出 peak~0.15 偏轻，不归一响度低于基线；CPU 合成 ~1s/句，加载 2.4s）；`server.py` push_tts 改本地合成（executor 防阻塞事件循环），推 WAV（前端 decodeAudioData 内容嗅探，Blob type 改 audio/wav）；`eval.py` 合成路径同切本地，requirements 去 edge-tts。**客观验证**（用户远程无法试听，机器自检）：3 句 ASR 回环 CER 均 4.3%（6%/0%/7%），波形非静音无削波，归一后 rms -14.6dB；edge-tts 基线因服务侧限流不可达（1006）——反证外网依赖脆弱。样本存 samples/（gitignore），待用户回来人耳复核。

## M5 多轮上下文验证＋会话管理（2026-12-31，Tier1-2）

- **验证**（test_multiturn.py，直驱 PiBridge）：`--no-session` 内存会话连接内多轮历史累积成立——跨轮引用（名字/喜好）全对，barge 打断后上下文完好，ALL_PASS。
- **会话管理缺口**：长连接内无法主动清空（只能刷新）。实现轻量方案：语音指令「重新开始/重置会话」（免唤醒词，子串匹配）→ RPC `new_session` 原地清历史不重启进程；RESET 轮验证通过（清后 agent 不再记得名字）。
- 持久化方案（--session-dir 落盘+重连续接）未做：与「纯净临时会话」设计意图冲突，需要时再议。
- 文档同步：README/USAGE/INSTALL/EVAL 全部去 edge-tts 描述，补 melo-tts 安装与重置指令说明。

## M6 并发工程＋监控（2026-12-31，Tier2-1）

- **ASR 识别器共享**：asr.py 拆 AsrRecognizer（权重全进程一份）/AsrSession（每连接独立流）；旧 API AsrPipeline 兼容子类，eval/test 零改动。
- **连接上限**：VOICE_MAX_CONNECTIONS（默认 4），满员 accept 后 1013 拒绝；/metrics 端点（active/total/utterances/barge/tts/tts_seconds）；连接关闭日志。
- **验证**（test_concurrency.py）：本地 TTS 合成音频喂 2 个 WS 客户端同时说话 → 各自 3.8s 内拿到响应；满员拒绝 PASS。
- **踩坑**：唤醒词「小皮」被 ASR 写成同音异体字（\u5c41≠皮）→ strip_wake 未命中→ignored，首轮测试 FAIL 真因在此非并发。唤醒词改 env VOICE_WAKE_WORDS 可配；测试改用「同学」。生产注意：melo-tts 时代唤醒词识别对同音字更敏感，真人实测留意，别名兜底。

## M7 WS 鉴权＋审计日志（2026-12-31，Tier2-2）

- **鉴权**：`VOICE_WS_TOKEN` 设则 WS 要求 `?token=` 匹配（不匹配 accept 后 1008 拒绝＋审计 auth_fail）；留空不鉴权（本地默认）。前端页面 URL `?token=` 透传到 WS。
- **审计**：audit.log JSONL（gitignore）同步追加：conn_open/conn_close(含时长)/auth_fail/utterance(文本)/barge/reset(ok)；不记音频。
- **验证**（test_auth.py）：无 token 1008 PASS / 带 token 接受 PASS / 审计事件齐 PASS，ALL_PASS。

## M8 部署产物（2026-12-31，#476 前置；用户指示：部署规划后置，产物先行）

- **bootstrap.py**：一键 venv+依赖+模型（~660MB）；幂等（已存在且体积正常则 skip）；GitHub 直连失败自动切 gh-proxy；解包后按最小体积校验防 LFS 指针；`--models-only` 供容器复用；SINGLE_FILES 单文件项含 VAD＋bge（hf-mirror 直连，下载/校验实测通过）。
- **Docker 产物**（本机无 Docker，未构建验证）：Dockerfile（python:3.13-slim＋Node 22＋Pi CLI）/ entrypoint.sh（模型自下载→env 生成 models.json→uvicorn）/ docker-compose.yml（models/ 卷挂载免重下）/ .env.example / .dockerignore。
- **provider 外部可配置 URL**：Pi 走 agent dir `models.json`（providers.<name>.baseUrl＋api:openai-completions，apiKey 支持 $ENV 插值）；pi_bridge 加 `VOICE_PI_MODEL`/`VOICE_PI_PROVIDER` env（未设则走现有默认配置，向后兼容）；容器 entrypoint 从 `VOICE_LLM_BASE_URL/MODEL/API_KEY` 生成。
- **部署决策（2026-12-31 用户）**：分两轨——① docker（产物就绪，未构建验证）② 目标机器直装（bootstrap.py 一键＋INSTALL.md）。余留：目标机规格/GPU、镜像形态（自下载 vs 预烘焙）待实机部署时定。
- 本轮修复：compose 补 RAG_* env 透传缺口；.gitignore 补 .env（防密钥入库）；server 加本地 .env 加载（双轨单一信源）。

## M9 RAG 向量知识库（2026-12-31，#477，完成）

- **用户决策**：知识源＝项目文档+代码+个人笔记（可能扩展别的源）；直接向量（跳 BM25）；注入预算可调、初始 2k 字；来源朗读未明确（默认不朗读，文本日志标注）。
- **调研**：Xenova/bge-small-zh-v1.5 onnx（hf-mirror 可达）：model_quantized.onnx 24MB int8 / model.onnx 94.9MB fp32 ＋ tokenizer.json/vocab.txt；dim=512；栈＝onnxruntime＋tokenizers（免 torch）。
- **硬盘估算**：模型 24–95MB＋向量库 2KB/块（1 万块≈20MB）＋块文本≈语料体积；个人规模合计 ~50–150MB。
- **设计**：检索注入（不工具化，保纯净会话）；rag.py（分块/embedder/store/检索）；server.py ASR 后注入，env：RAG_SOURCES/RAG_INJECT_CHARS=2000/RAG_TOP_K/RAG_ENABLED；语音指令「重建知识库」；启动后台建索引。
- **个人笔记路径**：E:/知识库/备忘录（用户已确认 2026-12-31；107 个 md/txt 共 0.8MB），经 RAG_NOTES_DIR 入索引（.env 配置）。
- **结果（2026-12-31）**：rag.py（分块/CLS 嵌入/numpy 余弦检索/CLI）＋ server 集成（注入/重建指令/启动建索引）＋ test_rag.py 端到端 ALL_PASS。建索引 266 块/1.6s（docs+*.py）；检索命中 USAGE 启动节，LLM 答「进入 voice-chat 目录」。模型 int8 24MB（hf-mirror Xenova）。
- **待办**：无（笔记源已启用入索引：1086 块，检索命中笔记源）。

## M10 前端 AudioWorklet 迁移（2026-12-31，#472，完成）

- **迁移**：index.html 采集链路 ScriptProcessor → AudioWorklet（WORKLET_SRC 内联 Blob 注入，保单文件架构）；float→Int16 转换与 4096 帧成块在 worklet 线程完成（节奏不变，服务端无感知）；静音输出显式清零；主线程 port.onmessage 只发 WS。
- **自检**：test_worklet.mjs（node）——语法/成块/截断钳位与旧实现一致/清零/空输入/transfer 全过；服务端冒烟 HTTP 200。
- **实测**：用户浏览器麦克风实测通过——可打断插话，TTFT 0.95-1.54s；另加免唤醒词模式（VOICE_WAKE_WORDS 留空＝直通，实测期临时，提交 ddb2c68/e855897）。

## M11 真人录音评估集（2026-12-31，#473，完成）

- **产物**：recorder.py（逐句引导录音：ffmpeg dshow 麦克风，16k 单声道 → eval/human/NN.wav，--only 重录指定句）＋eval_human.py（复用 eval.py 句源 SENTENCES，整段喂＋尾补 1.5s 静音触发端点，逐句 CER/端点延迟）。eval/human/ 已 gitignore（原始音频同 samples/）。
- **首轮踩坑**：平均 CER 0.183——根因是录音器时序而非 ASR：2 秒准备期在 ffmpeg 启动**前**跑，dshow 设备打开有 1.5-2s 延迟，句首被吞（11/20 句句首截断，wav 头静音 ≤0.24s；开头留余量的句子 CER 全 0.000）。修复：ffmpeg 先起预热、2s 后 ▶ 提示再朗读（9cf4bfd）。
- **干净基线（修复后重录）**：CER 0.007（19/20 句 0.000；唯一误差「到哪了→到哪儿了」为真人自然儿化插入），未断句 0，端点延迟均 0.84s（0.61-1.22s）。
- **结论**：TTS 代理基线 0.000 vs 真人 0.007——ASR 对真人语音近乎无损，真人语音才是真基线；评估异常先排查录音侧伪影再怀疑模型。

## 挂起事项（截至 2026-12-31）

- **未 push**：f0f2ad0（M4-M9）起的全部本地提交（含 M10/M11 与 recorder 修复）领先 origin/master，git status 原生标 ahead。原因：github.com:443 直连超时（curl 可通但 git 不可达），用户暂缓；网络好时 `git push origin master` 补齐。
- **刻意不入库**：gitignore＝models/ rag_store/ .venv/ samples/ eval/human/ .env audit.log __pycache__；info/exclude＝AGENTS.md 备忘录 debug_asr.py introspect.py probe_config.py。工作区无未提交项。获取方式：models/ 由 `python bootstrap.py` 一键下载（或 docs/INSTALL.md §2 手动 URL）；其余为本地生成（.env 自 .env.example 复制），无需下载。
- **#476 部署决策待用户**：目标机/GPU、容器内 Pi provider 落点、镜像形态（自下载 vs 预烘焙）。
- **唤醒词现状**：免唤醒词模式（VOICE_WAKE_WORDS 留空＝直通，实测期临时，见 M10/e855897）。