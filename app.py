import csv
import hmac
import html
import io
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st
from gtts import gTTS

# =====================================================================
# Configuración general
# =====================================================================
st.set_page_config(
    page_title="Sistema de Llamado de Pacientes",
    page_icon="🏥",
    layout="wide",
)

ZONA_HORARIA = ZoneInfo("America/Bogota")
MAX_LLAMADOS = 3  # al tercer llamado se anuncia "Último llamado"

# --- Límites de seguridad (evitan que la app se caiga con datos o archivos exagerados) ---
MAX_PACIENTES_POR_CARGA = 1000      # nombres por cada carga (pegada o archivo)
MAX_PACIENTES_EN_FILA = 3000        # pacientes en espera en total
MAX_LARGO_NOMBRE = 80               # caracteres por nombre
MAX_LARGO_CONSULTORIO = 30          # caracteres del nombre del consultorio
MAX_FILAS_EXCEL = 5000              # filas que se leen de un Excel
MAX_PIXELES_IMAGEN = 40_000_000     # ~40 megapíxeles

# --- Acceso ---
INTENTOS_MAXIMOS = 5                # intentos fallidos antes de bloquear
MINUTOS_BLOQUEO = 5

# Palabras que van en minúscula dentro de un nombre (excepto si es la primera)
PARTICULAS = {
    "de", "del", "la", "las", "los", "y", "e",
    "da", "das", "do", "dos", "di", "van", "von", "der",
}

ESTILOS = """
<style>
.tarjeta {
    border-radius: 16px; padding: 18px 14px; margin-bottom: 10px;
    background: #f1f5f9; border: 3px solid #e2e8f0; text-align: center;
    min-height: 165px; display: flex; flex-direction: column; justify-content: center;
}
.tarjeta.activa { background: #dcfce7; border-color: #16a34a; }
.tarjeta.ultimo { background: #fee2e2; border-color: #dc2626; }
.tarjeta .cons {
    font-size: 1.05rem; font-weight: 700; color: #334155;
    text-transform: uppercase; letter-spacing: .05em;
}
.tarjeta .pac { font-size: 1.9rem; font-weight: 800; color: #0f172a; margin: 8px 0; line-height: 1.15; }
.tarjeta .libre { font-size: 1.3rem; color: #94a3b8; font-weight: 600; margin: 8px 0; }
.tarjeta .info { font-size: .95rem; color: #475569; }

/* Celular / pantallas angostas: consultorios uno debajo del otro (vertical) */
@media (max-width: 768px) {
    div[data-testid="stHorizontalBlock"] {
        flex-direction: column !important;
        flex-wrap: nowrap !important;
        gap: .5rem !important;
    }
    div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"],
    div[data-testid="stHorizontalBlock"] > div[data-testid="column"] {
        width: 100% !important;
        flex: 1 1 100% !important;
        min-width: 100% !important;
    }
    .tarjeta { min-height: 120px; }
    .tarjeta .pac { font-size: 1.6rem; }
}
</style>
"""


# =====================================================================
# Utilidades
# =====================================================================
def normalizar_nombre(texto: str) -> str:
    """Deja el nombre como 'Maria de los Angeles Garcia'.

    - Primera letra de cada palabra en mayúscula y el resto en minúscula
      (así la voz no deletrea nombres escritos todos en MAYÚSCULAS).
    - Quita numeración, viñetas, tabulaciones y signos sobrantes.
    - Deja en minúscula partículas como 'de', 'del', 'la', 'los'.
    """
    t = texto.replace("\t", " ")
    t = re.sub(r"[\d_]", " ", t)              # números (1., 2), documentos...)
    t = re.sub(r"[^\w\s'\-]", " ", t)         # viñetas, puntos, comas, etc.
    palabras = []
    for p in t.split():
        p = p.lower().strip("-'")
        if not p:
            continue
        if palabras and p in PARTICULAS:
            palabras.append(p)
        else:
            palabras.append("-".join(s[:1].upper() + s[1:] for s in p.split("-")))
    return " ".join(palabras)[:MAX_LARGO_NOMBRE].strip()


def procesar_lista(texto: str) -> list[str]:
    """Convierte el texto pegado en una lista de nombres limpios."""
    lineas = re.split(r"[\n;]", (texto or "")[:200_000])
    nombres = [normalizar_nombre(linea) for linea in lineas[:MAX_PACIENTES_POR_CARGA * 3]]
    return [n for n in nombres if len(n) >= 2][:MAX_PACIENTES_POR_CARGA]


# ---------------------------------------------------------------------
# Lectura de archivos adjuntos (Excel, CSV o texto)
# ---------------------------------------------------------------------
TIPOS_IMAGEN = ["jpg", "jpeg", "png", "webp", "bmp", "gif", "tif", "tiff", "heic", "heif"]
TIPOS_ARCHIVO = ["xlsx", "xlsm", "csv", "txt"] + TIPOS_IMAGEN
PALABRAS_NOMBRE = ("nombre", "paciente", "usuario")
PALABRAS_APELLIDO = ("apellido",)
# Columnas que pueden decir "nombre" o "paciente" pero NO son el nombre del paciente
PALABRAS_EXCLUIR = {
    "documento", "doc", "cedula", "cédula", "identificacion", "identificación", "id", "no", "nro",
    "numero", "número", "tipo", "eps", "entidad", "fecha", "hora", "telefono", "teléfono",
    "celular", "edad", "sexo", "genero", "género", "direccion", "dirección", "correo", "email",
    "medico", "médico", "doctor", "profesional", "especialidad", "acompañante", "responsable",
}


def _texto_celda(valor) -> str:
    return "" if valor is None else str(valor).strip()


def _decodificar(datos: bytes) -> str:
    datos = datos[:3_000_000]
    for codificacion in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return datos.decode(codificacion)
        except UnicodeDecodeError:
            continue
    return datos.decode("utf-8", errors="ignore")


def _parece_nombre(texto: str) -> bool:
    """Verdadero si la celda parece un nombre de persona (2 o más palabras con letras)."""
    letras = sum(ch.isalpha() for ch in texto)
    digitos = sum(ch.isdigit() for ch in texto)
    return letras >= 4 and digitos <= 2 and len(texto.split()) >= 2


def _es_encabezado(celda: str, palabras) -> bool:
    c = celda.lower()
    return any(p in c for p in palabras)


def _es_columna_excluida(celda: str) -> bool:
    return any(t in PALABRAS_EXCLUIR for t in re.findall(r"\w+", celda.lower()))


def nombres_desde_tabla(filas: list[list[str]]) -> list[str]:
    """Saca los nombres de una tabla (filas de Excel o CSV).

    - Si hay una fila de títulos con 'Nombre', 'Paciente' o 'Apellido', usa esas columnas
      (y junta Nombres + Apellidos si vienen separados).
    - Si no hay títulos, escoge la columna que más parece tener nombres de personas.
    """
    filas = [[_texto_celda(c) for c in f] for f in filas if any(_texto_celda(c) for c in f)]
    if not filas:
        return []

    # 1) Buscar fila de títulos en las primeras 10 filas
    for pos, fila in enumerate(filas[:10]):
        col_nombre = [j for j, c in enumerate(fila)
                      if _es_encabezado(c, PALABRAS_NOMBRE) and not _es_columna_excluida(c)]
        col_apellido = [j for j, c in enumerate(fila)
                        if _es_encabezado(c, PALABRAS_APELLIDO) and not _es_columna_excluida(c)]
        if col_nombre or col_apellido:
            columnas = col_nombre + [j for j in col_apellido if j not in col_nombre]
            resultado = []
            for f in filas[pos + 1:]:
                partes = [f[j] for j in columnas if j < len(f) and f[j]]
                if partes:
                    resultado.append(" ".join(partes))
            return resultado

    # 2) Sin títulos: la columna con más celdas que parecen nombres
    ancho = max(len(f) for f in filas)
    puntajes = [sum(1 for f in filas if j < len(f) and _parece_nombre(f[j])) for j in range(ancho)]
    mejor = max(range(ancho), key=lambda j: puntajes[j])
    if puntajes[mejor] == 0:
        # Ninguna celda con dos palabras: tomar la columna con más texto
        mejor = max(range(ancho), key=lambda j: sum(1 for f in filas if j < len(f)
                                                     and sum(ch.isalpha() for ch in f[j]) >= 3))
    return [f[mejor] for f in filas if mejor < len(f) and f[mejor]]


# ---------------------------------------------------------------------
# Lectura de imágenes (fotos o capturas de una lista) con OCR
# ---------------------------------------------------------------------
# Siglas y palabras que suelen aparecer en las listas pero no son parte del nombre
RUIDO_OCR = {
    "cc", "ti", "tl", "ce", "rc", "pa", "ms", "as", "pe", "nuip", "cn",
    "eps", "sura", "sanitas", "compensar", "famisanar", "salud", "total", "nueva", "coosalud",
    "mutual", "ser", "savia", "emssanar", "asmet", "capresoca", "cajacopi", "comfenalco",
    "dr", "dra", "am", "pm", "hora", "fecha", "cita", "control", "primera", "vez",
    "consulta", "externa", "medicina", "general", "agenda", "paciente", "pacientes",
    "nombre", "nombres", "apellido", "apellidos", "documento", "doc", "no", "nro", "edad",
}


def es_imagen(nombre_archivo: str) -> bool:
    return nombre_archivo.lower().rsplit(".", 1)[-1] in TIPOS_IMAGEN


def _umbral_otsu(imagen) -> int:
    """Calcula el mejor punto de corte entre texto y fondo (método de Otsu)."""
    hist = imagen.histogram()
    total = sum(hist)
    suma_total = sum(i * h for i, h in enumerate(hist))
    suma_fondo = peso_fondo = 0
    mejor, umbral = 0.0, 128
    for t in range(256):
        peso_fondo += hist[t]
        if peso_fondo == 0:
            continue
        peso_texto = total - peso_fondo
        if peso_texto == 0:
            break
        suma_fondo += t * hist[t]
        media_fondo = suma_fondo / peso_fondo
        media_texto = (suma_total - suma_fondo) / peso_texto
        varianza = peso_fondo * peso_texto * (media_fondo - media_texto) ** 2
        if varianza > mejor:
            mejor, umbral = varianza, t
    return umbral


def _versiones_imagen(datos: bytes):
    """Prepara la foto de varias formas; se usa la que mejor se lea."""
    from PIL import Image, ImageFilter, ImageOps
    try:  # fotos de iPhone (.heic)
        import pillow_heif
        pillow_heif.register_heif_opener()
    except ImportError:
        pass
    Image.MAX_IMAGE_PIXELS = MAX_PIXELES_IMAGEN   # rechaza imágenes gigantes/maliciosas
    imagen = Image.open(io.BytesIO(datos))
    imagen = ImageOps.exif_transpose(imagen)          # enderezar fotos de celular
    imagen = ImageOps.grayscale(imagen.convert("RGB"))
    lado = max(imagen.size)
    if lado < 1800 or lado > 3500:                    # tamaño cómodo para leer
        factor = (1800 if lado < 1800 else 3000) / lado
        imagen = imagen.resize((int(imagen.width * factor), int(imagen.height * factor)))
    suave = ImageOps.autocontrast(imagen.filter(ImageFilter.MedianFilter(3)))   # quita granitos
    umbral = _umbral_otsu(suave)
    blanco_negro = suave.point(lambda v: 255 if v > umbral else 0)
    return [ImageOps.autocontrast(imagen), suave, blanco_negro]


def limpiar_linea_ocr(linea: str) -> str:
    """Quita de una línea leída de la foto lo que no es nombre (horas, cédulas, siglas, EPS...)."""
    palabras = []
    for p in re.split(r"[\s|]+", linea):
        limpia = re.sub(r"[^\wáéíóúüñÁÉÍÓÚÜÑ\-]", "", p)
        if not limpia or any(ch.isdigit() for ch in limpia):
            continue
        if limpia.lower() in RUIDO_OCR or len(limpia) == 1 and limpia.lower() not in ("y", "e"):
            continue
        palabras.append(limpia)
    # Quitar restos sueltos al principio o al final ("e", "pd", "de"...)
    while palabras and (len(palabras[-1]) <= 2 or palabras[-1].lower() in PARTICULAS):
        palabras.pop()
    while palabras and len(palabras[0]) <= 2:
        palabras.pop(0)
    return normalizar_nombre(" ".join(palabras))


@st.cache_data(show_spinner="Leyendo la imagen…", max_entries=20)
def nombres_desde_imagen(datos: bytes) -> list[str]:
    """Lee el texto de una foto o captura y devuelve los posibles nombres, uno por línea."""
    import pytesseract
    idioma = "spa" if "spa" in pytesseract.get_languages(config="") else "eng"
    mejor: list[str] = []
    # Probar varias versiones de la imagen y formas de leer; quedarse con la que más nombres dé
    for imagen in _versiones_imagen(datos):
        for modo in ("--psm 4", "--psm 6"):
            texto = pytesseract.image_to_string(imagen, lang=idioma, config=modo)
            nombres = []
            for linea in texto.splitlines():
                nombre = limpiar_linea_ocr(linea)
                if len(nombre.split()) >= 2 and nombre not in nombres:   # al menos 2 palabras
                    nombres.append(nombre)
            if len(nombres) > len(mejor):
                mejor = nombres
    return mejor

def mensaje_error_lectura(e: Exception) -> str:
    texto = str(e)
    if "tesseract" in texto.lower() or type(e).__name__ == "TesseractNotFoundError":
        return "el lector de imágenes (Tesseract) no está instalado en este equipo."
    if type(e).__name__ == "DecompressionBombError" or "decompression bomb" in texto.lower():
        return "la imagen es demasiado grande; envía una foto de menor resolución."
    if "cannot identify image" in texto.lower():
        return "el formato de la imagen no es compatible; prueba con JPG o PNG."
    return texto


def leer_archivo_pacientes(nombre_archivo: str, datos: bytes) -> list[str]:
    """Devuelve la lista de nombres (ya corregidos) de un archivo adjunto."""
    extension = nombre_archivo.lower().rsplit(".", 1)[-1]
    if extension in ("xlsx", "xlsm"):
        from openpyxl import load_workbook
        libro = load_workbook(io.BytesIO(datos), read_only=True, data_only=True)
        hoja = libro.worksheets[0]
        filas = [list(f)[:50] for f in hoja.iter_rows(max_row=MAX_FILAS_EXCEL, values_only=True)]
        libro.close()
        crudos = nombres_desde_tabla(filas)
    elif extension == "csv":
        texto = _decodificar(datos)
        try:
            dialecto = csv.Sniffer().sniff(texto[:4096], delimiters=";,\t|")
        except csv.Error:
            class dialecto(csv.excel):
                delimiter = ";" if texto.count(";") > texto.count(",") else ","
        crudos = nombres_desde_tabla(list(csv.reader(io.StringIO(texto), dialecto)))
    elif extension == "txt":
        texto = _decodificar(datos)
        if "\t" in texto or ";" in texto:
            # Probablemente copiado de Excel: tratarlo como tabla
            separador = "\t" if "\t" in texto else ";"
            crudos = nombres_desde_tabla([linea.split(separador) for linea in texto.splitlines()])
        else:
            crudos = texto.splitlines()
    elif extension in TIPOS_IMAGEN:
        return nombres_desde_imagen(datos)
    elif extension == "xls":
        raise ValueError("el formato .xls antiguo no es compatible; en Excel usa «Guardar como» → .xlsx")
    else:
        raise ValueError("usa un archivo de Excel (.xlsx), .csv o .txt")

    # Corregir mayúsculas, quitar números, etc. y descartar celdas sin nombre
    nombres = [normalizar_nombre(n) for n in crudos]
    nombres = [n for n in nombres if len(n) >= 2 and not _es_encabezado(n, PALABRAS_NOMBRE + PALABRAS_APELLIDO)]
    return nombres[:MAX_PACIENTES_POR_CARGA]


def texto_consultorio(nombre: str) -> str:
    nombre = nombre.strip()
    return f"consultorio número {nombre}" if nombre.isdigit() else f"consultorio {nombre}"


def generar_voz(texto: str):
    """Genera el audio MP3 con acento colombiano. Devuelve bytes o None."""
    try:
        tts = gTTS(text=texto, lang="es", tld="com.co")
        fp = io.BytesIO()
        tts.write_to_fp(fp)
        return fp.getvalue()
    except Exception as e:  # sin internet, servicio caído, etc.
        poner_mensaje("error", f"No se pudo generar la voz (¿hay internet?): {e}")
        return None


def poner_mensaje(tipo: str, texto: str):
    st.session_state.mensaje = (tipo, texto)


def ahora() -> str:
    return datetime.now(ZONA_HORARIA).strftime("%H:%M:%S")


# =====================================================================
# Estado de la sesión
# =====================================================================
MODO_POR_CONSULTORIO = "Una lista por consultorio"
MODO_GENERAL = "Fila general compartida"

VALORES_INICIALES = {
    "fase": "configuracion",   # "configuracion" o "trabajo"
    "modo": MODO_POR_CONSULTORIO,
    "consultorios": [],        # [{"nombre": "1", "paciente": None, "llamados": 0, "fila": []}]
    "fila": [],                # fila general (solo en modo compartido)
    "resultados": [],         # [{"hora", "consultorio", "paciente", "resultado", "llamados"}]
    "historial": [],           # registro de cada llamado
    "mensaje": None,
    "audio": None,
    "audio_contador": 0,
    "ultimo_consultorio": None,
    "version_archivo": {},     # para limpiar el selector de archivo después de cargar
}
for clave, valor in VALORES_INICIALES.items():
    if clave not in st.session_state:
        st.session_state[clave] = type(valor)(valor) if isinstance(valor, (list, dict)) else valor


# =====================================================================
# Acciones (se ejecutan ANTES de dibujar la pantalla, así nada sale atrasado)
# =====================================================================
def es_por_consultorio() -> bool:
    return st.session_state.modo == MODO_POR_CONSULTORIO


def fila_de(i: int) -> list:
    """Devuelve la fila de la que toma pacientes el consultorio i."""
    if es_por_consultorio():
        return st.session_state.consultorios[i]["fila"]
    return st.session_state.fila


def total_en_espera() -> int:
    if es_por_consultorio():
        return sum(len(c["fila"]) for c in st.session_state.consultorios)
    return len(st.session_state.fila)


def iniciar_jornada():
    n = int(st.session_state.cfg_n)
    st.session_state.modo = st.session_state.get("cfg_modo", MODO_POR_CONSULTORIO)
    st.session_state.consultorios = [
        {"nombre": str(i + 1), "paciente": None, "llamados": 0, "fila": []} for i in range(n)
    ]
    st.session_state.fila = []
    st.session_state.resultados = []
    st.session_state.historial = []
    st.session_state.audio = None
    st.session_state.ultimo_consultorio = None
    st.session_state.fase = "trabajo"
    if es_por_consultorio():
        poner_mensaje("info", f"Se montaron {n} consultorio(s). Carga los pacientes de cada uno en su recuadro «📋 Cargar pacientes».")
    else:
        poner_mensaje("info", f"Se montaron {n} consultorio(s). Carga la lista general en «📋 Cargar pacientes a la fila general».")


def _agregar_a_fila(i: int, nombres: list[str], origen: str):
    espacio = MAX_PACIENTES_EN_FILA - total_en_espera()
    if espacio <= 0:
        poner_mensaje("error", f"La fila ya tiene el máximo de {MAX_PACIENTES_EN_FILA} pacientes en espera.")
        return
    nombres = nombres[:espacio]
    if i < 0:
        st.session_state.fila.extend(nombres)
        donde = "la fila general"
    else:
        st.session_state.consultorios[i]["fila"].extend(nombres)
        donde = f"el consultorio {st.session_state.consultorios[i]['nombre']}"
    poner_mensaje("success", f"📋 {len(nombres)} paciente(s) cargados {origen} en {donde}.")


def cargar_pacientes(i: int):
    """Carga la lista pegada en el recuadro del consultorio i (o en la fila general si i == -1)."""
    clave = "carga_general" if i < 0 else f"carga_{i}"
    nombres = procesar_lista(st.session_state.get(clave, ""))
    if not nombres:
        poner_mensaje("warning", "Pega al menos un nombre para cargar.")
        return
    _agregar_a_fila(i, nombres, "desde la lista pegada")
    st.session_state[clave] = ""


def clave_archivo(i: int) -> str:
    # La versión cambia después de cada carga para dejar vacío el selector de archivo.
    version = st.session_state.version_archivo.get(i, 0)
    return f"archivo_{'general' if i < 0 else i}_{version}"


def cargar_archivo(i: int):
    """Carga los pacientes del archivo adjunto en el consultorio i (o en la fila general si i == -1)."""
    archivo = st.session_state.get(clave_archivo(i))
    if archivo is None:
        poner_mensaje("warning", "Primero adjunta un archivo.")
        return
    try:
        if es_imagen(archivo.name):
            # De una foto se cargan los nombres ya revisados/corregidos en el cuadro
            nombres = procesar_lista(st.session_state.get("revision_" + clave_archivo(i), ""))
        else:
            nombres = leer_archivo_pacientes(archivo.name, archivo.getvalue())
    except Exception as e:
        poner_mensaje("error", f"No se pudo leer «{archivo.name}»: {mensaje_error_lectura(e)}")
        return
    if not nombres:
        poner_mensaje("warning", f"No se encontraron nombres de pacientes en «{archivo.name}».")
        return
    _agregar_a_fila(i, nombres, f"desde «{archivo.name}»")
    st.session_state.version_archivo[i] = st.session_state.version_archivo.get(i, 0) + 1


def renombrar_consultorio(i: int):
    nuevo = re.sub(r"[<>`*_#\[\]|\\]", "", (st.session_state.get(f"nombre_{i}") or ""))
    nuevo = " ".join(nuevo.split())[:MAX_LARGO_CONSULTORIO]
    if nuevo:
        st.session_state.consultorios[i]["nombre"] = nuevo


def anunciar(i: int):
    c = st.session_state.consultorios[i]
    destino = texto_consultorio(c["nombre"])
    if c["llamados"] >= MAX_LLAMADOS:
        frase = f"Último llamado. Paciente {c['paciente']}, por favor acérquese al {destino}."
    else:
        frase = f"Paciente {c['paciente']}, por favor acérquese al {destino}."

    audio = generar_voz(frase)
    if audio:
        # Un contador distinto en cada llamado obliga al navegador a reproducir
        # de nuevo aunque la frase sea idéntica (bytes extra al final del MP3
        # son ignorados por el reproductor).
        st.session_state.audio_contador += 1
        st.session_state.audio = audio + b"\x00" * st.session_state.audio_contador
        poner_mensaje("info", f"📢 {c['paciente']} → Consultorio {c['nombre']} (llamado #{c['llamados']})")

    st.session_state.ultimo_consultorio = i
    st.session_state.historial.insert(0, {
        "hora": ahora(),
        "paciente": c["paciente"],
        "consultorio": c["nombre"],
        "llamado": c["llamados"],
    })


ATENDIDO = "Atendido"
NO_ASISTIO = "No asistió"


def registrar_resultado(i: int, resultado: str):
    c = st.session_state.consultorios[i]
    st.session_state.resultados.append({
        "hora": ahora(),
        "i": i,
        "consultorio": c["nombre"],
        "paciente": c["paciente"],
        "resultado": resultado,
        "llamados": c["llamados"],
    })


def cerrar_paciente_actual(i: int, resultado: str = ATENDIDO):
    c = st.session_state.consultorios[i]
    if c["paciente"]:
        registrar_resultado(i, resultado)
    c["paciente"] = None
    c["llamados"] = 0


def llamar_siguiente(i: int):
    cerrar_paciente_actual(i)
    c = st.session_state.consultorios[i]
    fila = fila_de(i)
    if not fila:
        poner_mensaje("warning", f"No quedan pacientes en la fila del consultorio {c['nombre']}.")
        return
    c["paciente"] = fila.pop(0)
    c["llamados"] = 1
    anunciar(i)


def repetir_llamado(i: int):
    c = st.session_state.consultorios[i]
    if c["paciente"]:
        c["llamados"] += 1
        anunciar(i)


def marcar_atendido(i: int):
    nombre = st.session_state.consultorios[i]["paciente"]
    cerrar_paciente_actual(i)
    poner_mensaje("success", f"✅ {nombre} atendido en consultorio {st.session_state.consultorios[i]['nombre']}.")


def no_llego(i: int):
    """El paciente no se presentó todavía: pasa al final de la fila para llamarlo después."""
    c = st.session_state.consultorios[i]
    if c["paciente"]:
        fila_de(i).append(c["paciente"])
        poner_mensaje("warning", f"↩️ {c['paciente']} se llamará después: pasó al final de la fila del consultorio {c['nombre']}.")
    c["paciente"] = None
    c["llamados"] = 0


def no_asistio(i: int):
    """El paciente no se presentó: queda registrado como NO ATENDIDO para la estadística."""
    c = st.session_state.consultorios[i]
    nombre = c["paciente"]
    if nombre:
        cerrar_paciente_actual(i, NO_ASISTIO)
        poner_mensaje("error", f"❌ {nombre} quedó registrado como NO ATENDIDO en el consultorio {c['nombre']}.")


def devolver_a_fila(pos: int):
    """Un paciente marcado como no atendido llegó tarde: vuelve de primero a la fila de su consultorio."""
    resultados = st.session_state.resultados
    if 0 <= pos < len(resultados) and resultados[pos]["resultado"] == NO_ASISTIO:
        r = resultados.pop(pos)
        i = r["i"] if r["i"] < len(st.session_state.consultorios) else 0
        fila_de(i).insert(0, r["paciente"])
        poner_mensaje("success", f"↩️ {r['paciente']} llegó: volvió de primero a la fila del consultorio {r['consultorio']}.")


def contar(resultado: str, i: int | None = None) -> int:
    return sum(1 for r in st.session_state.resultados
               if r["resultado"] == resultado and (i is None or r["i"] == i))


def agregar_paciente():
    nombre = normalizar_nombre(st.session_state.get("nuevo_paciente", ""))
    if len(nombre) < 2:
        poner_mensaje("warning", "Escribe un nombre válido.")
        return
    if es_por_consultorio():
        i = int(st.session_state.get("nuevo_consultorio") or 0)
        fila = fila_de(i)
        donde = f"la fila del consultorio {st.session_state.consultorios[i]['nombre']}"
    else:
        fila = st.session_state.fila
        donde = "la fila general"
    if total_en_espera() >= MAX_PACIENTES_EN_FILA:
        poner_mensaje("error", f"La fila ya tiene el máximo de {MAX_PACIENTES_EN_FILA} pacientes en espera.")
        return
    if st.session_state.get("nuevo_prioritario"):
        fila.insert(0, nombre)
        poner_mensaje("success", f"➕ {nombre} agregado de PRIMERO en {donde}.")
    else:
        fila.append(nombre)
        poner_mensaje("success", f"➕ {nombre} agregado al final de {donde}.")
    st.session_state.nuevo_paciente = ""
    st.session_state.nuevo_prioritario = False


def quitar_de_fila(i: int, pos: int):
    fila = fila_de(i)
    if 0 <= pos < len(fila):
        nombre = fila.pop(pos)
        poner_mensaje("info", f"🗑️ {nombre} se quitó de la fila.")


def nueva_jornada():
    st.session_state.confirmar_nueva_jornada = False
    st.session_state.fase = "configuracion"
    st.session_state.audio = None
    for clave in [k for k in st.session_state.keys() if k.startswith(("nombre_", "carga_"))]:
        del st.session_state[clave]
    st.session_state.mensaje = None


def tabla_estadisticas() -> list[dict]:
    """Resumen por consultorio: atendidos, no asistieron, en espera y % de asistencia."""
    filas = []
    for i, c in enumerate(st.session_state.consultorios):
        atendidos = contar(ATENDIDO, i)
        no_asist = contar(NO_ASISTIO, i)
        cerrados = atendidos + no_asist
        filas.append({
            "Consultorio": c["nombre"],
            "Atendidos": atendidos,
            "No asistieron": no_asist,
            "En consulta": 1 if c["paciente"] else 0,
            "En espera": len(c["fila"]) if es_por_consultorio() else None,
            "% asistencia": round(100 * atendidos / cerrados) if cerrados else None,
        })
    atendidos, no_asist = contar(ATENDIDO), contar(NO_ASISTIO)
    cerrados = atendidos + no_asist
    filas.append({
        "Consultorio": "TOTAL",
        "Atendidos": atendidos,
        "No asistieron": no_asist,
        "En consulta": sum(1 for c in st.session_state.consultorios if c["paciente"]),
        "En espera": total_en_espera(),
        "% asistencia": round(100 * atendidos / cerrados) if cerrados else None,
    })
    if not es_por_consultorio():
        for f in filas[:-1]:
            f.pop("En espera")
        filas[-1]["En espera (fila general)"] = filas[-1].pop("En espera")
    return filas


def reporte_excel() -> bytes:
    """Reporte del día en Excel: resumen, atendidos, no atendidos, en espera y llamados."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    libro = Workbook()
    negrita = Font(bold=True, color="FFFFFF")
    fondo = PatternFill("solid", fgColor="1F4E78")

    def hoja(titulo: str, encabezados: list[str], filas: list[list], primera: bool = False):
        h = libro.active if primera else libro.create_sheet()
        h.title = titulo
        h.append(encabezados)
        for celda in h[1]:
            celda.font, celda.fill = negrita, fondo
        for f in filas:
            h.append(f)
        for j, enc in enumerate(encabezados, start=1):
            ancho = max([len(str(enc))] + [len(str(f[j - 1])) for f in filas if j - 1 < len(f)] + [8])
            h.column_dimensions[get_column_letter(j)].width = min(ancho + 2, 45)
        h.freeze_panes = "A2"
        return h

    resumen = tabla_estadisticas()
    encabezados = list(resumen[0].keys()) if es_por_consultorio() else list(resumen[-1].keys())
    resumen_hoja = hoja("Resumen", encabezados,
                        [[f.get(k) for k in encabezados] for f in resumen], primera=True)
    for celda in resumen_hoja[resumen_hoja.max_row]:
        celda.font = Font(bold=True)

    resultados = st.session_state.resultados
    hoja("Atendidos", ["Hora", "Consultorio", "Paciente", "Veces llamado"],
         [[r["hora"], r["consultorio"], r["paciente"], r["llamados"]]
          for r in resultados if r["resultado"] == ATENDIDO])
    hoja("No atendidos", ["Hora", "Consultorio", "Paciente", "Veces llamado"],
         [[r["hora"], r["consultorio"], r["paciente"], r["llamados"]]
          for r in resultados if r["resultado"] == NO_ASISTIO])

    espera = []
    if es_por_consultorio():
        for c in st.session_state.consultorios:
            espera += [[c["nombre"], p] for p in c["fila"]]
    else:
        espera = [["Fila general", p] for p in st.session_state.fila]
    espera += [[c["nombre"], f"{c['paciente']} (en consulta)"] for c in st.session_state.consultorios if c["paciente"]]
    hoja("Sin atender aún", ["Consultorio", "Paciente"], espera)

    hoja("Llamados", ["Hora", "Consultorio", "Paciente", "Llamado #"],
         [[h["hora"], h["consultorio"], h["paciente"], h["llamado"]]
          for h in reversed(st.session_state.historial)])

    salida = io.BytesIO()
    libro.save(salida)
    return salida.getvalue()


# =====================================================================
# Seguridad: clave de acceso
# =====================================================================
def clave_configurada() -> str:
    """La clave se guarda en los «Secrets» de Streamlit (nunca en el código ni en GitHub)."""
    try:
        return str(st.secrets.get("clave_acceso", "")).strip()
    except Exception:  # no hay archivo de secretos
        return ""


def verificar_clave():
    clave = clave_configurada()
    ahora_s = time.time()
    if ahora_s < st.session_state.get("bloqueado_hasta", 0):
        return
    escrita = st.session_state.get("clave_escrita", "")
    st.session_state.clave_escrita = ""
    if not escrita:
        return
    if clave and hmac.compare_digest(escrita.encode(), clave.encode()):
        st.session_state.autenticado = True
        st.session_state.intentos_fallidos = 0
        st.session_state.mensaje = None
    else:
        time.sleep(1.5)  # hace muy lento adivinar la clave probando muchas
        st.session_state.intentos_fallidos = st.session_state.get("intentos_fallidos", 0) + 1
        if st.session_state.intentos_fallidos >= INTENTOS_MAXIMOS:
            st.session_state.bloqueado_hasta = ahora_s + MINUTOS_BLOQUEO * 60
            st.session_state.intentos_fallidos = 0


def cerrar_sesion():
    st.session_state.autenticado = False


def boton_cerrar_sesion():
    if clave_configurada():
        st.button("🔒 Cerrar sesión", on_click=cerrar_sesion, width="stretch")
    else:
        st.warning("🔓 La app no tiene clave de acceso. Configúrala en Streamlit Cloud → "
                   "Settings → Secrets con:  \n`clave_acceso = \"tu-clave\"`")


def pantalla_acceso():
    st.title("🏥 Sistema de Llamado de Pacientes")
    st.subheader("🔒 Acceso restringido")
    restante = st.session_state.get("bloqueado_hasta", 0) - time.time()
    if restante > 0:
        st.error(f"Demasiados intentos fallidos. Espera {int(restante // 60) + 1} minuto(s) e intenta de nuevo.")
        return
    with st.form("form_acceso"):
        st.text_input("Clave de acceso", type="password", key="clave_escrita")
        st.form_submit_button("Entrar", type="primary", on_click=verificar_clave)
    fallidos = st.session_state.get("intentos_fallidos", 0)
    if fallidos:
        st.error(f"Clave incorrecta. Te quedan {INTENTOS_MAXIMOS - fallidos} intento(s).")


# =====================================================================
# Pantallas
# =====================================================================
def mostrar_mensaje():
    if st.session_state.mensaje:
        tipo, texto = st.session_state.mensaje
        getattr(st, tipo)(texto)


def pantalla_configuracion():
    st.title("🏥 Sistema de Llamado de Pacientes")
    st.subheader("Iniciar jornada")

    st.number_input(
        "¿Con cuántos consultorios vamos a trabajar?",
        min_value=1, max_value=12, value=2, step=1, key="cfg_n",
    )

    with st.expander("Opciones avanzadas"):
        st.radio(
            "¿Cómo se reparten los pacientes?",
            [MODO_POR_CONSULTORIO, MODO_GENERAL],
            key="cfg_modo",
            help="Por consultorio: cada médico tiene su propia lista. "
                 "Fila general: el consultorio que se desocupe llama al siguiente de una sola lista.",
        )

    st.button("▶️ Montar consultorios", type="primary", on_click=iniciar_jornada)

    st.divider()
    boton_cerrar_sesion()


def panel_carga(i: int):
    """Recuadro para cargar pacientes: pegando la lista o adjuntando un archivo.

    i es el número del consultorio, o -1 para la fila general.
    """
    destino = "la fila general" if i < 0 else "este consultorio"
    sufijo = "general" if i < 0 else str(i)
    pestaña_pegar, pestaña_adjuntar = st.tabs(["✍️ Pegar lista", "📎 Adjuntar archivo"])

    with pestaña_pegar:
        st.text_area(
            "Pacientes (uno por línea)",
            placeholder="MARIA GARCIA\njuan perez\n3. Ana Lopez",
            height=150,
            key="carga_general" if i < 0 else f"carga_{i}",
        )
        st.button(f"📥 Cargar a {destino}", key=f"btn_carga_{sufijo}",
                  on_click=cargar_pacientes, args=(i,), width="stretch")

    with pestaña_adjuntar:
        archivo = st.file_uploader(
            "Excel, CSV, texto o foto/captura de la lista",
            type=TIPOS_ARCHIVO,
            key=clave_archivo(i),
            help="Si el archivo tiene una columna llamada «Nombre», «Paciente» o «Apellidos» se usa esa. "
                 "Si no, se detecta sola la columna con los nombres. "
                 "Si es una foto, se leen los nombres y puedes corregirlos antes de cargar.",
        )
        if archivo is not None:
            try:
                vista = leer_archivo_pacientes(archivo.name, archivo.getvalue())
            except Exception as e:
                st.error(f"No se pudo leer el archivo: {mensaje_error_lectura(e)}")
                vista = None
            if vista and es_imagen(archivo.name):
                st.caption(f"Se leyeron **{len(vista)}** nombre(s) de la imagen. "
                           "Revísalos y corrige o borra lo que haga falta antes de cargar:")
                st.text_area("Nombres leídos (uno por línea)", value="\n".join(vista),
                             height=180, key="revision_" + clave_archivo(i))
                st.button(f"📥 Cargar estos nombres a {destino}", key=f"btn_archivo_{sufijo}",
                          on_click=cargar_archivo, args=(i,), type="primary", width="stretch")
            elif vista:
                st.caption(f"Se encontraron **{len(vista)}** paciente(s): " + ", ".join(vista[:5])
                           + (" …" if len(vista) > 5 else ""))
                st.button(f"📥 Cargar archivo a {destino}", key=f"btn_archivo_{sufijo}",
                          on_click=cargar_archivo, args=(i,), type="primary", width="stretch")
            elif vista is not None:
                st.warning("No se encontraron nombres de pacientes en este archivo."
                           + (" Prueba con una foto más nítida, derecha y con buena luz."
                              if es_imagen(archivo.name) else ""))


def tarjeta_consultorio(c: dict, resaltar: bool, en_espera: int | None) -> str:
    nombre_cons = html.escape(c["nombre"])
    faltan = f'<div class="info">En espera: {en_espera}</div>' if en_espera is not None else ""
    if c["paciente"]:
        clase = "ultimo" if c["llamados"] >= MAX_LLAMADOS else ("activa" if resaltar else "")
        etiqueta = "ÚLTIMO LLAMADO" if c["llamados"] >= MAX_LLAMADOS else f"Llamado {c['llamados']} de {MAX_LLAMADOS}"
        cuerpo = (
            f'<div class="pac">{html.escape(c["paciente"])}</div>'
            f'<div class="info">{etiqueta}</div>'
        )
    else:
        clase = ""
        cuerpo = '<div class="libre">Disponible</div>'
    return f'<div class="tarjeta {clase}"><div class="cons">Consultorio {nombre_cons}</div>{cuerpo}{faltan}</div>'


def pantalla_trabajo():
    st.markdown(ESTILOS, unsafe_allow_html=True)

    # ---------------- Menú lateral ----------------
    with st.sidebar:
        st.header("➕ Agregar paciente")
        st.text_input("Nombre del paciente", key="nuevo_paciente", placeholder="Ej: CARLOS RAMIREZ")
        consultorios = st.session_state.consultorios
        if es_por_consultorio():
            st.selectbox(
                "Consultorio",
                options=list(range(len(consultorios))),
                format_func=lambda i: f"Consultorio {consultorios[i]['nombre']}",
                key="nuevo_consultorio",
            )
        st.checkbox("Prioritario (ponerlo de primero)", key="nuevo_prioritario")
        st.button("Agregar a la fila", on_click=agregar_paciente, type="primary")

        st.divider()
        st.header(f"🧾 En espera ({total_en_espera()})")

        def lista_con_quitar(i: int, fila: list):
            if not fila:
                st.caption("Sin pacientes en espera.")
            for pos, nombre in enumerate(fila):
                col_nombre, col_btn = st.columns([5, 1])
                col_nombre.write(f"{pos + 1}. {nombre}")
                col_btn.button("✖", key=f"quitar_{i}_{pos}_{nombre}", on_click=quitar_de_fila,
                               args=(i, pos), help="Quitar de la fila")

        if es_por_consultorio():
            for i, c in enumerate(consultorios):
                with st.expander(f"Consultorio {c['nombre']} ({len(c['fila'])})"):
                    lista_con_quitar(i, c["fila"])
        else:
            lista_con_quitar(0, st.session_state.fila)

        st.divider()
        if st.session_state.historial or st.session_state.resultados:
            st.download_button(
                "⬇️ Descargar estadísticas (Excel)",
                data=reporte_excel(),
                file_name=f"estadisticas_llamados_{datetime.now(ZONA_HORARIA):%Y-%m-%d}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        with st.popover("🔄 Nueva jornada", width="stretch"):
            st.warning("Se borrarán los pacientes en espera, los llamados y las estadísticas de hoy. "
                       "Descarga primero el Excel si lo necesitas.")
            st.checkbox("Sí, quiero borrar todo y empezar de nuevo", key="confirmar_nueva_jornada")
            st.button("🗑️ Borrar y empezar nueva jornada", on_click=nueva_jornada, type="primary",
                      disabled=not st.session_state.get("confirmar_nueva_jornada"))
        boton_cerrar_sesion()

    # ---------------- Pantalla principal ----------------
    st.title("🏥 Sistema de Llamado")
    mostrar_mensaje()

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("En espera", total_en_espera())
    m2.metric("En consulta", sum(1 for c in st.session_state.consultorios if c["paciente"]))
    m3.metric("✅ Atendidos", contar(ATENDIDO))
    m4.metric("❌ No atendidos", contar(NO_ASISTIO))

    if not es_por_consultorio():
        vacia = not st.session_state.fila and not any(c["paciente"] for c in st.session_state.consultorios)
        with st.expander("📋 Cargar pacientes a la fila general", expanded=vacia):
            panel_carga(-1)

    consultorios = st.session_state.consultorios
    # En PC los consultorios van uno al lado del otro (horizontal): hasta 4 por
    # fila y repartidos parejo (5 → 3+2, 6 → 3+3, 7 → 4+3...).
    # En celular el CSS de arriba los pone uno debajo del otro.
    n = len(consultorios)
    filas = -(-n // 4)            # número de filas necesarias
    por_fila = -(-n // filas)     # consultorios por fila, repartidos parejo
    for inicio in range(0, n, por_fila):
        columnas = st.columns(por_fila)
        for j, i in enumerate(range(inicio, min(inicio + por_fila, n))):
            c = consultorios[i]
            with columnas[j]:
                st.markdown(
                    tarjeta_consultorio(
                        c,
                        resaltar=(i == st.session_state.ultimo_consultorio),
                        en_espera=len(c["fila"]) if es_por_consultorio() else None,
                    ),
                    unsafe_allow_html=True,
                )
                hay_fila = bool(fila_de(i))
                st.button("📢 Llamar siguiente", key=f"sig_{i}", type="primary",
                          on_click=llamar_siguiente, args=(i,), disabled=not hay_fila,
                          width="stretch")
                if c["paciente"]:
                    b1, b2 = st.columns(2)
                    b1.button("🔁 Repetir", key=f"rep_{i}", on_click=repetir_llamado,
                              args=(i,), width="stretch")
                    b2.button("✅ Atendido", key=f"ok_{i}", on_click=marcar_atendido,
                              args=(i,), width="stretch")
                    b3, b4 = st.columns(2)
                    b3.button("↩️ Llamar después", key=f"no_{i}", on_click=no_llego,
                              args=(i,), width="stretch",
                              help="No se presentó todavía: pasa al final de la fila")
                    b4.button("❌ No asistió", key=f"na_{i}", on_click=no_asistio,
                              args=(i,), width="stretch",
                              help="Queda registrado como NO ATENDIDO para la estadística")

                # Recuadro propio del consultorio: nombre y carga de pacientes
                titulo = "📋 Cargar pacientes" if es_por_consultorio() else "⚙️ Nombre del consultorio"
                vacio = es_por_consultorio() and not c["fila"] and not c["paciente"]
                with st.expander(titulo, expanded=vacio):
                    if f"nombre_{i}" not in st.session_state:
                        st.session_state[f"nombre_{i}"] = c["nombre"]
                    st.text_input("Número o nombre del consultorio", key=f"nombre_{i}",
                                  on_change=renombrar_consultorio, args=(i,))
                    if es_por_consultorio():
                        panel_carga(i)

    if st.session_state.resultados:
        st.divider()
        st.subheader("📊 Estadísticas del día")
        tabla = tabla_estadisticas()
        for f in tabla:
            if f.get("% asistencia") is not None:
                f["% asistencia"] = f"{f['% asistencia']} %"
            for k, v in f.items():
                if v is None:
                    f[k] = "—"
        st.dataframe(tabla, hide_index=True, width="stretch")

        no_atendidos = [(pos, r) for pos, r in enumerate(st.session_state.resultados)
                        if r["resultado"] == NO_ASISTIO]
        if no_atendidos:
            with st.expander(f"❌ Pacientes no atendidos ({len(no_atendidos)})"):
                for pos, r in reversed(no_atendidos):
                    col_txt, col_btn = st.columns([4, 1])
                    col_txt.write(f"**{r['hora']}** — {r['paciente']} · Consultorio {r['consultorio']} "
                                  f"(llamado {r['llamados']} {'vez' if r['llamados'] == 1 else 'veces'})")
                    col_btn.button("↩️ Llegó", key=f"volver_{pos}_{r['paciente']}",
                                   on_click=devolver_a_fila, args=(pos,),
                                   help="Llegó tarde: volver a ponerlo de primero en la fila")

    if st.session_state.historial:
        st.divider()
        st.subheader("🕒 Últimos llamados")
        for h in st.session_state.historial[:6]:
            st.write(f"**{h['hora']}** — {h['paciente']} → Consultorio {h['consultorio']} (llamado #{h['llamado']})")

    # El audio se reproduce UNA sola vez y se descarta, así no se repite
    # cuando la página se recarga por otro motivo.
    audio = st.session_state.audio
    st.session_state.audio = None
    if audio:
        st.audio(audio, format="audio/mp3", autoplay=True)


# =====================================================================
if clave_configurada() and not st.session_state.get("autenticado"):
    pantalla_acceso()
elif st.session_state.fase == "configuracion":
    pantalla_configuracion()
else:
    pantalla_trabajo()
