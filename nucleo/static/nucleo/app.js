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

  // Una zona dibujada con el ratón rellena los campos de la zona y se añade. Con la herramienta «Zona en
  // negro»; sin JavaScript no hay herramientas.
  var dibujo = null;
  function herramienta() {
    var vista = document.querySelector(".revision-vista");
    return vista ? vista.dataset.herramienta : "zona";
  }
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
    if (!svg || e.button !== 0 || !document.getElementById("anadir-zona") || herramienta() !== "zona") {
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
      d.rect.remove(); // un clic, no una zona
      return;
    }
    var valores = {pagina: d.svg.dataset.pagina, x: c.x, y: c.y, ancho: c.w, alto: c.h};
    Object.keys(valores).forEach(function (k) {
      var v = valores[k];
      document.getElementById("zona-" + k).value = k === "pagina" ? v : (100 * v).toFixed(2);
    });
    document.getElementById("anadir-zona").click(); // sin recargar: la vista se queda donde está
  });

  // Revisión compacta (#171): pestañas para el resultado y el texto, la lista de datos con buscador, filtro,
  // orden y «Mostrar más», y las marcas, que siguen a las decisiones sin volver a pedir la página.
  // Lo que se ve (pestaña, filtros, datos abiertos) se recuerda en la sesión para la siguiente vista previa.
  var revision = null;

  function guardado(almacen, clave) {
    try {
      return JSON.parse(almacen.getItem(clave));
    } catch (e) {
      return null;
    }
  }
  function guardar(almacen, clave, valor) {
    try {
      almacen.setItem(clave, JSON.stringify(valor));
    } catch (e) {
      // sin almacenamiento, se pierde al recargar
    }
  }
  function formato(texto, valores) {
    return texto.replace(/%\((\w+)\)s|%s/g, function (todo, nombre) {
      return nombre ? valores[nombre] : valores.s;
    });
  }
  function marcas(clave) {
    return document.querySelectorAll(
      '#previa [data-clave="' + clave + '"], svg [data-clave="' + clave + '"]'
    );
  }

  function prepararPestanas() {
    var lista = document.querySelector(".pestanas");
    if (!lista) {
      return;
    }
    var pestanas = Array.prototype.slice.call(lista.querySelectorAll("[role=tab]"));
    lista.hidden = false;
    pestanas.forEach(function (p) {
      var panel = document.getElementById(p.getAttribute("aria-controls"));
      panel.setAttribute("role", "tabpanel");
      panel.setAttribute("aria-labelledby", p.id);
      panel.tabIndex = 0;
      panel.querySelector("h2").classList.add("oculto");
    });
    function elegir(pestana, enfocar) {
      pestanas.forEach(function (p) {
        var elegida = p === pestana;
        p.setAttribute("aria-selected", elegida ? "true" : "false");
        p.tabIndex = elegida ? 0 : -1;
        document.getElementById(p.getAttribute("aria-controls")).hidden = !elegida;
      });
      if (enfocar) {
        pestana.focus();
      }
      if (revision.ventana) {
        revision.ventana.cerrar(false);
      }
      revision.estado.pestana = pestana.id;
      revision.guardar();
    }
    revision.pestana = function (id) {
      elegir(document.getElementById(id));
    };
    lista.addEventListener("click", function (e) {
      var p = e.target.closest("[role=tab]");
      if (p) {
        elegir(p);
      }
    });
    lista.addEventListener("keydown", function (e) {
      var i = pestanas.indexOf(document.activeElement);
      var destino = {ArrowLeft: i - 1, ArrowRight: i + 1, Home: 0, End: pestanas.length - 1}[e.key];
      if (i < 0 || destino === undefined) {
        return;
      }
      e.preventDefault();
      elegir(pestanas[(destino + pestanas.length) % pestanas.length], true);
    });
    elegir(document.getElementById(revision.estado.pestana) || pestanas[0]);
  }

  function prepararLista() {
    var ul = document.getElementById("lista-datos");
    if (!ul) {
      return;
    }
    var form = ul.form || ul.closest("form");
    var elementos = Array.prototype.slice.call(ul.children);
    var buscar = document.getElementById("buscar-dato");
    var tipo = document.getElementById("tipo-dato");
    var orden = document.getElementById("orden-datos");
    var mas = document.getElementById("mas-datos");
    var cuantos = document.getElementById("cuantos-datos");
    var maximo = Number(ul.dataset.maximo);
    var visibles = maximo;
    var estado = revision.estado;

    function normalizar(texto) {
      return texto.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().trim();
    }
    elementos.forEach(function (li) {
      li.valor = li.querySelector(".valor").textContent;
    });

    function aplicar() {
      var texto = normalizar(buscar.value);
      var n = 0;
      elementos.forEach(function (li) {
        var coincide = (!tipo.value || li.dataset.tipo === tipo.value) &&
          (!texto || normalizar(li.valor).indexOf(texto) >= 0);
        n += coincide;
        li.hidden = !coincide || n > visibles;
      });
      mas.hidden = n <= visibles;
      // Solo si no se ven todos.
      cuantos.hidden = n === elementos.length && n <= visibles;
      cuantos.textContent = n === 0 ? cuantos.dataset.ninguno :
        formato(cuantos.dataset.texto, {n: Math.min(n, visibles), total: n});
    }
    function ordenar() {
      var o = orden.value;
      function porAparicion(a, b) {
        return a.dataset.orden - b.dataset.orden;
      }
      function textoDe(li) {
        return o === "tipo" ? li.querySelector(".tipo").textContent : li.valor;
      }
      elementos.sort(function (a, b) {
        if (o === "veces") {
          return b.dataset.veces - a.dataset.veces || porAparicion(a, b);
        }
        if (o === "tipo" || o === "valor") {
          return textoDe(a).localeCompare(textoDe(b), "es", {sensitivity: "base"}) || porAparicion(a, b);
        }
        return porAparicion(a, b);
      });
      elementos.forEach(function (li) {
        ul.appendChild(li);
      });
    }
    function recontar() {
      // Los recuentos del filtro por tipo, que cambian al cambiar el tipo de un dato.
      var cuentas = {};
      elementos.forEach(function (li) {
        cuentas[li.dataset.tipo] = (cuentas[li.dataset.tipo] || 0) + 1;
      });
      Array.prototype.slice.call(tipo.options, 1).forEach(function (o) {
        o.textContent = o.dataset.nombre + " (" + (cuentas[o.value] || 0) + ")";
        delete cuentas[o.value];
      });
      Object.keys(cuentas).forEach(function (codigo) {
        var li = ul.querySelector('[data-tipo="' + codigo + '"]');
        var o = new Option("", codigo);
        o.dataset.nombre = li.querySelector(".tipo").textContent;
        o.textContent = o.dataset.nombre + " (" + cuentas[codigo] + ")";
        tipo.add(o);
      });
    }
    function recordar() {
      estado.buscar = buscar.value;
      estado.tipo = tipo.value;
      revision.guardar();
    }

    Array.prototype.slice.call(tipo.options, 1).forEach(function (o) {
      o.dataset.nombre = o.textContent.replace(/ \(\d+\)$/, "");
    });
    document.querySelector(".filtros-datos").hidden = false;
    buscar.value = estado.buscar || "";
    tipo.value = estado.tipo || "";
    if (tipo.selectedIndex < 0) {
      tipo.value = "";
    }
    orden.value = guardado(localStorage, "anonimizador.revision.orden") || "aparicion";
    if (orden.selectedIndex < 0) {
      orden.value = "aparicion";
    }
    ordenar();
    aplicar();

    buscar.addEventListener("input", function () {
      visibles = maximo;
      aplicar();
      recordar();
    });
    buscar.addEventListener("keydown", function (e) {
      if (e.key === "Enter") {
        e.preventDefault(); // no envía el formulario
      }
    });
    tipo.addEventListener("change", function () {
      visibles = maximo;
      aplicar();
      recordar();
    });
    orden.addEventListener("change", function () {
      guardar(localStorage, "anonimizador.revision.orden", orden.value);
      ordenar();
      aplicar();
    });
    mas.addEventListener("click", function () {
      var antes = elementos.filter(function (li) { return !li.hidden; }).length;
      visibles += maximo;
      aplicar();
      var siguiente = elementos.filter(function (li) { return !li.hidden; })[antes];
      if (siguiente) {
        siguiente.querySelector("summary").focus();
      }
    });

    // Las decisiones se ven al momento en las marcas y en el resumen del dato.
    var textos = ul.dataset;
    var previa = document.getElementById("previa");
    function actualizar(li) {
      var clave = li.dataset.clave;
      var marcada = form.querySelector('input[name="grupo-' + clave + '"]:checked');
      var decision = marcada ? marcada.value : "todas";
      var select = document.getElementById("infotipo-" + clave);
      var nombre = select.options[select.selectedIndex].text;
      var cambia = li.dataset.tipo !== select.value;
      li.dataset.tipo = select.value;
      li.querySelector(".tipo").textContent = nombre;
      var ocultas = 0;
      var total = 0;
      Array.prototype.forEach.call(marcas(clave), function (m) {
        var casilla = document.getElementById("aparicion-" + m.dataset.aparicion);
        var oculta = decision === "todas" || (decision === "elegir" && (!casilla || casilla.checked));
        if (m.tagName.toLowerCase() === "rect") {
          m.classList.remove("zona-oculta", "zona-queda");
          m.classList.add(oculta ? "zona-oculta" : "zona-queda");
          var titulo = m.querySelector("title");
          if (titulo) {
            titulo.textContent = nombre;
          }
          return;
        }
        m.classList.remove("oculta", "queda");
        m.classList.add(oculta ? "oculta" : "queda");
        m.querySelector(".etiqueta").textContent =
          "[" + (oculta ? formato(previa.dataset.oculta, {s: nombre}) : previa.dataset.queda) + "]";
        total += 1;
        ocultas += oculta;
      });
      var e = li.querySelector(".estado-dato");
      e.dataset.estado = ocultas === total ? "oculta" : ocultas === 0 ? "queda" : "parte";
      e.textContent = textos[e.dataset.estado];
      if (cambia) {
        recontar();
      }
    }
    form.addEventListener("change", function (e) {
      var li = e.target.closest("#lista-datos > li");
      if (li) {
        actualizar(li);
      }
      var grafico = /^grafico-(\d+)$/.exec(e.target.id);
      if (grafico) {
        Array.prototype.forEach.call(
          document.querySelectorAll('svg [data-grafico="' + grafico[1] + '"]'),
          function (r) {
            r.classList.remove("zona-oculta", "zona-queda");
            r.classList.add(e.target.checked ? "zona-oculta" : "zona-queda");
          }
        );
      }
    });

    // Al abrir un dato se resaltan sus marcas y se lleva la vista a la primera.
    ul.addEventListener("toggle", function (e) {
      var li = e.target.closest("li");
      Array.prototype.forEach.call(marcas(li.dataset.clave), function (m) {
        m.classList.toggle("resaltada", e.target.open);
      });
      if (e.target.open && revision.listo) {
        var primera = Array.prototype.filter.call(marcas(li.dataset.clave), function (m) {
          return m.closest("[hidden]") === null;
        })[0];
        if (primera) {
          primera.scrollIntoView({block: "nearest"});
        }
      }
    }, true);

    revision.abrir = function (clave) {
      var li = ul.querySelector('li[data-clave="' + clave + '"]');
      if (!li) {
        return;
      }
      if (li.hidden) {
        buscar.value = "";
        tipo.value = "";
        visibles = Math.max(maximo, Math.ceil((elementos.indexOf(li) + 1) / maximo) * maximo);
        aplicar();
        recordar();
      }
      var detalles = li.querySelector("details");
      detalles.open = true;
      var resumen = detalles.querySelector("summary");
      resumen.focus({preventScroll: true});
      resumen.scrollIntoView({block: "nearest"});
    };
  }

  // Herramientas sobre el resultado (#171): «Seleccionar», por defecto, o «Zona en negro» para dibujar.
  function prepararHerramientas() {
    var grupo = document.querySelector(".herramientas");
    if (!grupo) {
      return;
    }
    var vista = grupo.closest(".revision-vista");
    var guardada = document.getElementById("herramienta-" + revision.estado.herramienta);
    if (guardada) {
      guardada.checked = true;
    }
    grupo.hidden = false;
    vista.dataset.herramienta = grupo.querySelector("input:checked").value;
    grupo.addEventListener("change", function (e) {
      vista.dataset.herramienta = e.target.value;
      revision.estado.herramienta = e.target.value;
      revision.guardar();
      if (revision.ventana) {
        revision.ventana.cerrar(false);
      }
    });
  }

  // Ventana de una marca (#171): al pinchar un dato en la página o en el texto, lo que se sabe de él y los
  // botones para decidir, que cambian los mismos campos del formulario que la lista.
  function prepararVentana(form) {
    var v = document.getElementById("ventana-marca");
    if (!v) {
      return;
    }
    var vista = v.parentNode;
    var titulo = document.getElementById("ventana-titulo");
    var estado = v.querySelector(".ventana-estado");
    var campoTipo = v.querySelector(".ventana-tipo");
    var selTipo = document.getElementById("ventana-infotipo");
    var contexto = v.querySelector(".ventana-contexto");
    var acciones = v.querySelector(".ventana-acciones");
    var textos = v.dataset;
    var actual = null;

    function copia(origen) {
      return Array.prototype.map.call(origen.childNodes, function (n) {
        return n.cloneNode(true);
      });
    }
    function avisar(campo) {
      campo.dispatchEvent(new Event("change", {bubbles: true}));
    }
    function decidir(clave, valor) {
      var opcion = document.getElementById("grupo-" + clave + "-" + valor);
      opcion.checked = true;
      avisar(opcion);
    }
    function decisionDe(clave) {
      var marcada = form.querySelector('input[name="grupo-' + clave + '"]:checked');
      return marcada ? marcada.value : "todas";
    }
    // Una aparición: se pasa a «Elegir dónde se oculta» con las demás como estaban.
    function marcarAparicion(clave, id, oculta) {
      var casillas = Array.prototype.slice.call(
        document.querySelectorAll("#dato-" + clave + ' input[id^="aparicion-"]')
      );
      var antes = decisionDe(clave);
      if (antes !== "elegir") {
        casillas.forEach(function (c) {
          c.checked = antes === "todas";
        });
      }
      document.getElementById("aparicion-" + id).checked = oculta;
      var marcadas = casillas.filter(function (c) { return c.checked; }).length;
      decidir(clave, marcadas === casillas.length ? "todas" : marcadas === 0 ? "ninguna" : "elegir");
    }
    function boton(texto, accion, sigue) {
      var b = document.createElement("button");
      b.type = "button";
      b.className = "secundario";
      b.textContent = texto;
      b.addEventListener("click", function () {
        accion();
        if (sigue !== false) {
          pintar();
          colocar();
          var primero = acciones.querySelector("button");
          if (primero) {
            primero.focus();
          }
        }
      });
      acciones.appendChild(b);
    }
    function oculta(marca) {
      return marca.classList.contains("zona-oculta") || marca.classList.contains("oculta");
    }

    // Lo seleccionado, en la página o en el texto, que no se ha detectado: cuántas veces aparece y añadirlo
    // solo ahí o en todas. Se añade con los campos de «Añadir un dato».
    function pintarSeleccion() {
      var sel = actual.seleccion;
      var completo = textoCompleto();
      var n = contar(completo, sel.texto);
      titulo.textContent = "«" + sel.texto + "»";
      var largo = sel.texto.length > 200;
      estado.textContent = largo ? textos.largo : n > 1 ? formato(textos.aparece, {s: n}) : textos.apareceUna;
      var nuevo = document.getElementById("nuevo-infotipo");
      selTipo.replaceChildren.apply(selTipo, copia(nuevo));
      selTipo.value = revision.estado.tipoAnadido || nuevo.value;
      if (selTipo.selectedIndex < 0) {
        selTipo.value = nuevo.value;
      }
      delete selTipo.dataset.clave;
      campoTipo.hidden = largo;
      var negrita = document.createElement("strong");
      negrita.textContent = completo.slice(sel.inicio, sel.fin);
      contexto.replaceChildren(
        "…" + completo.slice(Math.max(0, sel.inicio - 40), sel.inicio), negrita,
        completo.slice(sel.fin, sel.fin + 40) + "…"
      );
      contexto.hidden = false;
      function anadir(boton, campos) {
        Object.keys(campos).forEach(function (id) {
          document.getElementById(id).value = campos[id];
        });
        document.getElementById("nuevo-infotipo").value = selTipo.value;
        revision.estado.tipoAnadido = selTipo.value;
        revision.guardar();
        cerrar(false);
        document.getElementById(boton).click();
      }
      if (!largo) {
        if (n > 1) {
          boton(textos.anadirEsta, function () {
            anadir("anadir-aparicion", {"nuevo-inicio": sel.inicio, "nuevo-fin": sel.fin});
          }, false);
          boton(formato(textos.anadirTodas, {s: n}), function () {
            anadir("anadir-termino", {"nuevo-texto": sel.texto});
          }, false);
        } else {
          // Si aparece una vez, o no aparece como palabras completas, se añade justo lo seleccionado.
          boton(textos.anadir, function () {
            anadir("anadir-aparicion", {"nuevo-inicio": sel.inicio, "nuevo-fin": sel.fin});
          }, false);
        }
      }
      boton(textos.cancelar, function () { cerrar(true); }, false);
    }

    function pintar() {
      acciones.textContent = "";
      if (actual.seleccion) {
        pintarSeleccion();
        return;
      }
      if (actual.dataset.grafico !== undefined) {
        var casilla = document.getElementById("grafico-" + actual.dataset.grafico);
        titulo.textContent = document.querySelector('label[for="' + casilla.id + '"]').textContent;
        campoTipo.hidden = contexto.hidden = true;
        estado.textContent = casilla.checked ? textos.oculta : textos.queda;
        boton(casilla.checked ? textos.no : textos.si, function () {
          casilla.checked = !casilla.checked;
          avisar(casilla);
        });
        boton(textos.lista, function () {
          cerrar(false);
          document.getElementById("bloque-graficos").open = true;
          casilla.focus();
        }, false);
        return;
      }
      var clave = actual.dataset.clave;
      var id = actual.dataset.aparicion;
      var li = form.querySelector('#lista-datos > li[data-clave="' + clave + '"]');
      var veces = Number(li.dataset.veces);
      var seOculta = oculta(actual);
      titulo.textContent = li.querySelector(".valor").textContent;
      estado.textContent = (veces === 1 ? textos.unaVez : formato(textos.veces, {s: veces})) + " · " +
        (seOculta ? textos.oculta : textos.queda);
      var select = document.getElementById("infotipo-" + clave);
      selTipo.replaceChildren.apply(selTipo, copia(select));
      selTipo.value = select.value;
      selTipo.dataset.clave = clave;
      campoTipo.hidden = false;
      var etiqueta = document.querySelector('label[for="aparicion-' + id + '"]') || li.querySelector(".contexto");
      contexto.hidden = !etiqueta;
      if (etiqueta) {
        contexto.replaceChildren.apply(contexto, copia(etiqueta));
      }
      var decision = decisionDe(clave);
      if (veces > 1) {
        boton(seOculta ? textos.estaNo : textos.estaSi, function () {
          marcarAparicion(clave, id, !seOculta);
        });
        if (decision !== "ninguna") {
          boton(textos.ninguna, function () { decidir(clave, "ninguna"); });
        }
        if (decision !== "todas") {
          boton(textos.todas, function () { decidir(clave, "todas"); });
        }
      } else {
        boton(seOculta ? textos.no : textos.si, function () {
          decidir(clave, seOculta ? "ninguna" : "todas");
        });
      }
      boton(textos.lista, function () {
        cerrar(false);
        revision.abrir(clave);
      }, false);
    }
    function colocar() {
      var r = (actual.ancla || actual).getBoundingClientRect();
      var base = vista.getBoundingClientRect();
      // Debajo de la marca; encima si debajo no cabe y encima sí (abajo puede estar la barra de botones).
      var barra = document.querySelector(".barra-revision");
      var limite = barra && getComputedStyle(barra).position === "sticky" ?
        barra.getBoundingClientRect().top : window.innerHeight;
      var encima = r.bottom + 6 + v.offsetHeight > limite && r.top - 6 - v.offsetHeight > 0;
      v.style.top = (encima ? r.top - base.top - 6 - v.offsetHeight : r.bottom - base.top + 6) + "px";
      var izquierda = Math.min(r.left - base.left, vista.clientWidth - v.offsetWidth);
      v.style.left = Math.max(0, izquierda) + "px";
      // Si no cabe ni debajo ni encima, se desplaza la página lo justo para verla entera.
      var caja = v.getBoundingClientRect();
      var sobra = caja.bottom + 8 - limite;
      if (sobra > 0) {
        window.scrollBy(0, Math.min(sobra, caja.top - 8));
      }
    }
    function soltar() {
      if (actual && actual.seleccion) {
        if (actual.limpiar) {
          actual.limpiar();
        }
      } else if (actual) {
        actual.classList.remove("elegida");
      }
    }
    function abrir(marca) {
      soltar();
      actual = marca;
      if (!marca.seleccion) {
        marca.classList.add("elegida");
      }
      pintar();
      v.hidden = false;
      colocar();
      v.focus({preventScroll: true});
    }
    function cerrar(volver) {
      if (v.hidden) {
        return;
      }
      v.hidden = true;
      var marca = actual;
      soltar();
      actual = null;
      if (volver) {
        var enTexto = marca && (marca.seleccion ? marca.enTexto : marca.closest("#previa"));
        var foco = enTexto ? document.getElementById("previa") :
          vista.querySelector(".herramientas:not([hidden]) input:checked") || vista;
        foco.focus({preventScroll: true});
      }
    }

    selTipo.addEventListener("change", function () {
      if (!selTipo.dataset.clave) {
        return; // una selección: el tipo se usa al añadirla
      }
      var select = document.getElementById("infotipo-" + selTipo.dataset.clave);
      select.value = selTipo.value;
      avisar(select);
    });
    v.addEventListener("click", function (e) {
      if (e.target.closest("[data-cerrar]")) {
        cerrar(true);
      }
    });
    v.addEventListener("keydown", function (e) {
      if (e.key === "Escape") {
        e.preventDefault();
        cerrar(true);
      }
    });
    function clic(e) {
      // Por la ruta del evento: un botón de la ventana ya se ha redibujado cuando llega aquí.
      if (!e.target.closest || e.composedPath().indexOf(v) >= 0) {
        return;
      }
      var previa = document.getElementById("previa");
      var enTexto = previa && previa.contains(e.target);
      var enPagina = e.target.closest("svg[data-pagina]");
      if (enTexto && !window.getSelection().isCollapsed) {
        return; // se está seleccionando texto (ver `seleccionEnTexto`)
      }
      if (enPagina && herramienta() !== "seleccionar") {
        return; // la selección o la zona ya se ha tratado al soltar
      }
      var marca = e.target.closest("svg [data-clave], svg [data-grafico], #previa [data-clave]");
      if (marca) {
        abrir(marca);
      } else {
        cerrar(false);
      }
    }
    revision.ventana = {
      cerrar: cerrar,
      clic: clic,
      seleccion: abrir,
      recolocar: function () {
        if (actual) {
          colocar();
        }
      }
    };
  }

  // Una sola vez: la ventana cambia cuando la página se actualiza sin recargarse.
  document.addEventListener("click", function (e) {
    if (revision && revision.ventana) {
      revision.ventana.clic(e);
    }
  });
  window.addEventListener("resize", function () {
    if (revision && revision.ventana) {
      revision.ventana.recolocar();
    }
  });

  // El texto completo, como lo tiene el servidor: el de la vista previa sin las etiquetas de los datos.
  function textoHasta(contenedor, desplazamiento) {
    var previa = document.getElementById("previa");
    var r = document.createRange();
    r.setStart(previa, 0);
    if (contenedor === undefined) {
      r.setEnd(previa, previa.childNodes.length);
    } else {
      r.setEnd(contenedor, desplazamiento);
    }
    var copia = r.cloneContents();
    Array.prototype.forEach.call(copia.querySelectorAll(".etiqueta"), function (e) {
      e.remove();
    });
    return copia.textContent;
  }
  function textoCompleto() {
    return textoHasta();
  }
  // Las veces que aparece como palabras completas, sin distinguir mayúsculas: como `revision.buscar`.
  function contar(texto, termino) {
    var palabras = termino.split(/\s+/).filter(Boolean).map(function (p) {
      return p.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    });
    if (!palabras.length) {
      return 0;
    }
    var patron = new RegExp(
      "(?<![\\p{L}\\p{N}_])" + palabras.join("\\s+") + "(?![\\p{L}\\p{N}_])", "giu"
    );
    return (texto.match(patron) || []).length;
  }
  // Un tramo del texto ampliado a palabras completas y sin espacios en los extremos.
  function ajustarTramo(texto, a, b) {
    var letra = /[\p{L}\p{N}_]/u;
    while (a > 0 && letra.test(texto[a - 1]) && letra.test(texto[a])) {
      a--;
    }
    while (b < texto.length && letra.test(texto[b]) && letra.test(texto[b - 1])) {
      b++;
    }
    while (a < b && /\s/.test(texto[a])) {
      a++;
    }
    while (b > a && /\s/.test(texto[b - 1])) {
      b--;
    }
    return {inicio: a, fin: b, texto: texto.slice(a, b).replace(/\s+/g, " ")};
  }

  // Seleccionar en el texto: al soltar, la ventana ofrece añadir lo seleccionado.
  function seleccionEnTexto() {
    var previa = document.getElementById("previa");
    var s = window.getSelection();
    if (!revision || !revision.ventana || !previa || s.isCollapsed || !s.rangeCount) {
      return;
    }
    var r = s.getRangeAt(0);
    if (!previa.contains(r.startContainer) || !previa.contains(r.endContainer)) {
      return;
    }
    var tramo = ajustarTramo(
      textoCompleto(), textoHasta(r.startContainer, r.startOffset).length,
      textoHasta(r.endContainer, r.endOffset).length
    );
    if (tramo.fin > tramo.inicio) {
      revision.ventana.seleccion({seleccion: tramo, ancla: r, enTexto: true});
    }
  }
  document.addEventListener("mouseup", function (e) {
    var previa = document.getElementById("previa");
    if (previa && previa.contains(e.target)) {
      setTimeout(seleccionEnTexto); // cuando la selección ya está hecha
    }
  });

  // Seleccionar texto sobre la página: se arrastra de una palabra a otra. Las palabras y dónde están se piden
  // al servidor la primera vez, por página.
  var arrastre = null;
  function palabrasDe(svg) {
    if (!svg.palabras) {
      svg.palabras = fetch(svg.dataset.palabras, {credentials: "same-origin"})
        .then(function (r) { return r.ok ? r.json() : {palabras: []}; })
        .then(function (d) { return d.palabras; }, function () { return []; });
    }
    return svg.palabras;
  }
  function puntoEn(svg, e) {
    var f = fraccion(svg, e);
    var vista = svg.viewBox.baseVal;
    return {x: f.x * vista.width, y: f.y * vista.height};
  }
  function masCercana(palabras, punto) {
    var mejor = null;
    var distancia = Infinity;
    palabras.forEach(function (p) {
      var dx = Math.max(p[2] - punto.x, 0, punto.x - (p[2] + p[4]));
      var dy = Math.max(p[3] - punto.y, 0, punto.y - (p[3] + p[5]));
      var d = dx * dx + dy * dy;
      if (d < distancia) {
        distancia = d;
        mejor = p;
      }
    });
    return mejor;
  }
  function pintarArrastre(a) {
    a.grupo.textContent = "";
    if (!a.primera || !a.ultima) {
      return;
    }
    a.inicio = Math.min(a.primera[0], a.ultima[0]);
    a.fin = Math.max(a.primera[1], a.ultima[1]);
    a.palabras.forEach(function (p) {
      if (p[0] >= a.inicio && p[1] <= a.fin) {
        var r = document.createElementNS("http://www.w3.org/2000/svg", "rect");
        r.setAttribute("x", p[2]);
        r.setAttribute("y", p[3]);
        r.setAttribute("width", p[4]);
        r.setAttribute("height", p[5]);
        a.grupo.appendChild(r);
      }
    });
  }
  document.addEventListener("pointerdown", function (e) {
    var svg = e.target.closest && e.target.closest("svg[data-palabras]");
    if (!svg || e.button !== 0 || herramienta() !== "texto" || !revision || !revision.ventana) {
      return;
    }
    e.preventDefault();
    svg.setPointerCapture(e.pointerId);
    revision.ventana.cerrar(false);
    var grupo = document.createElementNS("http://www.w3.org/2000/svg", "g");
    grupo.setAttribute("class", "seleccion-texto");
    svg.appendChild(grupo);
    var a = arrastre = {svg: svg, grupo: grupo, palabras: [], inicial: puntoEn(svg, e), punto: puntoEn(svg, e)};
    palabrasDe(svg).then(function (palabras) {
      a.palabras = palabras;
      a.primera = masCercana(palabras, a.inicial);
      a.ultima = masCercana(palabras, a.punto);
      if (arrastre === a) {
        pintarArrastre(a);
      } else {
        terminarArrastre(a); // se soltó antes de tener las palabras
      }
    });
  });
  document.addEventListener("pointermove", function (e) {
    if (!arrastre) {
      return;
    }
    arrastre.punto = puntoEn(arrastre.svg, e);
    if (arrastre.palabras.length) {
      arrastre.ultima = masCercana(arrastre.palabras, arrastre.punto);
      pintarArrastre(arrastre);
    }
  });
  function terminarArrastre(a) {
    if (!a.palabras.length) {
      return; // aún no han llegado: se termina al llegar
    }
    pintarArrastre(a);
    var ancla = a.grupo.lastChild;
    if (!ancla) {
      a.grupo.remove();
      return;
    }
    var tramo = ajustarTramo(textoCompleto(), a.inicio, a.fin);
    revision.ventana.seleccion({
      seleccion: tramo,
      ancla: ancla,
      limpiar: function () { a.grupo.remove(); }
    });
  }
  document.addEventListener("pointerup", function (e) {
    if (!arrastre) {
      return;
    }
    var a = arrastre;
    arrastre = null;
    a.punto = puntoEn(a.svg, e);
    if (a.palabras.length) {
      a.ultima = masCercana(a.palabras, a.punto);
    }
    terminarArrastre(a);
  });

  function prepararRevision() {
    var form = document.getElementById("revision");
    if (!form || !form.dataset.trabajo) {
      return;
    }
    var clave = "anonimizador.revision." + form.dataset.trabajo;
    revision = {
      estado: guardado(sessionStorage, clave) || {},
      guardar: function () {
        guardar(sessionStorage, clave, revision.estado);
      }
    };
    prepararPestanas();
    prepararLista();
    prepararHerramientas();
    prepararVentana(form);
    // Los apartados que estaban abiertos lo siguen estando. Los que abre la propia página no se cierran.
    (revision.estado.abiertos || []).forEach(function (id) {
      var d = document.getElementById(id);
      if (d && form.contains(d)) {
        d.open = true;
      }
    });
    form.addEventListener("toggle", function () {
      revision.estado.abiertos = Array.prototype.map.call(form.querySelectorAll("details[open]"), function (d) {
        return d.id;
      });
      revision.guardar();
    }, true);
    // Tras restaurar lo anterior, para no mover la vista al cargar.
    setTimeout(function () {
      revision.listo = true;
    });
  }

  // La revisión cambia sin recargarse al añadir, deshacer, rehacer o pedir la vista previa (#171): las
  // imágenes de las páginas se conservan (`hx-preserve`), y también la posición, la lista y el foco.
  var antesDeRevisar = null;
  document.addEventListener("htmx:beforeRequest", function (e) {
    var form = e.detail.elt.closest && e.detail.elt.closest("#revision");
    if (!form) {
      antesDeRevisar = null;
      return;
    }
    var datos = document.querySelector(".revision-datos");
    antesDeRevisar = {
      foco: document.activeElement && document.activeElement.id,
      lista: datos ? datos.scrollTop : 0,
      ventana: window.scrollY
    };
  });

  document.addEventListener("htmx:afterSettle", function (e) {
    preparar();
    var anuncio = document.querySelector("[data-anuncio]");
    if (anuncio) {
      anunciar(anuncio.dataset.anuncio);
    }
    if (e.target.id === "contenido" && antesDeRevisar && document.getElementById("revision")) {
      var antes = antesDeRevisar;
      antesDeRevisar = null;
      prepararRevision();
      var datos = document.querySelector(".revision-datos");
      if (datos) {
        datos.scrollTop = antes.lista;
      }
      window.scrollTo(0, antes.ventana);
      var error = e.target.querySelector(".aviso-error[role=alert]:not([hidden])");
      var foco = document.getElementById(antes.foco);
      if (error) {
        error.setAttribute("tabindex", "-1");
        error.focus({preventScroll: true});
        error.scrollIntoView({block: "nearest"});
      } else if (foco && !foco.disabled && foco.offsetParent !== null) {
        foco.focus({preventScroll: true});
      } else {
        var titulo = document.getElementById("titulo-anadidos") || document.getElementById("titulo-datos");
        titulo.setAttribute("tabindex", "-1");
        titulo.focus({preventScroll: true});
      }
      return;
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
    prepararRevision();
    var errores = document.querySelector("[data-errores]");
    if (errores) {
      enfocar(document);
    }
  });
})();
