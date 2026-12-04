# lampac-fixed

Готовый к развёртыванию набор для **[lampac-nextgen/lampac](https://github.com/lampac-nextgen/lampac)** с исправлениями, которые мы накопили на боевом стенде.

Это **не форк исходников** и не пересборка образа: репозиторий использует официальный образ `ghcr.io/lampac-nextgen/lampac:latest` и добавляет к нему:

- проверенный `init.conf`;
- `ts.js` (TorrServer) и стоковый `gst.js` (GStreamer);
- свой HLS-транскодер `hls-transcode` (GStreamer/ffmpeg: MKV/HEVC/AC3 → H.264/AAC);
- override-плагины Lampa (`lampainit.js`, `deny.js`);
- nginx с прокси RuTube;
- `docker-compose.yml` и установщик.

## Быстрый старт

```bash
curl -fsSL https://raw.githubusercontent.com/DrVidjet/lampac-fixed/main/install.sh | sudo bash
```

Установщик:

1. поставит Docker, если его нет;
2. скачает этот репозиторий в `/opt/lampac-fixed`;
3. сгенерирует токен accsdb и пароль TorrServer;
4. создаст каталоги и выставит права (uid/gid 1000);
5. спросит, ставить ли локальную медиатеку (qBittorrent + плагин «Локально»), — по умолчанию нет;
6. запустит `docker compose up -d` (с профилем `localfilms`, если выбрали медиатеку);
7. применит настройки TorrServer (`UseDisk=false`, кэш 128 МБ, preload 100);
8. выведет адрес, токен и пароль.

По умолчанию:

- Lampa: `http://<IP>:8080`
- каталог: `/opt/lampac-fixed`
- медиа: `/mnt/media` (переопределяется `MEDIA_PATH`)

```bash
MEDIA_PATH=/mnt/media INSTALL_DIR=/opt/lampac-fixed \
  curl -fsSL https://raw.githubusercontent.com/DrVidjet/lampac-fixed/main/install.sh | sudo bash
```

## Что исправлено

| Проблема | Решение |
|---|---|
| TorrServer отдавал 401 из-за Basic-кред в `/ts.js` | патч `ts.js`: креды не подставляются при `accsdb=false`, чистятся устаревшие |
| «Не удалось подключиться к TorrServer» | truthiness-проверка `Storage.get`, guard `stale.auth` |
| AVI/HEVC/AC3 не играют | `gst.transcodeAVI/H265=true` + сервис `hls-transcode` |
| Пароль в Lampa виден как текст | `password: true` + DOM-маскировка в `deny.js` |
| Слепые зоны кликов мышью | `appReplace` для `canClick`/`noDubleClick` + runtime `platform=browser` + rescue скруглённых углов |
| Тип навигации | по умолчанию «Пульт с мышкой» |
| Заставка | по умолчанию «Природа» |
| Буфер предзагрузки | по умолчанию выключен |
| Android-плеер | по умолчанию встроенный плеер Lampa |
| Браузер не играет MKV: «Видео не найдено или повреждено» | «Транскодирование» включено по умолчанию (`appReplace`: `torrserver_gts` → `true`), поток отдаётся как HLS |
| Лишние источники | убраны «Shots», остались «Торренты», «Онлайн» и «Трейлеры» |
| Трейлеры только с YouTube | источник RuTube: поиск + HLS через nginx-прокси + встроенный `Lampa.Player` |
| Утечка доступа к TorrServer | accsdb-токен, `defaultPasswd`, Basic-auth, без публикации 9118/9085 |
| Браузер падает с `details [manifestIncompatibleCodecsError] fatal [true]` | `hls-transcode` качает источник через внутренний origin, кодеки без `CODECS` определяет `ffprobe`, fail-open в оригинал убран |

## Состав

```
.
├── docker-compose.yml
├── init.conf                 # шаблон, секреты подставляются установщиком
├── install.sh                # curl | sudo bash
├── nginx/
│   ├── nginx.conf            # HTTP 8080 + RuTube-прокси + /hlsx/
│   └── lampac-plugins/
│       └── hlsx.js           # перехват .m3u8 -> /hlsx/play
├── overrides/
│   ├── deny.js               # маскировка пароля
│   └── lampainit.js          # RuTube-трейлеры, click rescue, platform fix
├── plugins/
│   ├── gst.js                # GStreamer (стоковый из образа)
│   └── torrserver-plugins.js # патченный ts.js
├── hls-transcode/            # GStreamer/ffmpeg → HLS (порт 8090)
│   ├── Dockerfile
│   └── app.py
└── scripts/update.sh
```

## Docker Compose

```yaml
name: lampac-fixed

x-logging: &default-logging
  driver: json-file
  options:
    max-size: "10m"
    max-file: "3"

services:
  lampac:
    image: ghcr.io/lampac-nextgen/lampac:latest
    container_name: lampac
    network_mode: host
    restart: unless-stopped
    shm_size: 1024mb
    ulimits:
      core: 0
    environment:
      TZ: ${TZ:-Europe/Samara}
    volumes:
      - ./init.conf:/lampac/init.conf
      - ./passwd:/lampac/passwd
      - ./data/cache:/lampac/cache
      - ./data/database:/lampac/database
      - ./data/ts:/lampac/data/ts
      - ./data/dlna:/lampac/data/dlna
      - ./data/cloudflare:/lampac/data/cloudflare
      - ${MEDIA_PATH:-./media}:/mnt/media
      - ./plugins/torrserver-plugins.js:/lampac/module/TorrServer/plugins.js:ro
      - ./plugins/gst.js:/lampac/module/GStreamer/plugins/gst.js:ro
      - ./overrides:/lampac/plugins/override:ro
    logging: *default-logging

  jackett:
    image: lscr.io/linuxserver/jackett:latest
    container_name: jackett
    network_mode: host
    restart: unless-stopped
    environment:
      PUID: 0
      PGID: 0
      TZ: ${TZ:-Europe/Samara}
      AUTO_UPDATE: "true"
    volumes:
      - ./data/jackett:/config
      - ${MEDIA_PATH:-./media}/downloads:/downloads
      - ${MEDIA_PATH:-./media}:/mnt/media
    logging: *default-logging

  hls-transcode:
    build: ./hls-transcode
    container_name: hls-transcode
    network_mode: host
    restart: unless-stopped
    environment:
      LOCAL_ORIGIN: ${LOCAL_ORIGIN:-http://127.0.0.1:9118}
      PUBLIC_HOSTS: ${PUBLIC_HOSTS:-}
    volumes:
      - ${MEDIA_PATH:-./media}/hls-cache:/cache
    logging: *default-logging

  nginx:
    image: nginx:1.27-alpine
    container_name: lampac-fixed-nginx
    network_mode: host
    restart: unless-stopped
    volumes:
      - ./nginx/nginx.conf:/etc/nginx/nginx.conf:ro
      - ./nginx/lampac-plugins:/etc/nginx/lampac-plugins:ro
    depends_on:
      - lampac
    logging: *default-logging
```

`MEDIA_PATH` и `TZ` берутся из `.env` (создаёт установщик) или окружения.

## Локальная медиатека (опционально)

Во время установки скрипт спрашивает: «Установить локальную медиатеку?» (`y/N`).
Ответ сохраняется в `.env` (`LOCAL_LIBRARY=yes|no`), без вопроса:
`LOCAL_LIBRARY=yes bash install.sh` или `LOCAL_LIBRARY=no ...`.

Что добавляется:

- **`qbittorrent`** — контейнер с профилем `localfilms`, WebUI `http://<IP>:8081`
  (логин `admin`, пароль генерируется в `data/localfilms/qbt.pass`, `0600`);
- **`localfilms`** — Python-бэкенд (`:8099`): API, Range-стриминг и воркер, который
  после завершения раскладывает файлы в `$MEDIA_PATH/films/<Название (Год)>/` и
  `$MEDIA_PATH/serials/<Название (Год)>/Season NN/`, пишет `.localfilms.json`
  и удаляет торрент из qBittorrent (файлы остаются);
- **плагин Lampa** — кнопки «Скачать» и «Локально» в карточке фильма/сериала;
- **звук**: если в файле AC3/DTS (частая причина «видео идёт, звука нет» на ТВ/в
  браузере), сервер перекодирует звук в AAC (`-c:v copy`) и **заменяет** файл на
  `.mp4`: дублей не остаётся. **Все аудиодорожки сохраняются**: совместимые (AAC/MP3)
  копируются, остальные переводятся в AAC по отдельности, языки/названия остаются.
  Встроенные текстовые субтитры сохраняются (в MP4 как `mov_text`) и дополнительно
  выгружаются рядом как `<имя>.<язык>.srt` — VLC подхватывает их сам.
  Новые загрузки конвертируются сразу после торрента (в фоне); уже лежащие файлы —
  при первом локальном запуске (индикатор «Готовлю звук»). Если видео HEVC — файл
  отдаётся как есть (перекодирование видео — задача `hls-transcode`, для медиатеки
  пока не включено).
- **сон ТВ и обрывы сети**: плагин `/resume.js` (включён по умолчанию, работает для
  всех источников) держит экран, пока идёт видео (Screen Wake Lock), а после
  пробуждения ждёт сеть до 3 минут и перезапускает поток с последней позиции.
  Пакетная конвертация уже скачанного: `python3 scripts/convert-all.py`.

Плагин **выключен по умолчанию**: `lampainit` регистрирует его в «Расширениях» со
статусом 0. Включение — Lampa → Настройки → **Расширения** → «Локальная медиатека»
→ перезапуск приложения. Включается только на выбранных устройствах (статус
хранится в localStorage).

Переменные `.env`:

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `LOCAL_LIBRARY` | `ask` | `ask` — спросить; `yes`/`no` — без вопроса |
| `QBIT_WEBUI_PORT` | `8081` | порт WebUI qBittorrent (8080 занят nginx) |
| `QBIT_WEBUI_BIND` | `0.0.0.0` | `127.0.0.1` — WebUI только с хоста |
| `LF_PORT` | `8099` | порт бэкенда localfilms |

Проверка: `curl -s http://127.0.0.1:8099/localfilms/health` → `{"ok": true, ...}`.
Повторный запуск установщика идемпотентен: существующие пароль, категории и
`.env` сохраняются.

## Ручная установка

```bash
git clone https://github.com/DrVidjet/lampac-fixed.git
cd lampac-fixed

# 1. Секреты
TOKEN="$(openssl rand -hex 16)"
TSPASS="$(openssl rand -hex 8)"
python3 - init.conf "$TOKEN" "$TSPASS" <<'PY'
import json, sys
p, token, tspass = sys.argv[1:4]
c = json.load(open(p))
for u in c["accsdb"]["users"]:
    u["id"] = token
c["TorrServer"]["defaultPasswd"] = tspass
json.dump(c, open(p, "w"), ensure_ascii=False, indent=2)
PY

# 2. Каталоги и права (lampac работает от uid 1000)
mkdir -p data/{cache,database,ts,dlna,cloudflare,jackett} /mnt/media/torrents
touch passwd
chown -R 1000:1000 data passwd /mnt/media/torrents
chmod 600 passwd

# 3. Запуск
docker compose up -d
```

Откройте `http://<IP>:8080`, войдите через «Вход по паролю» токеном из шага 1.

## HTTPS и свой домен

В комплекте nginx слушает **8080 без TLS** — так проще запустить с нуля. Для боевого домена:

1. поставьте контейнер за существующий reverse proxy (nginx/Caddy) с Let's Encrypt;
2. либо добавьте в `nginx/nginx.conf` `listen 443 ssl;` и смонтируйте сертификаты.

При внешнем proxy обязательно продублируйте пять location:

- `/rutube-api/` → `https://rutube.ru/api/`
- `/rutube-master/` → `https://bl.rutube.ru/`
- `~ ^/rutube-hls/(?<rhhost>[^/]+)/(?<rhpath>.*)$` → `https://$rhhost/$rhpath$is_args$args`
- `/hlsx/` → `http://127.0.0.1:8090/` (`proxy_buffering off`)
- `= /hlsx.js` → файл `nginx/lampac-plugins/hlsx.js`

Иначе встроенный плеер RuTube-трейлеров не сможет получить HLS, а `hlsx.js`
не включится (он проверяет `/hlsx/health`) и HEVC/AC3 пойдут в браузер как есть.

## HLS-транскодер и кодеки

`hlsx.js` уводит любой `.m3u8` через `/hlsx/play`, а `hls-transcode` скачивает
источник и при необходимости перекодирует в H.264/AAC.

**Почему был `manifestIncompatibleCodecsError`.** Транскодер качал исходник по
публичному адресу (`https://<домен>/...`). Внутри контейнера это имя нередко
указывает на него самого (или на внутренний IP, где 443/8080 не слушают) —
ffmpeg получал `Connection refused`, а при падении код отдавал оригинальный
манифест (fail-open). В итоге `hls.js` получал HEVC/AC-3 и падал фатально:
`details [manifestIncompatibleCodecsError] fatal [true]`. На Android TV,
телефонах и Linux-плеерах тот же поток играл, поэтому проблема выглядела
«виндовой».

Теперь:

- источник для `ffmpeg`/`ffprobe` переписывается на `LOCAL_ORIGIN`
  (по умолчанию `http://127.0.0.1:9118`); публичный адрес используется только
  для редиректа браузеру;
- «свой» хост берётся из заголовка `Host` запроса `/play`, дополнительные алиасы
  — `PUBLIC_HOSTS` (через запятую), например `PUBLIC_HOSTS=media.example.com`;
- если в мастере нет `CODECS` (media playlist, progressive, `/ts/`), кодеки
  определяет `ffprobe` по первым мегабайтам; passthrough только для
  h264/aac/mp3, всё остальное транскодируется;
- при падении ffmpeg отдаётся **502** и причина пишется в
  `docker logs hls-transcode`, оригинал клиенту больше не подсовывается.

Диагностика: `docker logs --tail 50 hls-transcode` и
`${MEDIA_PATH}/hls-cache/<id>/ffmpeg.log`.

## TorrServer

- `UseDisk=false` — при просмотре на диск не пишется.
- `TorrentsSavePath=/mnt/media/torrents` — остаётся на случай временного включения диска.
- `PreloadCache=100`, `CacheSize=128 МБ`.
- Отдельной кнопки «скачать на диск» нет: `&save` пишет торрент в БД, `/download/:size` — тест скорости.

## Клиенты

- **Браузеры (ПК/телефон).** Открыть адрес сервера → «Вход по паролю» → токен из установки.
  Торренты играют через HLS‑транскод, дополнительно ничего настраивать не нужно.
- **Android TV.** Если WebView не тянет HLS или нужные кодеки: поставить VLC, в Lampa
  «Тип плеера для торрентов: Android», и **выключить** «Настройки → TorrServer → Транскодирование».
  Тогда Lampa отдаёт VLC прямую ссылку `/ts/stream/...`, декодирует VLC.
  При «Транскодирование = Да» Lampa использует собственный путь `/ts/gst/...`;
  на части сборок Lampac он отвечает `502 gst-discoverer returned no stream info`,
  и плеер падает с `manifestLoadError` — это лечится именно выключением транскодирования
  на таком устройстве (серверный дефолт при этом остаётся «Да»).

## Обновление

```bash
cd /opt/lampac-fixed
docker compose pull
docker compose up -d
```

Если обновился образ lampac и в нём изменился `lampainit.js`, override может отстать. Тогда обновите `overrides/lampainit.js` из нового образа и заново примените наши вставки (RuTube, click rescue, platform fix). `init.conf` и секреты при обновлении не трогаются.

## «Нативная» установка

`curl | bash` — это установка **Docker-стека** на чистый хост, без сборки .NET-приложения. Полностью нативная установка lampac без Docker здесь не поддерживается: upstream поставляет образ и модули, а наши исправления рассчитаны на этот образ.

## Безопасность

- `accsdb` включён; токен и `defaultPasswd` генерируются случайно.
- Не публикуйте наружу `9118` (lampac) и `9085` (TorrServer) — только nginx.
- Токен/пароль — секреты. Не коммитьте `init.conf` после подстановки значений.
- `passwd` (root-пароль AdminPanel) создаётся пустым; задайте свой, если используете `/stats` и AdminPanel.

## Атрибуция

Используется образ и модули [lampac-nextgen/lampac](https://github.com/lampac-nextgen/lampac). Права на upstream-код и образ принадлежат их авторам; здесь только конфигурация, патчи плагинов и обвязка развёртывания.
