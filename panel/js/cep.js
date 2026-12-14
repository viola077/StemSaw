'use strict';
// 最小 CEP 桥（自写，仅覆盖本面板用到的能力，不依赖 Adobe CSInterface）
window.SS_CEP = {
  evalScript: function (script, callback) {
    window.__adobe_cep__.evalScript(script, callback || function () {});
  },
  getSystemPath: function (type) {
    return window.__adobe_cep__.getSystemPath(type);
  },
  addEventListener: function (type, fn) {
    window.__adobe_cep__.addEventListener(type, fn);
  },
  removeEventListener: function (type, fn) {
    window.__adobe_cep__.removeEventListener(type, fn);
  }
};