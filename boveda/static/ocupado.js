// 0.9.6: que se vea que la bóveda está trabajando. Muchas acciones hablan con otras máquinas y tardan; sin una
// señal, la persona pulsa otra vez o recarga la página. Va después de hoja.js (base.html): lo que envía la hoja ya
// enseña su propio «Cargando…», y lo que paró la confirmación no se marca.
//
// - Al enviar un formulario: su botón dice que está trabajando, no se puede volver a pulsar y sale una barra arriba.
// - Al ir a otra página de la bóveda que tarda más de un momento: la misma barra.
// - Si se vuelve con «atrás» (la página sale de la caché del navegador), todo vuelve a su sitio.
// Un formulario que descarga un fichero (la página no cambia) lleva data-sin-espera y no se marca.
(function () {
  "use strict";
  var barra = null, reloj = null;

  function mostrarBarra() {
    if (!barra) {
      barra = document.createElement("div");
      barra.className = "barra-ocupado";
      barra.setAttribute("role", "progressbar");
      barra.setAttribute("aria-label", "Trabajando");
      document.body.appendChild(barra);
    }
    barra.hidden = false;
    document.body.setAttribute("aria-busy", "true");
  }

  function quitarTodo() {
    if (reloj) { clearTimeout(reloj); reloj = null; }
    if (barra) { barra.hidden = true; }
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
    mostrarBarra();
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
    reloj = setTimeout(mostrarBarra, 250);      // una página que llega enseguida no hace parpadear nada
  });

  window.addEventListener("pageshow", function (ev) { if (ev.persisted) { quitarTodo(); } });
}());
