#!/usr/bin/env python3
"""
Compressor de Vídeo — reduz um vídeo para um tamanho alvo (ex: 70 MB -> 35 MB).

Uso:
  Interface gráfica:   python compressor.py
  Linha de comando:    python compressor.py video.mp4 35
                       python compressor.py video.mp4 35 -o saida.mp4

Requer o FFmpeg instalado (no PATH) ou o pacote `imageio-ffmpeg`.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Callable

MB = 1024 * 1024  # mesmo "MB" que o Windows/macOS mostram


# ----------------------------------------------------------------------------
# Núcleo
# ----------------------------------------------------------------------------

def find_ffmpeg() -> str:
    path = shutil.which("ffmpeg")
    if path:
        return path
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass
    raise RuntimeError(
        "FFmpeg não encontrado. Instale o FFmpeg (https://ffmpeg.org/download.html) "
        "ou rode: pip install imageio-ffmpeg"
    )


def probe(ffmpeg: str, path: str) -> dict:
    """Lê duração, resolução e se há áudio, a partir da saída do `ffmpeg -i`."""
    res = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", path],
        capture_output=True, text=True, errors="replace",
    )
    info = res.stderr
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", info)
    if not m:
        raise RuntimeError("Não foi possível ler a duração do vídeo. O arquivo é um vídeo válido?")
    h, mi, s = m.groups()
    duration = int(h) * 3600 + int(mi) * 60 + float(s)
    if duration <= 0:
        raise RuntimeError("Duração do vídeo inválida.")

    height = None
    vm = re.search(r"Stream #.*Video:.*?(\d{2,5})x(\d{2,5})", info)
    if vm:
        height = int(vm.group(2))
    return {
        "duration": duration,
        "height": height,
        "has_audio": "Audio:" in info,
    }


def plan(target_mb: float, duration: float, has_audio: bool, height: int | None) -> dict:
    """Calcula bitrates de vídeo/áudio e, se preciso, uma resolução menor."""
    target_kbits = target_mb * MB * 8 / 1000
    total_kbps = target_kbits / duration * 0.96  # ~4% de margem p/ o container

    audio_kbps = 0
    if has_audio:
        audio_kbps = 128
        if total_kbps < 600:
            audio_kbps = 96
        if total_kbps < 250:
            audio_kbps = 64
        if total_kbps < 120:
            audio_kbps = 32

    video_kbps = int(total_kbps - audio_kbps)
    if video_kbps < 50:
        raise RuntimeError(
            f"Tamanho alvo muito pequeno para um vídeo de {duration:.0f}s. "
            f"Tente pelo menos {minimum_mb(duration, has_audio):.1f} MB."
        )

    # Com pouco bitrate, reduzir a resolução deixa o vídeo bem mais nítido.
    scale_to = None
    if height:
        if video_kbps < 300:
            scale_to = 360
        elif video_kbps < 700:
            scale_to = 480
        elif video_kbps < 1500:
            scale_to = 720
        elif video_kbps < 3000:
            scale_to = 1080
        if scale_to and scale_to >= height:
            scale_to = None

    return {"video_kbps": video_kbps, "audio_kbps": audio_kbps, "scale_to": scale_to}


def minimum_mb(duration: float, has_audio: bool) -> float:
    kbps = (50 + (32 if has_audio else 0)) / 0.96
    return kbps * 1000 * duration / 8 / MB


def _run_pass(cmd: list[str], duration: float, on_progress, base: float, span: float) -> None:
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, errors="replace",
    )
    assert proc.stdout is not None
    for line in proc.stdout:
        if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
            try:
                t = int(line.split("=", 1)[1]) / 1_000_000
            except ValueError:
                continue
            frac = max(0.0, min(1.0, t / duration))
            on_progress(base + span * frac)
    err = proc.stderr.read() if proc.stderr else ""
    if proc.wait() != 0:
        raise RuntimeError("Erro no FFmpeg:\n" + err[-1500:])


def compress(
    src: str,
    target_mb: float,
    dst: str | None = None,
    on_progress: Callable[[float], None] = lambda p: None,
    on_status: Callable[[str], None] = lambda s: None,
) -> str:
    ffmpeg = find_ffmpeg()
    if not os.path.isfile(src):
        raise RuntimeError(f"Arquivo não encontrado: {src}")

    original_mb = os.path.getsize(src) / MB
    if target_mb >= original_mb:
        raise RuntimeError(
            f"O vídeo já tem {original_mb:.1f} MB — escolha um tamanho menor que isso."
        )

    if dst is None:
        root, _ = os.path.splitext(src)
        dst = f"{root}_{target_mb:g}MB.mp4"

    info = probe(ffmpeg, src)
    p = plan(target_mb, info["duration"], info["has_audio"], info["height"])

    attempt_target = target_mb
    for attempt in range(3):
        on_status(
            f"Vídeo {p['video_kbps']} kbps"
            + (f", áudio {p['audio_kbps']} kbps" if p["audio_kbps"] else "")
            + (f", reduzindo para {p['scale_to']}p" if p["scale_to"] else "")
            + (f" (tentativa {attempt + 1})" if attempt else "")
        )
        _encode(ffmpeg, src, dst, info, p, on_progress)

        final_mb = os.path.getsize(dst) / MB
        if final_mb <= target_mb:
            on_progress(1.0)
            on_status(f"Pronto! {original_mb:.1f} MB → {final_mb:.1f} MB")
            return dst
        # Passou do alvo: reduz um pouco e tenta de novo.
        attempt_target *= (target_mb / final_mb) * 0.97
        p = plan(attempt_target, info["duration"], info["has_audio"], info["height"])

    on_status(f"Concluído com {final_mb:.1f} MB (ligeiramente acima do alvo).")
    return dst


def _encode(ffmpeg: str, src: str, dst: str, info: dict, p: dict, on_progress) -> None:
    vf = ["-vf", f"scale=-2:{p['scale_to']}"] if p["scale_to"] else []
    v = [
        "-c:v", "libx264", "-preset", "medium",
        "-b:v", f"{p['video_kbps']}k",
        "-maxrate", f"{int(p['video_kbps'] * 1.5)}k",
        "-bufsize", f"{p['video_kbps'] * 2}k",
        "-pix_fmt", "yuv420p",
    ]
    common = [ffmpeg, "-y", "-hide_banner", "-nostats", "-progress", "pipe:1", "-i", src]

    with tempfile.TemporaryDirectory() as tmp:
        log = os.path.join(tmp, "pass")
        # 1ª passada: analisa o vídeo (sem áudio, saída descartada)
        _run_pass(
            common + vf + v + ["-pass", "1", "-passlogfile", log, "-an", "-f", "mp4", os.devnull],
            info["duration"], on_progress, 0.0, 0.4,
        )
        # 2ª passada: gera o arquivo final
        a = ["-c:a", "aac", "-b:a", f"{p['audio_kbps']}k"] if p["audio_kbps"] else ["-an"]
        _run_pass(
            common + vf + v + ["-pass", "2", "-passlogfile", log] + a
            + ["-movflags", "+faststart", dst],
            info["duration"], on_progress, 0.4, 0.6,
        )


# ----------------------------------------------------------------------------
# Interface gráfica
# ----------------------------------------------------------------------------

def run_gui() -> None:
    import threading
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title("Compressor de Vídeo")
    root.geometry("520x260")
    root.resizable(False, False)

    src_var = tk.StringVar()
    size_var = tk.StringVar()
    info_var = tk.StringVar(value="Escolha um vídeo para começar.")
    status_var = tk.StringVar()

    frm = ttk.Frame(root, padding=16)
    frm.pack(fill="both", expand=True)

    def choose():
        path = filedialog.askopenfilename(
            title="Escolha o vídeo",
            filetypes=[("Vídeos", "*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.wmv *.flv"),
                       ("Todos", "*.*")],
        )
        if not path:
            return
        src_var.set(path)
        mb = os.path.getsize(path) / MB
        info_var.set(f"Tamanho atual: {mb:.1f} MB")
        size_var.set(f"{mb / 2:.0f}")  # sugestão: metade
        status_var.set("")
        bar["value"] = 0

    ttk.Label(frm, text="Vídeo:").grid(row=0, column=0, sticky="w")
    ttk.Entry(frm, textvariable=src_var, width=44).grid(row=0, column=1, padx=6)
    ttk.Button(frm, text="Escolher…", command=choose).grid(row=0, column=2)

    ttk.Label(frm, textvariable=info_var).grid(row=1, column=1, sticky="w", pady=(4, 10))

    ttk.Label(frm, text="Tamanho final (MB):").grid(row=2, column=0, sticky="w")
    ttk.Entry(frm, textvariable=size_var, width=10).grid(row=2, column=1, sticky="w", padx=6)

    btn = ttk.Button(frm, text="Comprimir")
    btn.grid(row=3, column=1, sticky="w", padx=6, pady=12)

    bar = ttk.Progressbar(frm, length=480, maximum=100)
    bar.grid(row=4, column=0, columnspan=3, pady=(4, 6))
    ttk.Label(frm, textvariable=status_var, wraplength=480).grid(
        row=5, column=0, columnspan=3, sticky="w")

    def start():
        src = src_var.get().strip()
        try:
            target = float(size_var.get().replace(",", "."))
        except ValueError:
            messagebox.showerror("Erro", "Digite um tamanho em MB, ex: 35")
            return
        if not src:
            messagebox.showerror("Erro", "Escolha um vídeo primeiro.")
            return
        root_, _ = os.path.splitext(src)
        dst = filedialog.asksaveasfilename(
            title="Salvar como", defaultextension=".mp4",
            initialfile=os.path.basename(f"{root_}_{target:g}MB.mp4"),
            initialdir=os.path.dirname(src), filetypes=[("MP4", "*.mp4")],
        )
        if not dst:
            return
        btn.state(["disabled"])
        bar["value"] = 0

        def prog(p):
            root.after(0, lambda: bar.configure(value=p * 100))

        def stat(s):
            root.after(0, lambda: status_var.set(s))

        def work():
            try:
                out = compress(src, target, dst, prog, stat)
                root.after(0, lambda: messagebox.showinfo(
                    "Pronto", f"Vídeo salvo em:\n{out}\n\n{status_var.get()}"))
            except Exception as e:
                msg = str(e)
                root.after(0, lambda: (status_var.set("Falhou."),
                                       messagebox.showerror("Erro", msg)))
            finally:
                root.after(0, lambda: btn.state(["!disabled"]))

        threading.Thread(target=work, daemon=True).start()

    btn.configure(command=start)
    root.mainloop()


# ----------------------------------------------------------------------------
# Linha de comando
# ----------------------------------------------------------------------------

def main() -> None:
    if len(sys.argv) == 1:
        run_gui()
        return

    ap = argparse.ArgumentParser(description="Comprime um vídeo para um tamanho alvo em MB.")
    ap.add_argument("video", help="arquivo de vídeo de entrada")
    ap.add_argument("tamanho", type=float, help="tamanho final desejado em MB (ex: 35)")
    ap.add_argument("-o", "--output", help="arquivo de saída (padrão: <nome>_<tamanho>MB.mp4)")
    args = ap.parse_args()

    def prog(p):
        n = int(p * 30)
        print(f"\r[{'#' * n}{'.' * (30 - n)}] {p * 100:5.1f}%", end="", flush=True)

    def stat(s):
        print(f"\n{s}")

    try:
        out = compress(args.video, args.tamanho, args.output, prog, stat)
    except RuntimeError as e:
        print(f"\nErro: {e}", file=sys.stderr)
        sys.exit(1)
    print(f"Salvo em: {out}")


if __name__ == "__main__":
    main()
