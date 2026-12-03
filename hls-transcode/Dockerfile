FROM python:3.12-alpine
RUN apk add --no-cache ffmpeg
WORKDIR /app
COPY app.py /app/app.py
EXPOSE 8090
CMD ["python3", "/app/app.py"]
