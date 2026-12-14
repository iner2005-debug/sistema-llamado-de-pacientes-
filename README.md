# 🏥 Sistema de Llamado de Pacientes

Aplicación en Streamlit para llamar pacientes por voz (español de Colombia) a varios consultorios desde una sola pantalla.

## Funciones

- Al iniciar pregunta **con cuántos consultorios** se va a trabajar (1 a 12) y permite ponerles número o nombre.
- Se pega una **lista general** de pacientes, uno por línea.
- Los nombres se **corrigen automáticamente**: primera letra en mayúscula y el resto en minúscula (`MARIA DE LOS ANGELES` → `Maria de los Angeles`). Así la voz no deletrea. También se quitan números, viñetas y signos sobrantes.
- Cada consultorio tiene su tarjeta en pantalla con los botones **Llamar siguiente**, **Repetir**, **Atendido** y **No llegó** (este último devuelve al paciente al final de la fila).
- Al tercer llamado se anuncia **"Último llamado"** y la tarjeta se pone en rojo.
- Se pueden **agregar pacientes** durante la jornada, al final de la fila o de primero (prioritario), y quitar pacientes de la fila.
- Muestra los últimos llamados y permite **descargar el historial del día** en CSV (se abre en Excel).

## Cómo ejecutarla

```bash
pip install -r requirements.txt
streamlit run app.py
```

O se puede desplegar gratis en [Streamlit Community Cloud](https://streamlit.io/cloud) apuntando a este repositorio.

## Notas

- La voz se genera con gTTS (Google), así que **necesita internet**, y los nombres de los pacientes se envían al servicio de Google para crear el audio.
- La pantalla se maneja desde un solo computador; conviene conectarlo a un TV en la sala de espera.
- Los datos se guardan solo mientras la pestaña está abierta. Si se recarga la página, se pierde la jornada.
