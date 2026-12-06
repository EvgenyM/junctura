FROM python:3.12-slim
RUN pip install --no-cache-dir prometheus-client==0.20.0
WORKDIR /app
COPY ollama_exporter.py .
EXPOSE 9000
CMD ["python", "ollama_exporter.py"]
