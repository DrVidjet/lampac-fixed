FROM python:3.13-alpine

# ffmpeg нужен для перекодирования звука AC3/DTS -> AAC при первом
# локальном воспроизведении (видео копируется без перекодирования).
RUN apk add --no-cache ffmpeg

WORKDIR /app
COPY server.py /app/server.py

ENV LF_FFMPEG=/usr/bin/ffmpeg \
    LF_FFPROBE=/usr/bin/ffprobe

EXPOSE 8099
CMD ["python3", "-u", "/app/server.py"]
