// Único JS de la bóveda. Sin dependencias ni CDN. La confirmación de verdad está en el servidor (ensayo + plan
// pendiente); esto solo evita un clic por descuido y abre las ayudas «ⓘ». Sin JS todo sigue funcionando: el «ⓘ» es
// un enlace a /ayuda y los formularios se envían sin preguntar.

// 0. 0.8.14 (A11): cada formulario POST lleva la página desde la que se envía («_desde»). Si la acción pide la sesión
// abierta, el desbloqueo vuelve ahí. La web no manda Referer (Referrer-Policy: no-referrer), por eso va en el cuerpo.
// En fase de captura: antes de que la hoja lea el formulario.
document.addEventListener("submit", function (ev) {
  var f = ev.target;
  if (!f || !f.method || f.method.toLowerCase() !== "post" || !f.querySelector) { return; }
  var d = f.querySelector("input[name=_desde]");
  if (!d) {
    d = document.createElement("input");
    d.type = "hidden";
    d.name = "_desde";
    f.appendChild(d);
  }
  d.value = location.pathname + location.search;
}, true);

// 1. Pedir confirmación en los formularios con data-confirmar (0.4.14: con un diálogo propio, no window.confirm).
document.addEventListener("submit", function (ev) {
  var f = ev.target;
  var texto = f && f.getAttribute && f.getAttribute("data-confirmar");
  if (!texto) { return; }
  if (f.getAttribute("data-confirmado") === "1") { f.removeAttribute("data-confirmado"); return; }
  // 0.8.14: dentro de una hoja no se abre otro diálogo encima (nunca una hoja dentro de otra): el botón pide una
  // segunda pulsación y dice qué va a pasar. A los 8 s vuelve a su texto.
  if (f.closest && f.closest("dialog.hoja")) {
    var b = ev.submitter || f.querySelector("button[type=submit], button:not([type])");
    if (b && b.getAttribute("data-armado") === "1") { b.removeAttribute("data-armado"); return; }
    ev.preventDefault();
    if (!b) { return; }
    var antes = b.textContent;
    b.setAttribute("data-armado", "1");
    b.textContent = "Pulsa otra vez para confirmar";
    var aviso = f.querySelector(".confirmar-aviso");
    if (!aviso) {
      aviso = document.createElement("p");
      aviso.className = "confirmar-aviso ojo";
      aviso.setAttribute("role", "alert");
      f.insertBefore(aviso, f.firstChild);
    }
    aviso.textContent = texto;
    setTimeout(function () {
      if (b.getAttribute("data-armado") === "1") { b.removeAttribute("data-armado"); b.textContent = antes; aviso.textContent = ""; }
    }, 8000);
    return;
  }
  var d = document.getElementById("confirmar-global");
  if (!d || typeof d.showModal !== "function") {
    if (!window.confirm(texto)) { ev.preventDefault(); }
    return;
  }
  ev.preventDefault();
  var boton = ev.submitter || null;
  document.getElementById("confirmar-texto").textContent = texto;
  d.returnValue = "";
  d.onclose = function () {
    d.onclose = null;
    if (d.returnValue !== "si") { if (boton) { boton.focus(); } return; }
    f.setAttribute("data-confirmado", "1");
    if (typeof f.requestSubmit === "function") { f.requestSubmit(boton || undefined); } else { f.submit(); }
    f.removeAttribute("data-confirmado");      // si otro script cancelara el envío, el siguiente vuelve a preguntar
  };
  d.showModal();
});

// 2. Las ayudas «ⓘ»: abren su <dialog> (base.html) y, al cerrarlo, el foco vuelve al «ⓘ».
document.addEventListener("click", function (ev) {
  var a = ev.target && ev.target.closest && ev.target.closest("a.info[data-ayuda]");
  if (!a) { return; }
  var d = document.getElementById(a.getAttribute("data-ayuda"));
  if (!d || typeof d.showModal !== "function") { return; }      // sin <dialog>: el enlace lleva a /ayuda
  ev.preventDefault();
  d.onclose = function () { d.onclose = null; a.focus(); };
  d.showModal();
});
// Con teclado: Espacio también abre el «ⓘ» (es un enlace con aspecto y papel de botón).
document.addEventListener("keydown", function (ev) {
  var a = ev.target;
  if (ev.key === " " && a && a.matches && a.matches("a.info[data-ayuda]")) { ev.preventDefault(); a.click(); }
});
// Un clic fuera del recuadro (en el fondo) cierra la ayuda, como Escape.
document.addEventListener("click", function (ev) {
  var d = ev.target;
  if (d && d.tagName === "DIALOG" && d.classList.contains("ayuda") && d.open) {
    var r = d.getBoundingClientRect();
    var dentro = ev.clientX >= r.left && ev.clientX <= r.right && ev.clientY >= r.top && ev.clientY <= r.bottom;
    if (!dentro) { d.close(); }
  }
});

// 0.4.15: el menú «Más» (un <details>) se cierra con Escape o al pulsar fuera; sin JS se cierra pulsándolo otra vez.
document.addEventListener("click", function (ev) {
  document.querySelectorAll("details.menu-mas[open]").forEach(function (m) {
    if (!m.contains(ev.target)) { m.open = false; }
  });
});
document.addEventListener("keydown", function (ev) {
  if (ev.key !== "Escape") { return; }
  document.querySelectorAll("details.menu-mas[open]").forEach(function (m) {
    var dentro = m.contains(document.activeElement);
    m.open = false;
    if (dentro) { m.querySelector("summary").focus(); }
  });
});
// Y al salir de él con el tabulador, para que la lista no tape lo que viene después.
document.addEventListener("focusout", function (ev) {
  var m = ev.target && ev.target.closest && ev.target.closest("details.menu-mas[open]");
  if (m && !(ev.relatedTarget && m.contains(ev.relatedTarget))) { m.open = false; }
});

// 3. Mostrar el grupo de campos que corresponde a la opción elegida (data-muestra / data-grupo).
document.addEventListener("change", function (ev) {
  var e = ev.target;
  if (!e || !e.getAttribute) { return; }
  var grupo = e.getAttribute("data-muestra");
  if (!grupo) { return; }
  document.querySelectorAll("[data-grupo='" + grupo + "']").forEach(function (n) {
    n.hidden = n.getAttribute("data-valor") !== e.value;
  });
});

// 4. 0.4.16: en el móvil, las tablas de 3 o más columnas se leen como tarjetas (estilo.css, table.tarjetas). Cada
// celda lleva como data-label el texto de su cabecera, sin el «ⓘ». Sin JS, la tabla se desplaza de lado.
function bovedaTablas(raiz) {
  raiz.querySelectorAll(".tabla table, table.tabla").forEach(function (t) {
    if (t.classList.contains("tarjetas")) { return; }
    var cab = t.querySelector("tr");
    if (!cab) { return; }
    var ths = cab.querySelectorAll("th");
    if (ths.length < 3) { return; }
    var nombres = Array.prototype.map.call(ths, function (th) {
      var c = th.cloneNode(true);
      c.querySelectorAll("a.info, .solo-lector").forEach(function (a) { a.remove(); });
      return (c.textContent || "").replace(/\s+/g, " ").trim();
    });
    t.querySelectorAll("tr").forEach(function (tr) {
      if (tr === cab) { return; }
      Array.prototype.forEach.call(tr.children, function (td, i) {
        if (td.tagName === "TD" && !td.hasAttribute("colspan")) { td.setAttribute("data-label", nombres[i] || ""); }
      });
    });
    // Con display:block algunos lectores de pantalla dejan de ver una tabla: los papeles nativos, explícitos.
    t.setAttribute("role", "table");
    t.querySelectorAll("thead, tbody").forEach(function (g) { g.setAttribute("role", "rowgroup"); });
    t.querySelectorAll("tr").forEach(function (tr) { tr.setAttribute("role", "row"); });
    t.querySelectorAll("th").forEach(function (th) {
      th.setAttribute("role", th.getAttribute("scope") === "row" ? "rowheader" : "columnheader");
    });
    t.querySelectorAll("td").forEach(function (td) { td.setAttribute("role", "cell"); });
    t.classList.add("tarjetas");
  });
  bovedaFocoTablas();
}
// La fila de cabeceras queda oculta en el móvil: sus enlaces («ⓘ» y los que ordenan) no deben recibir el foco
  // (cada celda ya lleva su nombre; para ordenar, la línea «Ordenar» de la página).
var bovedaMovil = window.matchMedia ? window.matchMedia("(max-width: 40rem)") : null;
function bovedaFocoTablas() {
  document.querySelectorAll("table.tarjetas th a").forEach(function (a) {
    if (bovedaMovil && bovedaMovil.matches) { a.setAttribute("tabindex", "-1"); } else { a.removeAttribute("tabindex"); }
  });
}
if (bovedaMovil) {
  if (bovedaMovil.addEventListener) { bovedaMovil.addEventListener("change", bovedaFocoTablas); }
  else if (bovedaMovil.addListener) { bovedaMovil.addListener(bovedaFocoTablas); }
}

// 5. 0.4.16: las fechas (<time datetime data-local>) en la hora de quien mira; el servidor las da en la suya.
function bovedaFechas(raiz) {
  if (typeof Intl === "undefined" || !Intl.DateTimeFormat) { return; }
  var hora = new Intl.DateTimeFormat("es", { hour: "2-digit", minute: "2-digit" });
  var fecha = new Intl.DateTimeFormat("es", { day: "numeric", month: "short", year: "numeric", hour: "2-digit",
                                              minute: "2-digit" });
  raiz.querySelectorAll("time[data-local][datetime]").forEach(function (t) {
    var d = new Date(t.getAttribute("datetime"));
    if (isNaN(d.getTime())) { return; }
    t.textContent = (t.getAttribute("data-local") === "hora" ? hora : fecha).format(d).replace(/\./g, "");
    t.title = fecha.format(d).replace(/\./g, "");
  });
}

// 6. 0.5.1 (I1): la tabla de Secretos se filtra mientras se escribe en «Buscar» (input[data-filtra]). Cada fila
// lleva en data-buscar su texto de búsqueda, ya sin mayúsculas ni tildes (el servidor, app.texto_de_busqueda); nunca
// un valor. Sin JS, «Filtrar» hace lo mismo en el servidor. Alt+B lleva al buscador (con Alt: un atajo de una sola
// tecla se dispara sin querer con el dictado por voz, WCAG 2.1.4; B y no «/», que en el teclado español es Mayús+7).
// Se mira la tecla física (KeyB): en el Mac, Alt+B escribe «∫».
(function () {
  var campo = document.querySelector("input[data-filtra]");
  if (!campo) { return; }
  var tabla = document.getElementById(campo.getAttribute("data-filtra"));
  var filas = tabla ? tabla.querySelectorAll("[data-buscar]") : [];
  // 0.18.0: las filas pueden ir en grupos plegados. Al escribir se abren los que casan y se esconden los demás; al borrar,
  // vuelven a como estaban. Un secreto que está en dos grupos cuenta una vez (data-nombre).
  var grupos = tabla ? tabla.querySelectorAll("details[data-grupo]") : [];
  var temas = tabla ? tabla.querySelectorAll("[data-tema]") : [];
  var antes = null;
  var cuenta = document.getElementById("cuenta-secretos");
  var viva = document.getElementById("cuenta-viva");
  var vacio = document.getElementById("sin-resultados");
  var espera = null;
  function plano(t) {
    t = (t || "").toLowerCase();
    return t.normalize ? t.normalize("NFKD").replace(/[̀-ͯ]/g, "") : t;
  }
  function filtrar(callado) {
    var palabras = plano(campo.value).split(/\s+/).filter(Boolean);
    var vistos = {};
    Array.prototype.forEach.call(filas, function (tr, i) {
      var texto = tr.getAttribute("data-buscar") || "";
      var casa = palabras.every(function (p) { return texto.indexOf(p) !== -1; });
      tr.hidden = !casa;
      if (casa) { vistos[tr.getAttribute("data-nombre") || "#" + i] = true; }
    });
    var n = Object.keys(vistos).length;
    if (palabras.length && !antes) { antes = Array.prototype.map.call(grupos, function (g) { return g.open; }); }
    var conAlgo = {};
    Array.prototype.forEach.call(grupos, function (g, i) {
      var suyas = g.querySelectorAll("[data-buscar]:not([hidden])").length;
      var c = g.querySelector("[data-cuenta]");
      if (c) { c.textContent = String(suyas); }
      g.hidden = suyas === 0;
      if (suyas) { conAlgo[g.getAttribute("data-grupo")] = true; }
      if (palabras.length) { g.open = suyas > 0; } else if (antes) { g.open = antes[i]; }
    });
    if (!palabras.length) { antes = null; }
    Array.prototype.forEach.call(temas, function (t) { t.hidden = !conAlgo[t.getAttribute("data-tema")]; });
    if (cuenta) { cuenta.textContent = String(n); }
    if (vacio) { vacio.hidden = n !== 0; }
    clearTimeout(espera);                    // el lector de pantalla oye el total al dejar de escribir, no cada tecla
    if (callado === true) { return; }
    espera = setTimeout(function () { if (viva) { viva.textContent = n === 1 ? "1 secreto" : n + " secretos"; } }, 600);
  }
  campo.addEventListener("input", function () { filtrar(false); });
  // Al volver con «Atrás», el navegador repone el texto sin avisar: la tabla tiene que seguirlo.
  window.addEventListener("pageshow", function () { if (campo.value) { filtrar(true); } });
  var conTeclado = window.matchMedia && window.matchMedia("(hover: hover)").matches;
  if (!campo.placeholder && conTeclado) { campo.placeholder = "Alt+B para buscar"; }
  document.addEventListener("keydown", function (e) {
    if (!e.altKey || e.ctrlKey || e.metaKey) { return; }
    if (e.code !== "KeyB" && e.key !== "b" && e.key !== "B") { return; }
    e.preventDefault();
    campo.focus();
    campo.select();
  });
})();

// 7. 0.5.1 (I3): «Copiar» en Revelar. Copia el texto de la caja (el valor no está en ningún atributo) y, a los 30 s
// de reloj (no de ticks: una pestaña congelada o un equipo suspendido no lo alargan), el valor sale de la página: no
// se tapa, se quita. «30 s más» lo alarga (WCAG 2.2.1). Si se copió (con el botón o con Ctrl+C sobre la caja,
// también con Ctrl+A), se intenta vaciar el portapapeles; si el navegador no deja (otra ventana con el foco), se
// reintenta una vez al volver. Si el navegador repone la página desde su caché al volver con «Atrás», se quita ya.
function bovedaRevelado(raiz) {
  var caja = raiz.querySelector("#valor-revelado");
  if (!caja) { return; }
  function porId(id) { return raiz.querySelector("#" + id); }
  var segundos = parseInt(caja.getAttribute("data-quitar"), 10) || 30;
  var limite = Date.now() + segundos * 1000;
  var boton = porId("copiar-valor");
  var mas = porId("mas-tiempo");
  var zona = porId("copiar-caja");
  var estado = porId("copiar-estado");
  var final = porId("portapapeles");
  var cuenta = porId("cuenta-atras");
  var yaNo = porId("ya-no");
  var copiado = false;
  var quitado = false;
  var avisado = false;
  var reloj = null;
  var puede = !!(navigator.clipboard && navigator.clipboard.writeText && window.isSecureContext);
  function decir(t) { if (estado) { estado.textContent = t; } }
  function decirFinal(t) { if (final) { final.textContent = t; } }
  if (zona) { zona.hidden = false; }
  if (boton && !puede) {
    boton.remove();
    boton = null;
  }
  // Con teclado: al llegar a la caja, el valor queda seleccionado para Ctrl+C (sobre todo si no hay botón).
  caja.addEventListener("focus", function () {
    var sel = window.getSelection ? window.getSelection() : null;
    if (!sel || !document.createRange) { return; }
    var r = document.createRange();
    r.selectNodeContents(caja);
    sel.removeAllRanges();
    sel.addRange(r);
  });
  if (boton) {
    boton.addEventListener("click", function () {
      navigator.clipboard.writeText(caja.textContent).then(function () {
        copiado = true;
        decir("Copiado al portapapeles.");
        boton.textContent = "Copiado";
        setTimeout(function () { if (boton) { boton.textContent = "Copiar"; } }, 2000);
      }, function () {
        decir("No se pudo copiar: selecciona el valor y pulsa Ctrl+C.");
      });
    });
  }
  if (mas) {
    mas.addEventListener("click", function () {
      limite = Math.max(limite, Date.now()) + 30000;
      avisado = false;
      mirar();
      decir("30 segundos más.");
    });
  }
  document.addEventListener("copy", function () {
    var sel = window.getSelection ? window.getSelection() : null;
    if (sel && sel.rangeCount && (sel.containsNode ? sel.containsNode(caja, true)
                                  : caja.contains(sel.getRangeAt(0).commonAncestorContainer))) { copiado = true; }
  });
  function vaciar(reintento) {
    if (!copiado || !puede) { return; }
    navigator.clipboard.writeText("").then(function () {
      copiado = false;
      decirFinal("El portapapeles se vació.");
    }, function () {
      if (!reintento) {
        decirFinal("El navegador no dejó vaciar el portapapeles: se intentará al volver a esta ventana; si no, copia otra cosa encima.");
        window.addEventListener("focus", function () { vaciar(true); }, { once: true });
      } else {
        decirFinal("No se pudo vaciar el portapapeles: copia otra cosa encima.");
      }
    });
  }
  function quitar() {
    if (quitado) { return; }
    quitado = true;
    clearInterval(reloj);
    var teniaFoco = !!((zona && zona.contains(document.activeElement)) || document.activeElement === caja);
    if (window.getSelection) { window.getSelection().removeAllRanges(); }
    caja.textContent = "";
    caja.remove();
    if (zona) { zona.remove(); }
    if (yaNo) {
      yaNo.hidden = false;
      if (teniaFoco) { yaNo.focus(); }               // el foco no cae al <body> con el botón
    }
    decir("El valor ya no se enseña.");               // siempre, tenga quien mira el foco donde lo tenga
    vaciar(false);
  }
  function mirar() {
    if (quitado) { return; }
    var quedan = Math.ceil((limite - Date.now()) / 1000);
    if (cuenta) { cuenta.textContent = String(Math.max(quedan, 0)); }
    if (quedan <= 10 && quedan > 0 && !avisado) {
      avisado = true;
      decir("Quedan 10 segundos. «30 s más» lo alarga.");   // un solo aviso, no cada segundo
    }
    if (quedan <= 0) { quitar(); }
  }
  reloj = setInterval(mirar, 1000);
  document.addEventListener("visibilitychange", mirar);
  window.addEventListener("pageshow", function (e) { if (e.persisted) { quitar(); } });
  // 0.8.14: en una hoja, al cerrarla se quita ya (y se intenta vaciar el portapapeles si se copió).
  document.addEventListener("boveda:hoja-cerrada", function () { quitar(); }, { once: true });
}

// 0.8.14: lo que hay que preparar en un trozo de página nuevo. Se llama al cargar y cada vez que una hoja
// (hoja.js) pinta su contenido.
window.bovedaIniciar = function (raiz) {
  bovedaTablas(raiz);
  bovedaFechas(raiz);
  bovedaRevelado(raiz);
};
window.bovedaIniciar(document);
