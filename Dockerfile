FROM node:22-slim
ENV PYTHONUNBUFFERED=1
# Python for the bot, Node for the `claude` CLI (subscription backend). The fonts are for PDF files.
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-venv fonts-liberation \
 && rm -rf /var/lib/apt/lists/* \
 && npm install -g @anthropic-ai/claude-code@2.1.352 \
 && python3 -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY main.py .
COPY engine ./engine
COPY scenarios ./scenarios
# Chat history/stats live in /app/data (mounted from ./data by docker-compose).
CMD ["python", "main.py"]
