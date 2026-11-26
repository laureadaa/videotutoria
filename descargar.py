"""
Descarga de videotutorías a Google Drive desde GitHub Actions.
Recibe la lista de grabaciones desde el snippet del campus (variable VIDEOS)
y descarga cada grabación UNA sola vez (registro: Videotutorias/descargados.txt).
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ZOOM_PASS = os.environ.get("ZOOM_PASS") or "ILERNA"
ZOOM_COOKIES = os.environ.get("ZOOM_COOKIES", "").strip()
DRIVE = os.environ.get("DRIVE_DEST") or "gdrive:Videotutorias"
ARCHIVO = "descargados.txt"
SALIDA = "salida"

PISTAS = [
    ("invalid_grant", "Token de Google Drive caducado: regenera la config de rclone."),
    ("couldn't fetch token", "Token de Google Drive caducado: regenera la config de rclone."),
    ("wrong password", "Contraseña de Zoom incorrecta: revisa el secret ZOOM_PASS."),
    ("password", "Zoom pide una contraseña distinta: revisa el secret ZOOM_PASS."),
    ("does not exist", "La grabación ya no existe en Zoom (borrada o enlace caducado)."),
    ("http error 404", "La grabación ya no existe en Zoom (borrada o enlace caducado)."),
    ("http error 403", "Zoom deniega el acceso: exige iniciar sesión. Añade el secret ZOOM_COOKIES."),
    ("sign in", "Zoom exige iniciar sesión. Añade el secret ZOOM_COOKIES."),
    ("unsupported url", "yt-dlp no reconoce la URL: revisa el enlace que genera el snippet."),
    ("unable to extract", "Extractor de Zoom roto: el workflow debe instalar yt-dlp nightly (--pre)."),
    ("ffmpeg", "Falta ffmpeg o falló la unión de audio y vídeo."),
]


def log(msg):
    print(msg, flush=True)


def run(cmd, **kw):
    return subprocess.run(cmd, text=True, **kw)


def diagnostico(texto):
    t = (texto or "").lower()
    for clave, pista in PISTAS:
        if clave in t:
            return pista
    lineas = [l for l in (texto or "").splitlines() if "ERROR" in l]
    return lineas[-1].strip() if lineas else "Error desconocido (revisa el log completo)."


# ---------- nombres y claves ----------

def carpeta(nombre):
    nombre = (str(nombre) if nombre else "Sin_asignatura").strip()
    if nombre.lower().startswith(("tutoría", "tutoria")):
        return "Tutoría"
    return re.sub(r"[^\w\s.-]", "_", nombre).strip() or "Sin_asignatura"


def numero(n):
    m = re.search(r"\d+", str(n))
    return f"{int(m.group()):02d}" if m else re.sub(r"\W", "_", str(n))


def normalizar_url(url):
    return url.split("#")[0].split("?")[0].rstrip("/").lower()


def claves(asig, n, url):
    """Identificadores propios de una grabación, independientes del ID de yt-dlp."""
    a = re.sub(r"\s+", "_", str(asig or "").strip().lower())
    return {f"campus {a}|VT{numero(n)}", f"url {normalizar_url(url)}"}


# ---------- registro ----------

def leer(ruta):
    if not os.path.exists(ruta):
        return None
    with open(ruta, encoding="utf-8") as f:
        return f.read()


def restaurar(ruta, contenido):
    if contenido is None:
        if os.path.exists(ruta):
            os.remove(ruta)
    else:
        with open(ruta, "w", encoding="utf-8") as f:
            f.write(contenido)


def cargar_registro():
    return {l.strip() for l in (leer(ARCHIVO) or "").splitlines() if l.strip()}


def marcar(nuevas, registro):
    nuevas = set(nuevas) - registro
    if not nuevas:
        return
    with open(ARCHIVO, "a", encoding="utf-8") as f:
        for k in sorted(nuevas):
            f.write(k + "\n")
    registro.update(nuevas)


# ---------- entorno y Drive ----------

def comprobar_entorno():
    for herramienta in ("yt-dlp", "rclone", "ffmpeg"):
        if not shutil.which(herramienta):
            sys.exit(f"❌ Falta '{herramienta}' en el runner: revisa el paso de instalación del workflow.")
    log("🔧 yt-dlp " + run(["yt-dlp", "--version"], capture_output=True).stdout.strip())

    remoto = DRIVE.split(":", 1)[0] + ":"
    r = run(["rclone", "lsd", remoto, "--max-depth", "1"], capture_output=True)
    if r.returncode != 0:
        sys.exit("❌ rclone no puede acceder a Google Drive. " + diagnostico(r.stderr)
                 + "\n" + r.stderr[-1500:])
    run(["rclone", "mkdir", DRIVE], capture_output=True)


def traer_registro():
    r = run(["rclone", "lsf", DRIVE, "--files-only", "--include", f"/{ARCHIVO}"], capture_output=True)
    if r.returncode != 0:
        sys.exit("❌ No se pudo consultar Drive: " + diagnostico(r.stderr))
    if ARCHIVO not in r.stdout.splitlines():
        log("📄 No hay registro previo en Drive: se creará uno nuevo.")
        return
    r = run(["rclone", "copyto", f"{DRIVE}/{ARCHIVO}", ARCHIVO], capture_output=True)
    if r.returncode != 0:
        # Sin registro se volvería a descargar todo: mejor parar.
        sys.exit("❌ No se pudo bajar el registro de Drive: " + diagnostico(r.stderr))
    log(f"📄 Registro cargado: {len(cargar_registro())} entradas.")


def listar_drive():
    r = run(["rclone", "lsf", DRIVE, "-R", "--files-only"], capture_output=True)
    if r.returncode != 0:
        log("⚠️ No se pudo listar Drive; se usará solo el registro.")
        return set()
    return set(r.stdout.splitlines())


def ya_en_drive(asig, n, ficheros):
    c = carpeta(asig)
    if c == "Tutoría":  # varias asignaturas comparten carpeta: el número no es único
        return False
    prefijo = f"{c}/VT{numero(n)}_"
    return any(f.startswith(prefijo) for f in ficheros)


def subir_videos():
    if not (os.path.isdir(SALIDA) and any(fs for _, _, fs in os.walk(SALIDA))):
        return True, ""
    r = run(["rclone", "move", SALIDA, DRIVE, "--delete-empty-src-dirs", "--retries", "5"],
            capture_output=True)
    return r.returncode == 0, r.stderr


def subir_registro():
    if not os.path.exists(ARCHIVO):
        return True, ""
    r = run(["rclone", "copyto", ARCHIVO, f"{DRIVE}/{ARCHIVO}", "--retries", "5"], capture_output=True)
    return r.returncode == 0, r.stderr


# ---------- descarga ----------

def cargar_videos():
    bruto = os.environ.get("VIDEOS", "").strip()
    if not bruto or bruto == "null":
        sys.exit("❌ VIDEOS está vacía: el snippet del campus no ha enviado la lista al workflow.")
    try:
        datos = json.loads(bruto)
        if isinstance(datos, str):  # JSON codificado dos veces
            datos = json.loads(datos)
    except json.JSONDecodeError as e:
        sys.exit(f"❌ VIDEOS no es JSON válido ({e}). Inicio recibido: {bruto[:200]!r}")

    videos, vistos = [], set()
    for item in datos:
        if isinstance(item, dict):
            asig = item.get("asig") or item.get("asignatura")
            n = item.get("n", item.get("num"))
            url = item.get("url")
        else:
            asig, n, url = (list(item) + [None, None, None])[:3]
        if not (url and str(url).strip().startswith("http")):
            log(f"⚠️ Entrada sin URL válida, ignorada: {item!r}")
            continue
        url = str(url).strip()
        clave = (str(asig).strip().lower(), numero(n))
        if clave in vistos:  # duplicada dentro de la misma lista
            continue
        vistos.add(clave)
        videos.append((asig, n, url))
    return videos


def preparar_cookies():
    if not ZOOM_COOKIES:
        return []
    ruta = os.path.join(tempfile.gettempdir(), "zoom_cookies.txt")
    with open(ruta, "w", encoding="utf-8") as f:
        f.write(ZOOM_COOKIES + "\n")
    log("🍪 Usando cookies de Zoom.")
    return ["--cookies", ruta]


def descargar(asig, n, url, extra):
    cmd = [
        "yt-dlp", "--video-password", ZOOM_PASS,
        "--download-archive", ARCHIVO,
        "-f", "bv*+ba/b", "--merge-output-format", "mp4",
        "--retries", "10", "--fragment-retries", "10", "--extractor-retries", "3",
        "--no-progress",
        "-o", f"{SALIDA}/{carpeta(asig)}/VT{numero(n)}_%(title).150B.%(ext)s",
        *extra, url,
    ]
    r = run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    log(r.stdout.rstrip())
    return r.returncode == 0, r.stdout


def main():
    comprobar_entorno()
    videos = cargar_videos()
    log(f"📚 Recibidas {len(videos)} grabaciones del campus")
    traer_registro()
    registro = cargar_registro()
    en_drive = listar_drive()
    extra = preparar_cookies()

    nuevas, omitidas, fallos = 0, 0, []
    registro_pendiente = False

    for i, (asig, n, url) in enumerate(videos, 1):
        etiqueta = f"[{i}/{len(videos)}] {asig} – VT{numero(n)}"
        ks = claves(asig, n, url)

        if ks & registro:
            omitidas += 1
            continue

        if ya_en_drive(asig, n, en_drive):
            log(f"⏭ {etiqueta}: ya está en Drive, se anota y se omite")
            marcar(ks, registro)
            registro_pendiente = True
            omitidas += 1
            continue

        log(f"\n▶ {etiqueta}")
        previo = leer(ARCHIVO)

        ok, salida = descargar(asig, n, url, extra)
        if not ok:
            shutil.rmtree(SALIDA, ignore_errors=True)
            restaurar(ARCHIVO, previo)
            registro = cargar_registro()
            fallos.append((asig, n, diagnostico(salida)))
            continue

        ok, err = subir_videos()
        if not ok:
            # No llegó a Drive: se deja sin anotar para reintentarlo la próxima vez.
            shutil.rmtree(SALIDA, ignore_errors=True)
            restaurar(ARCHIVO, previo)
            registro = cargar_registro()
            fallos.append((asig, n, "Fallo al subir a Drive: " + diagnostico(err)))
            continue

        marcar(ks, registro)
        registro = cargar_registro() | registro  # incluye la línea que añade yt-dlp
        nuevas += 1
        ok, _ = subir_registro()
        registro_pendiente = not ok

    if registro_pendiente:
        ok, err = subir_registro()
        if not ok:
            fallos.append(("—", "—", "Registro sin actualizar en Drive: " + diagnostico(err)))

    log(f"\n✅ Terminado. Nuevas: {nuevas} · Ya descargadas (omitidas): {omitidas} · Errores: {len(fallos)}")
    for asig, n, motivo in fallos:
        log(f"   ✗ {asig} – VT{numero(n)}: {motivo}")
    if fallos:
        sys.exit(1)


if __name__ == "__main__":
    main()
