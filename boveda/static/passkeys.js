// Passkeys (WebAuthn) de la bóveda. Sin dependencias: el servidor (py_webauthn) manda las opciones en JSON con
// base64url y aquí se pasan a ArrayBuffer y de vuelta. El CSRF va en el cuerpo, como en los formularios.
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
    var r = c.response, salida = { id: c.id, rawId: aTexto(c.rawId), type: c.type,
      clientExtensionResults: c.getClientExtensionResults ? c.getClientExtensionResults() : {},
      authenticatorAttachment: c.authenticatorAttachment || undefined, response: {} };
    salida.response.clientDataJSON = aTexto(r.clientDataJSON);
    if (r.attestationObject) {
      salida.response.attestationObject = aTexto(r.attestationObject);
      if (r.getTransports) { salida.response.transports = r.getTransports(); }
    } else {
      salida.response.authenticatorData = aTexto(r.authenticatorData);
      salida.response.signature = aTexto(r.signature);
      if (r.userHandle) { salida.response.userHandle = aTexto(r.userHandle); }
    }
    return JSON.stringify(salida);
  }
  function mensaje(caja, texto) {
    var m = caja.querySelector("[data-passkey-mensaje]");
    if (m) { m.textContent = texto; }
  }
  function entrar(caja) {
    var csrf = caja.getAttribute("data-csrf");
    mensaje(caja, "Esperando a la passkey…");
    enviar(caja.getAttribute("data-opciones"), { _csrf: csrf }).then(leer).then(function (op) {
      op.challenge = aBuf(op.challenge);
      (op.allowCredentials || []).forEach(function (c) { c.id = aBuf(c.id); });
      return navigator.credentials.get({ publicKey: op });
    }).then(function (c) {
      return enviar(caja.getAttribute("data-enviar"), { _csrf: csrf, respuesta: credencial(c) });
    }).then(leer).then(function (d) {
      window.location.assign(d.ir);
    }).catch(function (e) { mensaje(caja, e.message || String(e)); });
  }
  function registrar(caja) {
    var csrf = caja.getAttribute("data-csrf");
    var actual = caja.querySelector("#pk-actual"), nombre = caja.querySelector("#pk-nombre");
    mensaje(caja, "Comprobando la contraseña…");
    enviar(caja.getAttribute("data-opciones"), { _csrf: csrf, actual: actual.value }).then(leer).then(function (op) {
      actual.value = "";
      mensaje(caja, "Esperando a la passkey…");
      op.challenge = aBuf(op.challenge);
      op.user.id = aBuf(op.user.id);
      (op.excludeCredentials || []).forEach(function (c) { c.id = aBuf(c.id); });
      return navigator.credentials.create({ publicKey: op });
    }).then(function (c) {
      return enviar(caja.getAttribute("data-enviar"), { _csrf: csrf, respuesta: credencial(c), nombre: nombre.value });
    }).then(leer).then(function (d) {
      window.location.assign(d.ir);
    }).catch(function (e) { mensaje(caja, e.message || String(e)); });
  }
  document.addEventListener("click", function (ev) {
    var b = ev.target && ev.target.closest && ev.target.closest("[data-passkey]");
    if (!b) { return; }
    var caja = b.closest("[data-opciones]");
    if (!window.PublicKeyCredential) { mensaje(caja, "Este navegador no admite passkeys."); return; }
    if (b.getAttribute("data-passkey") === "entrar") { entrar(caja); } else { registrar(caja); }
  });
}());
