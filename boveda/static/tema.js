// 0.8: el tema elegido (claro u oscuro) antes de pintar la página, para que no parpadee. Sin elegir, el del sistema.
// Va sin defer en <head>; marca también <html class="js"> para que el CSS sepa que el menú del móvil se puede plegar.
(function () {
  "use strict";
  var r = document.documentElement;
  r.className += " js";
  try {
    var t = window.localStorage.getItem("boveda-tema");
    if (t === "dark" || t === "light") { r.setAttribute("data-theme", t); }
  } catch (e) { /* sin localStorage (navegación privada estricta): el del sistema */ }
}());
