// La aplicación funciona sin este fichero. Con él, los cambios de página parciales no pierden el foco.
(function () {
  "use strict";

  function enfocar(raiz) {
    // Si hay errores, primero su resumen; si no, el título. Así el lector de pantalla anuncia el cambio.
    var destino = raiz.querySelector("[data-errores]") || raiz.querySelector("h1");
    if (destino) {
      destino.setAttribute("tabindex", "-1");
      destino.focus();
    }
  }

  // Una región que ya estaba en la página se anuncia siempre; una que llega nueva, según el lector.
  function anunciar(texto) {
    var region = document.getElementById("anuncios");
    if (region.textContent !== texto) {
      region.textContent = texto;
    }
  }

  function preparar() {
    var botones = document.querySelectorAll("[data-copiar], #usar-seleccion");
    for (var i = 0; i < botones.length; i++) {
      botones[i].hidden = false;
    }
  }

  function copiar(origen) {
    if (navigator.clipboard) {
      return navigator.clipboard.writeText(origen.textContent);
    }
    // Sin HTTPS no existe lo anterior.
    var seleccion = window.getSelection();
    seleccion.selectAllChildren(origen);
    return document.execCommand("copy") ? Promise.resolve() : Promise.reject(new Error());
  }

  document.addEventListener("click", function (e) {
    var boton = e.target.closest("[data-copiar]");
    if (!boton) {
      return;
    }
    var estado = document.getElementById(boton.dataset.copiar + "-copiado");
    estado.textContent = "";
    copiar(document.getElementById(boton.dataset.copiar)).then(
      function () { estado.textContent = boton.dataset.bien; },
      function () { estado.textContent = boton.dataset.mal; }
    );
  });

  // Revisión de lo detectado. Sin este código se hace lo mismo con los campos del formulario.
  var seleccion = "";
  document.addEventListener("selectionchange", function () {
    var previa = document.getElementById("previa");
    var s = window.getSelection();
    if (!previa || !s.rangeCount || s.isCollapsed) {
      return;
    }
    if (previa.contains(s.anchorNode) && previa.contains(s.focusNode)) {
      var copia = s.getRangeAt(0).cloneContents();
      var etiquetas = copia.querySelectorAll(".etiqueta");
      for (var i = 0; i < etiquetas.length; i++) {
        etiquetas[i].remove();
      }
      seleccion = copia.textContent.trim().slice(0, 200);
    }
  });

  document.addEventListener("click", function (e) {
    if (e.target.id !== "usar-seleccion" || !seleccion) {
      return;
    }
    document.getElementById("nuevo-texto").value = seleccion;
    document.getElementById("nuevo-infotipo").focus();
  });

  document.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && e.target.id === "nuevo-texto") {
      e.preventDefault();
      document.getElementById("anadir-termino").click();
    }
  });

  // Una zona dibujada con el ratón rellena los campos de la zona y se añade.
  var dibujo = null;
  function fraccion(svg, e) {
    var r = svg.getBoundingClientRect();
    return {
      x: Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)),
      y: Math.min(1, Math.max(0, (e.clientY - r.top) / r.height))
    };
  }
  function caja(a, b) {
    return {x: Math.min(a.x, b.x), y: Math.min(a.y, b.y), w: Math.abs(a.x - b.x), h: Math.abs(a.y - b.y)};
  }
  document.addEventListener("pointerdown", function (e) {
    var svg = e.target.closest && e.target.closest("svg[data-pagina]");
    if (!svg || e.button !== 0 || !document.getElementById("anadir-zona")) {
      return;
    }
    e.preventDefault();
    svg.setPointerCapture(e.pointerId);
    var rect = document.createElementNS("http://www.w3.org/2000/svg", "rect");
    rect.setAttribute("class", "zona-nueva");
    svg.appendChild(rect);
    dibujo = {svg: svg, rect: rect, inicio: fraccion(svg, e)};
  });
  document.addEventListener("pointermove", function (e) {
    if (!dibujo) {
      return;
    }
    var c = caja(dibujo.inicio, fraccion(dibujo.svg, e));
    var vista = dibujo.svg.viewBox.baseVal;
    dibujo.rect.setAttribute("x", c.x * vista.width);
    dibujo.rect.setAttribute("y", c.y * vista.height);
    dibujo.rect.setAttribute("width", c.w * vista.width);
    dibujo.rect.setAttribute("height", c.h * vista.height);
  });
  document.addEventListener("pointerup", function (e) {
    if (!dibujo) {
      return;
    }
    var d = dibujo;
    dibujo = null;
    var c = caja(d.inicio, fraccion(d.svg, e));
    if (c.w < 0.005 || c.h < 0.005) {
      d.rect.remove();
      return;
    }
    var valores = {pagina: d.svg.dataset.pagina, x: c.x, y: c.y, ancho: c.w, alto: c.h};
    Object.keys(valores).forEach(function (k) {
      var v = valores[k];
      document.getElementById("zona-" + k).value = k === "pagina" ? v : (100 * v).toFixed(2);
    });
    var boton = document.getElementById("anadir-zona");
    boton.form.action = "#pagina-" + d.svg.dataset.pagina;
    boton.click();
  });

  document.addEventListener("htmx:afterSettle", function (e) {
    preparar();
    var anuncio = document.querySelector("[data-anuncio]");
    if (anuncio) {
      anunciar(anuncio.dataset.anuncio);
    }
    if (e.target.id === "contenido") {
      window.scrollTo(0, 0);
      enfocar(e.target);
    }
  });

  ["htmx:responseError", "htmx:sendError"].forEach(function (nombre) {
    document.addEventListener(nombre, function (e) {
      if (e.detail.elt.id === "proceso") {
        return; // la consulta automática se repite sola
      }
      var aviso = document.getElementById("fallo-conexion");
      aviso.hidden = false;
      aviso.focus();
    });
  });

  // Menú principal: por debajo de 768 px se pliega en el botón «Menú». Sin este código se ve entero.
  function prepararMenu() {
    var boton = document.querySelector(".boton-menu");
    if (!boton) {
      return;
    }
    var menu = document.getElementById(boton.getAttribute("aria-controls"));
    boton.closest(".cabecera").setAttribute("data-plegable", "");
    boton.hidden = false;
    function mostrar(abierto) {
      boton.setAttribute("aria-expanded", abierto ? "true" : "false");
      menu.classList.toggle("abierto", abierto);
    }
    boton.addEventListener("click", function () {
      mostrar(boton.getAttribute("aria-expanded") !== "true");
    });
    menu.addEventListener("keydown", function (e) {
      if (e.key === "Escape") {
        mostrar(false);
        boton.focus();
      }
    });
  }

  // Zona de subida: se resalta mientras se arrastra un fichero encima. Soltarlo lo hace el propio control.
  ["dragenter", "dragleave", "drop"].forEach(function (evento) {
    document.addEventListener(evento, function (e) {
      if (e.target instanceof HTMLInputElement && e.target.type === "file") {
        e.target.classList.toggle("arrastrando", evento === "dragenter");
      }
    });
  });

  document.addEventListener("DOMContentLoaded", function () {
    prepararMenu();
    preparar();
    var errores = document.querySelector("[data-errores]");
    if (errores) {
      enfocar(document);
    }
  });
})();
