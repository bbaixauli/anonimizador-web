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
    var botones = document.querySelectorAll("[data-copiar]");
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

  document.addEventListener("DOMContentLoaded", function () {
    preparar();
    var errores = document.querySelector("[data-errores]");
    if (errores) {
      enfocar(document);
    }
  });
})();
