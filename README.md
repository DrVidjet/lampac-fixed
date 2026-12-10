# lampac-fixed

Готовый к развёртыванию набор для **[lampac-nextgen/lampac](https://github.com/lampac-nextgen/lampac)** с исправлениями, которые мы накопили на боевом стенде.

Это **не форк исходников** и не пересборка образа: репозиторий использует официальный образ `ghcr.io/lampac-nextgen/lampac:latest` и добавляет к нему:

- проверенный `init.conf`;
- `ts.js` (TorrServer) и стоковый `gst.js` (GStreamer);
- свой HLS-транскодер `hls-transcode` (GStreamer/ffmpeg: MKV/HEVC/AC3 → H.264/AAC);
- override-плагины Lampa (`lampainit.js`, `deny.js`);
- клиентские плагины `hlsx.js`/`gts-on.js`/`resume.js` (их отдаёт сам lampac);
- образец конфига reverse proxy (`nginx/nginx.conf`);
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

- Lampa: `http://<IP>:9118`
- каталог: `/opt/lampac-fixed`
- медиа: `/mnt/media` (переопределяется `MEDIA_PATH`)

> Транскод (HLS) требует reverse proxy: `/hlsx/` и `/hls/` должны указывать на
> `127.0.0.1:8090` — см. раздел «Reverse proxy». Без него браузер не проиграет
> MKV/HEVC/AC3/AVI из торрентов (в Lampa будет «Видео не найдено или
> повреждено»).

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
| Заставка | выключена по умолчанию (`trigger('screensaver', true)` → `false`); если включить — тип «Природа» |
| Буфер предзагрузки | по умолчанию выключен |
| Android-плеер | по умолчанию встроенный плеер Lampa |
| Браузер не играет MKV: «Видео не найдено или повреждено» | «Транскодирование» включено по умолчанию (`appReplace`: `torrserver_gts` → `true`), поток отдаётся как HLS |
| Лишние источники | убраны «Shots», остались «Торренты», «Онлайн» и «Трейлеры» |
| Трейлеры только с YouTube | источник RuTube: поиск + HLS через reverse proxy + встроенный `Lampa.Player` |
| Утечка доступа к TorrServer | accsdb-токен, `defaultPasswd`, Basic-auth, без публикации 9118/9085 |
| Браузер падает с `details [manifestIncompatibleCodecsError] fatal [true]` | `hls-transcode` качает источник через внутренний origin, кодеки без `CODECS` определяет `ffprobe`, fail-open в оригинал убран |

## Состав

```
.
├── docker-compose.yml
├── init.conf                 # шаблон, секреты подставляются установщиком
├── install.sh                # curl | sudo bash
├── nginx/
│   └── nginx.conf            # образец reverse proxy: RuTube + /hlsx/ + /hls/
├── modules/
│   ├── WatchTogether.manifest.json  # включает модуль WatchTogether из образа
│   └── Tracks.manifest.json         # включает модуль Tracks из образа
├── overrides/
│   ├── deny.js               # маскировка пароля
│   └── lampainit.js          # RuTube-трейлеры, click rescue, platform fix
├── plugins/
│   ├── client/               # клиентские плагины Lampa (hlsx, gts-on, resume, localfilms)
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
      - ./modules/WatchTogether.manifest.json:/lampac/module/WatchTogether/manifest.json:ro
      - ./modules/Tracks.manifest.json:/lampac/module/Tracks/manifest.json:ro
      - ./data/ffprobe:/lampac/data/ffprobe:ro
      - ./plugins/client/hlsx.js:/lampac/wwwroot/hlsx.js:ro
      - ./plugins/client/gts-on.js:/lampac/wwwroot/gts-on.js:ro
      - ./plugins/client/resume.js:/lampac/wwwroot/resume.js:ro
      - ./plugins/client/localfilms-boot.js:/lampac/wwwroot/localfilms-boot.js:ro
      - ./plugins/client/localfilms.js:/lampac/wwwroot/localfilms.js:ro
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

# nginx/Caddy не входят в compose: ставьте их снаружи (см. раздел
# «Reverse proxy»). Образец — nginx/nginx.conf.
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
| `QBIT_WEBUI_PORT` | `8081` | порт WebUI qBittorrent |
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

Откройте `http://<IP>:9118`, войдите через «Вход по паролю» токеном из шага 1.

## Reverse proxy (nginx / Caddy)

lampac слушает `:9118` (Kestrel, HTTP/1.1 + WebSocket), транскодер —
`:8090`, локальная медиатека — `:8099`. Всё, что нужно снаружи, — один
TLS-сайт, который проксирует их как есть и **дополнительно** отдаёт
служебные префиксы:

| Путь | Куда | Зачем |
|---|---|---|
| `/` (остальное) | `127.0.0.1:9118` | UI Lampa, `/ts/*`, `/lite/*`, `/watch_together/`, WS `/wt/c/*`, `/sync` |
| `/hlsx/` | `127.0.0.1:8090/` — префикс **срезать** | вход транскодера: `/play`, `/health` |
| `/hls/` | `127.0.0.1:8090` — префикс **не срезать** | плейлисты и сегменты после редиректа `/gst/play` |
| `/localfilms/` | `127.0.0.1:8099` | API + Range-стриминг (профиль `localfilms`) |
| `/hlsx.js`, `/gts-on.js`, `/resume.js` | отдаёт сам lampac (`plugins/client/` → `/lampac/wwwroot/`) | клиентские плагины |

Что чаще всего ломает просмотр:

- **`/hls/` нельзя срезать.** `hls-transcode` ждёт `/hls/<id>/index.m3u8`;
  при `proxy_pass http://127.0.0.1:8090/;` (со слэшем) манифест уйдёт как
  `/<id>/index.m3u8` → 404 и в Lampa «Видео не найдено или повреждено».
- **`/hlsx/` наоборот срезается** (`proxy_pass .../` со слэшем) — сервис
  отвечает на `/play`, `/health`, `/hls/...`.
- `proxy_buffering off` + `proxy_read_timeout 3600s` для `/`, `/hlsx/`,
  `/hls/`, `/localfilms/`: HLS и торрент-потоки живут минутами, буфер ломает
  перемотку.
- WebSocket: `proxy_http_version 1.1` и `Upgrade`/`Connection` — нужны для
  `/wt/c/*` (WatchTogether), `/sync`, `/ts/*`.
- `Host` передавать как есть: из него `hls-transcode` берёт публичное имя,
  а lampac строит абсолютные ссылки.
- `X-Forwarded-Proto $scheme` и `X-Forwarded-For`: без них accsdb и ссылки на
  `/gst/...` могут получить `http`.
- Если внешнее имя не совпадает с тем, что видит контейнер, задайте
  `PUBLIC_HOSTS=<домен>[,<домен>]` для `hls-transcode` — иначе ffmpeg пойдёт по
  публичному URL и получит `Connection refused`.
- `client_max_body_size 0` — загрузка `.torrent` и постеров в AdminPanel.
- `/adminpanel`, `/weblog` лучше закрыть по IP или basic-auth: это root-доступ.

### nginx

`map` — в `http {}` (например, `/etc/nginx/conf.d/upgrade.conf`):

```nginx
map $http_upgrade $connection_upgrade {
    default upgrade;
    ''      close;
}
```

`server {}`:

```nginx
server {
    listen 443 ssl;
    http2 on;
    server_name media.example.com;

    ssl_certificate     /etc/letsencrypt/live/media.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/media.example.com/privkey.pem;

    client_max_body_size 0;

    # Транскодер: вход /play и /health (префикс срезаем).
    location /hlsx/ {
        proxy_pass http://127.0.0.1:8090/;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_buffering off;
        proxy_read_timeout 3600s;
    }

    # Плейлисты/сегменты после редиректа /gst/play — префикс НЕ срезаем.
    location /hls/ {
        proxy_pass http://127.0.0.1:8090;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_buffering off;
        proxy_read_timeout 3600s;
    }

    # Локальная медиатека (профиль localfilms).
    location /localfilms/ {
        proxy_pass http://127.0.0.1:8099;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header Range $http_range;
        proxy_set_header If-Range $http_if_range;
        proxy_buffering off;
        proxy_read_timeout 3600s;
    }

    # Всё остальное — lampac (включая WebSocket /wt/c/, /sync, /ts/*).
    location / {
        proxy_pass http://127.0.0.1:9118;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_buffering off;
        proxy_read_timeout 3600s;
    }
}
```

Плагины можно отдавать файлом, а не через lampac:
`cp plugins/client/*.js /etc/nginx/lampac-plugins/` и

```nginx
location = /hlsx.js {
    alias /etc/nginx/lampac-plugins/hlsx.js;
    default_type application/javascript;
    add_header Cache-Control "no-cache";
}
```

(то же для `gts-on.js`, `resume.js`, `localfilms*.js`).

Если нужны RuTube-трейлеры, продублируйте ещё три location из
`nginx/nginx.conf`: `/rutube-api/` → `https://rutube.ru/api/`,
`/rutube-master/` → `https://bl.rutube.ru/` и
`~ ^/rutube-hls/(?<rhhost>[^/]+)/(?<rhpath>.*)$` → `https://$rhhost/$rhpath$is_args$args`
(с `proxy_ssl_server_name on` и проверкой `$rh_allowed`).

### Caddy

```caddyfile
media.example.com {
    encode zstd gzip

    # Вход транскодера: Caddy префикс не срезает — срезаем вручную.
    handle /hlsx/* {
        uri strip_prefix /hlsx
        reverse_proxy 127.0.0.1:8090 {
            flush_interval -1
        }
    }

    # Плейлисты/сегменты: путь передаём как есть.
    handle /hls/* {
        reverse_proxy 127.0.0.1:8090 {
            flush_interval -1
        }
    }

    handle /localfilms/* {
        reverse_proxy 127.0.0.1:8099 {
            flush_interval -1
        }
    }

    handle {
        reverse_proxy 127.0.0.1:9118 {
            flush_interval -1
        }
    }
}
```

Caddy сам проксирует WebSocket (HTTP/1.1 upgrade) и передаёт `Host`.
`flush_interval -1` отключает буферизацию — обязателен для HLS и Range.
Плагины: `handle /hlsx.js { root * /srv/lampac-plugins; file_server }`
(или `respond` с содержимым файла).

### Проверка после настройки

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://media.example.com/hlsx/health   # 200
curl -s -o /dev/null -w '%{http_code}\n' https://media.example.com/gts-on.js     # 200
curl -s -o /dev/null -w '%{http_code}\n' https://media.example.com/              # 200
```

- `/hlsx/health` не 200 → `hlsx.js` не активируется, HEVC/AC3 пойдут в браузер.
- `/hls/<id>/...` отдаёт JSON с `accsdb` → забыт блок `/hls/`.
- манифест 404 → префикс `/hls` срезан лишним слэшем в `proxy_pass`.

## HLS-транскодер и кодеки

`hlsx.js` уводит любой `.m3u8` (а также торрент-потоки `/ts/stream`) через
`/hlsx/play`, а `hls-transcode` скачивает источник и при необходимости
перекодирует в H.264/AAC. `gts-on.js` принудительно включает в Lampa
«Транскодирование» (`torrserver_gts=true`) — без него клиент идёт в сломанный
встроенный `/ts/gst`.

nginx обязан проксировать в `hls-transcode` **два** префикса: `/hlsx/`
(вход `/play`) и `/hls/` (`/gst/play` редиректит на `/hls/<id>/index.m3u8`).
Без `/hls/` запрос уходит в lampac и отдаёт JSON accsdb вместо плейлиста —
в Lampa это «Видео не найдено или повреждено».

**Почему был `manifestIncompatibleCodecsError`.** Транскодер качал исходник по
публичному адресу (`https://<домен>/...`). Внутри контейнера это имя нередко
указывает на него самого (или на внутренний IP, где 443 не слушает) —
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

## Модули из образа: WatchTogether и Tracks

Оба модуля есть в образе, но выключены (`"enable": false` в
`/lampac/module/<Mod>/manifest.json`). В репозитории лежат включённые манифесты
(`modules/`), которые монтируются в контейнер, — правки в образе не нужны.

- **WatchTogether** — синхронизированный просмотр: `/watchtogether.js` (плагин
  Lampa), `/watch_together/` (веб-плеер для гостей), WS `/wt/c/{channel}`.
  Комнаты совместимы с lparty.js/JustPlus Player. Лимиты и GC — секция
  `WatchTogether` в `init.conf`.
- **Tracks** — переключение аудиодорожек и субтитров: `/tracks.js` и `/ffprobe`.
  Модуль ищет бинарь `data/ffprobe`, затем `PATH`; `install.sh` скачивает
  статическую сборку в `data/ffprobe` (x86_64).

В `init.conf` оба модуля подключены как клиентские плагины
(`{localhost}/watchtogether.js`, `{localhost}/tracks.js`), а `Tracks` убран из
`BaseModule.SkipModules` — иначе lampac его не компилирует.

Проверка:

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:9118/watchtogether.js  # 200
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:9118/tracks.js         # 200
docker logs lampac | grep -E 'loaded module: (WatchTogether|Tracks)'
```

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
- Наружу — только reverse proxy с TLS; `9118` (lampac) и `9085` (TorrServer) не публикуйте напрямую.
- Токен/пароль — секреты. Не коммитьте `init.conf` после подстановки значений.
- `passwd` (root-пароль AdminPanel) создаётся пустым; задайте свой, если используете `/stats` и AdminPanel.

## Атрибуция

Используется образ и модули [lampac-nextgen/lampac](https://github.com/lampac-nextgen/lampac). Права на upstream-код и образ принадлежат их авторам; здесь только конфигурация, патчи плагинов и обвязка развёртывания.
