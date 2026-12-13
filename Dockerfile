FROM python:3.13-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOST=0.0.0.0 PORT=10000 NAV_ENABLE_LIVE=0
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --gid 10001 navigator \
    && useradd --uid 10001 --gid navigator --no-create-home navigator
COPY run.py .
COPY nav_agent/ nav_agent/
COPY scripts/ scripts/
COPY frontend/ frontend/
COPY datasets/ datasets/
COPY schema/ schema/
COPY examples/mock_results/ examples/mock_results/
COPY results/result_A.json results/result_B.json results/result_B_clearance.json results/result_C.json results/
COPY logs/live_phase5.jsonl logs/live_phase5_flash_lite.jsonl logs/
RUN chmod -R a+rX /app
USER 10001:10001
EXPOSE 10000
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s CMD ["python", "-c", "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.getenv('PORT','10000')+'/healthz',timeout=2).close()"]
CMD ["python", "scripts/serve_frontend.py"]
