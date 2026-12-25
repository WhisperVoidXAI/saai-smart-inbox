FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY saai saai
COPY static static
COPY data/samples data/samples
RUN useradd -m app && mkdir -p /data && chown app /data
USER app
ENV SAAI_DATA_DIR=/data
VOLUME /data
EXPOSE 8090
CMD ["uvicorn", "saai.server:app", "--host", "0.0.0.0", "--port", "8090"]
