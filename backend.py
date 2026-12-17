# -*- coding: utf-8 -*-
"""Operações de sistema do Otimizador do Notebook.

Funções puras (sem interface) extraídas do aplicativo original em tkinter.
As travas de segurança da limpeza de temporários foram preservadas:

- somente %TEMP% e C:\\Windows\\Temp são permitidos;
- a raiz é validada via ``realpath`` a cada chamada;
- symlinks/junções nunca são seguidos;
- arquivos em uso, sem permissão ou recém-criados são ignorados;
- a própria pasta raiz nunca é removida.
"""

from __future__ import annotations

import ctypes
import os
import socket
import stat
import sys
import time
from dataclasses import dataclass

import psutil

IS_WINDOWS = sys.platform.startswith("win")
MB = 1024 * 1024

# Arquivos temporários muito recentes podem estar em uso por instaladores;
# eles são ignorados pela limpeza.
MIN_TEMP_AGE_SECONDS = 300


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


# ---------------------------------------------------------------------------
# Memória RAM
# ---------------------------------------------------------------------------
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
# Discos e processos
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


# ---------------------------------------------------------------------------
# Limpeza de temporários (com travas de segurança)
# ---------------------------------------------------------------------------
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
# Rede (opcional)
# ---------------------------------------------------------------------------
def ping_latency(timeout: float = 0.8) -> float:
    """Latência aproximada (ms) até um host público, via conexão TCP.

    Levanta OSError se nenhum alvo responder dentro do tempo limite.
    """
    targets = [("1.1.1.1", 53), ("8.8.8.8", 53)]
    last_error: Exception | None = None
    for host, port in targets:
        start = time.perf_counter()
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return (time.perf_counter() - start) * 1000.0
        except OSError as exc:
            last_error = exc
    raise OSError(f"Sem conexão ({last_error})" if last_error else "Sem conexão")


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
