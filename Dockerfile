FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1
RUN pip install --no-cache-dir "numpy>=2,<3" "pillow>=11,<13"
WORKDIR /app
COPY mcmap ./mcmap
COPY run.sh ./run.sh
CMD ["sh", "/app/run.sh"]
