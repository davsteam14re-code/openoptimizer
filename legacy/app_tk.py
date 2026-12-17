#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Otimizador do Notebook - utilitário de manutenção para Windows.

Interface em português do Brasil, tema escuro, construída apenas com
tkinter (biblioteca padrão) e psutil.

Uso:
    python app.py             # abre a interface gráfica
    python app.py --selftest  # imprime dados da máquina, sem abrir a GUI
"""

from __future__ import annotations

import ctypes
import os
import platform
import queue
import stat
import sys
import threading
import time
import traceback
from dataclasses import dataclass
from datetime import datetime

import psutil

import tkinter as tk
from tkinter import messagebox

# ---------------------------------------------------------------------------
# Identidade, limites e tema
# ---------------------------------------------------------------------------
APP_NAME = "Otimizador do Notebook"
APP_VERSION = "1.0.0"
IS_WINDOWS = sys.platform.startswith("win")
MB = 1024 * 1024

# Arquivos temporários muito recentes podem estar em uso por instaladores;
# eles são ignorados pela limpeza.
MIN_TEMP_AGE_SECONDS = 300

FONT_FAMILY = "Segoe UI"

COLOR_BG = "#0a0f14"
COLOR_SIDEBAR = "#0d131a"
COLOR_NAV_ACTIVE = "#152330"
COLOR_NAV_HOVER = "#111a23"
COLOR_CARD = "#111922"
COLOR_CARD_SOFT = "#0e151d"
COLOR_BORDER = "#1d2a38"
COLOR_TEXT = "#e7eef6"
COLOR_MUTED = "#8fa3b8"
COLOR_ACCENT = "#2dd4bf"
COLOR_ACCENT_HOVER = "#5eead4"
COLOR_ACCENT_TEXT = "#04211d"
COLOR_GREEN = "#22c55e"
COLOR_YELLOW = "#eab308"
COLOR_RED = "#ef4444"
COLOR_RED_HOVER = "#f87171"
COLOR_BLUE = "#38bdf8"
COLOR_TRACK = "#1c2834"
COLOR_BUTTON = "#1b2733"
COLOR_BUTTON_HOVER = "#26364a"


# ---------------------------------------------------------------------------
# API do Windows via ctypes (sem dependências externas)
# ---------------------------------------------------------------------------
class _SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint32),
        ("i64Size", ctypes.c_int64),
        ("i64NumItems", ctypes.c_int64),
    ]


_LIBS: dict[str, ctypes.CDLL] = {}
_CONFIGURED: set[str] = set()


def _win_lib(name: str) -> ctypes.CDLL:
    if not IS_WINDOWS:
        raise OSError("Este recurso está disponível apenas no Windows.")
    lib = _LIBS.get(name)
    if lib is None:
        lib = ctypes.WinDLL(name, use_last_error=True)
        _LIBS[name] = lib
    return lib


def _shell32() -> ctypes.CDLL:
    lib = _win_lib("shell32")
    if "shell32" not in _CONFIGURED:
        lib.SHQueryRecycleBinW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(_SHQUERYRBINFO)]
        lib.SHQueryRecycleBinW.restype = ctypes.c_long
        lib.SHEmptyRecycleBinW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32]
        lib.SHEmptyRecycleBinW.restype = ctypes.c_long
        lib.IsUserAnAdmin.argtypes = []
        lib.IsUserAnAdmin.restype = ctypes.c_int
        _CONFIGURED.add("shell32")
    return lib


def _ole32() -> ctypes.CDLL:
    lib = _win_lib("ole32")
    if "ole32" not in _CONFIGURED:
        lib.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        lib.CoInitializeEx.restype = ctypes.c_long
        lib.CoUninitialize.argtypes = []
        lib.CoUninitialize.restype = None
        _CONFIGURED.add("ole32")
    return lib


def _kernel32() -> ctypes.CDLL:
    lib = _win_lib("kernel32")
    if "kernel32" not in _CONFIGURED:
        lib.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        lib.OpenProcess.restype = ctypes.c_void_p
        lib.CloseHandle.argtypes = [ctypes.c_void_p]
        lib.CloseHandle.restype = ctypes.c_int
        _CONFIGURED.add("kernel32")
    return lib


def _psapi() -> ctypes.CDLL:
    lib = _win_lib("psapi")
    if "psapi" not in _CONFIGURED:
        lib.EmptyWorkingSet.argtypes = [ctypes.c_void_p]
        lib.EmptyWorkingSet.restype = ctypes.c_int
        _CONFIGURED.add("psapi")
    return lib


def _hresult_hex(value: int) -> str:
    return f"0x{value & 0xFFFFFFFF:08X}"


def is_admin() -> bool:
    """Informa se o processo atual tem privilégios de administrador."""
    if not IS_WINDOWS:
        return False
    try:
        return bool(_shell32().IsUserAnAdmin())
    except Exception:
        return False


def recycle_bin_info() -> tuple[int, int]:
    """Retorna (bytes, quantidade de itens) de todas as lixeiras do sistema."""
    if not IS_WINDOWS:
        raise OSError("A lixeira do Windows só está disponível no Windows.")
    info = _SHQUERYRBINFO()
    info.cbSize = ctypes.sizeof(_SHQUERYRBINFO)
    result = _shell32().SHQueryRecycleBinW(None, ctypes.byref(info))
    if result != 0:
        raise OSError(
            f"Não foi possível consultar a lixeira (HRESULT {_hresult_hex(result)})."
        )
    return int(info.i64Size), int(info.i64NumItems)


def empty_recycle_bin() -> None:
    """Esvazia todas as lixeiras do Windows (sem confirmação nativa)."""
    if not IS_WINDOWS:
        raise OSError("A lixeira do Windows só está disponível no Windows.")
    shell32 = _shell32()
    ole32 = _ole32()
    flags = 0x1 | 0x2 | 0x4  # NOCONFIRMATION | NOPROGRESSUI | NOSOUND
    com_initialized = False
    try:
        com_result = ole32.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED
        com_initialized = com_result in (0, 1)  # S_OK ou S_FALSE
        result = shell32.SHEmptyRecycleBinW(None, None, flags)
        if result not in (0, 1):  # S_OK ou S_FALSE (já vazia)
            raise OSError(
                f"Não foi possível esvaziar a lixeira (HRESULT {_hresult_hex(result)})."
            )
    finally:
        if com_initialized:
            ole32.CoUninitialize()


# Processos de sistema que não devem ser tocados pela liberação de RAM.
_CRITICAL_PROCESSES = {
    "system",
    "system idle process",
    "registry",
    "memory compression",
    "secure system",
    "smss.exe",
    "csrss.exe",
    "wininit.exe",
    "services.exe",
    "lsass.exe",
    "winlogon.exe",
    "dwm.exe",
    "fontdrvhost.exe",
}


def free_working_sets() -> dict:
    """Chama EmptyWorkingSet nos processos acessíveis e mede o ganho.

    A operação é segura (o sistema recarrega as páginas quando precisar),
    mas sem privilégio de administrador só os processos do próprio
    usuário podem ser otimizados.
    """
    if not IS_WINDOWS:
        raise OSError("A liberação de RAM só está disponível no Windows.")

    kernel32 = _kernel32()
    psapi = _psapi()
    access = 0x0100 | 0x0400  # PROCESS_SET_QUOTA | PROCESS_QUERY_INFORMATION

    available_before = psutil.virtual_memory().available
    optimized = 0
    denied = 0
    reduced = 0
    own_pid = os.getpid()

    for proc in psutil.process_iter(["pid", "name"]):
        try:
            pid = int(proc.info["pid"])
            name = (proc.info.get("name") or "").lower()
        except (psutil.Error, KeyError, TypeError):
            continue
        if pid <= 4 or pid == own_pid or name in _CRITICAL_PROCESSES:
            continue

        handle = kernel32.OpenProcess(access, False, pid)
        if not handle:
            denied += 1
            continue
        try:
            try:
                rss_before = proc.memory_info().rss
            except (psutil.Error, OSError):
                rss_before = None

            if psapi.EmptyWorkingSet(handle):
                optimized += 1
                try:
                    rss_after = proc.memory_info().rss
                except (psutil.Error, OSError):
                    rss_after = None
                if rss_before is not None and rss_after is not None and rss_after < rss_before:
                    reduced += rss_before - rss_after
            else:
                denied += 1
        finally:
            kernel32.CloseHandle(handle)

    available_after = psutil.virtual_memory().available
    return {
        "optimized": optimized,
        "denied": denied,
        "working_set_bytes": reduced,
        "available_delta_bytes": available_after - available_before,
        "admin": is_admin(),
    }


# ---------------------------------------------------------------------------
# Operações do sistema
# ---------------------------------------------------------------------------
@dataclass
class DiskInfo:
    device: str
    mountpoint: str
    fstype: str
    total: int
    used: int
    free: int
    percent: float
    removable: bool


def list_disks() -> list[DiskInfo]:
    """Lista discos fixos e removíveis com seus números de uso."""
    disks: list[DiskInfo] = []
    try:
        partitions = psutil.disk_partitions(all=False)
    except (psutil.Error, OSError) as exc:
        raise OSError(f"Não foi possível listar os discos: {exc}") from exc

    for part in partitions:
        fstype = (part.fstype or "").lower()
        opts = (part.opts or "").lower()
        if "cdrom" in opts or fstype in {"cdfs", "udf"}:
            continue
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except OSError:
            # Unidade vazia/sem mídia, sem permissão etc.
            continue
        disks.append(
            DiskInfo(
                device=part.device,
                mountpoint=part.mountpoint,
                fstype=part.fstype or "",
                total=usage.total,
                used=usage.used,
                free=usage.free,
                percent=usage.percent,
                removable="removable" in opts,
            )
        )
    disks.sort(key=lambda item: item.mountpoint.lower())
    return disks


def top_ram_processes(limit: int = 5) -> list[dict]:
    """Os processos que mais consomem RAM no momento."""
    processes: list[dict] = []
    for proc in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            info = proc.info
            memory = info.get("memory_info")
            if memory is None:
                continue
            processes.append(
                {
                    "pid": int(info["pid"]),
                    "name": info.get("name") or f"PID {info['pid']}",
                    "rss": int(memory.rss),
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    processes.sort(key=lambda item: item["rss"], reverse=True)
    return processes[:limit]


def temp_directories() -> list[str]:
    """Pastas temporárias que esta limpeza tem permissão para tocar."""
    candidates: list[str] = []
    user_temp = os.environ.get("TEMP") or os.environ.get("TMP")
    if user_temp:
        candidates.append(user_temp)
    system_root = os.environ.get("SystemRoot") or r"C:\Windows"
    candidates.append(os.path.join(system_root, "Temp"))

    result: list[str] = []
    seen: set[str] = set()
    for path in candidates:
        try:
            full = os.path.abspath(path)
        except OSError:
            continue
        key = os.path.normcase(full)
        if key in seen or not os.path.isdir(full):
            continue
        seen.add(key)
        result.append(full)
    return result


def _is_reparse_point(entry: os.DirEntry) -> bool:
    """True para symlinks/junctions e entradas não confiáveis."""
    try:
        if entry.is_symlink():
            return True
        attrs = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
        return bool(attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
    except OSError:
        return True


def dir_size(path: str) -> tuple[int, int]:
    """Soma o tamanho dos arquivos de uma pasta: (bytes, arquivos).

    Nunca segue symlinks/junctions.
    """
    total = 0
    files = 0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if _is_reparse_point(entry):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                            files += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return total, files


def temp_overview() -> list[dict]:
    """Tamanho atual de cada pasta temporária."""
    result = []
    for path in temp_directories():
        size, files = dir_size(path)
        result.append({"path": path, "size": size, "files": files})
    return result


def _short_error(exc: OSError) -> str:
    if isinstance(exc, PermissionError):
        return "em uso ou sem permissão"
    if isinstance(exc, FileNotFoundError):
        return "já removido"
    return (str(exc) or exc.__class__.__name__)[:120]


def _clean_temp_folder(root: str, progress=None) -> dict:
    """Apaga somente o conteúdo de `root` (uma pasta temporária permitida).

    Nunca segue links/junctions, nunca remove a própria pasta raiz e ignora
    arquivos em uso, sem permissão ou recém-criados.
    """
    root = os.path.abspath(root)
    root_real = os.path.realpath(root)
    allowed = {os.path.normcase(os.path.realpath(path)) for path in temp_directories()}
    if os.path.normcase(root_real) not in allowed:
        raise ValueError(f"Pasta não permitida para limpeza: {root}")

    removed_files = 0
    removed_bytes = 0
    ignored = 0
    ignored_examples: list[str] = []
    directories: list[str] = []
    stack = [root]
    now = time.time()

    while stack:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError as exc:
            ignored += 1
            if len(ignored_examples) < 8:
                ignored_examples.append(f"{current} ({_short_error(exc)})")
            continue

        for entry in entries:
            try:
                if _is_reparse_point(entry):
                    ignored += 1
                    if len(ignored_examples) < 8:
                        ignored_examples.append(f"{entry.path} (link/junção ignorado)")
                    continue
                if entry.is_dir(follow_symlinks=False):
                    directories.append(entry.path)
                    stack.append(entry.path)
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue

                # Defesa extra: o arquivo precisa estar fisicamente dentro da raiz.
                parent_real = os.path.realpath(os.path.dirname(entry.path))
                try:
                    inside = os.path.commonpath([root_real, parent_real]) == root_real
                except ValueError:
                    inside = False
                if not inside:
                    ignored += 1
                    continue

                st = entry.stat(follow_symlinks=False)
                if now - st.st_mtime < MIN_TEMP_AGE_SECONDS:
                    ignored += 1
                    if len(ignored_examples) < 8:
                        ignored_examples.append(f"{entry.path} (criado há pouco tempo)")
                    continue
                try:
                    os.remove(entry.path)
                    removed_files += 1
                    removed_bytes += st.st_size
                except OSError as exc:
                    ignored += 1
                    if len(ignored_examples) < 8:
                        ignored_examples.append(f"{entry.path} ({_short_error(exc)})")
            except OSError as exc:
                ignored += 1
                if len(ignored_examples) < 8:
                    ignored_examples.append(f"{entry.path} ({_short_error(exc)})")

    removed_dirs = 0
    for directory in sorted(directories, key=len, reverse=True):
        try:
            os.rmdir(directory)
            removed_dirs += 1
        except OSError:
            pass

    if progress is not None:
        megabytes = f"{removed_bytes / MB:.1f}".replace(".", ",")
        progress(
            f"{root}: {removed_files} arquivo(s) removido(s), "
            f"{megabytes} MB; {ignored} ignorado(s)."
        )

    return {
        "path": root,
        "removed_files": removed_files,
        "removed_bytes": removed_bytes,
        "removed_dirs": removed_dirs,
        "ignored": ignored,
        "ignored_examples": ignored_examples,
    }


def clean_temp(progress=None) -> dict:
    """Limpa todas as pastas temporárias permitidas e agrega o resultado."""
    aggregate = {
        "removed_files": 0,
        "removed_bytes": 0,
        "ignored": 0,
        "ignored_examples": [],
        "folders": [],
    }
    for root in temp_directories():
        result = _clean_temp_folder(root, progress)
        aggregate["folders"].append(result)
        aggregate["removed_files"] += result["removed_files"]
        aggregate["removed_bytes"] += result["removed_bytes"]
        aggregate["ignored"] += result["ignored"]
        remaining = 8 - len(aggregate["ignored_examples"])
        if remaining > 0:
            aggregate["ignored_examples"].extend(result["ignored_examples"][:remaining])
    return aggregate


# ---------------------------------------------------------------------------
# Formatação
# ---------------------------------------------------------------------------
def format_bytes(value: float) -> str:
    value = float(max(value, 0))
    units = ["B", "KB", "MB", "GB", "TB", "PB"]
    index = 0
    while value >= 1024 and index < len(units) - 1:
        value /= 1024
        index += 1
    if index == 0:
        return f"{int(value)} B"
    return f"{value:.1f} {units[index]}".replace(".", ",")


def format_percent(value: float) -> str:
    return f"{value:.1f}%".replace(".", ",")


def usage_color(percent: float) -> str:
    if percent >= 90:
        return COLOR_RED
    if percent >= 70:
        return COLOR_YELLOW
    return COLOR_GREEN


# ---------------------------------------------------------------------------
# Widgets customizados
# ---------------------------------------------------------------------------
def rounded_rect(canvas: tk.Canvas, x1, y1, x2, y2, radius, **kwargs):
    radius = min(radius, (x2 - x1) / 2, (y2 - y1) / 2)
    points = [
        x1 + radius, y1, x2 - radius, y1, x2, y1,
        x2, y1 + radius, x2, y2 - radius, x2, y2,
        x2 - radius, y2, x1 + radius, y2, x1, y2,
        x1, y2 - radius, x1, y1 + radius, x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, **kwargs)


class UsageBar(tk.Canvas):
    """Barra de progresso arredondada e colorida, desenhada em um Canvas."""

    def __init__(self, master, height: int = 10, bg: str = COLOR_CARD):
        super().__init__(master, height=height, bg=bg, highlightthickness=0, bd=0)
        self._value = 0.0
        self._color = COLOR_GREEN
        self.bind("<Configure>", lambda _event: self._draw())

    def set(self, percent: float, color: str | None = None) -> None:
        self._value = max(0.0, min(100.0, float(percent)))
        self._color = color or usage_color(self._value)
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        width = self.winfo_width()
        height = self.winfo_height()
        if width <= 2 or height <= 2:
            return
        rounded_rect(self, 0, 0, width, height, height / 2, fill=COLOR_TRACK, outline="")
        filled = width * self._value / 100.0
        if filled >= 2:
            filled = max(filled, height)
            rounded_rect(self, 0, 0, filled, height, height / 2, fill=self._color, outline="")


class ScrollableFrame(tk.Frame):
    """Área vertical rolável com visual escuro."""

    def __init__(self, master, bg: str = COLOR_BG):
        super().__init__(master, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.scrollbar = tk.Scrollbar(
            self,
            orient="vertical",
            command=self.canvas.yview,
            bg=COLOR_CARD,
            troughcolor=bg,
            activebackground=COLOR_ACCENT,
            bd=0,
            highlightthickness=0,
            width=12,
        )
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar.pack(side="right", fill="y")
        self.inner.bind(
            "<Configure>",
            lambda _event: self.canvas.configure(scrollregion=self.canvas.bbox("all")),
        )
        self.canvas.bind(
            "<Configure>",
            lambda event: self.canvas.itemconfigure(self._window, width=event.width),
        )


# ---------------------------------------------------------------------------
# Aplicativo (interface)
# ---------------------------------------------------------------------------
class App:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self._queue: queue.Queue = queue.Queue()
        self._busy: set[str] = set()
        self._busy_buttons: dict[str, list[tk.Widget]] = {}
        self._nav_buttons: dict[str, tk.Button] = {}
        self._pages: dict[str, tk.Frame] = {}
        self._current_page = ""
        self._closing = False
        self._temp_overview: list[dict] | None = None

        self._configure_window()
        self._build_layout()
        self._show_page("storage")
        self.root.after(80, self._drain_queue)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind_all("<MouseWheel>", self._on_mousewheel)

        self.log("INFO", f"{APP_NAME} v{APP_VERSION} iniciado.")
        if not is_admin():
            self.log(
                "AVISO",
                "Sem privilégios de administrador: algumas otimizações serão limitadas.",
            )

        self.refresh_disks()
        self.refresh_recycle_bin()
        self.refresh_ram()
        self.refresh_temp_sizes()
        self._tick_ram()

    # -- janela ---------------------------------------------------------
    def _configure_window(self) -> None:
        self.root.title(APP_NAME)
        self.root.geometry("1120x740")
        self.root.minsize(1000, 660)
        self.root.configure(bg=COLOR_BG)
        self.root.grid_rowconfigure(1, weight=1)
        self.root.grid_columnconfigure(0, weight=1)

    def _build_layout(self) -> None:
        self._build_header()
        self._build_body()
        self._build_statusbar()
        self._build_storage_page()
        self._build_recycle_page()
        self._build_ram_page()
        self._build_cleanup_page()
        self._build_log_page()

    def _build_header(self) -> None:
        header = tk.Frame(self.root, bg=COLOR_BG)
        header.grid(row=0, column=0, sticky="ew", padx=24, pady=(18, 10))

        brand = tk.Frame(header, bg=COLOR_BG)
        brand.pack(side="left")
        row = tk.Frame(brand, bg=COLOR_BG)
        row.pack(anchor="w")

        logo = tk.Canvas(row, width=34, height=34, bg=COLOR_BG, highlightthickness=0)
        logo.pack(side="left", padx=(0, 10))
        rounded_rect(logo, 2, 2, 32, 32, 9, fill=COLOR_ACCENT, outline="")
        logo.create_text(17, 17, text="ON", fill=COLOR_ACCENT_TEXT, font=(FONT_FAMILY, 10, "bold"))

        title_box = tk.Frame(row, bg=COLOR_BG)
        title_box.pack(side="left")
        self._label(title_box, APP_NAME, 18, "bold", COLOR_TEXT, COLOR_BG).pack(anchor="w")
        self._label(
            title_box,
            "Manutenção leve e segura para o seu notebook",
            9,
            fg=COLOR_MUTED,
            bg=COLOR_BG,
        ).pack(anchor="w")

        admin = is_admin()
        badge = tk.Label(
            header,
            text="ADMINISTRADOR" if admin else "USUÁRIO PADRÃO",
            font=(FONT_FAMILY, 8, "bold"),
            fg="#4ade80" if admin else "#fbbf24",
            bg="#10291d" if admin else "#2a2110",
            padx=12,
            pady=6,
        )
        badge.pack(side="right")

    def _build_body(self) -> None:
        body = tk.Frame(self.root, bg=COLOR_BG)
        body.grid(row=1, column=0, sticky="nsew", padx=18, pady=(0, 6))
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)

        sidebar = tk.Frame(body, bg=COLOR_SIDEBAR, width=214)
        sidebar.grid(row=0, column=0, sticky="ns", padx=(0, 16))
        sidebar.grid_propagate(False)

        self._label(
            sidebar, "FERRAMENTAS", 8, "bold", COLOR_MUTED, COLOR_SIDEBAR
        ).pack(fill="x", padx=18, pady=(18, 8))

        nav_items = [
            ("storage", "Armazenamento"),
            ("recycle", "Lixeira"),
            ("ram", "Memória RAM"),
            ("cleanup", "Limpeza rápida"),
            ("log", "Log de atividades"),
        ]
        for key, text in nav_items:
            button = tk.Button(
                sidebar,
                text=text,
                anchor="w",
                font=(FONT_FAMILY, 10),
                bg=COLOR_SIDEBAR,
                fg=COLOR_MUTED,
                activebackground=COLOR_NAV_HOVER,
                activeforeground=COLOR_TEXT,
                relief="flat",
                bd=0,
                highlightthickness=0,
                padx=18,
                pady=9,
                cursor="hand2",
                command=lambda k=key: self._show_page(k),
            )
            button.pack(fill="x", padx=10, pady=1)
            button.bind("<Enter>", lambda _e, k=key: self._nav_hover(k, True))
            button.bind("<Leave>", lambda _e, k=key: self._nav_hover(k, False))
            self._nav_buttons[key] = button

        footer = tk.Frame(sidebar, bg=COLOR_SIDEBAR)
        footer.pack(side="bottom", fill="x", padx=18, pady=16)
        self._label(footer, f"v{APP_VERSION}", 8, fg=COLOR_MUTED, bg=COLOR_SIDEBAR).pack(anchor="w")
        self._label(
            footer, "Windows 10/11 - Python + psutil", 8, fg="#5b6b7c", bg=COLOR_SIDEBAR
        ).pack(anchor="w")

        self.content = tk.Frame(body, bg=COLOR_BG)
        self.content.grid(row=0, column=1, sticky="nsew")
        self.content.grid_rowconfigure(0, weight=1)
        self.content.grid_columnconfigure(0, weight=1)

    def _build_statusbar(self) -> None:
        bar = tk.Frame(self.root, bg=COLOR_BG)
        bar.grid(row=2, column=0, sticky="ew", padx=24, pady=(4, 12))
        self.status_dot = tk.Label(bar, text="●", fg=COLOR_GREEN, bg=COLOR_BG, font=(FONT_FAMILY, 9))
        self.status_dot.pack(side="left")
        self.status_label = tk.Label(
            bar, text="Pronto", fg=COLOR_MUTED, bg=COLOR_BG, font=(FONT_FAMILY, 9)
        )
        self.status_label.pack(side="left", padx=(6, 0))
        self._label(bar, APP_NAME, 8, fg="#4a5866", bg=COLOR_BG).pack(side="right")

    def _show_page(self, name: str) -> None:
        page = self._pages.get(name)
        if page is None:
            return
        page.tkraise()
        self._current_page = name
        for key, button in self._nav_buttons.items():
            active = key == name
            button.configure(
                bg=COLOR_NAV_ACTIVE if active else COLOR_SIDEBAR,
                fg=COLOR_ACCENT if active else COLOR_MUTED,
                font=(FONT_FAMILY, 10, "bold" if active else "normal"),
            )

    def _nav_hover(self, key: str, entering: bool) -> None:
        if key == self._current_page:
            return
        button = self._nav_buttons[key]
        button.configure(
            bg=COLOR_NAV_HOVER if entering else COLOR_SIDEBAR,
            fg=COLOR_TEXT if entering else COLOR_MUTED,
        )

    def _on_mousewheel(self, event):
        widget = getattr(event, "widget", None)
        while widget is not None:
            if isinstance(widget, ScrollableFrame):
                delta = -1 if event.delta > 0 else 1
                widget.canvas.yview_scroll(delta, "units")
                return "break"
            widget = getattr(widget, "master", None)
        return None

    def _on_close(self) -> None:
        self._closing = True
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    # -- fábricas de widgets -------------------------------------------
    def _label(self, parent, text, size=10, weight="normal", fg=COLOR_TEXT, bg=COLOR_CARD, wrap=0):
        label = tk.Label(
            parent,
            text=text,
            font=(FONT_FAMILY, size, weight),
            fg=fg,
            bg=bg,
            anchor="w",
            justify="left",
        )
        if wrap:
            label.configure(wraplength=wrap)
        return label

    def _button(self, parent, text, command, kind="primary", key=None):
        palette = {
            "primary": (COLOR_ACCENT, COLOR_ACCENT_TEXT, COLOR_ACCENT_HOVER),
            "danger": (COLOR_RED, "#ffffff", COLOR_RED_HOVER),
            "secondary": (COLOR_BUTTON, COLOR_TEXT, COLOR_BUTTON_HOVER),
            "ghost": (COLOR_CARD, COLOR_MUTED, COLOR_NAV_HOVER),
        }
        bg, fg, hover = palette.get(kind, palette["primary"])
        button = tk.Button(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=fg,
            activebackground=hover,
            activeforeground=fg,
            relief="flat",
            bd=0,
            highlightthickness=0,
            cursor="hand2",
            font=(FONT_FAMILY, 10, "bold"),
            padx=16,
            pady=8,
            disabledforeground="#6b7c8f",
        )
        button.bind("<Enter>", lambda _e: button.configure(bg=hover))
        button.bind("<Leave>", lambda _e: button.configure(bg=bg))
        if key:
            self._busy_buttons.setdefault(key, []).append(button)
        return button

    def card(self, parent, padx=16, pady=14):
        outer = tk.Frame(
            parent,
            bg=COLOR_CARD,
            highlightbackground=COLOR_BORDER,
            highlightthickness=1,
            bd=0,
        )
        inner = tk.Frame(outer, bg=COLOR_CARD)
        inner.pack(fill="both", expand=True, padx=padx, pady=pady)
        return outer, inner

    def _stat_tile(self, parent, title):
        outer, card = self.card(parent, padx=14, pady=12)
        self._label(card, title.upper(), 8, "bold", COLOR_MUTED, COLOR_CARD).pack(anchor="w")
        value = tk.Label(
            card, text="–", font=(FONT_FAMILY, 15, "bold"), fg=COLOR_TEXT, bg=COLOR_CARD, anchor="w"
        )
        value.pack(fill="x", pady=(4, 0))
        return outer, value

    def _make_page(self, name, title, subtitle, action_text=None, action_command=None, action_key=None):
        page = tk.Frame(self.content, bg=COLOR_BG)
        page.grid(row=0, column=0, sticky="nsew")
        self._pages[name] = page
        scroll = ScrollableFrame(page, bg=COLOR_BG)
        scroll.pack(fill="both", expand=True)
        inner = scroll.inner

        header = tk.Frame(inner, bg=COLOR_BG)
        header.pack(fill="x", pady=(2, 12))
        texts = tk.Frame(header, bg=COLOR_BG)
        texts.pack(side="left", fill="x", expand=True)
        self._label(texts, title, 17, "bold", COLOR_TEXT, COLOR_BG).pack(anchor="w")
        self._label(texts, subtitle, 9, fg=COLOR_MUTED, bg=COLOR_BG).pack(anchor="w", pady=(2, 0))
        if action_text and action_command:
            self._button(header, action_text, action_command, kind="secondary", key=action_key).pack(
                side="right", anchor="n"
            )
        return inner

    # -- páginas ---------------------------------------------------------
    def _build_storage_page(self) -> None:
        inner = self._make_page(
            "storage",
            "Armazenamento",
            "Uso dos discos fixos e removíveis conectados a esta máquina",
            "Atualizar",
            self.refresh_disks,
            "disks",
        )
        self.disks_summary = self._label(inner, "Medindo discos…", 9, fg=COLOR_MUTED, bg=COLOR_BG)
        self.disks_summary.pack(fill="x", pady=(0, 8))
        self.disks_container = tk.Frame(inner, bg=COLOR_BG)
        self.disks_container.pack(fill="x")

    def _build_recycle_page(self) -> None:
        inner = self._make_page(
            "recycle",
            "Lixeira",
            "Itens descartados no Windows e o espaço que eles ocupam",
        )
        outer, card = self.card(inner)
        outer.pack(fill="x", pady=(0, 10))
        head = tk.Frame(card, bg=COLOR_CARD)
        head.pack(fill="x")
        self._label(head, "Lixeira do Windows", 11, "bold", COLOR_TEXT, COLOR_CARD).pack(side="left")
        self._label(head, "SISTEMA", 8, "bold", COLOR_MUTED, COLOR_CARD_SOFT).pack(
            side="right", ipadx=8, ipady=3
        )
        self.bin_size_value = tk.Label(
            card, text="…", font=(FONT_FAMILY, 30, "bold"), fg=COLOR_TEXT, bg=COLOR_CARD, anchor="w"
        )
        self.bin_size_value.pack(fill="x", pady=(10, 0))
        self.bin_items_label = self._label(card, "Consultando…", 9, fg=COLOR_MUTED, bg=COLOR_CARD)
        self.bin_items_label.pack(fill="x", pady=(2, 0))
        tk.Frame(card, bg=COLOR_BORDER, height=1).pack(fill="x", pady=14)
        actions = tk.Frame(card, bg=COLOR_CARD)
        actions.pack(fill="x")
        self._button(actions, "Esvaziar lixeira", self._confirm_empty_bin, "danger", "bin-empty").pack(
            side="left"
        )
        self._button(actions, "Atualizar", self.refresh_recycle_bin, "secondary", "bin-info").pack(
            side="left", padx=8
        )
        self._label(
            card,
            "A lixeira é esvaziada de forma permanente. Não é possível desfazer.",
            9,
            fg=COLOR_MUTED,
            bg=COLOR_CARD,
            wrap=620,
        ).pack(fill="x", pady=(12, 0))

    def _build_ram_page(self) -> None:
        inner = self._make_page(
            "ram",
            "Memória RAM",
            "Uso atual da memória, processos mais pesados e liberação de memória",
            "Atualizar",
            self.refresh_ram,
            "ram-refresh",
        )
        tiles = tk.Frame(inner, bg=COLOR_BG)
        tiles.pack(fill="x", pady=(0, 10))
        for column in range(3):
            tiles.grid_columnconfigure(column, weight=1, uniform="ram")
        total_card, self.ram_total_value = self._stat_tile(tiles, "Total")
        total_card.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        used_card, self.ram_used_value = self._stat_tile(tiles, "Em uso")
        used_card.grid(row=0, column=1, sticky="ew", padx=4)
        free_card, self.ram_free_value = self._stat_tile(tiles, "Disponível")
        free_card.grid(row=0, column=2, sticky="ew", padx=(8, 0))

        outer, card = self.card(inner)
        outer.pack(fill="x", pady=(0, 10))
        head = tk.Frame(card, bg=COLOR_CARD)
        head.pack(fill="x")
        self._label(head, "Uso de memória", 11, "bold", COLOR_TEXT, COLOR_CARD).pack(side="left")
        self.ram_percent_label = tk.Label(
            head, text="–", font=(FONT_FAMILY, 15, "bold"), fg=COLOR_ACCENT, bg=COLOR_CARD
        )
        self.ram_percent_label.pack(side="right")
        self.ram_bar = UsageBar(card, height=12, bg=COLOR_CARD)
        self.ram_bar.pack(fill="x", pady=(10, 8))
        self.ram_detail_label = self._label(card, "Lendo…", 9, fg=COLOR_MUTED, bg=COLOR_CARD)
        self.ram_detail_label.pack(fill="x")

        outer, card = self.card(inner)
        outer.pack(fill="x", pady=(0, 10))
        self._label(card, "Top 5 processos por RAM", 11, "bold", COLOR_TEXT, COLOR_CARD).pack(
            fill="x", pady=(0, 6)
        )
        self.process_container = tk.Frame(card, bg=COLOR_CARD)
        self.process_container.pack(fill="x")

        outer, card = self.card(inner)
        outer.pack(fill="x", pady=(0, 10))
        actions = tk.Frame(card, bg=COLOR_CARD)
        actions.pack(fill="x")
        self._button(actions, "Liberar RAM", self.free_ram, "primary", "ram-free").pack(side="left")
        self.ram_result_label = self._label(actions, "", 9, fg=COLOR_MUTED, bg=COLOR_CARD)
        self.ram_result_label.pack(side="left", padx=12)
        self._label(
            card,
            "A otimização reduz o working set dos processos acessíveis. Sem privilégio de "
            "administrador, apenas processos do seu usuário podem ser otimizados e o ganho é limitado.",
            9,
            fg=COLOR_MUTED,
            bg=COLOR_CARD,
            wrap=640,
        ).pack(fill="x", pady=(10, 0))

    def _build_cleanup_page(self) -> None:
        inner = self._make_page(
            "cleanup",
            "Limpeza rápida",
            "Arquivos temporários do usuário e do Windows",
            "Medir novamente",
            self.refresh_temp_sizes,
            "temp-size",
        )
        self.temp_cards_container = tk.Frame(inner, bg=COLOR_BG)
        self.temp_cards_container.pack(fill="x", pady=(0, 4))
        self.temp_total_label = self._label(inner, "Medindo…", 9, fg=COLOR_MUTED, bg=COLOR_BG)
        self.temp_total_label.pack(fill="x", pady=(0, 10))

        outer, card = self.card(inner)
        outer.pack(fill="x", pady=(0, 10))
        actions = tk.Frame(card, bg=COLOR_CARD)
        actions.pack(fill="x")
        self._button(actions, "Limpar temporários", self._confirm_clean_temp, "danger", "temp-clean").pack(
            side="left"
        )
        self.temp_result_label = self._label(actions, "", 9, fg=COLOR_MUTED, bg=COLOR_CARD)
        self.temp_result_label.pack(side="left", padx=12)
        self._label(
            card,
            "Somente arquivos dentro das pastas temporárias listadas acima são removidos. "
            "Arquivos em uso, protegidos ou recém-criados são ignorados.",
            9,
            fg=COLOR_MUTED,
            bg=COLOR_CARD,
            wrap=640,
        ).pack(fill="x", pady=(10, 0))

    def _build_log_page(self) -> None:
        page = tk.Frame(self.content, bg=COLOR_BG)
        page.grid(row=0, column=0, sticky="nsew")
        self._pages["log"] = page

        header = tk.Frame(page, bg=COLOR_BG)
        header.pack(fill="x", pady=(2, 12))
        texts = tk.Frame(header, bg=COLOR_BG)
        texts.pack(side="left", fill="x", expand=True)
        self._label(texts, "Log de atividades", 17, "bold", COLOR_TEXT, COLOR_BG).pack(anchor="w")
        self._label(
            texts, "Cada ação executada pelo aplicativo, com horário", 9, fg=COLOR_MUTED, bg=COLOR_BG
        ).pack(anchor="w", pady=(2, 0))
        self._button(header, "Limpar log", self._clear_log, "secondary").pack(side="right", anchor="n")

        outer = tk.Frame(page, bg=COLOR_CARD, highlightbackground=COLOR_BORDER, highlightthickness=1, bd=0)
        outer.pack(fill="both", expand=True)
        wrap = tk.Frame(outer, bg=COLOR_CARD)
        wrap.pack(fill="both", expand=True, padx=12, pady=12)
        scrollbar = tk.Scrollbar(
            wrap,
            orient="vertical",
            bg=COLOR_CARD,
            troughcolor=COLOR_CARD_SOFT,
            activebackground=COLOR_ACCENT,
            bd=0,
            highlightthickness=0,
            width=12,
        )
        scrollbar.pack(side="right", fill="y")
        self.log_text = tk.Text(
            wrap,
            bg="#080d12",
            fg=COLOR_TEXT,
            insertbackground=COLOR_TEXT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=("Consolas", 9),
            wrap="word",
            state="disabled",
            yscrollcommand=scrollbar.set,
            padx=10,
            pady=8,
        )
        self.log_text.pack(side="left", fill="both", expand=True)
        scrollbar.configure(command=self.log_text.yview)
        self.log_text.tag_configure("time", foreground="#5b6b7c")
        self.log_text.tag_configure("INFO", foreground=COLOR_BLUE)
        self.log_text.tag_configure("OK", foreground=COLOR_GREEN)
        self.log_text.tag_configure("AVISO", foreground=COLOR_YELLOW)
        self.log_text.tag_configure("ERRO", foreground=COLOR_RED)
        self.log_text.tag_configure("msg", foreground=COLOR_TEXT)

    # -- fila de UI / tarefas em segundo plano --------------------------
    def post(self, callback, *args) -> None:
        self._queue.put((callback, args))

    def _drain_queue(self) -> None:
        if self._closing:
            return
        while True:
            try:
                callback, args = self._queue.get_nowait()
            except queue.Empty:
                break
            try:
                callback(*args)
            except Exception:
                try:
                    self.log("ERRO", f"Falha interna na interface: {traceback.format_exc(limit=2)}")
                except Exception:
                    pass
        try:
            self.root.after(80, self._drain_queue)
        except tk.TclError:
            pass

    def run_async(self, key: str, work, done, description: str) -> None:
        if key in self._busy:
            self.log("AVISO", "Aguarde: a operação anterior ainda está em andamento.")
            return
        self._busy.add(key)
        self._set_button_state(key, "disabled")
        self.set_status(description, "busy")

        def worker() -> None:
            try:
                result = work()
            except Exception as exc:
                self.post(self._task_failed, key, description, exc)
            else:
                self.post(self._task_succeeded, key, done, result)

        threading.Thread(target=worker, name=f"task-{key}", daemon=True).start()

    def _task_succeeded(self, key: str, done, result) -> None:
        if self._closing:
            return
        self._busy.discard(key)
        self._set_button_state(key, "normal")
        self._refresh_status()
        try:
            done(result)
        except Exception:
            self.log("ERRO", f"Falha ao atualizar a interface: {traceback.format_exc(limit=2)}")

    def _task_failed(self, key: str, description: str, exc: Exception) -> None:
        if self._closing:
            return
        self._busy.discard(key)
        self._set_button_state(key, "normal")
        self._refresh_status()
        self.log("ERRO", f"{description} falhou: {exc}")
        messagebox.showerror(APP_NAME, f"{description} falhou:\n\n{exc}", parent=self.root)

    def _set_button_state(self, key: str, state: str) -> None:
        for button in self._busy_buttons.get(key, []):
            try:
                button.configure(state=state)
            except tk.TclError:
                pass

    def _refresh_status(self) -> None:
        if self._busy:
            self.set_status("Processando…", "busy")
        else:
            self.set_status("Pronto", "idle")

    def set_status(self, text: str, kind: str = "idle") -> None:
        colors = {"idle": COLOR_GREEN, "busy": COLOR_YELLOW, "error": COLOR_RED}
        try:
            self.status_label.configure(text=text)
            self.status_dot.configure(fg=colors.get(kind, COLOR_GREEN))
        except tk.TclError:
            pass

    # -- log -------------------------------------------------------------
    def log(self, level: str, message: str) -> None:
        try:
            self._append_log(level, message)
        except tk.TclError:
            pass

    def _append_log(self, level: str, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        level = level if level in {"INFO", "OK", "AVISO", "ERRO"} else "INFO"
        text = self.log_text
        text.configure(state="normal")
        text.insert("end", f"{stamp}  ", ("time",))
        text.insert("end", f"{level:<5}  ", (level,))
        text.insert("end", f"{message}\n", ("msg",))
        lines = int(text.index("end-1c").split(".")[0])
        if lines > 2500:
            text.delete("1.0", f"{lines - 2000}.0")
        text.configure(state="disabled")
        text.see("end")

    def _clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")
        self.log("INFO", "Log limpo.")

    # -- armazenamento ---------------------------------------------------
    def refresh_disks(self) -> None:
        self.run_async("disks", list_disks, self._render_disks, "Medindo discos…")

    def _render_disks(self, disks: list[DiskInfo]) -> None:
        for child in self.disks_container.winfo_children():
            child.destroy()
        if not disks:
            self.disks_summary.configure(text="Nenhum disco detectado")
            self._label(
                self.disks_container, "Nenhum disco fixo ou removível detectado.", 10,
                fg=COLOR_MUTED, bg=COLOR_BG,
            ).pack(anchor="w")
            return
        total = sum(disk.total for disk in disks)
        used = sum(disk.used for disk in disks)
        free = sum(disk.free for disk in disks)
        percent = (used / total * 100) if total else 0
        self.disks_summary.configure(
            text=f"{len(disks)} disco(s) - {format_bytes(used)} usados de {format_bytes(total)} "
            f"({format_percent(percent)}) - {format_bytes(free)} livres"
        )
        for disk in disks:
            self._disk_card(disk)

    def _disk_card(self, disk: DiskInfo) -> None:
        color = usage_color(disk.percent)
        tint = {
            COLOR_GREEN: "#10301f",
            COLOR_YELLOW: "#332910",
            COLOR_RED: "#3a1515",
        }.get(color, "#152330")
        outer, card = self.card(self.disks_container, pady=12)
        outer.pack(fill="x", pady=(0, 9))

        top = tk.Frame(card, bg=COLOR_CARD)
        top.pack(fill="x")
        badge = tk.Canvas(top, width=46, height=46, bg=COLOR_CARD, highlightthickness=0)
        badge.pack(side="left", padx=(0, 12))
        rounded_rect(badge, 1, 1, 45, 45, 11, fill=tint, outline="")
        letter = disk.mountpoint.rstrip("\\/")[:2] or "?"
        badge.create_text(23, 23, text=letter, fill=color, font=(FONT_FAMILY, 13, "bold"))

        info = tk.Frame(top, bg=COLOR_CARD)
        info.pack(side="left", fill="x", expand=True)
        kind = "Unidade removível" if disk.removable else "Disco local"
        self._label(info, f"{kind} ({letter})", 11, "bold", COLOR_TEXT, COLOR_CARD).pack(anchor="w")
        fstype = disk.fstype or "sistema de arquivos desconhecido"
        self._label(
            info, f"{fstype} - montado em {disk.mountpoint}", 9, fg=COLOR_MUTED, bg=COLOR_CARD
        ).pack(anchor="w", pady=(1, 0))
        tk.Label(
            top,
            text=format_percent(disk.percent),
            font=(FONT_FAMILY, 14, "bold"),
            fg=color,
            bg=COLOR_CARD,
        ).pack(side="right")

        bar = UsageBar(card, height=10, bg=COLOR_CARD)
        bar.pack(fill="x", pady=(12, 7))
        bar.set(disk.percent, color)

        details = tk.Frame(card, bg=COLOR_CARD)
        details.pack(fill="x")
        self._label(
            details, f"Usado {format_bytes(disk.used)} de {format_bytes(disk.total)}", 9,
            fg=COLOR_MUTED, bg=COLOR_CARD,
        ).pack(side="left")
        self._label(details, f"Livre {format_bytes(disk.free)}", 9, fg=COLOR_MUTED, bg=COLOR_CARD).pack(
            side="right"
        )

    # -- lixeira ---------------------------------------------------------
    def refresh_recycle_bin(self) -> None:
        self.run_async("bin-info", recycle_bin_info, self._render_recycle, "Consultando a lixeira…")

    def _render_recycle(self, info: tuple[int, int]) -> None:
        size, items = info
        self.bin_size_value.configure(text=format_bytes(size))
        self.bin_items_label.configure(
            text=f"{items} item(ns) na lixeira" if items else "A lixeira está vazia"
        )

    def _confirm_empty_bin(self) -> None:
        if "bin-empty" in self._busy:
            return
        try:
            size, items = recycle_bin_info()
        except Exception as exc:
            messagebox.showerror(
                APP_NAME, f"Não foi possível consultar a lixeira:\n\n{exc}", parent=self.root
            )
            return
        if size == 0 and items == 0:
            messagebox.showinfo(APP_NAME, "A lixeira já está vazia.", parent=self.root)
            return
        confirmed = messagebox.askyesno(
            APP_NAME,
            f"Esvaziar a lixeira?\n\n{items} item(ns) - {format_bytes(size)}\n\n"
            "Esta ação é permanente e não pode ser desfeita.",
            parent=self.root,
        )
        if not confirmed:
            return
        self.run_async("bin-empty", self._empty_bin_work, self._bin_emptied, "Esvaziando a lixeira…")

    @staticmethod
    def _empty_bin_work() -> bool:
        empty_recycle_bin()
        return True

    def _bin_emptied(self, _result) -> None:
        self.log("OK", "Lixeira esvaziada.")
        self.refresh_recycle_bin()

    # -- memória RAM -----------------------------------------------------
    def refresh_ram(self) -> None:
        self._update_ram_overview()
        self.run_async("ram-procs", top_ram_processes, self._render_processes, "Lendo processos…")

    def _update_ram_overview(self) -> None:
        if not hasattr(self, "ram_bar"):
            return
        try:
            vm = psutil.virtual_memory()
        except Exception:
            return
        self.ram_total_value.configure(text=format_bytes(vm.total))
        self.ram_used_value.configure(text=format_bytes(vm.used))
        self.ram_free_value.configure(text=format_bytes(vm.available))
        self.ram_percent_label.configure(text=format_percent(vm.percent))
        self.ram_bar.set(vm.percent, COLOR_ACCENT)
        self.ram_detail_label.configure(
            text=f"Usado {format_bytes(vm.used)} de {format_bytes(vm.total)} - "
            f"disponível {format_bytes(vm.available)}"
        )

    def _tick_ram(self) -> None:
        if self._closing:
            return
        self._update_ram_overview()
        try:
            self.root.after(2000, self._tick_ram)
        except tk.TclError:
            pass

    def _render_processes(self, processes: list[dict]) -> None:
        for child in self.process_container.winfo_children():
            child.destroy()
        if not processes:
            self._label(
                self.process_container, "Nenhum processo acessível.", 9, fg=COLOR_MUTED, bg=COLOR_CARD
            ).pack(anchor="w")
            return
        max_rss = max(item["rss"] for item in processes) or 1
        for item in processes:
            row = tk.Frame(self.process_container, bg=COLOR_CARD)
            row.pack(fill="x", pady=(0, 8))
            line = tk.Frame(row, bg=COLOR_CARD)
            line.pack(fill="x")
            name = item["name"]
            if len(name) > 38:
                name = name[:37] + "…"
            self._label(line, name, 10, "bold", COLOR_TEXT, COLOR_CARD).pack(side="left")
            self._label(line, f"PID {item['pid']}", 8, fg=COLOR_MUTED, bg=COLOR_CARD).pack(
                side="left", padx=(8, 0)
            )
            self._label(line, format_bytes(item["rss"]), 9, fg=COLOR_TEXT, bg=COLOR_CARD).pack(
                side="right"
            )
            bar = UsageBar(row, height=6, bg=COLOR_CARD)
            bar.pack(fill="x", pady=(3, 0))
            bar.set(item["rss"] / max_rss * 100, COLOR_ACCENT)

    def free_ram(self) -> None:
        self.run_async("ram-free", free_working_sets, self._ram_freed, "Liberando memória…")

    def _ram_freed(self, result: dict) -> None:
        reduced = result["working_set_bytes"]
        self.log(
            "OK",
            f"RAM: {result['optimized']} processo(s) otimizado(s), "
            f"~{format_bytes(reduced)} de working set reduzido "
            f"({result['denied']} sem acesso).",
        )
        self.ram_result_label.configure(
            text=f"{result['optimized']} processos otimizados - ~{format_bytes(reduced)} liberados"
        )
        if not result["admin"]:
            self.log(
                "AVISO",
                "Sem privilégios de administrador, o ganho é limitado aos processos do seu usuário.",
            )

    # -- limpeza ---------------------------------------------------------
    def refresh_temp_sizes(self) -> None:
        self.run_async(
            "temp-size", temp_overview, self._render_temp_sizes, "Medindo arquivos temporários…"
        )

    def _render_temp_sizes(self, overview: list[dict]) -> None:
        self._temp_overview = overview
        for child in self.temp_cards_container.winfo_children():
            child.destroy()
        total = 0
        files = 0
        for item in overview:
            total += item["size"]
            files += item["files"]
            outer, card = self.card(self.temp_cards_container, pady=12)
            outer.pack(fill="x", pady=(0, 8))
            top = tk.Frame(card, bg=COLOR_CARD)
            top.pack(fill="x")
            self._label(top, item["path"], 10, "bold", COLOR_TEXT, COLOR_CARD).pack(side="left")
            size_color = COLOR_YELLOW if item["size"] else COLOR_GREEN
            self._label(top, format_bytes(item["size"]), 15, "bold", size_color, COLOR_CARD).pack(
                side="right"
            )
            self._label(card, f"{item['files']} arquivo(s)", 9, fg=COLOR_MUTED, bg=COLOR_CARD).pack(
                anchor="w", pady=(2, 0)
            )
        if not overview:
            self._label(
                self.temp_cards_container, "Nenhuma pasta temporária encontrada.", 10,
                fg=COLOR_MUTED, bg=COLOR_BG,
            ).pack(anchor="w")
        self.temp_total_label.configure(text=f"Total: {format_bytes(total)} em {files} arquivo(s)")

    def _confirm_clean_temp(self) -> None:
        if "temp-clean" in self._busy:
            return
        overview = self._temp_overview
        if overview is None:
            messagebox.showinfo(
                APP_NAME,
                "Aguarde a medição das pastas temporárias terminar.",
                parent=self.root,
            )
            return
        total = sum(item["size"] for item in overview)
        paths = "\n".join(f"- {item['path']}" for item in overview)
        confirmed = messagebox.askyesno(
            APP_NAME,
            f"Limpar arquivos temporários?\n\nPastas afetadas:\n{paths}\n\n"
            f"Tamanho medido: {format_bytes(total)}\n\n"
            "Somente o conteúdo dessas pastas será removido. Arquivos em uso ou "
            "recém-criados serão ignorados.",
            parent=self.root,
        )
        if not confirmed:
            return
        self.run_async("temp-clean", self._clean_temp_work, self._temp_cleaned, "Limpando temporários…")

    def _clean_temp_work(self) -> dict:
        return clean_temp(progress=lambda message: self.post(self.log, "INFO", message))

    def _temp_cleaned(self, result: dict) -> None:
        self.log(
            "OK",
            f"Limpeza concluída: {result['removed_files']} arquivo(s) removido(s), "
            f"{format_bytes(result['removed_bytes'])}; {result['ignored']} ignorado(s).",
        )
        for example in result["ignored_examples"]:
            self.log("AVISO", f"Ignorado: {example}")
        self.temp_result_label.configure(
            text=f"{result['removed_files']} arquivos - {format_bytes(result['removed_bytes'])} liberados"
        )
        self.refresh_temp_sizes()


# ---------------------------------------------------------------------------
# Autoteste (sem GUI)
# ---------------------------------------------------------------------------
def run_selftest() -> int:
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass

    print(f"{APP_NAME} v{APP_VERSION} - autoteste")
    print("=" * 64)
    print(f"Sistema : {platform.platform()}")
    print(f"Python  : {platform.python_version()}")
    print(f"psutil  : {psutil.__version__}")
    print(f"Admin   : {'sim' if is_admin() else 'não'}")
    failures = 0

    print("\nDiscos:")
    try:
        disks = list_disks()
        if not disks:
            print("  (nenhum disco detectado)")
        for disk in disks:
            kind = "removível" if disk.removable else "fixo"
            print(
                f"  {disk.mountpoint:<4} {disk.fstype:<6} "
                f"total {format_bytes(disk.total):>9} | usado {format_bytes(disk.used):>9} | "
                f"livre {format_bytes(disk.free):>9} | {format_percent(disk.percent):>6} ({kind})"
            )
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nLixeira:")
    try:
        size, items = recycle_bin_info()
        print(f"  {format_bytes(size)} em {items} item(ns)")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nMemória RAM:")
    try:
        vm = psutil.virtual_memory()
        print(
            f"  total {format_bytes(vm.total)} | usado {format_bytes(vm.used)} | "
            f"disponível {format_bytes(vm.available)} | {format_percent(vm.percent)}"
        )
        print("  Top 5 processos por RAM:")
        for proc in top_ram_processes(5):
            print(f"    {proc['name'][:30]:<30} PID {proc['pid']:>6}  {format_bytes(proc['rss']):>9}")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print()
    if failures:
        print(f"Autoteste terminou com {failures} falha(s).")
        return 1
    print("Autoteste concluído com sucesso.")
    return 0


# ---------------------------------------------------------------------------
# Entrada
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--selftest" in args:
        return run_selftest()
    if not IS_WINDOWS:
        print("O Otimizador do Notebook foi feito para Windows 10/11.")
        return 1
    root = tk.Tk()
    App(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
