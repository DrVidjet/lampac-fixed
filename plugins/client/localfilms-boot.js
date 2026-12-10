(function () {
  'use strict';

  // Регистрирует localfilms.js в «Расширениях» Lampa со статусом 0 (выключен),
  // затем убирает себя из списка, чтобы не путать пользователей.
  if (!window.Lampa || !Lampa.Plugins || !Lampa.Plugins.get) return;

  var BOOT_MARK = 'localfilms-boot.js';
  var src = (document.currentScript && document.currentScript.src) || '';
  var REAL_URL = src && src.indexOf(BOOT_MARK) !== -1
    ? src.replace(BOOT_MARK, 'localfilms.js')
    : location.origin + '/localfilms.js';

  var list = [];
  try {
    list = Lampa.Plugins.get() || [];
  } catch (e) {
    return;
  }

  var hasReal = false;
  var self = null;
  for (var i = 0; i < list.length; i++) {
    var p = list[i] || {};
    var url = String(p.url || '');
    if (url.indexOf('/localfilms.js') !== -1) hasReal = true;
    if (url.indexOf(BOOT_MARK) !== -1) self = p;
  }

  if (!hasReal) {
    Lampa.Plugins.add({
      url: REAL_URL,
      status: 0,
      name: 'Локальная медиатека',
      author: 'local'
    });
    Lampa.Plugins.save();
  }

  if (self) {
    Lampa.Plugins.remove(self);
    Lampa.Plugins.save();
  }
})();
