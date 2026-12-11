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
        } catch (err) {}
        busy = false;
      }, 10);
    } catch (err) {
      busy = false;
    }
  });
})();
