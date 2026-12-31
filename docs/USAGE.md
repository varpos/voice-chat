# 使用

## 启动

```bash
cd voice-chat
.venv/Scripts/python -m uvicorn server:app --host 127.0.0.1 --port 8765
```

浏览器打开 <http://127.0.0.1:8765>。

## 交互流程

1. 点「开始」→ 允许麦克风 → 状态灯绿（听你说）
2. 说「**小皮**，…」→ 黄灯（思考中）→ 蓝灯（说话中），回复按句流式朗读
3. 不带唤醒词时页面提示「（未唤醒，忽略: …）」，不响应
4. 它说话时**直接开口即可打断**（barge-in）：立即停播、重新监听
5. 点「停止」结束会话

状态灯：绿=听你说，黄=思考中，蓝=说话中；下方日志区显示双方文本。

## 关键参数（server.py 顶部常量）

| 参数 | 默认 | 说明 |
|---|---|---|
| `WAKE_WORDS` | `['小皮']` | 唤醒词，可加别名 |
| `VOICE` | `zh-CN-XiaoxiaoNeural` | TTS 音色 |
| `BARGE_GRACE` | 0.3s | TTS 开始后忽略 VAD 的宽限期，防自身回声误触发 |
| `BARGE_COOLDOWN` | 1.2s | 响应开始后不打断的免疫期，防用户话音尾巴误触 |

## 调优经验（实测得出）

- **断句用识别器端点检测**（asr.py），不用 VAD 断句：silero VAD 断句会弹空段，不可用；VAD 只做「用户在说话」的 barge-in 触发器。
- 端点参数 `rule2_min_trailing_silence` 试过 0.7 会**句中误切**（「昨天是 MONDAY」+「TODAY」被切开），保持默认。
- 打断误触频繁 → 调大 `BARGE_GRACE`，或调高 VadGate threshold（默认 0.5）。
- 延迟预算：端点断句 0.5–0.8s + LLM TTFT + TTS 首句 ~0.3s；**语音链路必须关 thinking**（pi_bridge 启动即发 `set_thinking_level: off`，否则 TTFT 显著拉高）。
- 人设走 `voice-persona.txt`（口语化、两三句、无 markdown、不编造）；Pi 以纯净会话启动（无工具/扩展/技能/MCP/上下文文件），杜绝 agent 工具口吻。
