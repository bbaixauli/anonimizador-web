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

  document.addEventListener("htmx:afterSettle", function (e) {
    if (e.target.id === "contenido") {
      window.scrollTo(0, 0);
      enfocar(e.target);
    }
  });

  ["htmx:responseError", "htmx:sendError"].forEach(function (nombre) {
    document.addEventListener(nombre, function () {
      var aviso = document.getElementById("fallo-conexion");
      aviso.hidden = false;
      aviso.focus();
    });
  });

  document.addEventListener("DOMContentLoaded", function () {
    var errores = document.querySelector("[data-errores]");
    if (errores) {
      enfocar(document);
    }
  });
})();
