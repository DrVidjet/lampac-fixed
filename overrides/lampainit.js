(function() {
  'use strict';

  window.lampac_version = { major: 0, minor: 0 };

  //localStorage.setItem('cub_mirrors', '["mirror-kurwa.men"]');
  
  window.lampa_settings = window.lampa_settings || {};
  window.lampa_settings.torrents_use = true;    // Показывать кнопку торрентов
  window.lampa_settings.demo = false;           // demo off
  window.lampa_settings.read_only = false;      // Режим только для чтения, без кнопок онлайн и расширений
  window.lampa_settings.socket_use = true;      // cub - Использовать сокеты для синхронизации данных
  window.lampa_settings.socket_url = undefined; // cub - Адрес сокета, по умолчанию лампа берет адреса из манифеста
  window.lampa_settings.socket_methods = true;  // cub - Обрабатывать сообщения сокетов
  window.lampa_settings.account_use = true;   // cub - Использовать аккаунты
  window.lampa_settings.account_sync = true;  // cub - Синхронизировать закладки, таймкоды и прочее
  window.lampa_settings.plugins_store = true; // cub магазин расширений
  window.lampa_settings.feed = true;          // cub лента
  window.lampa_settings.iptv = false;         // Является ли приложение IPTV
  window.lampa_settings.white_use = false;    // Белая и пушистая лампа, для одобрения модерации
  window.lampa_settings.push_state = true;    // адрес в url /?card=1241982&media=movie 
  window.lampa_settings.lang_use = true;      // Подключить другие языки интерфейса, по умолчанию только русский и английский
  window.lampa_settings.plugins_use = true;   // Разрешить установку плагинов и расширений
  window.lampa_settings.dcma = false;         // Добавить список блокировки карточек, пример: [{"id":3566556,"cat":"movie"},...]
  window.lampa_settings.services = true;      // Различные сервисы cub в приложении
  window.lampa_settings.youtube = true;       // Подключить YouTube API
  window.lampa_settings.geo = true;           // Определять гео по IP, иначе будет RU
  window.lampa_settings.mirrors = true;       // Использовать поиск зеркал

  window.lampa_settings.disable_features = window.lampa_settings.disable_features || {};
  window.lampa_settings.disable_features.dmca = true;           // шлет нахер правообладателей - on
  window.lampa_settings.disable_features.ads = true;            // Вспомогатиленые сервисы на подписку према
  window.lampa_settings.disable_features.reactions = false;     // cub реакции
  window.lampa_settings.disable_features.discuss = false;       // cub комментарии
  window.lampa_settings.disable_features.ai = false;            // cub AI-поиск
  window.lampa_settings.disable_features.install_proxy = false; // cub tmdb proxy
  window.lampa_settings.disable_features.subscribe = false;     // cub подписки
  window.lampa_settings.disable_features.blacklist = false;     // Черный список плагинов
  window.lampa_settings.disable_features.persons = false;       // Подписка на актеров
  window.lampa_settings.disable_features.trailers = false;      // Трейлеры
  window.lampa_settings.disable_features.lgbt = true;           // Разрешить ЛГБТ контент

  window.lampa_settings.developer = window.lampa_settings.developer || {};
  
  
  {lampainit-invc}

  var timer = setInterval(function() {
    if (typeof Lampa !== 'undefined') {
      clearInterval(timer);
	  
      if (lampainit_invc)
        lampainit_invc.appload();

      if ({btn_priority_forced})
        Lampa.Storage.set('full_btn_priority', '{full_btn_priority_hash}');

      var unic_id = Lampa.Storage.get('lampac_unic_id', '');
      if (!unic_id) {
        unic_id = Lampa.Utils.uid(8).toLowerCase();
        Lampa.Storage.set('lampac_unic_id', unic_id);
      }

      Lampa.Utils.putScriptAsync(["{localhost}/privateinit.js?account_email=" + encodeURIComponent(Lampa.Storage.get('account_email', '')) + "&uid=" + encodeURIComponent(Lampa.Storage.get('lampac_unic_id', ''))], function() {});

      if (window.appready) {
        start();
      }
      else {
        Lampa.Listener.follow('app', function(e) {
          if (e.type == 'ready') {
            start();
          }
        });
      }

	  {pirate_store}
    }
  }, 200);

  function pluginBaseName(url) {
    if (!url) return null;
    var tokenized = url.match(/\/([a-z0-9_-]+)\/js\//i);
    if (tokenized) return tokenized[1].toLowerCase();
    var nested = url.match(/\/([a-z0-9_-]+)\/([a-z0-9_-]+)\.js(\?|$)/i);
    if (nested) return nested[2].toLowerCase();
    var flat = url.match(/\/([a-z0-9_-]+)\.js(\?|$)/i);
    if (flat) return flat[1].toLowerCase();
    return null;
  }

  function hasPluginFamily(installed, baseName) {
    return installed.some(function (p) {
      return pluginBaseName(p.url) === baseName;
    });
  }

  var syncOrchestratorChildren = { bookmark: true, timecode: true };

  function shouldSkipPlugin(plugin, installed) {
    if (installed.some(function (p) { return p.url == plugin.url; }))
      return true;

    var base = pluginBaseName(plugin.url);
    if (!base) return false;

    if (hasPluginFamily(installed, base))
      return true;

    if (syncOrchestratorChildren[base] && hasPluginFamily(installed, 'sync'))
      return true;

    return false;
  }

  function cleanupFamilyDuplicates(plugins) {
    if (typeof Lampa.Plugins.remove !== 'function')
      return plugins;

    var byBase = {};
    plugins.forEach(function (p) {
      var base = pluginBaseName(p.url);
      if (!base) return;
      if (!byBase[base]) byBase[base] = [];
      byBase[base].push(p);
    });

    var changed = false;
    Object.keys(byBase).forEach(function (base) {
      var group = byBase[base];
      var hasTokenized = group.some(function (p) { return /\/js\//.test(p.url); });
      if (!hasTokenized) return;
      group.forEach(function (p) {
        if (/\/js\//.test(p.url)) return;
        if (!/\.js(\?|$)/.test(p.url)) return;
        Lampa.Plugins.remove(p.url);
        changed = true;
      });
    });

    if (changed)
      Lampa.Plugins.save();

    return Lampa.Plugins.get();
  }

  function start() {
    {deny}
	
    if (lampainit_invc) lampainit_invc.appready();
    var first_initiale = !Lampa.Storage.get('lampac_initiale', 'false');

    if (first_initiale) {
      Lampa.Storage.set('lampac_initiale', 'true');
      Lampa.Storage.set('source', 'cub');
      Lampa.Storage.set('video_quality_default', '2160');
      Lampa.Storage.set('full_btn_priority', '{full_btn_priority_hash}');
      Lampa.Storage.set('proxy_tmdb', '{country}' == 'RU');
      Lampa.Storage.set('poster_size', 'w300');

      Lampa.Storage.set('parser_use', 'true');
      Lampa.Storage.set('jackett_url', '{jachost}');
      Lampa.Storage.set('jackett_key', '1');
      Lampa.Storage.set('parser_torrent_type', 'jackett');
    }

    // А плагины — каждый запуск: восстановление бэкапа из облака перезаписывает список целиком,
    // и раньше флаг запрещал переустановку, то есть сервер исчезал для клиента навсегда.
    // Добавляется только отсутствующее, так что повторный проход ничего не дублирует.
    var plugins = Lampa.Plugins.get();
    plugins = cleanupFamilyDuplicates(plugins);

    var plugins_add = {initiale};

    var plugins_push = [];

    plugins_add.forEach(function(plugin) {
      if (shouldSkipPlugin(plugin, plugins))
        return;

      Lampa.Plugins.add(plugin);
      Lampa.Plugins.save();

      plugins_push.push(plugin.url);
      plugins.push(plugin);
    });

    if (plugins_push.length) Lampa.Utils.putScript(plugins_push, function() {}, function() {}, function() {}, true);
	
    if (lampainit_invc && first_initiale)
      lampainit_invc.first_initiale();

  }
})();
(function () {
  'use strict';

  if (window.__rutubeTrailers) return;
  window.__rutubeTrailers = true;

  function origin() {
    return window.location.protocol + '//' + window.location.host;
  }

  function httpGet(url, ok, fail, asText) {
    var xhr = new XMLHttpRequest();
    xhr.open('GET', url, true);
    xhr.setRequestHeader('Accept', asText ? '*/*' : 'application/json');
    xhr.timeout = 20000;
    xhr.onreadystatechange = function () {
      if (xhr.readyState !== 4) return;
      if (xhr.status >= 200 && xhr.status < 300) {
        try { ok(asText ? xhr.responseText : JSON.parse(xhr.responseText)); }
        catch (e) { fail(e); }
      } else {
        fail(xhr.status);
      }
    };
    xhr.onerror = function () { fail('network'); };
    xhr.ontimeout = function () { fail('timeout'); };
    xhr.send();
  }

  function proxiedMaster(master) {
    var u = new URL(master);
    return origin() + '/rutube-master' + u.pathname + (u.search || '');
  }

  function proxiedMedia(media) {
    var u = new URL(media);
    return origin() + '/rutube-hls/' + u.host + u.pathname + (u.search || '');
  }

  function bestStream(text) {
    var lines = String(text || '').split(/\r?\n/);
    var bw = -1, best = null, bestBw = -1;
    for (var i = 0; i < lines.length; i++) {
      var line = lines[i].trim();
      if (line.indexOf('#EXT-X-STREAM-INF') === 0) {
        var m = line.match(/BANDWIDTH=(\d+)/);
        bw = m ? parseInt(m[1], 10) : -1;
      } else if (/^https?:\/\//.test(line)) {
        if (bw >= bestBw) { bestBw = bw; best = line; }
      }
    }
    return best;
  }

  function iframeFallback(id) {
    var url = 'https://rutube.ru/play/embed/' + encodeURIComponent(id) + '?autoplay=1';
    var html = $(
      '<div>' +
        '<div style="position:relative;width:100%;height:70vh;background:#000">' +
          '<iframe src="' + url + '" style="position:absolute;top:0;left:0;width:100%;height:100%;border:0" allow="autoplay; fullscreen; encrypted-media; picture-in-picture" allowfullscreen frameborder="0"></iframe>' +
        '</div>' +
        '<div style="padding:10px 4px"><a href="' + url + '" target="_blank" style="color:#7fb2ff">Открыть в браузере</a></div>' +
      '</div>'
    );
    Lampa.Modal.open({
      title: 'Трейлер RuTube',
      html: html,
      size: 'full',
      scroll: { nopadding: true },
      onBack: function () { Lampa.Modal.close(); }
    });
  }

  function playTrailer(id, title) {
    httpGet(origin() + '/rutube-api/play/options/' + encodeURIComponent(id) + '/?no_404=true', function (opts) {
      var master = (opts.video_balancer || {}).m3u8;
      if (!master) return iframeFallback(id);
      httpGet(proxiedMaster(master), function (text) {
        var media = bestStream(text);
        if (!media) return iframeFallback(id);
        var url = proxiedMedia(media);
        try {
          Lampa.Player.play({ url: url, title: title || 'Трейлер RuTube', youtube: false });
        } catch (e) {
          iframeFallback(id);
        }
      }, function () { iframeFallback(id); }, true);
    }, function () { iframeFallback(id); }, false);
  }

  function showList(title, year) {
    var query = title + (year ? ' ' + year : '') + ' трейлер';
    httpGet(origin() + '/rutube-api/search/video/?query=' + encodeURIComponent(query), function (json) {
      var raw = (json && json.results) || [];
      var seen = {};
      var items = [];
      for (var i = 0; i < raw.length && items.length < 15; i++) {
        var r = raw[i];
        if (!r || !r.id || seen[r.id] || r.is_hidden || r.is_deleted || r.is_locked) continue;
        seen[r.id] = 1;
        var author = r.author && r.author.name ? r.author.name : '';
        var dur = r.duration ? (Math.floor(r.duration / 60) + ':' + ('0' + (r.duration % 60)).slice(-2)) : '';
        items.push({
          title: r.title,
          subtitle: (author ? author + ' · ' : '') + dur,
          rutube_id: r.id,
          template: 'selectbox_icon',
          icon: r.thumbnail_url ? '<img class="size-youtube" src="' + r.thumbnail_url + '">' : '',
          thumbnail: r.thumbnail_url || ''
        });
      }
      if (!items.length) {
        Lampa.Noty.show('Трейлеры RuTube не найдены');
        return;
      }
      Lampa.Select.show({
        title: 'RuTube — трейлеры',
        items: items,
        onSelect: function (a) {
          try { if (Lampa.Select && Lampa.Select.hide) Lampa.Select.hide(); } catch (e) {}
          playTrailer(a.rutube_id, a.title);
        },
        onBack: function () { Lampa.Controller.toggle('full_start'); }
      });
    }, function () {
      Lampa.Noty.show('RuTube: ошибка поиска');
    }, false);
  }

  function movieInfo(data) {
    if (!data || !data.movie) return null;
    var m = data.movie;
    var title = m.title || m.name || m.original_title || m.original_name;
    if (!title) return null;
    var date = m.release_date || m.first_air_date || '';
    return { title: title, year: date ? String(date).substring(0, 4) : '' };
  }

  function patchSelect() {
    if (!window.Lampa || !Lampa.Select || !Lampa.Select.show) return false;
    if (Lampa.Select.show.__rutubePatched) return true;
    var orig = Lampa.Select.show;
    Lampa.Select.show = function (opts) {
      try {
        if (opts && typeof opts.title === 'string' && opts.title.indexOf('YouTube') === 0 && window.__rutubeCurrent) {
          showList(window.__rutubeCurrent.title, window.__rutubeCurrent.year);
          return;
        }
      } catch (e) {}
      return orig.apply(this, arguments);
    };
    Lampa.Select.show.__rutubePatched = true;
    return true;
  }

  function hook(body, data) {
    var info = movieInfo(data);
    if (!info) return;
    var handler = function () { showList(info.title, info.year); };

    if (body && body.find) {
      var existing = body.find('.view--trailer');
      if (existing.length) {
        existing.off('hover:enter').on('hover:enter', handler);
      } else {
        var buttons = body.find('.full-start-new__buttons');
        if (!buttons.length) buttons = body.find('.full-start__buttons');
        if (buttons.length) {
          var btn = buttons.find('.button--rutube');
          if (!btn.length) {
            btn = $('<div class="full-start__button selector button--rutube"><svg><use xlink:href="#sprite-trailer"></use></svg><span>Трейлеры RuTube</span></div>');
            btn.on('hover:enter', handler);
            buttons.append(btn);
            try { Lampa.Controller.collectionSet(body); } catch (e) {}
          } else {
            btn.off('hover:enter').on('hover:enter', handler);
          }
        }
      }
    }
    patchSelect();
  }

  function attach(e) {
    if (!e) return;
    if (e.type === 'complite') {
      var info = movieInfo(e.data);
      if (info) window.__rutubeCurrent = info;
      var body = (e.body && e.body.length) ? e.body : null;
      if (!body && e.object && e.object.activity) {
        try { body = e.object.activity.render(); } catch (err) { body = null; }
      }
      hook(body, e.data);
    } else if (e.type === 'build' && e.item && e.item.html) {
      hook(e.item.html, e.data);
    }
  }

  function bind() {
    if (!window.Lampa || !Lampa.Listener || !Lampa.Listener.follow) return false;
    Lampa.Listener.follow('full', attach);
    patchSelect();
    return true;
  }

  if (!bind()) {
    var timer = setInterval(function () {
      if (bind()) clearInterval(timer);
    }, 300);
  }
  setTimeout(function () { patchSelect(); }, 1500);
})();

(function () {
  'use strict';
  if (window.__lampaClickRescue) return;
  window.__lampaClickRescue = true;

  function mouseMode() {
    try {
      if (!navigator.maxTouchPoints) return true;
      return window.Lampa && Lampa.Storage && Lampa.Storage.field('navigation_type') === 'mouse';
    } catch (e) { return true; }
  }

  function rescue(e) {
    if (!mouseMode() || e.button !== 0 || e.defaultPrevented) return;
    var t = e.target;
    if (!t || !t.closest) return;
    if (t.closest('.selector, .modal, .layer, .settings, .selectbox, input, textarea, select, a, .scroll__bar, .scrollbar')) return;

    var best = null, bestArea = 1e12;
    var list = document.querySelectorAll('.selector');
    for (var i = 0; i < list.length; i++) {
      var el = list[i];
      if (!el.trigger_click) continue;
      var r = el.getBoundingClientRect();
      if (r.width <= 0 || r.height <= 0) continue;
      if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) continue;
      var area = r.width * r.height;
      if (area < bestArea) { bestArea = area; best = el; }
    }
    if (!best || best.closest('.modal, .layer')) return;
    e.preventDefault();
    e.stopPropagation();
    best.trigger_click(e);
  }

  document.addEventListener('click', rescue, true);
})();

(function () {
  'use strict';
  if (window.__lampaPlatformFix) return;
  window.__lampaPlatformFix = true;
  var tries = 0;
  var timer = setInterval(function () {
    tries++;
    try {
      if (window.Lampa && Lampa.Storage) {
        var p = Lampa.Storage.get('platform', '');
        if (!p || p === 'noname') Lampa.Storage.set('platform', 'browser');
      }
    } catch (e) {}
    if (tries >= 40) clearInterval(timer);
  }, 500);
})();
