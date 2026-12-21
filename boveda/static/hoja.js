// 0.8.14 (I1 de docs/INTERFAZ-0.9.md): las hojas. Un enlace o un formulario con data-hoja abre su página en un
// <dialog> sin salir de donde estás: simular, aplicar y ver el resultado en la misma hoja. Sin JS (o sin <dialog>)
// el enlace y el formulario van a su página de siempre: el servidor no cambia por tener hojas.
//
// Reglas (las de docs/INTERFAZ-0.9.md):
// - la página pedida se enseña en la hoja si su <main> lleva data-hoja (base.html, «{% set hoja = true %}»); si no
//   (por ejemplo, tras crear algo la respuesta es la ficha), la hoja se cierra y se va a esa página;
// - nunca una hoja dentro de otra: lo que se abre desde dentro sustituye su contenido;
// - «atrás» la cierra (history.pushState al abrirla) y el foco vuelve a lo que la abrió;
// - al cerrarla su contenido se borra (replaceChildren), no solo se oculta: un valor revelado no se queda en el DOM;
// - si dentro se cambió algo (un POST), al cerrarla se recarga la página de debajo para que su estado cuadre.
(function () {
  "use strict";
  if (!window.fetch || !window.DOMParser || !window.FormData || !window.history || !history.pushState) { return; }
  var dlg = document.createElement("dialog");
  if (typeof dlg.showModal !== "function") { return; }
  dlg.className = "hoja";
  dlg.id = "hoja";
  dlg.setAttribute("aria-labelledby", "hoja-t");
  var cab = document.createElement("div");
  cab.className = "hoja-cab";
  var cerrarB = document.createElement("button");
  cerrarB.type = "button";
  cerrarB.className = "secundario hoja-cerrar";
  cerrarB.textContent = "← Cerrar";
  var titulo = document.createElement("h2");
  titulo.id = "hoja-t";
  cab.appendChild(cerrarB);
  cab.appendChild(titulo);
  var cuerpo = document.createElement("div");
  cuerpo.className = "hoja-cuerpo";
  cuerpo.tabIndex = -1;
  dlg.appendChild(cab);
  dlg.appendChild(cuerpo);
  document.body.appendChild(dlg);

  var origen = null;        // lo que la abrió: el foco vuelve ahí
  var cambio = false;       // se envió algo que cambia: al cerrar, recargar la página de debajo
  var empujado = false;     // hay una entrada de historial nuestra que «atrás» debe quitar
  var porAtras = false;     // se cierra porque se pulsó «atrás»
  var recargar = false;     // recargar cuando llegue el popstate de nuestro history.back()
  var turno = 0;            // solo vale la última petición (un doble clic no pinta dos veces)
  var volverA = null;       // a dónde ir al cerrar tras un cambio (data-hoja-volver del resultado), si no es esta página

  function mismaPagina(url) {
    try {
      var u = new URL(url, location.href);
      return u.origin === location.origin && u.pathname === location.pathname && u.search === location.search;
    } catch (e) { return false; }
  }
  function deEsteSitio(url) {
    try { return new URL(url, location.href).origin === location.origin; } catch (e) { return false; }
  }

  function cargando() {
    cuerpo.setAttribute("aria-busy", "true");
    cuerpo.replaceChildren();
    var p = document.createElement("p");
    p.className = "suave";
    p.textContent = "Cargando…";
    cuerpo.appendChild(p);
  }

  function fallo(url) {
    cuerpo.removeAttribute("aria-busy");
    cuerpo.replaceChildren();
    var p = document.createElement("p");
    p.className = "mal";
    p.setAttribute("role", "alert");
    p.textContent = "No se pudo cargar. ";
    var a = document.createElement("a");
    a.href = url;
    a.textContent = "Abrirlo como página";
    a.setAttribute("data-fuera", "1");
    p.appendChild(a);
    cuerpo.appendChild(p);
  }

  function pintar(res, texto, envio) {
    var doc = new DOMParser().parseFromString(texto, "text/html");
    var main = doc.querySelector("main");
    var paraHoja = main && main.hasAttribute("data-hoja");
    // La respuesta es una página normal a la que se puede volver por su URL (un GET o tras una redirección): se va
    // allí. Un POST que no redirige se enseña aquí igual: su URL no se puede volver a pedir con un GET.
    if (!paraHoja && (res.redirected || !envio)) {
      cambio = cambio || !!envio;
      cerrarYIr(res.url);
      return;
    }
    if (!main) { fallo(res.url); return; }
    var h1 = main.querySelector("h1");
    var copia = h1 ? h1.cloneNode(true) : null;
    if (copia) { copia.querySelectorAll("a.info, .solo-lector").forEach(function (n) { n.remove(); }); }
    titulo.textContent = (copia ? copia.textContent : (doc.title || "")).replace(/\s+/g, " ").trim();
    if (h1) { h1.remove(); }
    main.querySelectorAll("nav.migas").forEach(function (n) { n.remove(); });
    // Las ayudas «ⓘ» que use la página vienen al final de <body>: se añaden a esta si aún no están.
    doc.querySelectorAll("dialog.ayuda[id]").forEach(function (d) {
      if (!document.getElementById(d.id)) { document.body.appendChild(document.importNode(d, true)); }
    });
    volverA = main.getAttribute("data-hoja-volver") || volverA;
    var nodos = Array.prototype.map.call(main.childNodes, function (n) { return document.importNode(n, true); });
    cuerpo.removeAttribute("aria-busy");
    cuerpo.replaceChildren.apply(cuerpo, nodos);
    cuerpo.scrollTop = 0;
    if (window.bovedaIniciar) { window.bovedaIniciar(cuerpo); }
    var foco = cuerpo.querySelector("[autofocus], [role=alert], input:not([type=hidden]), textarea, select");
    (foco || cuerpo).focus();
  }

  function pedir(url, opciones, envio) {
    var mio = ++turno;
    cargando();
    opciones.credentials = "same-origin";
    opciones.cache = "no-store";
    opciones.headers = { "X-Boveda-Hoja": "1" };
    fetch(url, opciones).then(function (res) {
      return res.text().then(function (t) { if (mio === turno && dlg.open) { pintar(res, t, envio); } });
    }).catch(function () { if (mio === turno && dlg.open) { fallo(url); } });
  }

  function abrir(url, quien) {
    origen = quien || document.activeElement;
    if (!dlg.open) {
      cambio = false;
      volverA = null;
      titulo.textContent = "";
      dlg.showModal();
      history.pushState({ hoja: 1 }, "");
      empujado = true;
      document.documentElement.classList.add("con-hoja");
    }
    pedir(url, { method: "GET" }, false);
  }

  var yendo = false;        // se va a otra página: al cerrar no se vuelve atrás ni se recarga
  function cerrarYIr(url) {
    yendo = true;                // la página nueva sustituye a la nuestra: no hace falta deshacer el pushState
    recargar = false;
    if (dlg.open) { dlg.close(); }
    location.assign(url);
  }

  dlg.addEventListener("close", function () {
    turno += 1;
    cuerpo.replaceChildren();    // un valor revelado no se queda en el DOM
    titulo.textContent = "";
    document.documentElement.classList.remove("con-hoja");
    document.dispatchEvent(new CustomEvent("boveda:hoja-cerrada"));
    var habiaCambio = cambio, fueAtras = porAtras;
    cambio = false;
    porAtras = false;
    if (yendo) { yendo = false; empujado = false; origen = null; return; }
    // Tras un cambio que se lleva la página de debajo (retirar), se va a donde dice el resultado.
    if (habiaCambio && volverA && !mismaPagina(volverA)) { var ir = volverA; volverA = null; empujado = false; location.assign(ir); return; }
    if (empujado && !fueAtras) {
      empujado = false;
      recargar = habiaCambio;
      history.back();            // quita nuestra entrada; si había cambio, se recarga al llegar el popstate
    } else {
      empujado = false;
      if (habiaCambio) { location.reload(); return; }
    }
    if (!habiaCambio && origen && document.contains(origen) && origen.focus) { origen.focus(); }
    origen = null;
  });

  window.addEventListener("popstate", function () {
    if (recargar) { recargar = false; location.reload(); return; }
    if (dlg.open) {
      porAtras = true;           // el «close» llega después (es asíncrono): lo lee y lo vuelve a poner a false
      empujado = false;
      dlg.close();
    }
  });

  cerrarB.addEventListener("click", function () { dlg.close(); });
  // Un clic en el fondo (fuera del recuadro) la cierra, como Escape.
  dlg.addEventListener("click", function (ev) {
    if (ev.target !== dlg) { return; }
    var r = dlg.getBoundingClientRect();
    if (ev.clientX < r.left || ev.clientX > r.right || ev.clientY < r.top || ev.clientY > r.bottom) { dlg.close(); }
  });

  document.addEventListener("click", function (ev) {
    if (ev.defaultPrevented || ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) { return; }
    var a = ev.target && ev.target.closest && ev.target.closest("a[href]");
    if (!a || a.target || a.hasAttribute("download") || a.getAttribute("data-ayuda")) { return; }
    var href = a.getAttribute("href");
    if (!href || href.charAt(0) === "#" || !deEsteSitio(a.href)) { return; }
    if (dlg.contains(a)) {
      if (a.hasAttribute("data-fuera")) { ev.preventDefault(); cerrarYIr(a.href); return; }
      ev.preventDefault();
      // «Volver» a la página de debajo: basta con cerrar la hoja.
      if (mismaPagina(a.href)) { dlg.close(); return; }
      abrir(a.href, origen);
      return;
    }
    if (!a.hasAttribute("data-hoja")) { return; }
    ev.preventDefault();
    abrir(a.href, a);
  });

  // Va después de confirmar.js (base.html): si la confirmación paró el envío, aquí no se hace nada.
  document.addEventListener("submit", function (ev) {
    var f = ev.target;
    if (ev.defaultPrevented || !f || f.tagName !== "FORM") { return; }
    var dentro = dlg.contains(f);
    if (!dentro && !f.hasAttribute("data-hoja")) { return; }
    if ((f.getAttribute("method") || "get").toLowerCase() === "dialog") { return; }
    var boton = ev.submitter || null;
    var accion = (boton && boton.getAttribute("formaction")) || f.getAttribute("action") || location.href;
    if (!deEsteSitio(new URL(accion, location.href).href)) { return; }
    ev.preventDefault();
    var metodo = ((boton && boton.getAttribute("formmethod")) || f.getAttribute("method") || "get").toLowerCase();
    var datos;
    try { datos = new FormData(f, boton || undefined); } catch (e) {
      datos = new FormData(f);
      if (boton && boton.name) { datos.append(boton.name, boton.value); }
    }
    if (!dentro) {
      origen = boton || f;
      if (!dlg.open) {
        cambio = false;
        volverA = null;
        dlg.showModal();
        history.pushState({ hoja: 1 }, "");
        empujado = true;
        document.documentElement.classList.add("con-hoja");
      }
    }
    if (metodo === "get") {
      var u = new URL(accion, location.href);
      datos.forEach(function (v, k) { if (typeof v === "string") { u.searchParams.append(k, v); } });
      pedir(u.href, { method: "GET" }, false);
      return;
    }
    cambio = true;
    pedir(new URL(accion, location.href).href, { method: "POST", body: datos }, true);
  });
}());
