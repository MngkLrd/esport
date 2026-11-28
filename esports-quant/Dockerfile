FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY esports_quant ./esports_quant
COPY config.json .
ENTRYPOINT ["python", "-m", "esports_quant"]
CMD ["demo"]
