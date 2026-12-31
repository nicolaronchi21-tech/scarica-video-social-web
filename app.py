#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Scarica Video Social — Versione Web (Streamlit Community Cloud)
Incolla i link e scarica i video direttamente dal browser.
Nessuna installazione richiesta: funziona da PC, Android, iPhone.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

import streamlit as st
import yt_dlp

VERSIONE = "2.0.0-web"
NOME_APP = "Scarica Video Social"
VERSIONE_POT = "2.0.2"
URL_RE = re.compile(r"https?://[^\s<>\"'()\[\]{}]+", re.IGNORECASE)

# Durata di vita dei file scaricati (secondi). Dopo questo tempo
# vengono eliminati automaticamente per non riempire il disco del server.
MAX_ETA_FILE = 15 * 60  # 15 minuti


# ================================================================ UTILITA'
def estrai_url(testo: str) -> list:
    """Trova gli URL anche dentro il testo di condivisione delle app."""
    trovati = []
    for m in URL_RE.finditer(testo or ""):
        url = m.group(0).rstrip(".,;:!?…")
        if url not in trovati:
            trovati.append(url)
    return trovati


def nome_sito(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    if "tiktok" in host:
        return "TikTok"
    if "instagram" in host:
        return "Instagram"
    if "facebook" in host or host in ("fb.watch", "fb.com"):
        return "Facebook"
    if "youtube" in host or host == "youtu.be":
        return "YouTube"
    if host in ("x.com", "twitter.com"):
        return "X"
    return host or "Sito"


def formato_mb(byte) -> str:
    if not byte:
        return "?"
    mb = byte / (1024 * 1024)
    return f"{mb:.1f} MB".replace(".", ",")


def tipo_errore(msg: str) -> str:
    m = (msg or "").lower()
    if "not a bot" in m or "confirm you" in m:
        return "bot"
    if any(s in m for s in ("login required", "requiring login", "sign in",
                            "log in", "authentication", "private")):
        return "login"
    if "403" in m or "forbidden" in m:
        return "blocco"
    if "requested format" in m or "no video formats" in m:
        return "formato"
    if "not available" in m or "unavailable" in m or "removed" in m:
        return "non_disponibile"
    if "unsupported url" in m:
        return "url_non_supportato"
    return "altro"


def traduci_errore(msg: str) -> str:
    msg = re.sub(r"\x1b\[[0-9;]*m", "", msg or "")
    m = msg.lower()
    if tipo_errore(msg) == "bot":
        return ("il sito fa il controllo anti-bot. Riprova tra qualche "
                "minuto: è un blocco temporaneo.")
    if any(s in m for s in ("login required", "sign in", "log in",
                            "cookies", "authentication", "private")):
        return ("il video richiede login o è privato. Questa versione "
                "web supporta solo video pubblici.")
    if "403" in m or "forbidden" in m:
        return "il sito ha bloccato la richiesta (403). Riprova più tardi."
    if "unsupported url" in m:
        return "link non riconosciuto: copia il link del singolo video/reel."
    if "not available" in m or "unavailable" in m or "removed" in m:
        return "il video non è disponibile (rimosso o limitato dal sito)."
    if "timed out" in m or "timeout" in m or "connection" in m:
        return "problema di connessione: riprova."
    pulito = re.sub(r"^ERROR:\s*", "", msg or "").strip()
    return pulito[:300] or "errore sconosciuto"


def percorso_ffmpeg():
    """ffmpeg installato via packages.txt di Streamlit Cloud."""
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).exists():
            return exe
    except Exception:
        pass
    return ""


def percorso_deno() -> str:
    """Cerca l'eseguibile Deno ovunque possa stare: pacchetto pip,
    cartella bin del venv, PATH, percorsi tipici di Streamlit Cloud."""
    try:
        from deno import find_deno_bin
        trovato = find_deno_bin()
        if trovato and Path(trovato).exists():
            return str(trovato)
    except Exception:
        pass
    # Percorsi tipici su Linux / Streamlit Cloud
    cartelle = [
        Path(sys.executable).parent,
        Path(sys.executable).parent / "bin",
        Path(sys.prefix) / "bin",
        Path.home() / ".local" / "bin",
        Path("/home/appuser/.local/bin"),
        Path("/usr/local/bin"),
    ]
    for cartella in cartelle:
        candidato = cartella / "deno"
        if candidato.exists():
            return str(candidato)
    return shutil.which("deno") or ""


def cartella_config() -> Path:
    """Cartella per il server bgutil (PO token YouTube)."""
    d = Path(tempfile.gettempdir()) / "ScaricaVideoSocial"
    d.mkdir(parents=True, exist_ok=True)
    return d


def prepara_pot(log) -> str:
    """Prepara il generatore di PO token per YouTube (bgutil con Deno).
    La prima volta scarica il server da GitHub e installa le dipendenze."""
    server = cartella_config() / "bgutil-server"
    if (server / "src" / "generate_once.ts").exists() and \
       (server / "node_modules").exists():
        return str(server)
    deno = percorso_deno()
    if not deno:
        log("Generatore PO token: Deno non trovato, YouTube potrebbe "
            "non funzionare in alta qualità.")
        return ""
    try:
        import io
        import urllib.request
        import zipfile
        log("Preparo il generatore PO token per YouTube (prima volta)…")
        url = ("https://codeload.github.com/Brainicism/"
               f"bgutil-ytdlp-pot-provider/zip/refs/tags/{VERSIONE_POT}")
        dati = urllib.request.urlopen(url, timeout=120).read()
        archivio = zipfile.ZipFile(io.BytesIO(dati))
        for nome in archivio.namelist():
            if "/server/" in nome and not nome.endswith("/"):
                destinazione = server / nome.split("/server/", 1)[1]
                destinazione.parent.mkdir(parents=True, exist_ok=True)
                destinazione.write_bytes(archivio.read(nome))
        log("Installo le dipendenze del generatore con Deno…")
        r = subprocess.run(
            [deno, "install", "--allow-scripts=npm:canvas", "--frozen"],
            cwd=str(server), capture_output=True, text=True, timeout=900)
        if r.returncode != 0:
            log("Installazione PO token fallita: " +
                (r.stderr or r.stdout or "").strip()[-300:])
            return ""
        log("Generatore PO token pronto.")
        return str(server)
    except Exception as e:
        log(f"Generatore PO token non preparato: {e}")
        return ""


class _LoggerSilenzioso:
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


def opzioni_ytdlp(cartella: Path, qualita: str, hook,
                  formato_semplice: bool = False,
                  server_pot: str = "") -> dict:
    ffmpeg = percorso_ffmpeg()
    if qualita == "audio":
        fmt = "bestaudio/best"
    elif ffmpeg:
        limite = "[height<=720]" if qualita == "720" else ""
        fmt = (f"bestvideo{limite}[ext=mp4][vcodec^=avc1]+bestaudio[ext=m4a]/"
               f"bestvideo{limite}[ext=mp4]+bestaudio[ext=m4a]/"
               f"best{limite}[ext=mp4][vcodec!=none][acodec!=none]/"
               f"best{limite}/best")
    elif qualita == "720":
        fmt = ("best[height<=720][ext=mp4][vcodec!=none][acodec!=none]/"
               "best[height<=720][vcodec!=none][acodec!=none]/"
               "best[height<=720]/best")
    else:
        fmt = ("best[ext=mp4][vcodec!=none][acodec!=none]/"
               "best[vcodec!=none][acodec!=none]/best")

    if formato_semplice:
        fmt = "bestaudio/best" if qualita == "audio" else \
              "best/bestvideo+bestaudio/bestaudio"

    opzioni = {
        "format": fmt,
        "outtmpl": str(cartella / "%(title).90B [%(id)s].%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "logger": _LoggerSilenzioso(),
        "noprogress": True,
        "progress_hooks": [hook],
        "overwrites": False,
        "continuedl": True,
        "retries": 3,
        "fragment_retries": 3,
        "socket_timeout": 30,
        "restrictfilenames": False,
    }
    if ffmpeg:
        opzioni["ffmpeg_location"] = ffmpeg
        opzioni["merge_output_format"] = "mp4"
    if qualita == "audio":
        opzioni["postprocessors"] = [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "192",
        }]

    # Motore JavaScript per YouTube (Deno o Node)
    runtime_js = {}
    deno_bin = percorso_deno()
    if deno_bin:
        runtime_js["deno"] = {"path": deno_bin}
    if shutil.which("node"):
        runtime_js["node"] = {"path": None}
    if runtime_js:
        opzioni["js_runtimes"] = runtime_js

    # Impersonificazione browser (riduce i blocchi su TikTok/Instagram)
    try:
        from yt_dlp.networking.impersonate import ImpersonateTarget
        opzioni["impersonate"] = ImpersonateTarget("chrome")
    except Exception:
        pass

    argomenti = {}
    if server_pot:
        argomenti["youtubepot-bgutilscript"] = {"server_home": [server_pot]}
    if argomenti:
        opzioni["extractor_args"] = argomenti

    return opzioni


def _scarica_singolo(url: str, cartella: Path, qualita: str, hook,
                     client_youtube: str = "",
                     formato_semplice: bool = False,
                     server_pot: str = "") -> dict:
    """Scarica un video. Ritorna dict con ok/file/dimensione/errore."""
    cartella.mkdir(parents=True, exist_ok=True)
    ultimo = {"percentuale": 0.0}

    def hook_progress(d):
        if d.get("status") == "downloading":
            totale = d.get("total_bytes") or d.get("total_bytes_estimate")
            scaricati = d.get("downloaded_bytes") or 0
            perc = (scaricati / totale * 100) if totale else 0.0
            if perc - ultimo["percentuale"] >= 1 or perc >= 100:
                ultimo["percentuale"] = perc
                hook({"percentuale": perc,
                      "velocita": d.get("speed"),
                      "eta": d.get("eta"),
                      "totale": totale})
        elif d.get("status") == "finished":
            hook({"percentuale": 100.0, "velocita": None,
                  "eta": 0, "totale": d.get("total_bytes")})

    opzioni = opzioni_ytdlp(cartella, qualita, hook_progress,
                            formato_semplice, server_pot)
    try:
        with yt_dlp.YoutubeDL(opzioni) as ydl:
            info = ydl.extract_info(url, download=True)
    except Exception as e:
        return {"ok": False, "errore": traduci_errore(str(e)),
                "tipo": tipo_errore(str(e)), "grezzo": str(e)[:300]}

    if not info:
        return {"ok": False, "errore": "nessuna informazione dal sito."}

    if info.get("_type") == "playlist" and info.get("entries"):
        entries = [e for e in info["entries"] if e]
        if entries:
            info = entries[0]

    percorso = ""
    richiesti = info.get("requested_downloads") or []
    if richiesti:
        percorso = richiesti[0].get("filepath") or ""
    if not percorso:
        percorso = info.get("filepath") or info.get("_filename") or ""

    dimensione = 0
    if percorso and Path(percorso).exists():
        dimensione = Path(percorso).stat().st_size
    if not dimensione:
        return {"ok": False,
                "errore": "download finito ma file non trovato."}
    return {"ok": True, "file": percorso, "dimensione": dimensione,
            "titolo": info.get("title") or Path(percorso).stem}


def scarica_uno(url: str, cartella: Path, qualita: str, hook, log) -> dict:
    """Primo tentativo; se il formato non va, riprova con formato semplice.
    Niente retry con browser/cookie (versione web = solo video pubblici)."""
    sito = nome_sito(url)
    server_pot = prepara_pot(log) if sito == "YouTube" else ""

    esito = _scarica_singolo(url, cartella, qualita, hook, "", False,
                             server_pot)
    if esito["ok"]:
        return esito

    if esito.get("tipo") == "formato":
        log("Formato richiesto non disponibile: riprovo col formato semplice…")
        esito2 = _scarica_singolo(url, cartella, qualita, hook, "", True,
                                  server_pot)
        if esito2["ok"]:
            return esito2
        return esito2

    # Per YouTube provo alcuni client alternativi (senza cookie)
    if sito == "YouTube":
        for client in ("tv_embedded", "web_embedded", "android_vr",
                       "web_safari", "mweb"):
            log(f"Riprovo YouTube con client {client}…")
            esito = _scarica_singolo(url, cartella, qualita, hook, client,
                                     False, server_pot)
            if esito["ok"]:
                log(f"Funzionato con client {client}.")
                return esito
            if esito.get("tipo") == "formato":
                esito2 = _scarica_singolo(url, cartella, qualita, hook,
                                          client, True, server_pot)
                if esito2["ok"]:
                    return esito2
    return esito


def pulisci_vecchi_file(session_dir: Path) -> None:
    """Elimina i file scaricati più vecchi di MAX_ETA_FILE."""
    if not session_dir.exists():
        return
    ora = time.time()
    for f in session_dir.iterdir():
        if f.is_file() and ora - f.stat().st_mtime > MAX_ETA_FILE:
            try:
                f.unlink()
            except Exception:
                pass


# ================================================================ INTERFACCIA
st.set_page_config(page_title=NOME_APP, page_icon="📹", layout="wide")

st.title(f"📹 {NOME_APP}")
st.caption(f"Versione web {VERSIONE} · TikTok · Instagram · Facebook · YouTube")

# Stato persistente tra i rerun di Streamlit
if "session_id" not in st.session_state:
    st.session_state.session_id = str(uuid.uuid4())[:8]
if "session_dir" not in st.session_state:
    st.session_state.session_dir = Path(tempfile.gettempdir()) / \
        f"vs-{st.session_state.session_id}"
    st.session_state.session_dir.mkdir(parents=True, exist_ok=True)
if "risultati" not in st.session_state:
    st.session_state.risultati = []
if "log_righe" not in st.session_state:
    st.session_state.log_righe = []

# Pulizia automatica file vecchi
pulisci_vecchi_file(st.session_state.session_dir)


# ---- SIDEBAR
with st.sidebar:
    st.header("Impostazioni")
    qualita = st.radio(
        "Qualità",
        options=["migliore", "720", "audio"],
        format_func=lambda x: {
            "migliore": "🎬 Video migliore (MP4)",
            "720": "📺 Video max 720p",
            "audio": "🎵 Solo audio (MP3)",
        }[x],
        index=0,
    )
    st.divider()
    st.markdown("### Come funziona")
    st.markdown(
        "1. Copia il link del video (pulsante *Condividi* dell'app)\n"
        "2. Incollalo qui sotto\n"
        "3. Premi **Scarica**\n"
        "4. Scarica il file sul tuo dispositivo"
    )
    st.divider()
    st.caption(
        "⚠️ Solo video pubblici. I file vengono cancellati "
        f"automaticamente dopo {MAX_ETA_FILE // 60} minuti."
    )


# ---- INPUT
st.markdown("### 🔗 Incolla i link")
st.caption(
    "Uno per riga. Puoi anche incollare il testo completo del "
    "\"Condividi\" di TikTok/Instagram: estraggo io l'URL."
)
testo_link = st.text_area(
    "Link dei video",
    height=150,
    placeholder="https://www.tiktok.com/@utente/video/...\n"
                "https://www.instagram.com/reel/...\n"
                "https://www.youtube.com/watch?v=...",
    label_visibility="collapsed",
)

col_btn, col_clean = st.columns([1, 3])
with col_btn:
    scarica = st.button("⬇️  SCARICA", type="primary", use_container_width=True)
with col_clean:
    if st.button("🗑️  Pulisci risultati", use_container_width=True):
        st.session_state.risultati = []
        st.session_state.log_righe = []
        # Pulisce anche i file fisici
        for f in st.session_state.session_dir.iterdir():
            try:
                f.unlink()
            except Exception:
                pass
        st.rerun()


# ---- DOWNLOAD
if scarica:
    urls = estrai_url(testo_link)
    if not urls:
        st.error("Nessun link riconosciuto. Incolla almeno un URL valido "
                 "(deve iniziare con https://).")
        st.stop()

    # Reset risultati precedenti
    st.session_state.risultati = []
    st.session_state.log_righe = []

    def log_web(riga):
        st.session_state.log_righe.append(riga)

    barra = st.progress(0, text="Preparo…")
    status = st.empty()

    for i, url in enumerate(urls, 1):
        sito = nome_sito(url)
        status.text(f"Video {i} di {len(urls)} · {sito}…")
        barra.progress(0, text=f"{i}/{len(urls)} · {sito} · 0%")

        risultati_locali = []

        def hook(d, _res=risultati_locali):
            if d.get("percentuale") is not None:
                perc = int(d["percentuale"])
                parti = [f"{i}/{len(urls)} · {sito} · {perc}%"]
                if d.get("velocita"):
                    parti.append(f"{d['velocita'] / 1048576:.1f} MB/s"
                                 .replace(".", ","))
                if d.get("eta"):
                    parti.append(f"~{int(d['eta'])}s")
                barra.progress(perc / 100, text=" · ".join(parti))

        log_web(f"[{i}/{len(urls)}] {sito}: {url}")

        esito = scarica_uno(
            url=url,
            cartella=st.session_state.session_dir,
            qualita=qualita,
            hook=hook,
            log=log_web,
        )

        if esito["ok"]:
            st.session_state.risultati.append({
                "url": url,
                "sito": sito,
                "ok": True,
                "file": esito["file"],
                "dimensione": esito["dimensione"],
                "titolo": esito.get("titolo", ""),
            })
            log_web(f"   ✔ {Path(esito['file']).name} "
                    f"({formato_mb(esito['dimensione'])})")
        else:
            st.session_state.risultati.append({
                "url": url,
                "sito": sito,
                "ok": False,
                "errore": esito["errore"],
                "tipo": esito.get("tipo", "altro"),
            })
            log_web(f"   ✘ {esito['errore']}")

    barra.progress(1.0, text="Finito!")
    status.empty()
    st.rerun()


# ---- RISULTATI
if st.session_state.risultati:
    st.divider()
    ok = sum(1 for r in st.session_state.risultati if r["ok"])
    fail = len(st.session_state.risultati) - ok
    st.markdown(
        f"### 📦 Risultati — **{ok}** scaricati"
        + (f", **{fail}** non scaricati" if fail else "")
    )

    for r in st.session_state.risultati:
        if r["ok"]:
            p = Path(r["file"])
            if not p.exists():
                st.warning(f"⏱️ {r['sito']}: il file è scaduto ed è stato "
                           f"cancellato. Scarica di nuovo il video.")
                continue
            try:
                dati = p.read_bytes()
            except Exception as e:
                st.error(f"Errore lettura file: {e}")
                continue
            mime = "audio/mpeg" if p.suffix.lower() == ".mp3" else "video/mp4"
            col_dl, col_info = st.columns([1, 3])
            with col_dl:
                st.download_button(
                    label=f"⬇️ {p.name}",
                    data=dati,
                    file_name=p.name,
                    mime=mime,
                    use_container_width=True,
                )
            with col_info:
                st.caption(
                    f"**{r['sito']}** · {formato_mb(r['dimensione'])} · "
                    f"{r.get('titolo', '')[:80]}"
                )
        else:
            st.error(f"**{r['sito']}** — {r['errore']}")


# ---- LOG ESPANDIBILE
if st.session_state.log_righe:
    with st.expander("📜 Log dettagliato", expanded=False):
        st.code("\n".join(st.session_state.log_righe), language="text")


# ---- FOOTER
st.divider()
st.caption(
    f"{NOME_APP} v{VERSIONE} · Motore yt-dlp {yt_dlp.version.__version__} · "
    "Scarica solo contenuti tuoi o che hai il diritto di salvare."
)
