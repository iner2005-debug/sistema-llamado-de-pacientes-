import csv
import html
import io
import re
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
    return " ".join(palabras)


def procesar_lista(texto: str) -> list[str]:
    """Convierte el texto pegado en una lista de nombres limpios."""
    lineas = re.split(r"[\n;]", texto or "")
    nombres = [normalizar_nombre(linea) for linea in lineas]
    return [n for n in nombres if len(n) >= 2]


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
    "atendidos": [],
    "historial": [],           # registro de cada llamado
    "mensaje": None,
    "audio": None,
    "audio_contador": 0,
    "ultimo_consultorio": None,
}
for clave, valor in VALORES_INICIALES.items():
    if clave not in st.session_state:
        st.session_state[clave] = valor if not isinstance(valor, list) else list(valor)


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
    modo = st.session_state.cfg_modo
    consultorios = []
    for i in range(n):
        nombre = (st.session_state.get(f"cfg_cons_{i}") or str(i + 1)).strip()
        fila = procesar_lista(st.session_state.get(f"cfg_lista_{i}", "")) if modo == MODO_POR_CONSULTORIO else []
        consultorios.append({"nombre": nombre, "paciente": None, "llamados": 0, "fila": fila})

    st.session_state.modo = modo
    st.session_state.consultorios = consultorios
    st.session_state.fila = procesar_lista(st.session_state.get("cfg_lista", "")) if modo == MODO_GENERAL else []
    st.session_state.atendidos = []
    st.session_state.historial = []
    st.session_state.audio = None
    st.session_state.ultimo_consultorio = None
    st.session_state.fase = "trabajo"

    total = total_en_espera()
    if total:
        poner_mensaje("success", f"Jornada iniciada: {n} consultorio(s) y {total} paciente(s) en espera.")
    else:
        poner_mensaje("info", f"Jornada iniciada con {n} consultorio(s). Agrega pacientes desde el menú lateral.")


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


def cerrar_paciente_actual(i: int):
    c = st.session_state.consultorios[i]
    if c["paciente"]:
        st.session_state.atendidos.append(c["paciente"])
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
    c = st.session_state.consultorios[i]
    if c["paciente"]:
        fila_de(i).append(c["paciente"])
        poner_mensaje("warning", f"↩️ {c['paciente']} no se presentó: se pasó al final de la fila del consultorio {c['nombre']}.")
    c["paciente"] = None
    c["llamados"] = 0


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
    st.session_state.fase = "configuracion"
    st.session_state.audio = None
    st.session_state.mensaje = None


def historial_csv() -> str:
    salida = io.StringIO()
    escritor = csv.DictWriter(salida, fieldnames=["hora", "paciente", "consultorio", "llamado"])
    escritor.writeheader()
    escritor.writerows(reversed(st.session_state.historial))
    return salida.getvalue()


# =====================================================================
# Pantallas
# =====================================================================
def mostrar_mensaje():
    if st.session_state.mensaje:
        tipo, texto = st.session_state.mensaje
        getattr(st, tipo)(texto)


def pantalla_configuracion():
    st.title("🏥 Sistema de Llamado de Pacientes")
    st.subheader("Configurar la jornada")

    st.number_input(
        "¿Con cuántos consultorios vamos a trabajar?",
        min_value=1, max_value=12, value=2, step=1, key="cfg_n",
    )
    n = int(st.session_state.cfg_n)

    st.radio(
        "¿Cómo se reparten los pacientes?",
        [MODO_POR_CONSULTORIO, MODO_GENERAL],
        key="cfg_modo",
        horizontal=True,
        help="Por consultorio: cada médico tiene su propia lista. "
             "Fila general: el consultorio que se desocupe llama al siguiente de una sola lista.",
    )

    if st.session_state.cfg_modo == MODO_POR_CONSULTORIO:
        st.caption("Pega en cada consultorio su lista de pacientes, uno por línea. "
                   "Los nombres se corrigen solos.")
        por_fila = min(n, 3)
        for inicio in range(0, n, por_fila):
            columnas = st.columns(por_fila)
            for j, i in enumerate(range(inicio, min(inicio + por_fila, n))):
                with columnas[j]:
                    st.text_input("Número o nombre del consultorio", value=str(i + 1), key=f"cfg_cons_{i}")
                    st.text_area(
                        "Pacientes",
                        placeholder="MARIA GARCIA\njuan perez\n3. Ana Lopez",
                        height=180,
                        key=f"cfg_lista_{i}",
                    )
                    pacientes = procesar_lista(st.session_state.get(f"cfg_lista_{i}", ""))
                    if pacientes:
                        st.caption(f"{len(pacientes)} paciente(s): " + ", ".join(pacientes[:6])
                                   + (" …" if len(pacientes) > 6 else ""))
    else:
        with st.expander("Número o nombre de cada consultorio (opcional)"):
            columnas = st.columns(min(n, 4))
            for i in range(n):
                columnas[i % len(columnas)].text_input(
                    f"Consultorio {i + 1}", value=str(i + 1), key=f"cfg_cons_{i}"
                )

        st.text_area(
            "Pega la lista general de pacientes (uno por línea):",
            placeholder="MARIA GARCIA\njuan perez\n3. Ana Lopez",
            height=220,
            key="cfg_lista",
        )
        pacientes = procesar_lista(st.session_state.get("cfg_lista", ""))
        if pacientes:
            st.caption(f"Así se mostrarán y leerán ({len(pacientes)} pacientes):")
            st.write(", ".join(pacientes[:15]) + (" …" if len(pacientes) > 15 else ""))

    st.button("▶️ Iniciar jornada", type="primary", on_click=iniciar_jornada)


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
        if st.session_state.historial:
            st.download_button(
                "⬇️ Descargar historial (CSV)",
                data=historial_csv().encode("utf-8-sig"),
                file_name=f"llamados_{datetime.now(ZONA_HORARIA):%Y-%m-%d}.csv",
                mime="text/csv",
            )
        st.button("🔄 Nueva jornada", on_click=nueva_jornada)

    # ---------------- Pantalla principal ----------------
    st.title("🏥 Sistema de Llamado")
    mostrar_mensaje()

    m1, m2, m3 = st.columns(3)
    m1.metric("En espera", total_en_espera())
    m2.metric("En consulta", sum(1 for c in st.session_state.consultorios if c["paciente"]))
    m3.metric("Atendidos", len(st.session_state.atendidos))

    consultorios = st.session_state.consultorios
    por_fila = min(len(consultorios), 3)
    for inicio in range(0, len(consultorios), por_fila):
        columnas = st.columns(por_fila)
        for j, i in enumerate(range(inicio, min(inicio + por_fila, len(consultorios)))):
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
                    b1, b2, b3 = st.columns(3)
                    b1.button("🔁 Repetir", key=f"rep_{i}", on_click=repetir_llamado,
                              args=(i,), width="stretch")
                    b2.button("✅ Atendido", key=f"ok_{i}", on_click=marcar_atendido,
                              args=(i,), width="stretch")
                    b3.button("↩️ No llegó", key=f"no_{i}", on_click=no_llego,
                              args=(i,), width="stretch")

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
if st.session_state.fase == "configuracion":
    pantalla_configuracion()
else:
    pantalla_trabajo()
