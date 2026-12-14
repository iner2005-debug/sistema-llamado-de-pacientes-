# 🏥 Sistema de Llamado de Pacientes

Aplicación en Streamlit para llamar pacientes por voz (español de Colombia) a varios consultorios desde una sola pantalla.

## Funciones

- Al iniciar **solo pregunta con cuántos consultorios** se va a trabajar (1 a 12) y los monta todos en pantalla.
- Cada consultorio tiene su recuadro **📋 Cargar pacientes** para ponerle número o nombre y cargar su lista de dos formas:
  - **✍️ Pegar lista:** un paciente por línea.
  - **📎 Adjuntar archivo:** Excel (.xlsx), CSV o texto (.txt). Si el archivo tiene una columna «Nombre», «Paciente» o «Apellidos» se usa esa (y se juntan nombres y apellidos si vienen separados); si no, se detecta sola la columna de nombres. Antes de cargar muestra cuántos pacientes encontró.
  - **📷 Foto o captura de la lista** (JPG, PNG, WEBP, HEIC del iPhone, etc.): la app lee los nombres de la imagen (OCR con Tesseract), quita horas, cédulas, siglas y EPS, y los muestra en un cuadro para **revisarlos y corregirlos antes de cargar**. Funciona mejor con fotos nítidas, derechas y con buena luz, o con capturas de pantalla.
  - Se pueden cargar más pacientes en cualquier momento.
- En *Opciones avanzadas* se puede escoger **Fila general compartida**: una sola lista y el consultorio que se desocupe llama al siguiente.
- Los nombres se **corrigen automáticamente**: primera letra en mayúscula y el resto en minúscula (`MARIA DE LOS ANGELES` → `Maria de los Angeles`). Así la voz no deletrea. También se quitan números, viñetas y signos sobrantes.
- Cada consultorio tiene su tarjeta en pantalla con los botones **Llamar siguiente**, **Repetir**, **Atendido**, **Llamar después** (pasa al final de la fila) y **No asistió** (queda registrado como no atendido). En modo por consultorio cada tarjeta muestra cuántos pacientes le faltan.
- Al tercer llamado se anuncia **"Último llamado"** y la tarjeta se pone en rojo.
- Se pueden **agregar pacientes** durante la jornada (escogiendo el consultorio), al final de la fila o de primero (prioritario), y quitar pacientes de la fila.
- **📊 Estadísticas del día:** por consultorio y en total muestra atendidos, no atendidos, en consulta, en espera y % de asistencia. La lista de no atendidos tiene el botón **↩️ Llegó** por si el paciente llega tarde.
- **⬇️ Descargar estadísticas (Excel)** con las hojas: Resumen, Atendidos, No atendidos, Sin atender aún y Llamados.

## Cómo ejecutarla

Para leer fotos se necesita Tesseract OCR con español. En Streamlit Cloud se instala solo gracias al archivo `packages.txt`. En un PC con Windows se instala desde https://github.com/UB-Mannheim/tesseract/wiki (marcando el idioma «Spanish»).

```bash
pip install -r requirements.txt
streamlit run app.py
```

O se puede desplegar gratis en [Streamlit Community Cloud](https://streamlit.io/cloud) apuntando a este repositorio.

## Notas

- La voz se genera con gTTS (Google), así que **necesita internet**, y los nombres de los pacientes se envían al servicio de Google para crear el audio.
- La pantalla se maneja desde un solo computador; conviene conectarlo a un TV en la sala de espera.
- Los datos se guardan solo mientras la pestaña está abierta. Si se recarga la página, se pierde la jornada.

## Que la app no se "duerma" (Streamlit Cloud)

Streamlit Community Cloud duerme las apps gratuitas después de unas 12 horas sin visitas. Este repositorio trae una tarea de GitHub Actions (`.github/workflows/mantener-despierta.yml`) que abre la app cada 6 horas y, si está dormida, pulsa el botón para despertarla.

Para activarla:

1. En GitHub, entra a **Settings → Secrets and variables → Actions → pestaña Variables → New repository variable**.
2. Nombre: `APP_URL` — Valor: la dirección de tu app (por ejemplo `https://llamado-pacientes.streamlit.app`).
3. Para probarla, ve a **Actions → Mantener la app despierta → Run workflow**.

Nota: GitHub pausa las tareas programadas si el repositorio pasa 60 días sin cambios; si pasa, se reactiva desde la pestaña Actions.

## Diseño en pantalla

- En **PC** los consultorios se ven uno al lado del otro (hasta 4 por fila).
- En **celular** se ven uno debajo del otro.

## Seguridad

- **Clave de acceso:** la app pide una clave antes de entrar. La clave **no está en el código ni en GitHub**; se guarda en Streamlit Cloud:
  1. Entra a share.streamlit.io → tu app → **⋮ → Settings → Secrets**.
  2. Escribe (cambiando la clave por la tuya) y guarda:
     ```toml
     clave_acceso = "TuClaveSegura2026"
     ```
  Si no hay clave configurada, la app funciona sin pedirla y muestra un aviso 🔓.
- **Bloqueo:** después de 5 claves incorrectas se bloquea el acceso por 5 minutos, y cada intento fallido tarda 1,5 s.
- **🔒 Cerrar sesión** en el menú lateral. Si se recarga la página también hay que volver a escribir la clave.
- **Nueva jornada con confirmación:** hay que marcar una casilla antes de borrar los datos del día.
- **Límites:** archivos de máximo 10 MB, imágenes de máximo ~40 megapíxeles, 1.000 pacientes por carga, 3.000 en espera, nombres de hasta 80 caracteres. Los nombres se limpian de símbolos para que no se pueda inyectar código en la pantalla.
- **Errores ocultos:** si algo falla, los usuarios no ven detalles técnicos del código.
- Recomendado: dejar el repositorio de GitHub en **privado** y activar la verificación en dos pasos (2FA) en tu cuenta de GitHub.
