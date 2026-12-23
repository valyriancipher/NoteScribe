"""NoteScribe — Offline Audio & Video Transcriber.

Transcribe lectures, voice notes, meetings, and videos locally into plain text
or SRT/VTT subtitles using faster-whisper with zero cloud uploads.
"""

from __future__ import annotations

import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

APP_NAME = "NoteScribe"
APP_VERSION = "1.0.0"

MODELS = ["tiny", "base", "small", "medium"]
LANGUAGES = [
    ("Auto-detect", None),
    ("English", "en"),
    ("Hindi", "hi"),
    ("Spanish", "es"),
    ("French", "fr"),
    ("German", "de"),
    ("Japanese", "ja"),
]


def format_timestamp_srt(seconds: float) -> str:
    ms = int(round(max(0.0, seconds) * 1000))
    hrs, rem = divmod(ms, 3_600_000)
    mins, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{millis:03d}"


def format_timestamp_vtt(seconds: float) -> str:
    return format_timestamp_srt(seconds).replace(",", ".")


def segments_to_srt(segments: list[dict]) -> str:
    blocks = []
    for idx, seg in enumerate(segments, start=1):
        start = format_timestamp_srt(seg["start"])
        end = format_timestamp_srt(seg["end"])
        blocks.append(f"{idx}\n{start} --> {end}\n{seg['text'].strip()}\n")
    return "\n".join(blocks)


def segments_to_vtt(segments: list[dict]) -> str:
    lines = ["WEBVTT", ""]
    for seg in segments:
        start = format_timestamp_vtt(seg["start"])
        end = format_timestamp_vtt(seg["end"])
        lines.append(f"{start} --> {end}\n{seg['text'].strip()}\n")
    return "\n".join(lines)


def segments_to_plain(segments: list[dict], include_timestamps: bool = True) -> str:
    lines = []
    for seg in segments:
        txt = seg["text"].strip()
        if not txt:
            continue
        if include_timestamps:
            m, s = divmod(int(seg["start"]), 60)
            lines.append(f"[{m:02d}:{s:02d}] {txt}")
        else:
            lines.append(txt)
    return "\n".join(lines)


def check_whisper_available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except ImportError:
        return False


class NoteScribeApp:
    BG = "#f3f3f3"

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(f"{APP_NAME} {APP_VERSION}")
        self.root.geometry("760x540")
        self.root.minsize(620, 440)
        self.root.configure(bg=self.BG)

        self.media_path: Path | None = None
        self.segments: list[dict] = []
        self.running = False

        self._build_ui()

    def _build_ui(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("vista")
        except tk.TclError:
            style.theme_use("clam")

        # File row
        top = ttk.Frame(self.root, padding=(12, 10, 12, 6))
        top.pack(fill="x")
        ttk.Label(top, text="Audio / Video:").pack(side="left")
        self.file_var = tk.StringVar()
        ttk.Entry(top, textvariable=self.file_var).pack(side="left", fill="x", expand=True, padx=8)
        ttk.Button(top, text="Browse...", command=self._pick_file).pack(side="left")

        # Controls row
        ctrl = ttk.Frame(self.root, padding=(12, 2, 12, 8))
        ctrl.pack(fill="x")

        ttk.Label(ctrl, text="Model:").pack(side="left")
        self.model_var = tk.StringVar(value="base")
        ttk.Combobox(ctrl, textvariable=self.model_var, values=MODELS, state="readonly", width=10).pack(side="left", padx=(4, 12))

        ttk.Label(ctrl, text="Language:").pack(side="left")
        self.lang_var = tk.StringVar(value="Auto-detect")
        ttk.Combobox(ctrl, textvariable=self.lang_var, values=[x[0] for x in LANGUAGES], state="readonly", width=14).pack(side="left", padx=(4, 12))

        self.ts_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(ctrl, text="Show timestamps", variable=self.ts_var, command=self._refresh_view).pack(side="left")

        self.start_btn = ttk.Button(ctrl, text="Transcribe", command=self._start_transcribe)
        self.start_btn.pack(side="right")

        # Transcript editor
        body = ttk.Frame(self.root, padding=(12, 0))
        body.pack(fill="both", expand=True)

        self.editor = tk.Text(
            body, wrap="word", font=("Segoe UI", 10),
            bg="#ffffff", fg="#111827", relief="solid", borderwidth=1, padx=10, pady=8
        )
        sb = ttk.Scrollbar(body, orient="vertical", command=self.editor.yview)
        self.editor.configure(yscrollcommand=sb.set)
        self.editor.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        # Export row
        foot = ttk.Frame(self.root, padding=(12, 8, 12, 8))
        foot.pack(fill="x")
        ttk.Button(foot, text="Copy Text", command=self._copy_text).pack(side="left")
        ttk.Button(foot, text="Export .txt", command=lambda: self._export("txt")).pack(side="left", padx=6)
        ttk.Button(foot, text="Export .srt (Subtitles)", command=lambda: self._export("srt")).pack(side="left")
        ttk.Button(foot, text="Export .vtt", command=lambda: self._export("vtt")).pack(side="left", padx=6)

        self.progress = ttk.Progressbar(foot, mode="indeterminate", length=140)
        self.progress.pack(side="right")

        ready_msg = "Ready." if check_whisper_available() else "Install faster-whisper (pip install faster-whisper) to transcribe locally."
        self.status_var = tk.StringVar(value=ready_msg)
        ttk.Label(self.root, textvariable=self.status_var, relief="sunken", anchor="w", padding=(10, 3)).pack(fill="x", side="bottom")

    def _pick_file(self) -> None:
        path = filedialog.askopenfilename(
            title="Select audio or video file",
            filetypes=[("Media Files", "*.mp3 *.wav *.m4a *.mp4 *.mkv *.ogg *.flac *.webm *.aac"), ("All Files", "*.*")],
        )
        if path:
            self.media_path = Path(path)
            self.file_var.set(path)
            self.status_var.set(f"Loaded: {self.media_path.name}")

    def _start_transcribe(self) -> None:
        if self.running:
            return
        raw_path = self.file_var.get().strip()
        if not raw_path or not Path(raw_path).is_file():
            messagebox.showinfo(APP_NAME, "Select an audio or video file first.")
            return
        if not check_whisper_available():
            messagebox.showwarning(
                APP_NAME,
                "faster-whisper is not installed.\n\nRun:\n  pip install faster-whisper",
            )
            return

        self.media_path = Path(raw_path)
        self.running = True
        self.start_btn.configure(state="disabled")
        self.progress.start(12)
        self.status_var.set(f"Loading '{self.model_var.get()}' model and transcribing (first run downloads model once)...")

        threading.Thread(target=self._run_worker, daemon=True).start()

    def _run_worker(self) -> None:
        try:
            from faster_whisper import WhisperModel

            lang_code = dict(LANGUAGES).get(self.lang_var.get())
            model = WhisperModel(self.model_var.get(), device="cpu", compute_type="int8")
            seg_iter, info = model.transcribe(str(self.media_path), language=lang_code)

            collected: list[dict] = []
            for seg in seg_iter:
                collected.append({"start": seg.start, "end": seg.end, "text": seg.text})
                self.segments = collected
                self.root.after(0, self._refresh_view)

            self.root.after(0, lambda: self._finish_ok(info.language, len(collected)))
        except Exception as exc:
            self.root.after(0, lambda e=str(exc): self._finish_err(e))

    def _refresh_view(self) -> None:
        if not self.segments:
            return
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", segments_to_plain(self.segments, self.ts_var.get()))

    def _finish_ok(self, detected_lang: str, count: int) -> None:
        self.running = False
        self.progress.stop()
        self.start_btn.configure(state="normal")
        self.status_var.set(f"Done — {count} segment(s) transcribed (language: {detected_lang}).")

    def _finish_err(self, err: str) -> None:
        self.running = False
        self.progress.stop()
        self.start_btn.configure(state="normal")
        self.status_var.set("Transcription failed.")
        messagebox.showerror(APP_NAME, err)

    def _copy_text(self) -> None:
        txt = self.editor.get("1.0", "end").strip()
        if txt:
            self.root.clipboard_clear()
            self.root.clipboard_append(txt)
            self.status_var.set("Transcript copied to clipboard.")

    def _export(self, fmt: str) -> None:
        if not self.segments and not self.editor.get("1.0", "end").strip():
            messagebox.showinfo(APP_NAME, "Nothing to export yet.")
            return
        stem = self.media_path.stem if self.media_path else "transcript"
        out = filedialog.asksaveasfilename(defaultextension=f".{fmt}", initialfile=f"{stem}.{fmt}")
        if not out:
            return
        if fmt == "srt":
            content = segments_to_srt(self.segments)
        elif fmt == "vtt":
            content = segments_to_vtt(self.segments)
        else:
            content = self.editor.get("1.0", "end").strip()
        Path(out).write_text(content, encoding="utf-8")
        self.status_var.set(f"Exported to {out}")


def main() -> None:
    root = tk.Tk()
    NoteScribeApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
