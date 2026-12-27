/* AudioMixing 公开 API v1 的轻量 JS SDK（给第三方/自定义 UI 用，不依赖内置页面）。
 *
 * 用法：
 *   <script src="/ui/audiomixing-sdk.js"></script>
 *   <script>
 *     const status = await AudioMixing.status();
 *     await AudioMixing.setMultout({ devices: [...] });
 *   </script>
 *
 * 跳过 JWT/跨域：默认同源；局域网/远程调用时用 AudioMixing.configure({ token: "..." })
 * 或 X-AudioMixing-Token 头；所有方法返回解包后的 data，失败抛 Error（带 .code/.status）。
 */
(function (global) {
  'use strict';

  var BASE = '/api/v1';
  var TOKEN = '';

  function headers(extra) {
    var out = Object.assign({ 'Content-Type': 'application/json' }, extra || {});
    if (TOKEN) out['X-AudioMixing-Token'] = TOKEN;
    return out;
  }

  async function request(method, path, body, options) {
    var opts = options || {};
    var init = { method: method, headers: headers(opts.headers), credentials: 'same-origin' };
    if (body !== undefined && method !== 'GET' && method !== 'HEAD') {
      init.body = JSON.stringify(body);
    }
    var response;
    try {
      response = await fetch(BASE + path, init);
    } catch (err) {
      var net = new Error('无法连接 AudioMixing：' + (err && err.message ? err.message : err));
      net.code = 'network_error';
      net.status = 0;
      throw net;
    }
    var payload = null;
    try { payload = await response.json(); } catch (_e) { payload = null; }
    if (!response.ok || !payload || payload.ok !== true) {
      var errInfo = payload && payload.error ? payload.error : {};
      var error = new Error(errInfo.message || ('HTTP ' + response.status));
      error.code = errInfo.code || 'http_error';
      error.status = response.status;
      throw error;
    }
    return payload.data;
  }

  function get(path, query) {
    var qs = '';
    if (query) {
      var parts = [];
      Object.keys(query).forEach(function (key) {
        var value = query[key];
        if (value === undefined || value === null) return;
        parts.push(encodeURIComponent(key) + '=' + encodeURIComponent(String(value)));
      });
      qs = parts.length ? '?' + parts.join('&') : '';
    }
    return request('GET', path + qs);
  }

  var AudioMixing = {
    version: 1,
    configure: function (options) {
      var opts = options || {};
      if (Object.prototype.hasOwnProperty.call(opts, 'token')) TOKEN = String(opts.token || '');
      if (opts.base) BASE = String(opts.base).replace(/\/$/, '');
      return AudioMixing;
    },
    request: request,
    health: function () { return get('/health'); },
    capabilities: function () { return get('/capabilities'); },
    status: function () { return get('/status'); },
    devices: function (refresh) { return get('/devices', refresh ? { refresh: 1 } : null); },
    peers: function () { return get('/peers'); },
    routes: function () { return get('/routes'); },
    setRoutes: function (routes, options) {
      return request('PUT', '/routes', Object.assign({ routes: routes }, options || {}));
    },
    addRoute: function (route) { return request('POST', '/routes/add', { route: route }); },
    updateRoute: function (route) { return request('POST', '/routes/update', route); },
    deleteRoute: function (route) { return request('POST', '/routes/delete', route); },
    settings: function () { return get('/settings'); },
    setSettings: function (patch) { return request('PATCH', '/settings', patch); },
    theme: function () { return get('/theme'); },
    setTheme: function (theme) { return request('PUT', '/theme', theme); },
    multout: function (refresh) { return get('/multout', refresh ? { refresh: 1 } : null); },
    setMultout: function (payload) { return request('PUT', '/multout', payload); },
    mix: function (payload) { return request('POST', '/mix', payload); },
    recover: function () { return request('POST', '/audio/recover', {}); },
    zone: function () { return get('/zone'); },
    zoneAction: function (payload) { return request('POST', '/zone', payload); },
    broadcast: function () { return get('/broadcast'); },
    setBroadcast: function (payload) { return request('POST', '/broadcast', payload); },
    logs: function () { return get('/logs'); },
    streams: function () { return get('/streams'); },
    app: function () { return get('/app'); },
    mic: function () { return get('/mic'); },
    micGain: function (name, gain) { return request('POST', '/mic/gain', { name: name, gain: gain }); },
    micMute: function (name, muted) { return request('POST', '/mic/mute', { name: name, muted: !!muted }); },
    micRevoke: function (name) { return request('POST', '/mic/revoke', { name: name }); },
    net: function () { return get('/net'); },
    monitor: function () { return get('/monitor'); },
    monitorDisconnect: function (kind, id) {
      return request('POST', '/monitor/disconnect', { kind: kind, id: id || '' });
    },
    diagnose: function () { return get('/diagnose'); },
    guide: function () { return get('/guide'); },
    fixGuide: function (payload) { return request('POST', '/guide/fix', payload || {}); },
    netcheck: function () { return get('/netcheck'); },
    automations: function () { return get('/automations'); },
    setAutomations: function (payload) { return request('POST', '/automations', payload); },
    runAutomations: function (payload) { return request('POST', '/automations/run', payload || {}); },
    bluetooth: function () { return get('/bluetooth'); },
    bluetoothConnect: function (id) { return request('POST', '/bluetooth/connect', { id: id }); },
    bluetoothDisconnect: function (id) { return request('POST', '/bluetooth/disconnect', { id: id }); },
    report: function () { return request('POST', '/report', {}); },
    rotateToken: function () { return request('POST', '/token/rotate', {}); },
    skins: function () { return get('/skins'); },
    activateSkin: function (id) { return request('PUT', '/skins/active', { active: id || '' }); },
    subscribeStatus: function (callback, intervalMs) {
      var ms = Math.max(250, Number(intervalMs) || 1000);
      var stopped = false;
      var timer = null;
      function tick() {
        if (stopped) return;
        Promise.resolve().then(function () { return AudioMixing.status(); }).then(function (data) {
          if (!stopped && typeof callback === 'function') callback(null, data);
        }).catch(function (err) {
          if (!stopped && typeof callback === 'function') callback(err, null);
        }).then(function () {
          if (!stopped) timer = setTimeout(tick, ms);
        });
      }
      tick();
      return {
        stop: function () {
          stopped = true;
          if (timer) clearTimeout(timer);
        }
      };
    }
  };

  global.AudioMixing = AudioMixing;
  if (typeof module !== 'undefined' && module.exports) module.exports = AudioMixing;
})(typeof window !== 'undefined' ? window : globalThis);
