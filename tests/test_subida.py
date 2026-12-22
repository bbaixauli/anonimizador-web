import logging
import re
from datetime import timedelta
from types import SimpleNamespace

import pymupdf
import pytest
from ayuda_almacen import guardado
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from auditoria.models import Registro
from motor.aislado import Limite, ejecutar
from parametros.valores import guardar as guardar_parametros
from trabajos import antivirus, subida, tareas
from trabajos.formularios import Ficheros
from trabajos.models import Consumo, Contenido, Documento, Trabajo
from trabajos.subida import Rechazo, es_pdf

pytestmark = pytest.mark.django_db
EICAR = "Win.Test.EICAR_HDB-1"


def pdf(paginas=1, texto="Hola", **guardar) -> bytes:
    doc = pymupdf.open()
    for _ in range(paginas):
        p = doc.new_page()
        if texto:
            p.insert_text((72, 72), texto)
    return doc.tobytes(**guardar)


def fichero(datos: bytes, nombre="Informe de Ana Ruiz.pdf"):
    return SimpleUploadedFile(nombre, datos, content_type="application/pdf")


def validar(f):
    """Las dos partes de la comprobación: la inmediata, al subir, y la que se hace después."""
    r = subida.recibir(f)
    try:
        return SimpleNamespace(nombre=r.nombre, paginas=subida.comprobar(r.datos(), r.formato))
    except Rechazo as e:
        subida.auditar(e)
        raise


def rechazo(datos, nombre="Informe de Ana Ruiz.pdf") -> Rechazo:
    with pytest.raises(Rechazo) as e:
        validar(fichero(datos, nombre))
    return e.value


# --- Proceso aislado


def ejecutar_prueba(nombre, segundos=5, **argumentos):
    return ejecutar(
        f"tests.ayuda_aislado:{nombre}", b"datos", memoria_mb=512, segundos=segundos, **argumentos
    )


def test_aislado_devuelve_el_resultado():
    assert ejecutar_prueba("eco", a=1) == {"longitud": 5, "argumentos": {"a": 1}}


@pytest.mark.parametrize(
    ("funcion", "motivo", "segundos"),
    [("memoria", "memoria", 5), ("bucle", "tiempo", 1), ("abortar", "fallo", 5)],
)
def test_aislado_limita_y_sobrevive(funcion, motivo, segundos):
    with pytest.raises(Limite) as e:
        ejecutar_prueba(funcion, segundos)
    assert e.value.motivo == motivo


def test_aislado_registra_el_fallo_sin_el_mensaje(caplog):
    with caplog.at_level(logging.WARNING, logger="motor"), pytest.raises(Limite) as e:
        ejecutar("tests.ayuda_aislado:fallar", b"secreto 12345678Z", memoria_mb=512, segundos=5)
    assert e.value.motivo == "fallo"
    texto = caplog.text
    assert "tests.ayuda_aislado:fallar" in texto and "ValueError" in texto and "ayuda_aislado.py" in texto
    assert "secreto" not in texto and "12345678Z" not in texto


def test_aislado_registra_lo_que_registra_el_motor(caplog):
    with caplog.at_level(logging.WARNING):
        assert ejecutar_prueba("registrar") == 1
    assert [(r.name, r.getMessage()) for r in caplog.records] == [("motor.prueba", "aviso del motor")]


def test_aislado_no_puede_escribir_ficheros(tmp_path):
    ruta = tmp_path / "copia"
    with pytest.raises(Limite):
        ejecutar_prueba("escribir", ruta=str(ruta))
    assert not ruta.exists() or ruta.stat().st_size == 0


def test_aislado_no_recibe_las_claves(monkeypatch):
    monkeypatch.setenv("CLAVES_CIFRADO", "secreta")
    variables = ejecutar_prueba("entorno")
    assert "CLAVES_CIFRADO" not in variables and "CLAVE_SECRETA" not in variables


# --- Validación


def test_la_cabecera_decide_y_no_la_extension():
    assert es_pdf(b"%PDF-1.7\n") and es_pdf(b"\n" * 100 + b"%PDF-1.4")
    assert not es_pdf(b"PK\x03\x04") and not es_pdf(b"\0" * 2000 + b"%PDF-")
    assert rechazo(b"PK\x03\x04 esto es un docx").codigo == "tipo"
    aceptado = validar(fichero(pdf(3), "sin extension"))
    assert aceptado.paginas == 3 and aceptado.nombre == "sin extension"


@pytest.mark.parametrize(
    ("datos", "codigo"),
    [
        (pdf(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="a", owner_pw="b"), "cifrado"),
        (pdf(texto=""), "vacio"),
        (b"%PDF-1.7\nesto no es un PDF", "danado"),
    ],
)
def test_pdf_que_no_se_puede_tratar(datos, codigo):
    r = rechazo(datos)
    assert r.codigo == codigo and r.mensaje
    registro = Registro.objects.get()
    assert registro.operacion == "rechazar_fichero" and registro.detalle == {"motivo": codigo}
    assert "Ana" not in str(vars(registro))


def test_pdf_con_permisos_restringidos_se_acepta():
    datos = pdf(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="b", permissions=0)
    assert validar(fichero(datos)).paginas == 1


def test_limites_de_tamano_y_paginas():
    guardar_parametros("documentos", {"tamano": 1, "paginas": 2})
    assert rechazo(b"%PDF-" + b"0" * 1024**2).mensaje == "ocupa más de 1 MB."
    assert rechazo(pdf(3)).mensaje == "tiene 3 páginas y el máximo es 2. Divídelo en varios documentos."


def test_un_pdf_que_agota_los_limites_se_rechaza(monkeypatch):
    def agotar(*args, **kw):
        raise Limite("memoria")

    monkeypatch.setattr(subida, "ejecutar", agotar)
    assert rechazo(pdf()).codigo == "complejo"


def test_se_usan_los_limites_configurados(monkeypatch):
    guardar_parametros("proceso", {"memoria": 300, "tiempo": 30})
    llamadas = []
    monkeypatch.setattr(subida, "ejecutar", lambda *a, **kw: llamadas.append(kw) or {"paginas": 1})
    validar(fichero(pdf()))
    assert llamadas == [{"memoria_mb": 300, "segundos": 30}]


# --- Antivirus


def test_antivirus_limpio(clamd):
    datos = pdf(paginas=40)  # varios trozos
    assert validar(fichero(datos)).paginas == 40
    assert clamd["recibido"] == datos


def test_antivirus_detecta_una_amenaza(clamd):
    clamd["respuesta"] = f"stream: {EICAR} FOUND\0".encode()
    r = rechazo(pdf())
    assert r.codigo == "virus" and "amenaza" in r.mensaje
    assert Registro.objects.get().detalle == {"motivo": "virus", "amenaza": EICAR}


def test_sin_antivirus_disponible_no_se_acepta(clamd, settings):
    clamd["respuesta"] = b"INSTREAM size limit exceeded. ERROR\0"
    assert rechazo(pdf()).codigo == "antivirus"
    settings.CLAMAV = "127.0.0.1:1"
    assert rechazo(pdf()).codigo == "antivirus"


def test_antivirus_desactivado(settings):
    settings.CLAMAV = ""
    assert not antivirus.activo()
    assert validar(fichero(pdf())).paginas == 1


# --- Formulario y almacenamiento


def test_formulario_con_varios_ficheros():
    buenos = [fichero(pdf(), "a.pdf"), fichero(pdf(2), "b.pdf")]
    form = Ficheros(files={"ficheros": buenos})
    assert form.is_valid()
    assert [(a.nombre, a.formato, a.comprobado) for a in form.cleaned_data["ficheros"]] == [
        ("a.pdf", "pdf", False),
        ("b.pdf", "pdf", False),
    ]

    form = Ficheros(files={"ficheros": [fichero(pdf(), "a.pdf"), fichero(b"hola", "falso.pdf")]})
    assert not form.is_valid()
    assert form.errors["ficheros"] == [
        "«falso.pdf» no tiene un formato admitido. Se admiten PDF, Word (DOCX), PowerPoint (PPTX), Excel (XLSX), TXT, CSV, Markdown, JPG, PNG y TIFF, comprobados por su contenido; los de texto, en UTF-8, UTF-16 o Windows-1252."
    ]
    assert Ficheros(files={}).errors["ficheros"] == ["Elige al menos un documento."]


def test_formulario_respeta_el_maximo_por_lote():
    guardar_parametros("documentos", {"ficheros": 2})
    form = Ficheros(files={"ficheros": [fichero(pdf())]}, ya=2)
    assert form.errors["ficheros"] == ["Se admiten 2 documentos por trabajo."]


def test_guardar_cifra_nombre_y_contenido(django_user_model):
    t = Trabajo.objects.create(propietario=django_user_model.objects.create(username="ana"), tipo="documento")
    datos = pdf(texto="Ana Ruiz")
    docs = subida.guardar(t, [subida.recibir(fichero(datos))])
    assert docs[0].abrir(Contenido.Tipo.NOMBRE) == b"Informe de Ana Ruiz.pdf"
    assert docs[0].abrir(Contenido.Tipo.ORIGINAL) == datos
    for c in Contenido.objects.all():
        assert b"Ana Ruiz" not in guardado(c) and b"%PDF" not in guardado(c)


def test_aislado_devuelve_un_fichero():
    informe, datos = ejecutar("tests.ayuda_aislado:fichero", b"abc\0", memoria_mb=512, segundos=5)
    assert informe == {"tamano": 4} and datos == b"\0cba"


# --- Comprobación en segundo plano


@pytest.fixture
def ana(django_user_model):
    return django_user_model.objects.create(username="ana")


def subir(trabajo, *contenidos):
    return subida.guardar(
        trabajo, [subida.recibir(fichero(c, f"f{i}.pdf")) for i, c in enumerate(contenidos)]
    )


def test_al_subir_solo_se_comprueban_tamano_y_formato(ana, monkeypatch):
    analizados = []
    monkeypatch.setattr(subida, "comprobar", lambda datos, formato: analizados.append(formato) or 1)
    t = Trabajo.objects.create(propietario=ana, tipo="lote")
    (d,) = subir(t, pdf())
    d.refresh_from_db()
    assert not analizados and d.estado == Documento.Estado.VALIDANDO and d.encolado


def test_el_fichero_admitido_queda_listo_con_sus_paginas(ana, django_capture_on_commit_callbacks):
    t = Trabajo.objects.create(propietario=ana, tipo="lote")
    with django_capture_on_commit_callbacks(execute=True):
        (d,) = subir(t, pdf(3))
    d.refresh_from_db()
    assert (d.estado, d.paginas, d.ejecucion) == (Documento.Estado.EN_COLA, 3, None)
    assert d.abrir(Contenido.Tipo.ORIGINAL)


def test_el_fichero_rechazado_pierde_el_contenido_y_conserva_el_nombre(
    ana, django_capture_on_commit_callbacks
):
    guardar_parametros("documentos", {"paginas": 2})
    t = Trabajo.objects.create(propietario=ana, tipo="lote")
    with django_capture_on_commit_callbacks(execute=True):
        (d,) = subir(t, pdf(3))
    d.refresh_from_db()
    assert (d.estado, d.error, d.detalle_error) == (Documento.Estado.RECHAZADO, "paginas", {"n": 3, "max": 2})
    assert d.mensaje_error == "tiene 3 páginas y el máximo es 2. Divídelo en varios documentos."
    assert d.abrir(Contenido.Tipo.ORIGINAL) is None and d.abrir(Contenido.Tipo.NOMBRE) == b"f0.pdf"
    registro = Registro.objects.get()
    assert (registro.usuario, registro.trabajo, registro.detalle) == ("ana", t.pk, {"motivo": "paginas"})


def test_un_mensaje_repetido_no_comprueba_dos_veces(ana, monkeypatch):
    llamadas = []
    monkeypatch.setattr(subida, "comprobar", lambda datos, formato: llamadas.append(1) or 1)
    t = Trabajo.objects.create(propietario=ana, tipo="lote")
    (d,) = subir(t, pdf())
    tareas.validar(str(d.pk))
    tareas.validar(str(d.pk))
    assert len(llamadas) == 1


def test_un_error_inesperado_rechaza_el_fichero(ana, monkeypatch):
    def fallar(datos, formato):
        raise RuntimeError("fallo")

    monkeypatch.setattr(subida, "comprobar", fallar)
    t = Trabajo.objects.create(propietario=ana, tipo="lote")
    (d,) = subir(t, pdf())
    tareas.validar(str(d.pk))
    d.refresh_from_db()
    assert (d.estado, d.error) == (Documento.Estado.RECHAZADO, "interno")


def _enviado(ana, *contenidos):
    """Trabajo enviado con los ficheros aún sin comprobar."""
    t = Trabajo.objects.create(propietario=ana, tipo="lote")
    docs = subir(t, *contenidos)
    t.guardar_privado({"infotipos": {}, "excepciones": []})
    assert t.enviar({"procedimiento": "anonimizar", "modo": "tokenizar"}) == []
    assert t.estado == Trabajo.Estado.VALIDANDO and not Consumo.objects.exists()
    return t, docs


def test_el_trabajo_enviado_entra_en_la_cola_al_comprobar_el_ultimo(ana, monkeypatch):
    encolados = []
    monkeypatch.setattr(tareas.procesar, "apply_async", lambda args, countdown: encolados.append(args[0]))
    t, (a, b) = _enviado(ana, pdf(1), pdf(2))
    tareas.validar(str(a.pk))
    t.refresh_from_db()
    assert t.estado == Trabajo.Estado.VALIDANDO
    tareas.validar(str(b.pk))
    t.refresh_from_db()
    assert t.estado == Trabajo.Estado.EN_COLA
    assert sorted(Consumo.objects.values_list("paginas", flat=True)) == [1, 2]


def test_si_se_rechaza_un_fichero_no_se_procesa_ninguno(ana):
    guardar_parametros("documentos", {"paginas": 2})
    t, (a, b) = _enviado(ana, pdf(1), pdf(3))
    tareas.validar(str(a.pk))
    tareas.validar(str(b.pk))
    t.refresh_from_db()
    assert (t.estado, t.motivo) == (Trabajo.Estado.RECHAZADO, "ficheros_rechazados") and t.caduca
    assert dict(t.documentos.values_list("orden", "estado")) == {1: "cancelado", 2: "rechazado"}
    assert set(Contenido.objects.values_list("tipo", flat=True)) == {"nombre"}
    assert not Consumo.objects.exists()
    assert Registro.objects.filter(operacion="terminar_trabajo", resultado="rechazado").exists()


def test_si_se_supera_un_limite_al_conocer_las_paginas_se_rechaza(ana):
    guardar_parametros("limites", {"activos": True, "modo": "bloqueo", "usuario_paginas_dia": 2})
    t, (a,) = _enviado(ana, pdf(3))
    tareas.validar(str(a.pk))
    t.refresh_from_db()
    assert (t.estado, t.motivo) == (Trabajo.Estado.RECHAZADO, "limite_superado")


def test_no_se_envia_un_trabajo_con_ficheros_rechazados(ana):
    guardar_parametros("documentos", {"paginas": 2})
    t = Trabajo.objects.create(propietario=ana, tipo="lote")
    (d,) = subir(t, pdf(3))
    tareas.validar(str(d.pk))
    with pytest.raises(ValueError, match="rechazados"):
        t.enviar({"procedimiento": "anonimizar", "modo": "tokenizar"})
    t.refresh_from_db()
    assert t.estado == Trabajo.Estado.BORRADOR


def test_recuperar_vuelve_a_pedir_la_comprobacion_perdida(ana, monkeypatch):
    pedidos = []
    monkeypatch.setattr(tareas.validar, "apply_async", lambda args, **kw: pedidos.append(args[0]))
    t = Trabajo.objects.create(propietario=ana, tipo="lote")
    (d,) = subir(t, pdf())
    Documento.objects.filter(pk=d.pk).update(encolado=timezone.now() - timedelta(hours=1))
    tareas.recuperar()
    assert Documento.objects.get(pk=d.pk).encolado > timezone.now() - timedelta(minutes=1)


# --- Aviso de la comprobación en los pasos siguientes (#183)


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("ldap_de_prueba")
@pytest.mark.parametrize("con_antivirus", [False, True])
def test_el_aviso_de_la_comprobacion_dice_lo_que_se_hace_y_se_actualiza(
    client, monkeypatch, settings, con_antivirus
):
    from ayuda_ldap import entrar

    settings.CLAMAV = "127.0.0.1:3310" if con_antivirus else ""
    monkeypatch.setattr(tareas.validar, "apply_async", lambda args: None)  # se comprueba a mano, después
    entrar(client, "usuario")
    r = client.post("/documento/", {"ficheros": fichero(pdf(), "e.pdf")})
    paso = r["Location"]
    html = client.get(paso).content.decode()
    aviso = re.search(r'<div id="comprobacion"([^>]*)>(.*?)</div>\s*</div>', html, re.DOTALL)
    assert (
        aviso and 'hx-trigger="every 2s"' in aviso.group(1) and 'hx-select="#comprobacion"' in aviso.group(1)
    )
    if con_antivirus:
        assert "Se está comprobando 1 documento con el antivirus." in aviso.group(2)
    else:
        assert "Se está comprobando que 1 documento se puede tratar." in aviso.group(2)
        assert "antivirus" not in aviso.group(2)
    # Al terminar, la consulta siguiente ya no muestra el aviso ni sigue preguntando.
    settings.CLAMAV = ""
    tareas.validar(str(Documento.objects.get().pk))
    html = client.get(paso, headers={"X-Sondeo": "1"}).content.decode()
    assert '<div id="comprobacion">\n\n</div>' in html
