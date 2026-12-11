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
      var url = e.data.url;
      if (url.indexOf('/hlsx/') !== -1) return;
      var isTsStream = url.indexOf('/ts/stream') !== -1;
      var u = null;
      try { u = new URL(url, location.href); } catch (err) { return; }
      var isMp4 = /\.mp4(\?|$)/i.test(u.pathname);
      if (!isTsStream && url.indexOf('/ts/') !== -1) return;
      // mp4-источники (часто без CORS или с credentials) проксируем байтами.
      if (!isTsStream && !isMp4) {
        if (u.hostname === location.hostname) return;
        if (!/\.m3u8(\?|$)/i.test(u.pathname)) return;
      }
      var b64 = encode(url);
      if (!b64 || busy) return;

      busy = true;
      e.abort();

      setTimeout(function () {
        try {
          Lampa.Player.close();
          var data = Object.assign({}, e.data);
          data.url_orig = url;
          data.url = isMp4 ? (BASE + '/raw?url=' + encodeURIComponent(b64))
                           : (BASE + '/play?url=' + encodeURIComponent(b64));
          data.hls_type = isMp4 ? 'native' : 'hlsjs';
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
