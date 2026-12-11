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
      var sameHost = u.hostname === location.hostname;
      var isHls = /\.m3u8(\?|$)/i.test(u.pathname);
      var isMp4 = /\.mp4(\?|$)/i.test(u.pathname);
      if (!isTsStream && url.indexOf('/ts/') !== -1) return;
      if (!isTsStream && sameHost) return;
      if (!isTsStream && !isHls && !isMp4) return;
      var b64 = encode(url);
      if (!b64 || busy) return;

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
