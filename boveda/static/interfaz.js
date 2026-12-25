// 0.8: lo que la interfaz del prototipo «Bóveda 4» hace con JS. Sin JS todo sigue: el menú se ve entero, el buscador
// es un formulario normal y el tema es el del sistema.
(function () {
  "use strict";
  var raiz = document.documentElement;

  // 1. Cambiar entre claro y oscuro; se recuerda en este navegador (localStorage), nunca en el servidor.
  var tema = document.getElementById("cambiar-tema");
  function oscuro() {
    var t = raiz.getAttribute("data-theme");
    if (t) { return t === "dark"; }
    return !!(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches);
  }
  function rotular() {
    if (!tema) { return; }
    tema.setAttribute("aria-pressed", oscuro() ? "true" : "false");
    tema.title = oscuro() ? "Tema claro" : "Tema oscuro";
  }
  if (tema) {
    tema.hidden = false;
    rotular();
    tema.addEventListener("click", function () {
      var nuevo = oscuro() ? "light" : "dark";
      raiz.setAttribute("data-theme", nuevo);
      try { window.localStorage.setItem("boveda-tema", nuevo); } catch (e) { /* se queda para esta página */ }
      rotular();
    });
  }

  // 2. El menú en el móvil: un botón lo abre; Escape, el botón otra vez o un clic fuera lo cierran.
  var boton = document.getElementById("abrir-menu");
  var lateral = document.getElementById("lateral");
  function cerrar(devolver) {
    if (!lateral || !lateral.classList.contains("abierto")) { return; }
    lateral.classList.remove("abierto");
    boton.setAttribute("aria-expanded", "false");
    if (devolver) { boton.focus(); }
  }
  if (boton && lateral) {
    boton.hidden = false;
    boton.addEventListener("click", function (ev) {
      ev.stopPropagation();
      if (lateral.classList.contains("abierto")) { cerrar(false); return; }
      lateral.classList.add("abierto");
      boton.setAttribute("aria-expanded", "true");
      var primero = lateral.querySelector("a");
      if (primero) { primero.focus(); }
    });
    document.addEventListener("click", function (ev) {
      if (lateral.classList.contains("abierto") && !lateral.contains(ev.target)) { cerrar(false); }
    });
  }

  // 0.9.11: un enlace a /ayuda#algo que cae dentro de un <details> plegado (un tutorial, o la explicación de una «i»)
  // lo abre, y también lo que se busque con la almohadilla después.
  var donde = typeof location !== "undefined" ? location : { hash: "" };
  function abrirAncla() {
    var id = decodeURIComponent((donde.hash || "").slice(1));
    var el = id && document.getElementById(id);
    for (var p = el; p; p = p.parentElement) {
      if (p.tagName === "DETAILS") { p.open = true; }
    }
    if (el && el.scrollIntoView) { el.scrollIntoView(); }
  }
  if (typeof window !== "undefined" && window.addEventListener) { window.addEventListener("hashchange", abrirAncla); }
  if (donde.hash) { abrirAncla(); }

  // 3. Ctrl+K (o ⌘K) lleva al buscador de la cabecera; Escape cierra el menú del móvil.
  document.addEventListener("keydown", function (ev) {
    if ((ev.ctrlKey || ev.metaKey) && !ev.altKey && (ev.key === "k" || ev.key === "K")) {
      var q = document.getElementById("buscar-global");
      if (q) { ev.preventDefault(); q.focus(); q.select(); }
    } else if (ev.key === "Escape") {
      cerrar(true);
    }
  });
}());
