// 0.9.2: passkeys de firma. Dar una de alta (navigator.credentials.create) y firmar un lote
// (navigator.credentials.get con el reto que da la bóveda: sha256 del lote). Sin dependencias.
(function () {
  "use strict";
  function aBuf(s) {
    s = s.replace(/-/g, "+").replace(/_/g, "/");
    while (s.length % 4) { s += "="; }
    var b = atob(s), u = new Uint8Array(b.length);
    for (var i = 0; i < b.length; i++) { u[i] = b.charCodeAt(i); }
    return u.buffer;
  }
  function aTexto(buf) {
    var u = new Uint8Array(buf), b = "";
    for (var i = 0; i < u.length; i++) { b += String.fromCharCode(u[i]); }
    return btoa(b).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }
  function enviar(url, campos) {
    var cuerpo = new URLSearchParams();
    Object.keys(campos).forEach(function (k) { cuerpo.append(k, campos[k]); });
    return fetch(url, { method: "POST", body: cuerpo, credentials: "same-origin",
                        headers: { "Accept": "application/json" } });
  }
  function leer(r) {
    return r.text().then(function (t) {
      var d = null;
      try { d = JSON.parse(t); } catch (e) { d = null; }
      if (!r.ok) { throw new Error((d && d.error) || ("Error " + r.status)); }
      return d;
    });
  }
  function credencial(c) {
    var r = c.response, s = { id: c.id, rawId: aTexto(c.rawId), type: c.type, response: {},
      clientExtensionResults: c.getClientExtensionResults ? c.getClientExtensionResults() : {} };
    s.response.clientDataJSON = aTexto(r.clientDataJSON);
    if (r.attestationObject) {
      s.response.attestationObject = aTexto(r.attestationObject);
    } else {
      s.response.authenticatorData = aTexto(r.authenticatorData);
      s.response.signature = aTexto(r.signature);
    }
    return JSON.stringify(s);
  }
  // Ir a la página que dice la bóveda. Si es esta misma con otro ancla, assign() solo movería la vista y no se
  // vería la passkey nueva: entonces se recarga.
  function ir(url) {
    var a = new URL(url, window.location.href);
    if (a.pathname === window.location.pathname && a.search === window.location.search) {
      window.location.hash = a.hash;
      window.location.reload();
    } else {
      window.location.assign(a.href);
    }
  }
  function mensaje(caja, texto) {
    var m = caja.querySelector("[data-firma-mensaje]");
    if (m) { m.textContent = texto; }
  }
  function registrar(caja) {
    var csrf = caja.getAttribute("data-csrf"), nombre = caja.querySelector("#firma-nombre");
    mensaje(caja, "Esperando a la passkey…");
    enviar(caja.getAttribute("data-opciones"), { _csrf: csrf }).then(leer).then(function (op) {
      op.challenge = aBuf(op.challenge);
      op.user.id = aBuf(op.user.id);
      (op.excludeCredentials || []).forEach(function (c) { c.id = aBuf(c.id); });
      return navigator.credentials.create({ publicKey: op });
    }).then(function (c) {
      return enviar(caja.getAttribute("data-enviar"), { _csrf: csrf, respuesta: credencial(c), nombre: nombre.value });
    }).then(leer).then(function (d) { ir(d.ir); })
      .catch(function (e) { mensaje(caja, e.message || String(e)); });
  }
  function firmar(caja) {
    var csrf = caja.getAttribute("data-csrf");
    mensaje(caja, "Esperando a la passkey…");
    enviar(caja.getAttribute("data-opciones"), { _csrf: csrf }).then(leer).then(function (op) {
      op.challenge = aBuf(op.challenge);
      (op.allowCredentials || []).forEach(function (c) { c.id = aBuf(c.id); });
      return navigator.credentials.get({ publicKey: op });
    }).then(function (c) {
      mensaje(caja, "Mandando lo firmado a cada máquina…");
      return enviar(caja.getAttribute("data-enviar"), { _csrf: csrf, respuesta: credencial(c) });
    }).then(leer).then(function (d) { ir(d.ir); })
      .catch(function (e) { mensaje(caja, e.message || String(e)); });
  }
  document.addEventListener("click", function (ev) {
    var b = ev.target && ev.target.closest && ev.target.closest("[data-firma]");
    if (!b) { return; }
    var caja = b.closest("[data-firma-registro], [data-firma-lote]");
    if (!caja) { return; }
    ev.preventDefault();
    if (b.getAttribute("data-firma") === "registrar") { registrar(caja); } else { firmar(caja); }
  });
}());
