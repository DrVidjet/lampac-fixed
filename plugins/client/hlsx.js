(function () {
  if (!window.Lampa || !Lampa.Player || !Lampa.Player.listener) return;

  var BASE = location.origin + '/hlsx';
  var enabled = false;
  try {
    var probe = new XMLHttpRequest();
    probe.open('GET', BASE + '/health', false);
    probe.send();
    enabled = probe.status === 200;
  } catch (e) { enabled = false; }
  if (!enabled) return;

  var busy = false;

  function encode(u) {
    try { return btoa(unescape(encodeURIComponent(u))); } catch (e) { return ''; }
  }

  // ---------------------------------------------------------------------------
  // Прогресс транскода: позицию берём из ffmpeg (-progress), длительность — из
  // ffprobe. Пока плеер открыт, опрос /status заодно держит транскод живым на
  // паузе; при закрытии плеера зовём /stop, чтобы ffmpeg не висел вхолостую.
  var active = null;
  var durations = {};

  function fetchDuration(origUrl, cb) {
    if (durations[origUrl] !== undefined) return cb(durations[origUrl]);
    var b = encode(origUrl);
    if (!b) return cb(0);
    fetch(BASE + '/duration?url=' + encodeURIComponent(b), { cache: 'no-store' })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        durations[origUrl] = (j && j.duration > 0) ? j.duration : 0;
        cb(durations[origUrl]);
      })
      .catch(function () { cb(0); });
  }

  function currentPlayhead() {
    var v = document.querySelector('video');
    if (!v || !isFinite(v.currentTime)) return -1;
    return v.currentTime;
  }

  function applyProgress(state, position) {
    var tl = state.timeline;
    var duration = state.duration;
    if (!tl || !(duration > 0)) return;
    var playhead = currentPlayhead();
    var pos = position;
    if (playhead > 0) pos = playhead;             // реальная позиция плеера важнее
    pos = Math.min(pos, playhead > 0 ? playhead + 5 : position);  // ffmpeg уходит вперёд
    if (!(pos > 0)) return;
    var percent = Math.max(1, Math.min(100, Math.round(pos / duration * 100)));
    if (percent === state.percent) return;
    state.percent = percent;
    tl.duration = Math.round(duration);
    tl.time = Math.round(pos);
    tl.percent = percent;
    try { if (Lampa.Timeline && Lampa.Timeline.update) Lampa.Timeline.update(tl); } catch (e) {}
  }

  function stopTracking() {
    var st = active;
    active = null;
    if (!st) return;
    if (st.timer) clearInterval(st.timer);
    try {
      var b = encode(st.url);
      if (b) fetch(BASE + '/stop?url=' + encodeURIComponent(b), { cache: 'no-store' }).catch(function () {});
    } catch (e) {}
  }

  function trackTranscode(origUrl, timeline) {
    var b = encode(origUrl);
    if (!b) return;
    stopTracking();
    var state = { url: origUrl, b64: b, timeline: timeline || null, duration: 0, percent: -1, timer: 0 };
    active = state;
    fetchDuration(origUrl, function (d) { state.duration = d; });
    state.timer = setInterval(function () {
      if (active !== state) return;
      fetch(BASE + '/status?url=' + encodeURIComponent(state.b64), { cache: 'no-store' })
        .then(function (r) { return r.json(); })
        .then(function (j) {
          if (!j || active !== state) return;
          if (!(j.position > 0)) return;
          if (state.duration > 0) return applyProgress(state, j.position);
          fetchDuration(origUrl, function (d) {
            state.duration = d;
            if (d > 0) applyProgress(state, j.position);
          });
        })
        .catch(function () {});
    }, 5000);
  }

  if (Lampa.Player.listener) {
    Lampa.Player.listener.follow('close', function () { stopTracking(); });
    Lampa.Player.listener.follow('destroy', function () { stopTracking(); });
  }

  // HLS-транскод отдаёт растущий плейлист (live), поэтому video.duration =
  // Infinity и Lampa пишет «Осталось Infinity ч.». Спрашиваем реальную
  // длительность у сервера и подставляем её в элемент.
  function applyDuration(origUrl) {
    var tries = 0;
    var timer = setInterval(function () {
      tries++;
      var v = document.querySelector('video');
      if (!v) {
        if (tries > 60) clearInterval(timer);
        return;
      }
      if (typeof v.duration === 'number' && isFinite(v.duration) && v.duration > 0) {
        clearInterval(timer);
        return;
      }
      if (v.duration !== Infinity && !isNaN(v.duration)) {
        if (tries > 60) clearInterval(timer);
        return;
      }
      var b = encode(origUrl);
      if (!b) { clearInterval(timer); return; }
      clearInterval(timer);
      fetch(BASE + '/duration?url=' + encodeURIComponent(b), { cache: 'no-store' })
        .then(function (r) { return r.json(); })
        .then(function (j) {
          if (!j || !(j.duration > 0)) return;
          try {
            Object.defineProperty(v, 'duration', {
              configurable: true,
              get: function () { return j.duration; },
            });
            if (typeof v._lp_duration_fix === 'undefined') v._lp_duration_fix = j.duration;
          } catch (e2) {}
        })
        .catch(function () {});
    }, 700);
  }

  Lampa.Player.listener.follow('create', function (e) {
    try {
      if (!e || !e.data || !e.data.url) return;
      var inRoom = false;
      try {
        var wt = window.WatchTogether;
        if (wt && typeof wt.state === 'function') {
          var st = wt.state();
          inRoom = !!(st && st.inRoom);
        }
      } catch (errWT) {}

      var url = e.data.url;
      if (url.indexOf('/hlsx/') !== -1) return;
      // Плейлист /gst/<id>/master.m3u8 уже транскодируется модулем GStreamer в
      // lampac; второй транскод поверх него не нужен, а такая задача живёт ~1 мин
      // без heartbeat от клиента и отдаёт 404 — плеер получает 502.
      if (url.indexOf('/gst/') !== -1) return;
      var isTsStream = url.indexOf('/ts/stream') !== -1;
      if (!isTsStream && url.indexOf('/ts/') !== -1) return;
      if (!isTsStream && !/\.m3u8(\?|$)/i.test(url)) return;
      var b64 = encode(url);
      if (!b64) return;

      // В комнате не перезапускаем плеер (рвёт синхронизацию lparty):
      // на Android поток играет нативно — не трогаем; в браузере подменяем
      // URL на месте, чтобы и комната, и транскод работали.
      if (inRoom) {
        if (/android/i.test(navigator.userAgent)) return;
        e.data.url = BASE + '/play?url=' + encodeURIComponent(b64);
        e.data.hls_type = 'hlsjs';
        applyDuration(url);
        trackTranscode(url, e.data.timeline);
        return;
      }

      if (busy) return;
      busy = true;
      e.abort();

      setTimeout(function () {
        try {
          Lampa.Player.close();
          var data = Object.assign({}, e.data);
          data.url_orig = url;
          data.url = BASE + '/play?url=' + encodeURIComponent(b64);
          data.hls_type = 'hlsjs';
          data.hls_manifest_timeout = 120000;
          Lampa.Player.play(data);
          applyDuration(url);
          trackTranscode(url, data.timeline);
        } catch (err) {}
        busy = false;
      }, 10);
    } catch (err) {
      busy = false;
    }
  });
})();
