(function () {
  'use strict';

  function on() {
    try {
      if (!window.Lampa || !Lampa.Storage) return;
      var v = Lampa.Storage.get('torrserver_gts', null);
      if (v !== true && v !== 'true' && v !== 1) {
        Lampa.Storage.set('torrserver_gts', true);
      }
    } catch (e) {}
  }

  if (window.appready) on();
  else if (window.Lampa && Lampa.Listener) {
    Lampa.Listener.follow('app', function (e) {
      if (e && e.type === 'ready') on();
    });
  }
})();
