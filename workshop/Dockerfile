# Where real work is made: a Claude Code session with the tools a person would have. It can't reach the internet while it works, so everything has to be in here.
FROM node:22-slim
ENV PYTHONUNBUFFERED=1 LANG=C.UTF-8 NODE_PATH=/usr/local/lib/node_modules CHROME=/usr/bin/chromium
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-venv chromium poppler-utils zip unzip git tini \
      fonts-liberation fonts-noto-core fonts-noto-color-emoji \
 && rm -rf /var/lib/apt/lists/* \
 && npm install -g @anthropic-ai/claude-code@2.1.352 playwright-core@1.66.1 \
 && python3 -m venv /opt/venv && mkdir /work && chown node:node /work
ENV PATH=/opt/venv/bin:$PATH
COPY requirements.txt /srv/
RUN pip install --no-cache-dir -r /srv/requirements.txt
COPY gate.py server.py /srv/
USER node
# tini cleans up after the programs a job leaves behind
ENTRYPOINT ["tini", "--"]
CMD ["python", "/srv/server.py"]
