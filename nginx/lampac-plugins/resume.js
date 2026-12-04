(function () {
  'use strict';

  if (!window.Lampa || !Lampa.Player || !Lampa.Player.listener) return;

  function enabledByUser() {
    try {
      if (!Lampa.Plugins || !Lampa.Plugins.get) return true;
      var list = Lampa.Plugins.get() || [];
      for (var i = 0; i < list.length; i++) {
        var p = list[i] || {};
        if (String(p.url || '').indexOf('resume.js') !== -1) return Number(p.status) === 1;
      }
    } catch (e) {}
    return true;
  }
  if (!enabledByUser()) return;

  var last = null;
  var hiddenAt = 0;
  var wasPlaying = false;
  var busy = false;
  var doneAt = 0;
  var wakeLock = null;

  function acquireWakeLock() {
    if (!navigator.wakeLock || wakeLock) return;
    navigator.wakeLock.request('screen').then(function (lock) {
      wakeLock = lock;
      lock.addEventListener('release', function () {
        if (wakeLock === lock) wakeLock = null;
      });
    }).catch(function () {});
  }

  function releaseWakeLock() {
    if (!wakeLock) return;
    try { wakeLock.release(); } catch (e) {}
    wakeLock = null;
  }

  Lampa.Player.listener.follow('start', function (data) {
    last = { data: data, time: 0, at: Date.now() };
    wasPlaying = true;
    acquireWakeLock();
  });

  Lampa.Player.listener.follow('timeupdate', function (e) {
    if (!last || !e) return;
    last.time = e.current || 0;
    last.at = Date.now();
  });

  Lampa.Player.listener.follow('play', acquireWakeLock);
  Lampa.Player.listener.follow('pause', releaseWakeLock);

  Lampa.Player.listener.follow('close', function () {
    wasPlaying = false;
    releaseWakeLock();
  });

  Lampa.Player.listener.follow('error', function () {
    wasPlaying = true;
    if (!hiddenAt) hiddenAt = Date.now();
    setTimeout(resume, 1500);
  });

  document.addEventListener('visibilitychange', function () {
    if (document.hidden) {
      hiddenAt = Date.now();
      wasPlaying = wasPlaying || !!(Lampa.Player.playdata && Lampa.Player.playdata());
      return;
    }
    if (hiddenAt && Date.now() - hiddenAt > 20000) setTimeout(resume, 1500);
  });

  function maybeResume() {
    if (hiddenAt && !document.hidden && Date.now() - hiddenAt > 20000) resume();
  }
  document.addEventListener('keydown', maybeResume, true);
  window.addEventListener('focus', maybeResume);
  setInterval(maybeResume, 20000);

  function online(callback) {
    var started = Date.now();
    (function attempt() {
      var x = new XMLHttpRequest();
      x.open('GET', location.origin + '/localfilms/health?ping=' + Date.now(), true);
      x.timeout = 5000;
      x.onload = function () { callback(true); };
      x.onerror = x.ontimeout = function () {
        if (Date.now() - started < 180000) setTimeout(attempt, 3000);
        else callback(false);
      };
      x.send();
    })();
  }

  function seekInternal(time) {
    var tries = 0;
    var timer = setInterval(function () {
      var v = document.querySelector('.player video') || document.querySelector('video');
      if (v && v.readyState >= 1) {
        clearInterval(timer);
        try {
          if (time > 1 && Math.abs(v.currentTime - time) > 5) v.currentTime = time;
          var p = v.play();
          if (p && p.catch) p.catch(function () {});
        } catch (e) {}
      }
      if (++tries > 20) clearInterval(timer);
    }, 1000);
  }

  function resume() {
    if (busy || !wasPlaying) return;
    if (doneAt && Date.now() - doneAt < 45000) return;
    busy = true;

    online(function (ok) {
      if (!ok) { busy = false; return; }

      var v = document.querySelector('.player video') || document.querySelector('video');
      if (v && !v.paused && v.readyState >= 2 && !v.error) {
        wasPlaying = false;
        busy = false;
        return;
      }

      var data = last && last.data;
      var time = (last && last.time) || 0;
      if (!data) { busy = false; return; }

      if (data.timeline && time > 1) data.timeline.time = time;

      // Плеер открыт (даже в состоянии ошибки) — перезапускаем поток
      // штатным play без close: close в состоянии error не срабатывает.
      try { Lampa.Player.play(data); } catch (e) {}
      seekInternal(time);
      doneAt = Date.now();
      busy = false;
      Lampa.Noty.show('Продолжаю просмотр', { time: 3000 });
    });
  }
})();
