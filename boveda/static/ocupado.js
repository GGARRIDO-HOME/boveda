// 0.9.6: que se vea que la bóveda está trabajando. Muchas acciones hablan con otras máquinas y tardan; sin una
// señal, la persona pulsa otra vez o recarga la página. Va después de hoja.js (base.html): lo que envía la hoja ya
// enseña su propio «Cargando…», y lo que paró la confirmación no se marca.
//
// 0.9.7: mientras trabaja, un velo tapa la página y la difumina: no se puede pulsar ni escribir nada debajo (el resto
// de la página queda `inert`). Dice cuánto lleva y, si pasa mucho rato, deja quitarlo sin repetir la acción.
//
// - Al enviar un formulario: el velo sale enseguida y el botón dice que está trabajando.
// - Al ir a otra página de la bóveda que tarda más de un momento: el mismo velo.
// - Si se vuelve con «atrás» (la página sale de la caché del navegador), todo vuelve a su sitio.
// Un formulario que descarga un fichero (la página no cambia) lleva data-sin-espera y no se marca.
(function () {
  "use strict";
  var velo = null, cuenta = null, salida = null, reloj = null, tic = null, inicio = 0, apagados = [];

  function crearVelo() {
    velo = document.createElement("div");
    velo.className = "velo-ocupado";
    velo.setAttribute("role", "status");
    velo.setAttribute("aria-live", "polite");
    var barra = document.createElement("div");
    barra.className = "barra-ocupado";
    var caja = document.createElement("div");
    caja.className = "velo-caja";
    var rueda = document.createElement("span");
    rueda.className = "rueda-ocupado";
    rueda.setAttribute("aria-hidden", "true");
    var t = document.createElement("p");
    t.className = "velo-titulo";
    t.textContent = "Trabajando…";
    var d = document.createElement("p");
    d.className = "suave";
    d.textContent = "Puede tardar si habla con otras máquinas. No recargues la página ni repitas la acción.";
    cuenta = document.createElement("p");
    cuenta.className = "suave velo-cuenta";
    salida = document.createElement("p");
    salida.className = "velo-salida";
    salida.hidden = true;
    var b = document.createElement("button");
    b.type = "button";
    b.className = "secundario";
    b.textContent = "Quitar este aviso";
    b.addEventListener("click", quitarTodo);
    var n = document.createElement("span");
    n.className = "suave";
    n.textContent = " Si la acción sigue en marcha, no la repitas: mira luego en el Resumen cómo acabó.";
    salida.append(b, n);
    caja.append(rueda, t, d, cuenta, salida);
    velo.append(barra, caja);
  }

  function mostrarVelo() {
    if (!velo) { crearVelo(); }
    if (velo.isConnected && !velo.hidden) { return; }
    document.body.appendChild(velo);
    velo.hidden = false;
    salida.hidden = true;
    cuenta.textContent = "";
    // Lo de debajo no recibe clics, foco ni teclas mientras tanto.
    apagados = [];
    Array.prototype.forEach.call(document.body.children, function (n) {
      if (n !== velo && !n.inert) { n.inert = true; apagados.push(n); }
    });
    document.body.setAttribute("aria-busy", "true");
    inicio = Date.now();
    if (tic) { clearInterval(tic); }
    tic = setInterval(function () {
      var s = Math.round((Date.now() - inicio) / 1000);
      if (s >= 5) { cuenta.textContent = "Lleva " + s + " s."; }
      if (s >= 45) { salida.hidden = false; }
    }, 1000);
  }

  function quitarTodo() {
    if (reloj) { clearTimeout(reloj); reloj = null; }
    if (tic) { clearInterval(tic); tic = null; }
    if (velo) { velo.hidden = true; }
    apagados.forEach(function (n) { n.inert = false; });
    apagados = [];
    document.body.removeAttribute("aria-busy");
    document.querySelectorAll("form[data-enviando]").forEach(function (f) { f.removeAttribute("data-enviando"); });
    document.querySelectorAll("button.ocupado").forEach(function (b) {
      b.classList.remove("ocupado");
      b.disabled = false;
      b.removeAttribute("aria-busy");
    });
  }

  // Un segundo envío del mismo formulario mientras el primero sigue en marcha no sale (fase de captura: antes que
  // la confirmación y la hoja).
  document.addEventListener("submit", function (ev) {
    var f = ev.target;
    if (f && f.hasAttribute && f.hasAttribute("data-enviando")) { ev.preventDefault(); ev.stopImmediatePropagation(); }
  }, true);

  document.addEventListener("submit", function (ev) {
    var f = ev.target;
    if (ev.defaultPrevented || !f || f.tagName !== "FORM" || f.hasAttribute("data-sin-espera") || f.target) { return; }
    if ((f.getAttribute("method") || "get").toLowerCase() === "dialog") { return; }
    var boton = ev.submitter || f.querySelector("button[type=submit], button:not([type])");
    f.setAttribute("data-enviando", "1");
    if (reloj) { clearTimeout(reloj); reloj = null; }
    mostrarVelo();
    if (boton) {
      boton.classList.add("ocupado");
      boton.setAttribute("aria-busy", "true");
      // Después de este turno: un botón desactivado ahora no entraría en lo que se envía.
      setTimeout(function () { boton.disabled = true; }, 0);
    }
  });

  document.addEventListener("click", function (ev) {
    if (ev.defaultPrevented || ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) { return; }
    var a = ev.target && ev.target.closest && ev.target.closest("a[href]");
    if (!a || a.target || a.hasAttribute("download") || a.hasAttribute("data-hoja")) { return; }
    var u;
    try { u = new URL(a.href, location.href); } catch (e) { return; }
    if (u.origin !== location.origin) { return; }
    if (u.pathname === location.pathname && u.search === location.search && u.hash) { return; }
    if (reloj) { clearTimeout(reloj); }
    reloj = setTimeout(mostrarVelo, 250);      // una página que llega enseguida no hace parpadear nada
  });

  window.addEventListener("pageshow", function (ev) { if (ev.persisted) { quitarTodo(); } });
}());
