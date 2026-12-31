# voice-chat 容器（产物：本机无 Docker，未构建验证；部署规划后置，见 PLAN.md）
# provider 走外部可配置 URL 端点：VOICE_LLM_BASE_URL / VOICE_LLM_MODEL / VOICE_LLM_API_KEY（entrypoint 生成 models.json）
FROM python:3.13-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && npm install -g --ignore-scripts @earendil-works/pi-coding-agent \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

EXPOSE 8765
ENTRYPOINT ["bash", "entrypoint.sh"]