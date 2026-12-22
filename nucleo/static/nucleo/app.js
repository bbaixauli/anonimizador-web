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
    prepararSecciones();
  }

  // Qué datos ocultar (#172): secciones que recuerdan si se dejaron plegadas, con un resumen al día, y casillas
  // para marcar o desmarcar un grupo entero. Sin este código, las secciones se pliegan igual y cada tipo de dato
  // se marca por separado.
  var SECCION = "anonimizador.seccion.";

  function leerEstado(clave) {
    try {
      return window.localStorage.getItem(SECCION + clave);
    } catch (e) {
      return null; // almacenamiento desactivado
    }
  }

  function guardarEstado(clave, abierta) {
    try {
      window.localStorage.setItem(SECCION + clave, abierta ? "abierta" : "plegada");
    } catch (e) {
      // sin almacenamiento, no se recuerda
    }
  }

  function casillas(raiz, selector) {
    return Array.prototype.slice.call(raiz.querySelectorAll(selector || 'input[type="checkbox"]:not([data-todos])'));
  }

  function marcadas(lista) {
    return lista.filter(function (c) { return c.checked; });
  }

  function actualizarSecciones(raiz) {
    casillas(raiz, "[data-todos]").forEach(function (todos) {
      var grupo = casillas(todos.closest("fieldset"));
      var n = marcadas(grupo).length;
      todos.checked = n === grupo.length;
      todos.indeterminate = n > 0 && n < grupo.length;
    });
    var datos = raiz.querySelector('[data-seccion="datos"]');
    if (datos) {
      var tipos = casillas(datos);
      datos.querySelector("[data-resumen]").textContent = datos.dataset.formato
        .replace("{n}", marcadas(tipos).length).replace("{total}", tipos.length);
    }
    var excepciones = raiz.querySelector('[data-seccion="excepciones"]');
    if (excepciones) {
      var listas = marcadas(casillas(excepciones)).length;
      var texto = excepciones.querySelector("textarea");
      var terminos = texto ? texto.value.split("\n").filter(function (l) { return l.trim(); }).length : 0;
      excepciones.querySelector("[data-resumen]").textContent = listas || terminos
        ? excepciones.dataset.formato.replace("{listas}", listas).replace("{terminos}", terminos)
        : excepciones.dataset.vacio;
    }
    var opciones = raiz.querySelector('[data-seccion="opciones"]');
    if (opciones) {
      var nombres = marcadas(casillas(opciones)).map(function (c) {
        var etiqueta = opciones.querySelector('label[for="' + c.id + '"]');
        return etiqueta ? etiqueta.textContent.split(":")[0].trim() : "";
      });
      opciones.querySelector("[data-resumen]").textContent = nombres.length
        ? opciones.dataset.formato.replace("{lista}", nombres.join(", "))
        : opciones.dataset.vacio;
    }
  }

  function prepararSecciones() {
    var raiz = document.querySelector(".secciones:not([data-preparada])");
    if (!raiz) {
      return;
    }
    raiz.setAttribute("data-preparada", "");
    casillas(raiz, "details[data-seccion]").forEach(function (seccion) {
      var estado = leerEstado(seccion.dataset.seccion);
      if (estado && !seccion.hasAttribute("data-error")) {
        seccion.open = estado === "abierta";
      }
      seccion.addEventListener("toggle", function () {
        guardarEstado(seccion.dataset.seccion, seccion.open);
      });
    });
    casillas(raiz, "fieldset.grupo").forEach(function (grupo) {
      if (!casillas(grupo).length) {
        return;
      }
      var etiqueta = document.createElement("label");
      var todos = document.createElement("input");
      var oculto = document.createElement("span");
      etiqueta.className = "todos";
      todos.type = "checkbox";
      todos.setAttribute("data-todos", "");
      oculto.className = "oculto";
      oculto.textContent = " (" + grupo.querySelector("legend").textContent.trim() + ")";
      etiqueta.append(todos, " " + raiz.dataset.todos, oculto);
      grupo.querySelector("legend").after(etiqueta);
    });
    var datos = raiz.querySelector('[data-seccion="datos"] .opciones');
    if (datos) {
      var botones = document.createElement("div");
      botones.className = "marcar-todos";
      [["marcar", true], ["desmarcar", false]].forEach(function (b) {
        var boton = document.createElement("button");
        boton.type = "button";
        boton.className = "secundario";
        boton.textContent = raiz.dataset[b[0]];
        boton.setAttribute("data-marcar-todos", b[1] ? "1" : "");
        botones.append(boton);
      });
      datos.before(botones);
    }
    actualizarSecciones(raiz);
  }

  document.addEventListener("change", function (e) {
    var raiz = e.target.closest(".secciones");
    if (!raiz) {
      return;
    }
    if (e.target.matches("[data-todos]")) {
      casillas(e.target.closest("fieldset")).forEach(function (c) {
        if (!c.disabled) {
          c.checked = e.target.checked;
        }
      });
    }
    actualizarSecciones(raiz);
  });

  document.addEventListener("input", function (e) {
    var raiz = e.target.closest(".secciones");
    if (raiz && e.target.matches("textarea")) {
      actualizarSecciones(raiz);
    }
  });

  document.addEventListener("click", function (e) {
    var boton = e.target.closest("[data-marcar-todos]");
    if (!boton) {
      return;
    }
    var seccion = boton.closest("[data-seccion]");
    casillas(seccion).forEach(function (c) {
      if (!c.disabled) {
        c.checked = Boolean(boton.dataset.marcarTodos);
      }
    });
    actualizarSecciones(boton.closest(".secciones"));
  });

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
