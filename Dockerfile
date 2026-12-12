FROM python:3.12-slim
WORKDIR /service
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY app.py resolver.py index.html agent.html agent_trace.json download_checks.json ./
USER 10001
EXPOSE 7860
CMD ["python", "-B", "-m", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", "7860"]
