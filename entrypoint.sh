#!/usr/bin/env bash
# 容器入口：模型自下载（models/ 卷挂载可免重复下载）→ 生成 Pi provider 配置 → 启动服务
set -e

python bootstrap.py --models-only

# Pi provider：外部可配置 URL 端点（OpenAI 兼容）。apiKey 支持 $ENV 插值，无鉴权端点用 dummy key。
PI_AGENT_DIR="${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}"
mkdir -p "$PI_AGENT_DIR"
if [ -n "$VOICE_LLM_API_KEY" ]; then
  API_KEY_JSON='"$VOICE_LLM_API_KEY"'
else
  API_KEY_JSON='"dummy"'
fi
cat > "$PI_AGENT_DIR/models.json" <<EOF
{
  "providers": {
    "voice-llm": {
      "baseUrl": "${VOICE_LLM_BASE_URL:?必须设置 VOICE_LLM_BASE_URL（OpenAI 兼容端点，如 http://host:12345/v1）}",
      "api": "openai-completions",
      "apiKey": ${API_KEY_JSON},
      "models": [
        { "id": "${VOICE_LLM_MODEL:?必须设置 VOICE_LLM_MODEL}" }
      ]
    }
  }
}
EOF

export VOICE_PI_MODEL="$VOICE_LLM_MODEL"
export VOICE_PI_PROVIDER="voice-llm"

exec uvicorn server:app --host 0.0.0.0 --port "${VOICE_PORT:-8765}"