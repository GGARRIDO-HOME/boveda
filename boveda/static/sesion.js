// 0.7.5: el aviso de inactividad, como en los bancos. Solo se carga con la sesión desbloqueada (base.html).
// El servidor manda: la sesión caduca allí a los BOVEDA_SESION_MIN minutos sin uso y un hilo borra la identidad. Esto
// solo le cuenta el uso que él no ve (leer, escribir en un formulario, mover el ratón) y avisa antes del bloqueo.
// Sin JS no hay aviso, y la sesión caduca igual que antes, a los minutos sin peticiones.
(function () {
  "use strict";
  var v = document.getElementById("sesion-vigia");
  var d = document.getElementById("sesion-aviso");
  if (!v || !d || typeof d.showModal !== "function" || !window.fetch) { return; }

  var PING_CADA = 60000;                     // como mucho un aviso de uso al servidor por minuto
  var aviso = parseInt(v.getAttribute("data-aviso"), 10) || 120;
  var fin = Date.now() + (parseInt(v.getAttribute("data-quedan"), 10) || 0) * 1000;
  var tope = v.getAttribute("data-tope") === "1";
  var ultimoPing = Date.now();               // la página que se acaba de pedir ya la alargó
  var preguntando = false, topeVisto = false, terminada = false;
  var cuenta = document.getElementById("sesion-cuenta");
  var textoTope = document.getElementById("sesion-aviso-tope");
  var seguir = document.getElementById("sesion-seguir");

  function pedir(url, metodo) {
    var op = { method: metodo, credentials: "same-origin", headers: { "Accept": "application/json" } };
    if (metodo === "POST") {
      var f = new FormData();
      f.append("_csrf", v.getAttribute("data-csrf"));
      op.body = f;
    }
    preguntando = true;
    return fetch(url, op)
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (j) { preguntando = false; if (j) { actualizar(j); } return j; },
            function () { preguntando = false; return null; });
  }

  function actualizar(j) {
    if (!j.desbloqueada) { bloqueada(); return; }
    fin = Date.now() + j.quedan * 1000;
    tope = !!j.tope;
    if (j.quedan > aviso && d.open) { d.close(); }
  }

  function bloqueada() {
    if (terminada) { return; }
    terminada = true;
    var ruta = location.pathname;
    location.href = v.getAttribute("data-desbloquear") + "?siguiente=" + encodeURIComponent(ruta);
  }

  function formato(s) {
    var m = Math.floor(s / 60), r = s % 60;
    return m + ":" + (r < 10 ? "0" : "") + r;
  }

  // Hay uso: con el aviso abierto solo cuenta su botón (un movimiento del ratón por encima no es «sigo aquí»).
  function uso() {
    if (d.open || terminada || preguntando) { return; }
    if (Date.now() - ultimoPing >= PING_CADA) {
      ultimoPing = Date.now();
      pedir(v.getAttribute("data-seguir"), "POST");
    }
  }

  function cada_segundo() {
    if (terminada) { return; }
    var quedan = Math.max(0, Math.round((fin - Date.now()) / 1000));
    if (quedan <= 0) {
      // Otra pestaña pudo alargarla: se pregunta antes de mandar a desbloquear.
      if (!preguntando) {
        pedir(v.getAttribute("data-estado"), "GET").then(function (j) {
          if (j && j.desbloqueada && j.quedan > 0) { return; }
          bloqueada();
        });
      }
      return;
    }
    if (quedan <= aviso && !d.open && !(tope && topeVisto)) {
      if (!preguntando) {
        pedir(v.getAttribute("data-estado"), "GET").then(function (j) {
          if (!j || terminada || d.open) { return; }
          if (j.quedan <= aviso) { abrir(); }
        });
      }
    }
    if (d.open) { cuenta.textContent = formato(quedan); }
  }

  function abrir() {
    textoTope.hidden = !tope;
    seguir.textContent = tope ? "Entendido" : "Seguir trabajando";
    cuenta.textContent = formato(Math.max(0, Math.round((fin - Date.now()) / 1000)));
    d.showModal();
  }

  function sigo() {
    if (tope) { topeVisto = true; d.close(); return; }
    d.close();
    ultimoPing = Date.now();
    pedir(v.getAttribute("data-seguir"), "POST");
  }

  seguir.addEventListener("click", sigo);
  d.addEventListener("cancel", function (ev) { ev.preventDefault(); sigo(); });   // Escape también es «sigo aquí»
  ["pointerdown", "keydown", "wheel", "touchstart", "input", "scroll"].forEach(function (n) {
    window.addEventListener(n, uso, { passive: true, capture: true });
  });
  var ultimoMovimiento = 0;
  window.addEventListener("pointermove", function () {
    var t = Date.now();
    if (t - ultimoMovimiento > 5000) { ultimoMovimiento = t; uso(); }
  }, { passive: true });
  document.addEventListener("visibilitychange", function () {
    if (!document.hidden) { pedir(v.getAttribute("data-estado"), "GET"); }       // al volver a la pestaña
  });
  setInterval(cada_segundo, 1000);
}());
