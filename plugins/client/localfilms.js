(function () {
  'use strict';

  if (!window.Lampa || !Lampa.Plugins || !Lampa.Plugins.get) return;

  // По умолчанию плагин выключен в «Расширениях»: lampainit подсовывает скрипт
  // при первом добавлении, но исполнять его нужно только после ручного включения.
  function enabledByUser() {
    try {
      var list = Lampa.Plugins.get() || [];
      for (var i = 0; i < list.length; i++) {
        var p = list[i] || {};
        if (String(p.url || '').indexOf('localfilms.js') !== -1) return Number(p.status) === 1;
      }
    } catch (e) {}
    return false;
  }

  if (!enabledByUser()) return;

  if (!Lampa.Listener || !Lampa.Player) return;

  var API = location.origin + '/localfilms/api';
  var PLAY = location.origin + '/localfilms/play';

  var LIBRARY_TTL = 60000;
  var DOWNLOAD_MODE_TTL = 15 * 60 * 1000;

  var library = { ts: 0, films: [], serials: [] };
  var library_loading = false;
  var download_mode = null;
  var status_cache = {};
  var started = false;

  var ICON_DOWNLOAD = '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12"/><path d="M7 10l5 5 5-5"/><path d="M4 21h16"/></svg>';
  var ICON_LOCAL = '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="4" width="20" height="16" rx="2"/><path d="M10 9l5 3-5 3z"/></svg>';

  function uid() {
    return Lampa.Storage.get('lampac_unic_id', '');
  }

  function apiUrl(path, params) {
    params = params || {};
    params.uid = uid();
    var qs = [];
    for (var k in params) {
      if (params[k] === undefined || params[k] === null || params[k] === '') continue;
      qs.push(encodeURIComponent(k) + '=' + encodeURIComponent(params[k]));
    }
    return API + path + (qs.length ? '?' + qs.join('&') : '');
  }

  function playUrl(rel) {
    return PLAY + '?p=' + encodeURIComponent(rel) + '&uid=' + encodeURIComponent(uid());
  }

  function getJson(url, callback) {
    try {
      var net = new Lampa.Reguest();
      net.timeout(8000);
      net.silent(url, function (json) { callback(json); }, function () { callback(null); });
    } catch (e) {
      callback(null);
    }
  }

  function norm(text) {
    if (!text) return '';
    text = String(text).toLowerCase().replace(/ё/g, 'е');
    text = text.replace(/[^0-9a-zа-я]+/g, ' ');
    return text.replace(/\s+/g, ' ').trim();
  }

  function yearOf(movie) {
    var d = movie.release_date || movie.first_air_date || '';
    return d ? String(d).slice(0, 4) : (movie.year || '');
  }

  function movieTitle(movie) {
    return movie.title || movie.name || '';
  }

  function movieOriginal(movie) {
    return movie.original_title || movie.original_name || '';
  }

  function pad(n) {
    return n < 10 ? '0' + n : '' + n;
  }

  function fmtClock(sec) {
    sec = Math.max(0, Math.round(Number(sec) || 0));
    var h = Math.floor(sec / 3600);
    var m = Math.floor((sec % 3600) / 60);
    var s = sec % 60;
    return (h ? h + ':' + pad(m) : '' + m) + ':' + pad(s);
  }

  // Метка в списке серий: ✓ — просмотрено, ▶ + время — остановились здесь.
  function watchBadge(time, duration) {
    time = Number(time) || 0;
    duration = Number(duration) || 0;
    if (time < 20) return '';
    if (duration > 0 && time / duration >= 0.95) return '✓ ';
    return '▶ ' + fmtClock(time) + ' · ';
  }

  // Текущее воспроизведение: куда сохранять позицию и с чего начинать.
  var playing = { path: '', last: 0, duration: 0, last_time: 0 };

  function savePosition(path, time, duration) {
    if (!path) return;
    try {
      $.ajax({
        url: apiUrl('/position'),
        type: 'POST',
        contentType: 'application/json',
        headers: { 'X-Uid': uid() },
        data: JSON.stringify({
          path: path,
          time: Math.round(Number(time) || 0),
          duration: Math.round(Number(duration) || 0)
        }),
        timeout: 6000
      });
    } catch (e) {}
  }

  function startTracking(path, startAt) {
    playing = { path: path, last: 0, duration: 0, last_time: Number(startAt) || 0 };
  }

  // Перемотка на сохранённую позицию: ждём, пока плеер отдаст метаданные.
  function seekTo(sec, path) {
    sec = Number(sec) || 0;
    if (sec < 20) return;
    var tries = 0;
    var timer = setInterval(function () {
      tries++;
      var v = document.querySelector('video');
      if (!v || playing.path !== path) {
        if (tries > 160) clearInterval(timer);
        if (playing.path !== path) clearInterval(timer);
        return;
      }
      if (v.readyState < 1 || (!v.duration && v.duration !== Infinity)) {
        if (tries > 160) clearInterval(timer);
        return;
      }
      clearInterval(timer);
      var target = sec;
      if (isFinite(v.duration) && v.duration > 5) target = Math.min(sec, v.duration - 5);
      try {
        if (Math.abs(v.currentTime - target) > 5) {
          v.currentTime = target;
          Lampa.Noty.show('Продолжаю с ' + fmtClock(target), { time: 2500 });
        }
      } catch (e) {}
    }, 500);
  }

  function installTracker() {
    if (!Lampa.Player || !Lampa.Player.listener) return;
    Lampa.Player.listener.follow('timeupdate', function (e) {
      if (!playing.path || !e) return;
      var v = document.querySelector('video');
      playing.last_time = Number(e.current) || 0;
      if (v && isFinite(v.duration) && v.duration > 0) playing.duration = v.duration;
      else if (Number(e.duration) > 0) playing.duration = Number(e.duration);
      var now = Date.now();
      if (now - playing.last < 15000) return;
      playing.last = now;
      savePosition(playing.path, playing.last_time, playing.duration);
    });
    function flush() {
      if (!playing.path) return;
      var v = document.querySelector('video');
      var t = (v && isFinite(v.currentTime)) ? v.currentTime : playing.last_time;
      var d = (v && isFinite(v.duration)) ? v.duration : playing.duration;
      var path = playing.path;
      playing.path = '';
      savePosition(path, t, d);
    }
    Lampa.Player.listener.follow('close', flush);
    Lampa.Player.listener.follow('destroy', flush);
  }

  function basename(path) {
    return String(path || '').split('/').pop();
  }

  function isSerial(movie) {
    return !!(movie && (movie.number_of_seasons || movie.number_of_episodes));
  }

  function pool(kind) {
    return kind === 'serial' ? library.serials : library.films;
  }

  function findLocal(movie, kind) {
    if (!movie) return null;
    var list = pool(kind);
    var tmdb = movie.id ? String(movie.id) : '';
    var i;
    if (tmdb) {
      for (i = 0; i < list.length; i++) {
        if (String(list[i].tmdb || '') === tmdb) return list[i];
      }
    }
    var names = [norm(movieTitle(movie)), norm(movieOriginal(movie))];
    var year = yearOf(movie);
    var best = null;
    for (i = 0; i < list.length; i++) {
      var it = list[i];
      var candidates = [norm(it.title), norm(it.folder)];
      var ok = false;
      for (var a = 0; a < names.length; a++) {
        if (!names[a] || names[a].length < 4) continue;
        for (var b = 0; b < candidates.length; b++) {
          var c = candidates[b];
          if (!c) continue;
          if (names[a] === c) ok = true;
          else if (year && String(it.year || '') === year &&
                   (c.indexOf(names[a]) !== -1 || names[a].indexOf(c) !== -1) &&
                   Math.min(c.length, names[a].length) >= 6) ok = true;
        }
      }
      if (ok) best = it;
    }
    return best;
  }

  function setLibrary(data) {
    if (data && data.films) {
      library = { ts: Date.now(), films: data.films || [], serials: data.serials || [] };
    }
  }

  function refreshLibrary(callback) {
    if (library_loading) { if (callback) callback(); return; }
    library_loading = true;
    getJson(apiUrl('/library'), function (json) {
      library_loading = false;
      setLibrary(json);
      if (callback) callback();
    });
  }

  function loadLibrary(callback) {
    if (library.ts && Date.now() - library.ts < LIBRARY_TTL) {
      if (callback) callback();
      return;
    }
    refreshLibrary(callback);
  }

  function refreshStatus(callback) {
    getJson(apiUrl('/downloads'), function (json) {
      status_cache = {};
      if (json && json.items) {
        json.items.forEach(function (it) {
          var key = it.tmdb ? String(it.tmdb) : norm(it.title);
          if (!key) return;
          var prev = status_cache[key];
          if (!prev || (it.progress || 0) > (prev.progress || 0)) status_cache[key] = it;
        });
      }
      if (callback) callback();
    });
  }

  function statusFor(movie) {
    if (!movie) return null;
    var tmdb = movie.id ? String(movie.id) : '';
    if (tmdb && status_cache[tmdb]) return status_cache[tmdb];
    var key = norm(movieTitle(movie));
    return key ? status_cache[key] : null;
  }

  function makeButton(cls, icon, text) {
    return $(
      '<div class="full-start__button selector ' + cls + '">' + icon +
      '<span>' + text + '</span></div>'
    );
  }

  function currentRender() {
    var act = Lampa.Activity.active();
    if (!act || act.component !== 'full') return null;
    if (act.activity && act.activity.render) return act.activity.render();
    return null;
  }

  function applyVisibility(render, movie, kind) {
    if (!render) return;
    var local = findLocal(movie, kind);
    var st = statusFor(movie);
    var in_progress = !!(st && st.progress < 100);
    var dl = render.find('.view--localfilms-download');
    var lc = render.find('.view--localfilms-local');
    if (!dl.length || !lc.length) return;

    dl.find('span').text(in_progress ? 'Загрузка ' + Math.round(st.progress) + '%' : 'Скачать');
    dl.toggleClass('hide', !!(local && !in_progress));
    lc.toggleClass('hide', !local);
  }

  function updateBadges() {
    var render = currentRender();
    if (!render) return;
    var movie = Lampa.Activity.active().card || {};
    applyVisibility(render, movie, isSerial(movie) ? 'serial' : 'film');
  }

  function preparePlayback(rel, callback) {
    var notified = false;
    function check() {
      getJson(apiUrl('/prepare', { p: rel }), function (json) {
        if (!json) return callback(null);
        if (json.ready) {
          return callback(json.url
            ? location.origin + json.url + '&uid=' + encodeURIComponent(uid())
            : playUrl(rel));
        }
        if (json.reason === 'error') {
          Lampa.Noty.show('Не удалось подготовить звук: ' + (json.error || ''), { time: 5000 });
          return callback(null);
        }
        if (!notified) {
          notified = true;
          Lampa.Noty.show('Готовлю звук (AC3 → AAC)…', { time: 4000 });
        }
        setTimeout(check, 3000);
      });
    }
    check();
  }

  function playLocal(movie, kind) {
    getJson(apiUrl('/find', {
      kind: kind,
      tmdb: movie.id || '',
      title: movieTitle(movie),
      original: movieOriginal(movie),
      year: yearOf(movie)
    }), function (json) {
      if (!json || !json.found || !json.item) {
        Lampa.Noty.show('Локальная копия не найдена', { time: 3000 });
        return;
      }
      var item = json.item;
      if (kind === 'film') {
        var startAt = Number(item.time) || 0;
        preparePlayback(item.path, function (url) {
          if (!url) return;
          Lampa.Player.play({ url: url, title: item.title, card: movie });
          startTracking(item.path, startAt);
          seekTo(startAt, item.path);
        });
        return;
      }
      var eps = (item.episodes || []).slice();
      if (!eps.length) {
        Lampa.Noty.show('Файлы сериала не найдены', { time: 3000 });
        return;
      }
      var items = eps.map(function (e) {
        var label = '';
        if (e.season) label += 'S' + pad(e.season);
        if (e.episode) label += 'E' + pad(e.episode);
        if (label) label += ' · ';
        var name = basename(e.path).replace(/^S\d{1,2}E\d{1,4}\s*[-–—.]?\s*/i, '');
        return {
          title: watchBadge(e.time, e.duration) + label + name,
          fname: label + name,
          time: Number(e.time) || 0,
          duration: Number(e.duration) || 0,
          season: e.season,
          episode: e.episode,
          url: playUrl(e.path),
          path: e.path,
          card: movie
        };
      });

      function playAt(index) {
        var sel = items[index];
        if (!sel) return;
        var startAt = Number(sel.time) || 0;
        var path = sel.path;
        preparePlayback(path, function (url) {
          if (!url) return;
          sel.url = url;
          Lampa.Player.play({ url: url, title: sel.fname, card: movie, playlist: items });
          Lampa.Player.playlist(items);
          startTracking(path, startAt);
          seekTo(startAt, path);
          if (items[index + 1]) {
            preparePlayback(items[index + 1].path, function (next) {
              if (next) {
                items[index + 1].url = next;
                try { Lampa.Player.playlist(items); } catch (e) {}
              }
            });
          }
        });
      }

      var enabled = Lampa.Controller.enabled().name;
      Lampa.Select.show({
        title: item.title,
        items: items,
        onBack: function () { Lampa.Controller.toggle(enabled); },
        onSelect: function (sel) {
          Lampa.Controller.toggle(enabled);
          playAt(items.indexOf(sel));
        }
      });
    });
  }

  function parserEnabled() {
    var v = Lampa.Storage.field('parser_use');
    return !(v === false || v === 'false' || v === 0 || v === '0' || v === undefined || v === null);
  }

  function startDownload(movie, kind) {
    if (!parserEnabled()) {
      Lampa.Noty.show('Торрент-поиск выключен в настройках Lampa', { time: 4000 });
      return;
    }
    download_mode = {
      movie: movie, kind: kind, ts: Date.now(),
      tmdb: movie.id || '', title: movieTitle(movie),
      year: yearOf(movie), original: movieOriginal(movie)
    };
    var act = Lampa.Activity.active();
    var torrent_btn = act && act.activity && act.activity.render ? act.activity.render().find('.view--torrent') : $();
    if (torrent_btn.length) {
      torrent_btn.trigger('hover:enter');
    } else {
      download_mode = null;
      Lampa.Noty.show('Не удалось открыть список торрентов', { time: 3000 });
    }
  }

  function sendDownload(ctx, element) {
    var link = element.MagnetUri || element.Link || element.magnet || element.link || '';
    if (!link) {
      Lampa.Noty.show('В раздаче нет magnet-ссылки', { time: 4000 });
      return;
    }
    var payload = {
      magnet: link,
      kind: ctx.kind,
      tmdb: ctx.tmdb,
      title: ctx.title,
      original: ctx.original,
      year: ctx.year,
      poster: (ctx.movie && (ctx.movie.img || ctx.movie.poster_path)) || ''
    };
    Lampa.Noty.show('Добавляю в загрузки…', { time: 2000 });
    $.ajax({
      url: apiUrl('/download'),
      type: 'POST',
      contentType: 'application/json',
      data: JSON.stringify(payload),
      headers: { 'X-Uid': uid() },
      success: function (res) {
        if (res && res.ok) {
          Lampa.Noty.show('Скачивание началось', { time: 3000 });
          refreshStatus(updateBadges);
        } else {
          Lampa.Noty.show('Ошибка: ' + ((res && res.error) || 'не добавлено'), { time: 5000 });
        }
      },
      error: function () {
        Lampa.Noty.show('Сервер загрузок недоступен', { time: 4000 });
      }
    });
  }

  function installTorrentHook() {
    var T = Lampa.Torrent;
    if (!T || !T.start || T.start.__lf) return;
    var orig = T.start;
    var patched = function (element, movie) {
      if (download_mode && Date.now() - download_mode.ts < DOWNLOAD_MODE_TTL) {
        var ctx = download_mode;
        download_mode = null;
        sendDownload(ctx, element);
        return;
      }
      download_mode = null;
      return orig.apply(this, arguments);
    };
    patched.__lf = true;
    T.start = patched;
  }

  function addButtons(body, movie, kind) {
    var container = body.find('.buttons--container');
    if (!container.length) return;
    if (container.find('.view--localfilms-download').length) {
      applyVisibility(body, movie, kind);
      return;
    }

    var dl = makeButton('view--localfilms-download', ICON_DOWNLOAD, 'Скачать');
    dl.on('hover:enter', function () { startDownload(movie, kind); });

    var lc = makeButton('view--localfilms-local', ICON_LOCAL, 'Локально');
    lc.on('hover:enter', function () { playLocal(movie, kind); });

    var torrent = container.find('.view--torrent');
    if (torrent.length) {
      torrent.after(dl);
      dl.after(lc);
    } else {
      container.append(dl);
      container.append(lc);
    }
    applyVisibility(body, movie, kind);
  }

  function periodic() {
    var act = Lampa.Activity.active();
    if (!act || act.component !== 'full') return;
    refreshStatus(updateBadges);
    loadLibrary(updateBadges);
  }

  function startup() {
    if (started) return;
    started = true;
    installTorrentHook();
    installTracker();
    refreshLibrary();
    setInterval(periodic, 20000);
  }

  Lampa.Listener.follow('full', function (e) {
    if (!e || e.type !== 'complite') return;
    var movie = e.data && e.data.movie;
    if (!movie) return;
    installTorrentHook();
    var kind = isSerial(movie) ? 'serial' : 'film';
    addButtons(e.body, movie, kind);
    refreshStatus(updateBadges);
    loadLibrary(function () { applyVisibility(e.body, movie, kind); });
  });

  Lampa.Listener.follow('app', function (e) {
    if (e && e.type === 'ready') startup();
  });

  if (window.appready) setTimeout(startup, 500);
  else setTimeout(startup, 3000);
})();
