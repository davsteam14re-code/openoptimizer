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
import fnmatch
import json
import os
import platform
import re
import socket
import stat
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import psutil

IS_WINDOWS = sys.platform.startswith("win")
MB = 1024 * 1024
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WINDOWS else 0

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
        lib.ShellExecuteW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_int,
        ]
        lib.ShellExecuteW.restype = ctypes.c_void_p
        lib.SHGetKnownFolderPath.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_wchar_p),
        ]
        lib.SHGetKnownFolderPath.restype = ctypes.c_long
        _CONFIGURED.add("shell32")
    return lib


def _ole32() -> ctypes.CDLL:
    lib = _win_lib("ole32")
    if "ole32" not in _CONFIGURED:
        lib.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        lib.CoInitializeEx.restype = ctypes.c_long
        lib.CoUninitialize.argtypes = []
        lib.CoUninitialize.restype = None
        lib.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        lib.CoTaskMemFree.restype = None
        _CONFIGURED.add("ole32")
    return lib


def _kernel32() -> ctypes.CDLL:
    lib = _win_lib("kernel32")
    if "kernel32" not in _CONFIGURED:
        lib.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        lib.OpenProcess.restype = ctypes.c_void_p
        lib.CloseHandle.argtypes = [ctypes.c_void_p]
        lib.CloseHandle.restype = ctypes.c_int
        lib.GlobalMemoryStatusEx.argtypes = [ctypes.c_void_p]
        lib.GlobalMemoryStatusEx.restype = ctypes.c_int
        _CONFIGURED.add("kernel32")
    return lib


def _advapi32() -> ctypes.CDLL:
    lib = _win_lib("advapi32")
    if "advapi32" not in _CONFIGURED:
        lib.OpenProcessToken.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        lib.OpenProcessToken.restype = ctypes.c_int
        lib.GetTokenInformation.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        lib.GetTokenInformation.restype = ctypes.c_int
        _CONFIGURED.add("advapi32")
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


def _user32() -> ctypes.CDLL:
    lib = _win_lib("user32")
    if "user32" not in _CONFIGURED:
        lib.GetSystemMetrics.argtypes = [ctypes.c_int]
        lib.GetSystemMetrics.restype = ctypes.c_int
        lib.GetDC.argtypes = [ctypes.c_void_p]
        lib.GetDC.restype = ctypes.c_void_p
        lib.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.ReleaseDC.restype = ctypes.c_int
        lib.IsWindowVisible.argtypes = [ctypes.c_void_p]
        lib.IsWindowVisible.restype = ctypes.c_bool
        lib.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
        lib.GetWindowTextLengthW.restype = ctypes.c_int
        lib.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        lib.GetWindowThreadProcessId.restype = ctypes.c_ulong
        lib.EnumWindows.restype = ctypes.c_bool
        _CONFIGURED.add("user32")
    return lib


def _gdi32() -> ctypes.CDLL:
    lib = _win_lib("gdi32")
    if "gdi32" not in _CONFIGURED:
        lib.GetDeviceCaps.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.GetDeviceCaps.restype = ctypes.c_int
        _CONFIGURED.add("gdi32")
    return lib


def _winreg():
    try:
        import winreg  # type: ignore
    except ImportError as exc:  # pragma: no cover - só fora do Windows
        raise OSError("O registro do Windows não está disponível.") from exc
    return winreg


def _run_hidden(args: list[str], timeout: float = 25.0) -> subprocess.CompletedProcess:
    """Executa um programa sem abrir janela de console."""
    return subprocess.run(
        args,
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=timeout,
        creationflags=_CREATE_NO_WINDOW,
    )


def _decode_output(data: bytes | None) -> str:
    if not data:
        return ""
    for encoding in ("utf-8", "oem", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode(errors="replace")


def _powershell(script: str, timeout: float = 30.0) -> str:
    """Executa um script do PowerShell escondido e devolve a saída padrão."""
    if not IS_WINDOWS:
        raise OSError("O PowerShell só está disponível no Windows.")
    result = _run_hidden(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            script,
        ],
        timeout=timeout,
    )
    out = _decode_output(result.stdout).strip()
    err = _decode_output(result.stderr).strip()
    if result.returncode != 0 and not out:
        detail = " ".join(err.split())[:200] or f"código {result.returncode}"
        raise OSError(f"PowerShell falhou: {detail}")
    return out


def _powershell_json(script: str, timeout: float = 30.0):
    out = _powershell(script, timeout=timeout)
    if not out:
        return None
    try:
        return json.loads(out)
    except ValueError as exc:
        raise OSError(f"Resposta inesperada do PowerShell: {out[:150]}") from exc


def _as_list(value) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _shell_open(target: str) -> None:
    """Abre um arquivo, programa ou URI (ms-settings:, windowsdefender:) no Windows."""
    if not IS_WINDOWS:
        raise OSError("Abrir programas só está disponível no Windows.")
    result = _shell32().ShellExecuteW(None, "open", target, None, None, 1)
    if not result or int(result) <= 32:
        raise OSError(f"O Windows não conseguiu abrir: {target}")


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
        "available_before": available_before,
        "available_after": available_after,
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
    """Os processos que mais consomem RAM no momento.

    Cada item traz ``cpu_time`` (segundos de CPU acumulados), ``create_time``,
    ``exe``, ``elevated`` e ``suspicious`` (executa a partir de
    %TEMP%/AppData - não é veredito de vírus). As consultas caras (exe/token)
    rodam apenas para os processos devolvidos.
    """
    basic: list[dict] = []
    for proc in psutil.process_iter(["pid", "name", "memory_info", "cpu_times", "create_time"]):
        try:
            info = proc.info
            memory = info.get("memory_info")
            if memory is None:
                continue
            cpu_times = info.get("cpu_times")
            cpu_time = (
                float(cpu_times.user) + float(cpu_times.system) if cpu_times is not None else None
            )
            basic.append(
                {
                    "pid": int(info["pid"]),
                    "name": info.get("name") or f"PID {info['pid']}",
                    "rss": int(memory.rss),
                    "cpu_time": cpu_time,
                    "create_time": info.get("create_time"),
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    basic.sort(key=lambda item: item["rss"], reverse=True)
    items = basic[:limit]
    for item in items:
        pid = item["pid"]
        exe = _safe(lambda: psutil.Process(pid).exe())
        item["exe"] = exe
        item["elevated"] = process_elevated(pid)
        item["suspicious"] = is_suspicious_executable(exe) if exe else False
    return items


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
# Rede: cache DNS
# ---------------------------------------------------------------------------
def flush_dns() -> str:
    """Limpa o cache DNS do Windows (``ipconfig /flushdns``). Não exige admin."""
    if not IS_WINDOWS:
        raise OSError("Limpar o cache DNS só está disponível no Windows.")
    result = _run_hidden(["ipconfig", "/flushdns"], timeout=20)
    output = _decode_output(result.stdout) + _decode_output(result.stderr)
    if result.returncode != 0:
        detail = " ".join(output.split())[:200] or f"código {result.returncode}"
        hint = "" if is_admin() else " O Windows pode exigir administrador para esta operação."
        raise OSError(f"O ipconfig retornou erro: {detail}.{hint}")
    return "Cache DNS limpo com sucesso."


def network_adapters() -> list[dict]:
    """Adaptadores de rede ativos: nome, IPv4, MAC e velocidade do enlace."""
    stats = psutil.net_if_stats()
    addrs = psutil.net_if_addrs()
    items: list[dict] = []
    for name, entries in addrs.items():
        info = stats.get(name)
        if info is not None and not info.isup:
            continue
        ipv4 = next(
            (entry.address for entry in entries if entry.family == socket.AF_INET and not entry.address.startswith("127.")),
            None,
        )
        if not ipv4:
            continue
        mac = next(
            (
                entry.address
                for entry in entries
                if entry.family == psutil.AF_LINK and entry.address and entry.address.strip("0-")
            ),
            None,
        )
        items.append(
            {
                "name": name,
                "ipv4": ipv4,
                "mac": mac,
                "speed_mbps": getattr(info, "speed", None) if info is not None else None,
            }
        )
    items.sort(key=lambda item: item["name"].lower())
    return items


def dns_servers() -> list[dict]:
    """Servidores DNS IPv4 configurados por adaptador (somente leitura)."""
    script = (
        "$items = Get-DnsClientServerAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | "
        "Where-Object { $_.ServerAddresses } | ForEach-Object { "
        "[pscustomobject]@{ adapter = $_.InterfaceAlias; servers = ($_.ServerAddresses -join ', ') } }; "
        "ConvertTo-Json -InputObject @($items) -Compress -Depth 3"
    )
    data = _as_list(_powershell_json(script, timeout=25))
    items = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        items.append(
            {
                "adapter": str(entry.get("adapter") or ""),
                "servers": str(entry.get("servers") or ""),
            }
        )
    return items


# ---------------------------------------------------------------------------
# Cache de miniaturas e ícones (com as mesmas travas da limpeza de temporários)
# ---------------------------------------------------------------------------
THUMB_CACHE_PATTERNS = ("thumbcache_*.db", "iconcache_*.db")


def thumbnail_cache_root() -> str:
    """Pasta permitida: %LOCALAPPDATA%\\Microsoft\\Windows\\Explorer."""
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        local = os.path.join(os.environ.get("USERPROFILE", ""), "AppData", "Local")
    return os.path.join(local, "Microsoft", "Windows", "Explorer")


def _allowed_thumbnail_roots() -> set[str]:
    return {os.path.normcase(os.path.realpath(thumbnail_cache_root()))}


def _is_thumbnail_cache_file(name: str) -> bool:
    lowered = name.lower()
    return any(fnmatch.fnmatch(lowered, pattern) for pattern in THUMB_CACHE_PATTERNS)


def thumbnail_cache_overview() -> dict:
    """Tamanho atual dos arquivos thumbcache_*.db e iconcache_*.db."""
    root = thumbnail_cache_root()
    total = 0
    files = 0
    if os.path.isdir(root):
        try:
            with os.scandir(root) as entries:
                for entry in entries:
                    try:
                        if _is_reparse_point(entry) or not entry.is_file(follow_symlinks=False):
                            continue
                        if not _is_thumbnail_cache_file(entry.name):
                            continue
                        total += entry.stat(follow_symlinks=False).st_size
                        files += 1
                    except OSError:
                        continue
        except OSError:
            pass
    return {"path": root, "bytes": total, "files": files}


def _clean_thumbnail_folder(root: str, progress=None) -> dict:
    """Remove somente thumbcache_*.db/iconcache_*.db dentro da raiz permitida.

    Mesmas travas da limpeza de temporários: a raiz é validada via realpath,
    links/junções nunca são seguidos, arquivos em uso são ignorados e a
    própria pasta raiz nunca é removida.
    """
    root = os.path.abspath(root)
    root_real = os.path.realpath(root)
    if os.path.normcase(root_real) not in _allowed_thumbnail_roots():
        raise ValueError(f"Pasta não permitida para limpeza: {root}")

    removed_files = 0
    removed_bytes = 0
    ignored = 0
    ignored_examples: list[str] = []

    if os.path.isdir(root_real):
        try:
            entries = list(os.scandir(root_real))
        except OSError as exc:
            entries = []
            ignored += 1
            ignored_examples.append(f"{root_real} ({_short_error(exc)})")
        for entry in entries:
            try:
                if _is_reparse_point(entry):
                    ignored += 1
                    if len(ignored_examples) < 8:
                        ignored_examples.append(f"{entry.path} (link/junção ignorado)")
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                if not _is_thumbnail_cache_file(entry.name):
                    continue
                parent_real = os.path.realpath(os.path.dirname(entry.path))
                try:
                    inside = os.path.commonpath([root_real, parent_real]) == root_real
                except ValueError:
                    inside = False
                if not inside:
                    ignored += 1
                    continue
                st = entry.stat(follow_symlinks=False)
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
    # A pasta raiz do Explorer nunca é removida.

    if progress is not None:
        progress(
            f"{root_real}: {removed_files} cache(s) removido(s), "
            f"{removed_bytes / MB:.1f} MB; {ignored} ignorado(s).".replace(".", ",", 1)
        )

    return {
        "path": root_real,
        "removed_files": removed_files,
        "removed_bytes": removed_bytes,
        "ignored": ignored,
        "ignored_examples": ignored_examples,
    }


def clean_thumbnail_cache(progress=None) -> dict:
    return _clean_thumbnail_folder(thumbnail_cache_root(), progress)


# ---------------------------------------------------------------------------
# Processos protegidos e encerramento
# ---------------------------------------------------------------------------
# Lista negra: qualquer nome que contenha um destes trechos (sem diferenciar
# maiúsculas/minúsculas) nunca pode ser encerrado pela interface.
PROTECTED_PROCESS_NAMES = (
    "system",
    "idle",
    "csrss",
    "wininit",
    "winlogon",
    "services",
    "lsass",
    "smss",
    "svchost",
    "dwm",
    "explorer",
    "msmpeng",
    "memcompression",
    "opencode",
    "python",
    "otimizadorpc",
    "openoptimizer",
)


def terminate_block_reason(name: str | None, pid: int) -> str | None:
    """Motivo para recusar o encerramento (ou None quando pode encerrar)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return "PID inválido"
    if pid <= 4:
        return "processo essencial do sistema"
    if pid == os.getpid():
        return "este é o processo do próprio Otimizador"
    lowered = (name or "").lower()
    for protected in PROTECTED_PROCESS_NAMES:
        if protected in lowered:
            return f"'{name}' está na lista negra de proteção"
    return None


def terminate_process(pid: int) -> dict:
    """Encerra um processo do usuário, respeitando a lista negra."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return {"ok": False, "message": "PID inválido."}
    try:
        proc = psutil.Process(pid)
        name = proc.name()
    except psutil.NoSuchProcess:
        return {"ok": False, "message": f"O processo {pid} já não existe."}
    except psutil.AccessDenied:
        return {"ok": False, "message": f"Sem acesso ao processo {pid}."}
    reason = terminate_block_reason(name, pid)
    if reason:
        return {"ok": False, "message": f"Encerramento recusado: {reason}."}
    try:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except psutil.TimeoutExpired:
            return {
                "ok": True,
                "message": f"'{name}' ({pid}) recebeu a solicitação, mas ainda está finalizando.",
            }
        return {"ok": True, "message": f"Processo '{name}' ({pid}) encerrado."}
    except psutil.NoSuchProcess:
        return {"ok": True, "message": f"O processo '{name}' ({pid}) já havia terminado."}
    except (psutil.AccessDenied, OSError) as exc:
        return {"ok": False, "message": f"Não foi possível encerrar '{name}': {exc}"}


# ---------------------------------------------------------------------------
# Inicialização (Run do registro, somente leitura)
# ---------------------------------------------------------------------------
def startup_entries() -> list[dict]:
    """Entradas Run de HKCU e HKLM: nome, comando e origem (somente leitura)."""
    if not IS_WINDOWS:
        raise OSError("A inicialização do Windows só está disponível no Windows.")
    winreg = _winreg()
    entries: list[dict] = []
    sources = [
        ("HKCU", winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0),
        (
            "HKLM",
            winreg.HKEY_LOCAL_MACHINE,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            getattr(winreg, "KEY_WOW64_64KEY", 0),
        ),
    ]
    for origin, hive, subkey, extra in sources:
        try:
            try:
                key = winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ | extra)
            except OSError:
                key = winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ)
            with key:
                index = 0
                while True:
                    try:
                        name, value, _kind = winreg.EnumValue(key, index)
                    except OSError:
                        break
                    index += 1
                    entries.append(
                        {"name": str(name), "command": str(value), "origin": origin}
                    )
        except OSError:
            continue
    entries.sort(key=lambda item: (item["origin"], item["name"].lower()))
    return entries


def open_task_manager() -> str:
    _shell_open("taskmgr.exe")
    return "Gerenciador de Tarefas aberto."


def open_uri(uri: str) -> str:
    _shell_open(uri)
    return f"Aberto: {uri}"


# ---------------------------------------------------------------------------
# Energia
# ---------------------------------------------------------------------------
_HIGH_PERFORMANCE_GUID = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
_POWER_SCHEMES = {
    "381b4222-f694-41f0-9685-ff5bb260df2e": "Equilibrado",
    "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c": "Alto desempenho",
    "a1841308-3541-4fab-bc81-f71556f20b4a": "Economia de energia",
}


def _active_power_guid() -> str | None:
    try:
        winreg = _winreg()
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes",
            0,
            winreg.KEY_READ,
        ) as key:
            value, _ = winreg.QueryValueEx(key, "ActivePowerScheme")
            if value:
                return str(value).lower()
    except OSError:
        pass
    try:
        result = _run_hidden(["powercfg", "/getactivescheme"], timeout=15)
        text = _decode_output(result.stdout)
        match = re.search(
            r"([0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12})", text
        )
        if match:
            return match.group(1).lower()
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def power_plan() -> dict:
    """Plano de energia ativo (somente leitura)."""
    if not IS_WINDOWS:
        raise OSError("O plano de energia só está disponível no Windows.")
    guid = _active_power_guid()
    name = _POWER_SCHEMES.get((guid or "").lower())
    if guid and name is None:
        name = f"Plano personalizado ({guid[:8]})"
    return {
        "guid": guid,
        "name": name or "Desconhecido",
        "high_performance": (guid or "").lower() == _HIGH_PERFORMANCE_GUID,
        "admin": is_admin(),
    }


def set_power_plan(scheme: str = "SCHEME_MIN") -> dict:
    """Ativa um plano de energia (padrão: Alto desempenho)."""
    if not IS_WINDOWS:
        raise OSError("O plano de energia só está disponível no Windows.")
    result = _run_hidden(["powercfg", "/setactive", scheme], timeout=20)
    plan = power_plan()
    if result.returncode != 0:
        detail = " ".join(
            (_decode_output(result.stderr) + " " + _decode_output(result.stdout)).split()
        )[:200]
        hint = " Execute o Otimizador como administrador." if not is_admin() else ""
        return {
            "ok": False,
            "message": f"Não foi possível mudar o plano de energia.{hint} {detail}".strip(),
            "plan": plan,
        }
    return {
        "ok": True,
        "message": f"Plano de energia alterado para {plan['name']}.",
        "plan": plan,
    }


# ---------------------------------------------------------------------------
# Configurações persistentes (%APPDATA%\OtimizadorPC\settings.json)
# ---------------------------------------------------------------------------
SETTINGS_DEFAULTS = {
    "accent": "vermelho",
    "refresh_interval": 2,
    "confirm_destructive": True,
    "show_ping": True,
    "density": "confortavel",
    "glass": "leve",
}
ACCENT_OPTIONS = ("vermelho", "azul", "verde", "roxo")
REFRESH_OPTIONS = (1, 2, 5)
DENSITY_OPTIONS = ("confortavel", "compacto")
GLASS_OPTIONS = ("leve", "forte")


def settings_path() -> Path:
    appdata = os.environ.get("APPDATA") or os.path.join(
        os.environ.get("USERPROFILE", ""), "AppData", "Roaming"
    )
    return Path(appdata) / "OtimizadorPC" / "settings.json"


def _normalize_settings(raw: dict | None) -> dict:
    data = dict(SETTINGS_DEFAULTS)
    if not isinstance(raw, dict):
        return data
    if raw.get("accent") in ACCENT_OPTIONS:
        data["accent"] = raw["accent"]
    try:
        interval = int(raw.get("refresh_interval"))
        if interval in REFRESH_OPTIONS:
            data["refresh_interval"] = interval
    except (TypeError, ValueError):
        pass
    for flag in ("confirm_destructive", "show_ping"):
        if flag in raw:
            data[flag] = bool(raw[flag])
    if raw.get("density") in DENSITY_OPTIONS:
        data["density"] = raw["density"]
    if raw.get("glass") in GLASS_OPTIONS:
        data["glass"] = raw["glass"]
    return data


def load_settings(path: str | os.PathLike | None = None) -> dict:
    target = Path(path) if path else settings_path()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = None
    return _normalize_settings(raw)


def save_settings(values: dict, path: str | os.PathLike | None = None) -> dict:
    target = Path(path) if path else settings_path()
    merged = _normalize_settings({**load_settings(target), **(values or {})})
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, target)
    return merged


# ---------------------------------------------------------------------------
# Relatório de diagnóstico
# ---------------------------------------------------------------------------
class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


_FOLDERID_DESKTOP = _GUID(
    0xB4BFCC3A, 0xDB2C, 0x424C, (0xB0, 0x29, 0x7F, 0xE9, 0x9A, 0x87, 0xC6, 0x41)
)


def _known_folder_desktop() -> str | None:
    try:
        pointer = ctypes.c_wchar_p()
        result = _shell32().SHGetKnownFolderPath(
            ctypes.byref(_FOLDERID_DESKTOP), 0, None, ctypes.byref(pointer)
        )
        if result != 0 or not pointer.value:
            return None
        try:
            return pointer.value
        finally:
            _ole32().CoTaskMemFree(ctypes.cast(pointer, ctypes.c_void_p))
    except Exception:
        return None


def desktop_directory() -> str:
    """Área de Trabalho real do usuário (respeita redirecionamento do OneDrive)."""
    if IS_WINDOWS:
        value = _known_folder_desktop()
        if value:
            return value
    home = os.environ.get("USERPROFILE") or str(Path.home())
    return os.path.join(home, "Desktop")


def build_report(log_entries: list[dict] | None = None) -> str:
    """Texto do relatório: sistema, discos, RAM, temporários, lixeira e log."""
    lines: list[str] = [
        "OpenOptimizer - Relatório de diagnóstico",
        f"Gerado em: {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}",
        "=" * 60,
        "",
        "SISTEMA",
        f"  Plataforma : {platform.platform()}",
        f"  Máquina    : {platform.node()}",
        f"  Python     : {platform.python_version()}",
        f"  psutil     : {psutil.__version__}",
        f"  Admin      : {'sim' if is_admin() else 'não'}",
        "",
    ]
    try:
        vm = psutil.virtual_memory()
        lines += [
            "MEMÓRIA RAM",
            f"  Total {format_bytes(vm.total)} | em uso {format_bytes(vm.used)} | "
            f"disponível {format_bytes(vm.available)} ({format_percent(vm.percent)})",
            "",
        ]
    except Exception as exc:
        lines += ["MEMÓRIA RAM", f"  Erro: {exc}", ""]
    lines.append("DISCOS")
    try:
        disks = list_disks()
        if not disks:
            lines.append("  (nenhum disco detectado)")
        for disk in disks:
            kind = "removível" if disk.removable else "fixo"
            lines.append(
                f"  {disk.mountpoint:<4} {disk.fstype:<6} total {format_bytes(disk.total)} | "
                f"usado {format_bytes(disk.used)} | livre {format_bytes(disk.free)} | "
                f"{format_percent(disk.percent)} ({kind})"
            )
    except Exception as exc:
        lines.append(f"  Erro: {exc}")
    lines.append("")
    lines.append("TEMPORÁRIOS")
    try:
        folders = temp_overview()
        if not folders:
            lines.append("  (nenhuma pasta temporária encontrada)")
        for folder in folders:
            lines.append(
                f"  {folder['path']}: {format_bytes(folder['size'])} em {folder['files']} arquivo(s)"
            )
    except Exception as exc:
        lines.append(f"  Erro: {exc}")
    lines.append("")
    lines.append("LIXEIRA")
    try:
        size, items = recycle_bin_info()
        lines.append(f"  {format_bytes(size)} em {items} item(ns)")
    except Exception as exc:
        lines.append(f"  Erro: {exc}")
    lines.append("")
    lines.append("LOG DA SESSÃO")
    entries = list(log_entries or [])
    if not entries:
        lines.append("  (nenhuma atividade registrada)")
    for entry in entries:
        lines.append(
            f"  [{entry.get('time', '--:--:--')}] {entry.get('level', 'INFO'):<5} "
            f"{entry.get('message', '')}"
        )
    lines.append("")
    return "\n".join(lines)


def export_report(log_entries: list[dict] | None = None, directory: str | os.PathLike | None = None) -> dict:
    """Salva o relatório .txt (padrão: Área de Trabalho) e devolve o caminho."""
    target_dir = Path(directory) if directory else Path(desktop_directory())
    target_dir.mkdir(parents=True, exist_ok=True)
    name = f"OpenOptimizer-relatorio-{datetime.now().strftime('%Y%m%d-%H%M%S')}.txt"
    path = target_dir / name
    path.write_text(build_report(log_entries), encoding="utf-8-sig")
    return {"path": str(path), "bytes": path.stat().st_size}


# ---------------------------------------------------------------------------
# Desempenho: vídeo, Game Mode e prioridade de processo
# ---------------------------------------------------------------------------
def display_info() -> dict:
    """Resolução e taxa de atualização do monitor principal."""
    if not IS_WINDOWS:
        return {"width": None, "height": None, "refresh_hz": None, "error": "Disponível apenas no Windows."}
    try:
        user32 = _user32()
        width = int(user32.GetSystemMetrics(0))
        height = int(user32.GetSystemMetrics(1))
        refresh = None
        hdc = user32.GetDC(None)
        if hdc:
            try:
                refresh = int(_gdi32().GetDeviceCaps(hdc, 116))  # VREFRESH
            finally:
                user32.ReleaseDC(None, hdc)
        return {"width": width, "height": height, "refresh_hz": refresh or None, "error": None}
    except Exception as exc:
        return {"width": None, "height": None, "refresh_hz": None, "error": str(exc)}


GAME_MODE_KEY = r"Software\Microsoft\GameBar"
GAME_MODE_VALUE = "AutoGameModeEnabled"


def _game_mode_backup_path() -> Path:
    return settings_path().parent / "game_mode_backup.json"


def _load_game_mode_backup() -> dict | None:
    try:
        return json.loads(_game_mode_backup_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def game_mode_status() -> dict:
    """Estado do Game Mode do Windows (None explícito = padrão do sistema)."""
    winreg = _winreg()
    value = None
    explicit = False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, GAME_MODE_KEY, 0, winreg.KEY_READ) as key:
            try:
                value, _ = winreg.QueryValueEx(key, GAME_MODE_VALUE)
                explicit = True
            except OSError:
                explicit = False
    except OSError:
        pass
    raw = int(value) if explicit and value is not None else None
    return {
        "enabled": bool(raw) if explicit else True,
        "explicit": explicit,
        "raw": raw,
        "has_backup": _load_game_mode_backup() is not None,
    }


def set_game_mode(enabled: bool) -> dict:
    """Ativa/desativa o Game Mode guardando o valor anterior para restaurar."""
    winreg = _winreg()
    status = game_mode_status()
    backup_path = _game_mode_backup_path()
    if not backup_path.exists():
        backup_path.parent.mkdir(parents=True, exist_ok=True)
        backup_path.write_text(
            json.dumps({"exists": status["explicit"], "value": status["raw"]}),
            encoding="utf-8",
        )
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER, GAME_MODE_KEY, 0, winreg.KEY_SET_VALUE
    ) as key:
        winreg.SetValueEx(key, GAME_MODE_VALUE, 0, winreg.REG_DWORD, 1 if enabled else 0)
    return {
        "ok": True,
        "message": f"Game Mode {'ativado' if enabled else 'desativado'}.",
        "status": game_mode_status(),
    }


def restore_game_mode() -> dict:
    """Restaura o valor do Game Mode salvo antes da primeira alteração."""
    backup = _load_game_mode_backup()
    if backup is None:
        return {"ok": False, "message": "Não há valor anterior salvo para restaurar."}
    winreg = _winreg()
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER, GAME_MODE_KEY, 0, winreg.KEY_SET_VALUE
    ) as key:
        if backup.get("exists") and backup.get("value") is not None:
            winreg.SetValueEx(
                key, GAME_MODE_VALUE, 0, winreg.REG_DWORD, int(backup["value"])
            )
        else:
            try:
                winreg.DeleteValue(key, GAME_MODE_VALUE)
            except OSError:
                pass
    try:
        os.remove(_game_mode_backup_path())
    except OSError:
        pass
    return {
        "ok": True,
        "message": "Valor anterior do Game Mode restaurado.",
        "status": game_mode_status(),
    }


_PRIORITY_LEVELS = {
    "high": ("HIGH_PRIORITY_CLASS", "Alta"),
    "above_normal": ("ABOVE_NORMAL_PRIORITY_CLASS", "Acima do normal"),
    "normal": ("NORMAL_PRIORITY_CLASS", "Normal"),
}


def _visible_window_pids() -> set[int]:
    pids: set[int] = set()
    try:
        user32 = _user32()
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def collect(hwnd, _lparam):
            try:
                if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
                    pid = ctypes.c_ulong()
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    if pid.value:
                        pids.add(int(pid.value))
            except Exception:
                pass
            return True

        user32.EnumWindows(callback_type(collect), 0)
    except Exception:
        pass
    return pids


def processes_with_windows() -> list[dict]:
    """Processos com janela visível (candidatos a receber prioridade alta)."""
    pids = _visible_window_pids()
    items: list[dict] = []
    for proc in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            info = proc.info
            pid = int(info["pid"])
            if pid not in pids:
                continue
            name = info.get("name") or f"PID {pid}"
            memory = info.get("memory_info")
            items.append(
                {
                    "pid": pid,
                    "name": name,
                    "rss": int(memory.rss) if memory else 0,
                    "protected": terminate_block_reason(name, pid) is not None,
                }
            )
        except (psutil.Error, KeyError, TypeError):
            continue
    items.sort(key=lambda item: item["name"].lower())
    return items


def set_process_priority(pid: int, level: str = "high") -> dict:
    """Muda apenas a prioridade do processo; nunca encerra nada."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return {"ok": False, "message": "PID inválido."}
    entry = _PRIORITY_LEVELS.get(str(level).lower())
    if not entry:
        return {"ok": False, "message": "Nível de prioridade desconhecido."}
    attribute, label = entry
    try:
        proc = psutil.Process(pid)
        name = proc.name()
    except psutil.NoSuchProcess:
        return {"ok": False, "message": f"O processo {pid} já não existe."}
    except psutil.AccessDenied:
        return {"ok": False, "message": f"Sem acesso ao processo {pid}."}
    reason = terminate_block_reason(name, pid)
    if reason:
        return {"ok": False, "message": f"Prioridade recusada: {reason}."}
    try:
        proc.nice(getattr(psutil, attribute))
    except (psutil.AccessDenied, OSError) as exc:
        return {"ok": False, "message": f"Não foi possível mudar a prioridade: {exc}"}
    return {"ok": True, "message": f"Prioridade de '{name}' ({pid}) agora é {label}."}


# ---------------------------------------------------------------------------
# Apps instalados, Appx, atualizações e sistema (somente leitura)
# ---------------------------------------------------------------------------
def _iter_uninstall_entries():
    winreg = _winreg()
    base = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    sources = [
        (winreg.HKEY_CURRENT_USER, getattr(winreg, "KEY_WOW64_64KEY", 0)),
        (winreg.HKEY_LOCAL_MACHINE, getattr(winreg, "KEY_WOW64_64KEY", 0)),
        (winreg.HKEY_LOCAL_MACHINE, getattr(winreg, "KEY_WOW64_32KEY", 0)),
    ]
    names = (
        "DisplayName",
        "DisplayVersion",
        "EstimatedSize",
        "Publisher",
        "InstallLocation",
        "DisplayIcon",
        "SystemComponent",
    )
    seen: set[tuple[str, str]] = set()
    for hive, flags in sources:
        try:
            root = winreg.OpenKey(hive, base, 0, winreg.KEY_READ | flags)
        except OSError:
            continue
        with root:
            index = 0
            while True:
                try:
                    subkey = winreg.EnumKey(root, index)
                except OSError:
                    break
                index += 1
                values: dict = {}
                try:
                    with winreg.OpenKey(root, subkey, 0, winreg.KEY_READ | flags) as key:
                        for value_name in names:
                            try:
                                values[value_name], _ = winreg.QueryValueEx(key, value_name)
                            except OSError:
                                continue
                except OSError:
                    continue
                display = str(values.get("DisplayName") or "").strip()
                if not display:
                    continue
                try:
                    if int(values.get("SystemComponent") or 0) == 1:
                        continue
                except (TypeError, ValueError):
                    pass
                version = str(values.get("DisplayVersion") or "")
                identity = (display.lower(), version)
                if identity in seen:
                    continue
                seen.add(identity)
                try:
                    size_kb = int(values.get("EstimatedSize") or 0)
                except (TypeError, ValueError):
                    size_kb = 0
                yield {
                    "name": display,
                    "version": version,
                    "publisher": str(values.get("Publisher") or ""),
                    "size_bytes": size_kb * 1024,
                    "location": str(values.get("InstallLocation") or ""),
                    "icon": str(values.get("DisplayIcon") or ""),
                }


def installed_apps(limit: int = 400) -> list[dict]:
    """Programas instalados (registro Uninstall de HKCU e HKLM)."""
    items = []
    for entry in _iter_uninstall_entries():
        items.append(
            {
                "name": entry["name"],
                "version": entry["version"],
                "publisher": entry["publisher"],
                "size_bytes": entry["size_bytes"],
            }
        )
        if len(items) >= limit:
            break
    items.sort(key=lambda item: item["name"].lower())
    return items


def optional_appx_packages(limit: int = 300) -> list[dict]:
    """Pacotes Appx do usuário (somente leitura; nada é desinstalado)."""
    script = (
        "$items = Get-AppxPackage -ErrorAction SilentlyContinue | "
        "Where-Object { -not $_.IsFramework } | Sort-Object Name | "
        "ForEach-Object { [pscustomobject]@{ name = $_.Name; version = $_.Version; publisher = $_.Publisher } }; "
        "ConvertTo-Json -InputObject @($items) -Compress -Depth 3"
    )
    data = _as_list(_powershell_json(script, timeout=60))
    items = []
    for entry in data[:limit]:
        if not isinstance(entry, dict):
            continue
        items.append(
            {
                "name": str(entry.get("name") or ""),
                "version": str(entry.get("version") or ""),
                "publisher": str(entry.get("publisher") or ""),
            }
        )
    items.sort(key=lambda item: item["name"].lower())
    return items


def recent_updates(limit: int = 5) -> list[dict]:
    """Últimas atualizações instaladas (Win32_QuickFixEngineering)."""
    script = (
        "$items = Get-CimInstance Win32_QuickFixEngineering -ErrorAction SilentlyContinue | "
        "Sort-Object InstalledOn -Descending | Select-Object -First "
        f"{int(limit)} | ForEach-Object {{ [pscustomobject]@{{ id = $_.HotFixID; "
        "description = $_.Description; installed = $(if ($_.InstalledOn) { $_.InstalledOn.ToString('dd/MM/yyyy') } else { '' }) } }; "
        "ConvertTo-Json -InputObject @($items) -Compress -Depth 3"
    )
    data = _as_list(_powershell_json(script, timeout=45))
    items = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        items.append(
            {
                "id": str(entry.get("id") or ""),
                "description": str(entry.get("description") or ""),
                "installed": str(entry.get("installed") or ""),
            }
        )
    return items


def pending_reboot_reasons() -> list[str]:
    """Motivos que indicam reinício pendente do Windows."""
    winreg = _winreg()
    reasons: list[str] = []
    checks = [
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired",
            None,
            "Windows Update",
        ),
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending",
            None,
            "Componentes do Windows",
        ),
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\Session Manager",
            "PendingFileRenameOperations",
            "Renomeação de arquivos",
        ),
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\PostRebootReporting",
            None,
            "Pós-reinício do Windows Update",
        ),
    ]
    for hive, subkey, value_name, label in checks:
        try:
            with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ) as key:
                if value_name is None:
                    reasons.append(label)
                else:
                    data, _ = winreg.QueryValueEx(key, value_name)
                    if data:
                        reasons.append(label)
        except OSError:
            continue
    return reasons


def system_info() -> dict:
    """Fabricante, modelo, CPU, placa-mãe, BIOS e versão do Windows."""
    script = (
        "$cs = Get-CimInstance Win32_ComputerSystem -ErrorAction SilentlyContinue; "
        "$bios = Get-CimInstance Win32_BIOS -ErrorAction SilentlyContinue; "
        "$board = Get-CimInstance Win32_BaseBoard -ErrorAction SilentlyContinue; "
        "$cpu = Get-CimInstance Win32_Processor -ErrorAction SilentlyContinue | Select-Object -First 1; "
        "$os = Get-CimInstance Win32_OperatingSystem -ErrorAction SilentlyContinue; "
        "[pscustomobject]@{ manufacturer = $cs.Manufacturer; model = $cs.Model; "
        "cpu = $cpu.Name; cpuCores = $cpu.NumberOfCores; cpuThreads = $cpu.NumberOfLogicalProcessors; "
        "board = \"$($board.Manufacturer) $($board.Product)\"; "
        "biosVendor = $bios.Manufacturer; biosVersion = $bios.SMBIOSBIOSVersion; "
        "biosDate = $(if ($bios.ReleaseDate) { $bios.ReleaseDate.ToString('dd/MM/yyyy') } else { '' }); "
        "windows = $os.Caption; windowsVersion = $os.Version; build = $os.BuildNumber } | "
        "ConvertTo-Json -Compress"
    )
    data = _powershell_json(script, timeout=60) or {}
    if not isinstance(data, dict):
        data = {}
    try:
        uptime = int(time.time() - psutil.boot_time())
    except Exception:
        uptime = None
    return {
        "manufacturer": data.get("manufacturer"),
        "model": data.get("model"),
        "cpu": data.get("cpu"),
        "cpu_cores": data.get("cpuCores"),
        "cpu_threads": data.get("cpuThreads"),
        "board": (data.get("board") or "").strip() or None,
        "bios_vendor": data.get("biosVendor"),
        "bios_version": data.get("biosVersion"),
        "bios_date": data.get("biosDate"),
        "windows": data.get("windows"),
        "windows_version": data.get("windowsVersion"),
        "build": data.get("build"),
        "uptime_seconds": uptime,
        "admin": is_admin(),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Segurança: Defender, Malwarebytes e itens suspeitos (somente leitura)
# ---------------------------------------------------------------------------
def defender_status() -> dict:
    """Estado do Windows Defender via Get-MpComputerStatus."""
    empty = {
        "available": False,
        "enabled": None,
        "realtime": None,
        "signature_version": None,
        "signature_age_days": None,
        "last_quick_scan": None,
        "last_full_scan": None,
        "error": None,
    }
    if not IS_WINDOWS:
        return {**empty, "error": "Disponível apenas no Windows."}
    script = (
        "$s = Get-MpComputerStatus -ErrorAction Stop; "
        "[pscustomobject]@{ enabled = [bool]$s.AntivirusEnabled; realtime = [bool]$s.RealTimeProtectionEnabled; "
        "signatureVersion = $s.AntivirusSignatureVersion; signatureAge = $s.AntivirusSignatureAge; "
        "lastQuickScan = $(if ($s.QuickScanEndTime) { $s.QuickScanEndTime.ToString('dd/MM/yyyy HH:mm') } else { '' }); "
        "lastFullScan = $(if ($s.FullScanEndTime) { $s.FullScanEndTime.ToString('dd/MM/yyyy HH:mm') } else { '' }) } | "
        "ConvertTo-Json -Compress"
    )
    try:
        data = _powershell_json(script, timeout=45) or {}
    except Exception as exc:
        return {**empty, "error": str(exc)[:200]}
    if not isinstance(data, dict):
        return {**empty, "error": "Resposta inesperada do PowerShell."}
    return {
        "available": True,
        "enabled": bool(data.get("enabled")),
        "realtime": bool(data.get("realtime")),
        "signature_version": data.get("signatureVersion"),
        "signature_age_days": data.get("signatureAge"),
        "last_quick_scan": data.get("lastQuickScan") or None,
        "last_full_scan": data.get("lastFullScan") or None,
        "error": None,
    }


def recent_threats(limit: int = 8) -> list[dict]:
    """Detecções recentes do Defender (nome, severidade e hora)."""
    script = (
        "$threats = @{}; "
        "Get-MpThreat -ErrorAction SilentlyContinue | ForEach-Object { $threats[[string]$_.ThreatID] = $_ }; "
        "$items = @(); "
        "Get-MpThreatDetection -ErrorAction SilentlyContinue | "
        "Sort-Object InitialDetectionTime -Descending | Select-Object -First " + str(int(limit)) + " | "
        "ForEach-Object { $threat = $threats[[string]$_.ThreatID]; $items += [pscustomobject]@{ "
        "name = $(if ($threat) { $threat.ThreatName } else { 'Ameaça ' + $_.ThreatID }); "
        "severity = $(if ($threat) { [int]$threat.SeverityID } else { 0 }); "
        "time = $(if ($_.InitialDetectionTime) { $_.InitialDetectionTime.ToString('dd/MM/yyyy HH:mm') } else { '' }); "
        "action = $(if ($_.ActionSuccess) { 'Ação aplicada' } else { 'Ação pendente' }) } }; "
        "ConvertTo-Json -InputObject @($items) -Compress -Depth 4"
    )
    data = _as_list(_powershell_json(script, timeout=60))
    severity_names = {0: "Desconhecida", 1: "Baixa", 2: "Moderada", 3: "Moderada", 4: "Alta", 5: "Grave"}
    items = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        try:
            severity_id = int(entry.get("severity") or 0)
        except (TypeError, ValueError):
            severity_id = 0
        items.append(
            {
                "name": str(entry.get("name") or ""),
                "severity": severity_names.get(severity_id, "Desconhecida"),
                "severity_id": severity_id,
                "time": str(entry.get("time") or ""),
                "action": str(entry.get("action") or ""),
            }
        )
    return items


def _security_center_products() -> list[str]:
    winreg = _winreg()
    names: list[str] = []
    base = r"SOFTWARE\Microsoft\Security Center\Provider\Av"
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            base,
            0,
            winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0),
        ) as root:
            index = 0
            while True:
                try:
                    subkey = winreg.EnumKey(root, index)
                except OSError:
                    break
                index += 1
                try:
                    with winreg.OpenKey(root, subkey) as key:
                        for value_name in ("DisplayName", "displayName"):
                            try:
                                value, _ = winreg.QueryValueEx(key, value_name)
                                names.append(str(value))
                                break
                            except OSError:
                                continue
                except OSError:
                    continue
    except OSError:
        pass
    return names


def _find_malwarebytes_exe(location: str = "") -> str | None:
    candidates: list[str] = []
    if location:
        candidates += [
            os.path.join(location, "mbam.exe"),
            os.path.join(location, "Malwarebytes.exe"),
        ]
    for root in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if root:
            base = os.path.join(root, "Malwarebytes")
            candidates += [
                os.path.join(base, "Anti-Malware", "mbam.exe"),
                os.path.join(base, "Anti-Malware", "Malwarebytes.exe"),
            ]
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


def malwarebytes_status() -> dict:
    """Detecta se o Malwarebytes está instalado/rodando (nunca assume)."""
    installed = False
    version = ""
    location = ""
    try:
        for entry in _iter_uninstall_entries():
            if "malwarebytes" in entry["name"].lower():
                installed = True
                version = entry["version"]
                location = entry["location"] or location
                break
    except OSError:
        pass
    registered = [name for name in _security_center_products() if "malwarebytes" in name.lower()]
    if registered:
        installed = True
    running = False
    for proc in psutil.process_iter(["name"]):
        try:
            if "malwarebytes" in (proc.info.get("name") or "").lower():
                running = True
                break
        except psutil.Error:
            continue
    return {
        "installed": installed,
        "running": running,
        "version": version,
        "registered": bool(registered),
        "exe": _find_malwarebytes_exe(location),
    }


def open_malwarebytes() -> str:
    status = malwarebytes_status()
    exe = status.get("exe")
    if not exe:
        raise OSError("O Malwarebytes não está instalado nesta máquina.")
    subprocess.Popen(
        [exe],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=_CREATE_NO_WINDOW,
    )
    return "Malwarebytes aberto."


def _temp_roots() -> list[str]:
    return [os.path.normcase(os.path.realpath(path)) for path in temp_directories()]


def _appdata_roots() -> list[str]:
    roots: list[str] = []
    for key in ("APPDATA", "LOCALAPPDATA"):
        value = os.environ.get(key)
        if value:
            roots.append(os.path.normcase(os.path.realpath(value)))
    profile = os.environ.get("USERPROFILE")
    if profile:
        roots.append(os.path.normcase(os.path.realpath(os.path.join(profile, "AppData"))))
    return roots


def _path_inside(root: str, path: str) -> bool:
    try:
        return os.path.commonpath([root, path]) == root
    except ValueError:
        return False


def _extract_executable(command: str) -> str | None:
    text = (command or "").strip()
    if not text:
        return None
    match = re.match(r'^"([^"]+)"', text)
    if match:
        return os.path.expandvars(match.group(1))
    match = re.match(r"^(.+?\.(?:exe|com|bat|cmd|vbs|ps1|scr))(\s|$)", text, re.IGNORECASE)
    if match:
        return os.path.expandvars(match.group(1))
    return os.path.expandvars(text.split(" ")[0])


def _common_program_roots() -> list[str]:
    roots = []
    for value in (
        os.environ.get("ProgramFiles"),
        os.environ.get("ProgramFiles(x86)"),
        os.environ.get("ProgramW6432"),
        os.environ.get("SystemRoot"),
        os.environ.get("ProgramData"),
        os.environ.get("APPDATA"),
        os.environ.get("LOCALAPPDATA"),
    ):
        if value:
            roots.append(os.path.normcase(os.path.realpath(value)))
    return roots


def _suspicious_processes() -> list[dict]:
    roots = _temp_roots() + _appdata_roots()
    temp_roots = _temp_roots()
    items: list[dict] = []
    own_pid = os.getpid()
    for proc in psutil.process_iter(["pid", "name", "exe"]):
        try:
            pid = int(proc.info["pid"])
            exe = proc.info.get("exe") or ""
            name = proc.info.get("name") or f"PID {pid}"
        except (psutil.Error, KeyError, TypeError):
            continue
        if pid == own_pid or not exe:
            continue
        lowered = name.lower()
        if "otimizadorpc" in lowered or "openoptimizer" in lowered:
            continue
        real = os.path.normcase(os.path.realpath(exe))
        for root in roots:
            if _path_inside(root, real):
                where = "pasta temporária" if root in temp_roots else "AppData"
                items.append(
                    {
                        "kind": "processo",
                        "name": name,
                        "pid": pid,
                        "detail": f"executa a partir de {where}",
                        "path": exe,
                    }
                )
                break
    items.sort(key=lambda item: item["name"].lower())
    return items


def _suspicious_startup(entries: list[dict]) -> list[dict]:
    temp_roots = _temp_roots()
    common = _common_program_roots()
    findings = []
    for entry in entries:
        exe = _extract_executable(entry.get("command", ""))
        if not exe:
            continue
        expanded = os.path.expandvars(exe)
        real = os.path.normcase(os.path.realpath(expanded))
        reason = None
        if not os.path.exists(expanded):
            reason = "arquivo não encontrado"
        elif any(_path_inside(root, real) for root in temp_roots):
            reason = "executa a partir de pasta temporária"
        elif not any(_path_inside(root, real) for root in common):
            reason = "fora dos diretórios comuns"
        if reason:
            findings.append(
                {
                    "kind": "inicialização",
                    "name": entry["name"],
                    "pid": None,
                    "detail": reason,
                    "path": entry.get("command", ""),
                }
            )
    return findings


def suspicious_items() -> dict:
    """Itens suspeitos (não é veredito de vírus): processos e entradas Run."""
    try:
        entries = startup_entries()
        startup_error = None
    except Exception as exc:
        entries = []
        startup_error = str(exc)
    processes = _suspicious_processes()
    startup = _suspicious_startup(entries)
    return {
        "processes": processes,
        "startup": startup,
        "generated": datetime.now().isoformat(timespec="seconds"),
        "error": startup_error,
    }


def defender_quick_scan() -> dict:
    """Dispara a verificação rápida do Defender (pode exigir admin)."""
    if not IS_WINDOWS:
        raise OSError("Disponível apenas no Windows.")
    result = _run_hidden(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "Start-MpScan -ScanType QuickScan",
        ],
        timeout=300,
    )
    if result.returncode != 0:
        detail = " ".join(
            (_decode_output(result.stderr) + " " + _decode_output(result.stdout)).split()
        )[:200]
        hint = "" if is_admin() else " Execute o Otimizador como administrador."
        return {
            "ok": False,
            "message": f"Não foi possível iniciar a verificação rápida.{hint} {detail}".strip(),
        }
    return {"ok": True, "message": "Verificação rápida do Defender iniciada/concluída."}


def update_defender_signatures() -> dict:
    """Atualiza as definições do Defender (pode exigir admin)."""
    if not IS_WINDOWS:
        raise OSError("Disponível apenas no Windows.")
    result = _run_hidden(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "Update-MpSignature -ErrorAction Stop",
        ],
        timeout=180,
    )
    if result.returncode != 0:
        detail = " ".join(
            (_decode_output(result.stderr) + " " + _decode_output(result.stdout)).split()
        )[:200]
        hint = "" if is_admin() else " Execute o Otimizador como administrador."
        return {"ok": False, "message": f"Não foi possível atualizar as definições.{hint} {detail}".strip()}
    return {"ok": True, "message": "Definições do Defender atualizadas."}


# ---------------------------------------------------------------------------
# Pontuação de desempenho (0-100)
# ---------------------------------------------------------------------------
# Pesos documentados no README:
# memória 25%, disco 20%, CPU 20%, limpeza 15%, segurança 10%, inicialização 10%.
SCORE_WEIGHTS = {
    "memoria": 0.25,
    "disco": 0.20,
    "cpu": 0.20,
    "limpeza": 0.15,
    "seguranca": 0.10,
    "inicializacao": 0.10,
}


def performance_score() -> dict:
    """Combina as 6 áreas em uma nota 0-100 e nos eixos do radar."""
    axes: list[dict] = []

    try:
        vm = psutil.virtual_memory()
        value = max(0.0, min(100.0, 100.0 - float(vm.percent)))
        detail = f"{format_percent(vm.percent)} da RAM em uso"
    except Exception as exc:
        value, detail = 50.0, f"indisponível ({exc})"
    axes.append({"key": "memoria", "label": "Memória", "value": round(value, 1), "detail": detail})

    try:
        disks = list_disks()
        total = sum(disk.total for disk in disks)
        used = sum(disk.used for disk in disks)
        percent = (used / total * 100.0) if total else 0.0
        value = max(0.0, min(100.0, 100.0 - percent))
        detail = f"{format_percent(percent)} dos discos em uso"
    except Exception as exc:
        value, detail = 50.0, f"indisponível ({exc})"
    axes.append({"key": "disco", "label": "Disco", "value": round(value, 1), "detail": detail})

    try:
        load = float(psutil.cpu_percent(interval=0.5))
        value = max(0.0, min(100.0, 100.0 - load))
        detail = f"{format_percent(load)} de carga de CPU"
    except Exception as exc:
        value, detail = 50.0, f"indisponível ({exc})"
    axes.append({"key": "cpu", "label": "CPU", "value": round(value, 1), "detail": detail})

    try:
        junk = sum(folder["size"] for folder in temp_overview()) + recycle_bin_info()[0]
        junk_mb = junk / MB
        value = max(0.0, min(100.0, 100.0 - junk_mb / 25.0))
        detail = f"{format_bytes(junk)} em temporários e lixeira"
    except Exception as exc:
        value, detail = 50.0, f"indisponível ({exc})"
    axes.append({"key": "limpeza", "label": "Limpeza", "value": round(value, 1), "detail": detail})

    defender = defender_status()
    if not defender.get("available"):
        value = 50.0
        detail = "estado do antivírus indisponível"
    else:
        value = 0.0
        if defender.get("enabled"):
            value += 40.0
        if defender.get("realtime"):
            value += 40.0
        age = defender.get("signature_age_days")
        if isinstance(age, (int, float)):
            value += 20.0 if age <= 7 else 10.0
        else:
            value += 10.0
        detail = (
            "Defender: tempo real "
            + ("ativo" if defender.get("realtime") else "inativo")
            + f"; assinaturas com {age if age is not None else '?'} dia(s)"
        )
    axes.append({"key": "seguranca", "label": "Segurança", "value": round(min(100.0, value), 1), "detail": detail})

    try:
        count = len(startup_entries())
        value = max(0.0, min(100.0, 100.0 - max(0, count - 3) * 8.0))
        detail = f"{count} programa(s) na inicialização"
    except Exception as exc:
        value, detail = 50.0, f"indisponível ({exc})"
    axes.append({"key": "inicializacao", "label": "Inicialização", "value": round(value, 1), "detail": detail})

    total = 0.0
    for axis in axes:
        weight = SCORE_WEIGHTS.get(axis["key"], 0.0)
        axis["weight"] = weight
        total += axis["value"] * weight
    score = int(round(total))
    if score >= 85:
        grade = "Excelente"
    elif score >= 70:
        grade = "Boa"
    elif score >= 50:
        grade = "Regular"
    else:
        grade = "Precisa de atenção"
    return {
        "score": score,
        "grade": grade,
        "axes": axes,
        "weights": dict(SCORE_WEIGHTS),
        "measured_at": datetime.now().isoformat(timespec="seconds"),
        "error": None,
    }


# ---------------------------------------------------------------------------
# VPN: gerencia conexões do Windows (nunca armazena usuário/senha)
# ---------------------------------------------------------------------------
VPN_CLIENTS = (
    {
        "key": "wireguard",
        "name": "WireGuard",
        "paths": (r"C:\Program Files\WireGuard\wireguard.exe",),
        "process": "wireguard",
    },
    {
        "key": "openvpn",
        "name": "OpenVPN",
        "paths": (
            r"C:\Program Files\OpenVPN\bin\openvpn-gui.exe",
            r"C:\Program Files (x86)\OpenVPN\bin\openvpn-gui.exe",
        ),
        "process": "openvpn",
    },
    {
        "key": "mullvad",
        "name": "Mullvad VPN",
        "paths": (
            r"C:\Program Files\Mullvad VPN\Mullvad VPN.exe",
            r"C:\Program Files\Mullvad VPN\resources\mullvad-gui.exe",
        ),
        "process": "mullvad",
    },
    {
        "key": "proton",
        "name": "Proton VPN",
        "paths": (
            r"C:\Program Files\Proton\VPN\ProtonVPN.exe",
            r"C:\Program Files\Proton VPN\ProtonVPN.exe",
            r"C:\Program Files (x86)\Proton VPN\ProtonVPN.exe",
        ),
        "process": "proton",
    },
)


def _vpn_pbk_paths() -> list[tuple[str, str]]:
    paths: list[tuple[str, str]] = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        paths.append(
            ("Usuário", os.path.join(appdata, "Microsoft", "Network", "Connections", "Pbk", "rasphone.pbk"))
        )
    programdata = os.environ.get("PROGRAMDATA")
    if programdata:
        paths.append(
            ("Todos os usuários", os.path.join(programdata, "Microsoft", "Network", "Connections", "Pbk", "rasphone.pbk"))
        )
    return paths


def _parse_pbk(path: str) -> list[dict]:
    """Parsing simples do rasphone.pbk: seção = nome, HostName = servidor."""
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return []
    text = None
    for encoding in ("utf-8", "cp1252", "latin-1"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        return []
    entries: list[dict] = []
    current: dict | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if current and current.get("host"):
                entries.append(current)
            current = {"name": stripped[1:-1].strip(), "host": None}
        elif current is not None and "=" in stripped:
            key, _, value = stripped.partition("=")
            if key.strip().lower() == "hostname":
                current["host"] = value.strip()
    if current and current.get("host"):
        entries.append(current)
    return entries


def _rasdial_active_names() -> set[str]:
    try:
        result = _run_hidden(["rasdial"], timeout=15)
    except (OSError, subprocess.SubprocessError):
        return set()
    text = _decode_output(result.stdout) + _decode_output(result.stderr)
    return {line.strip().lower() for line in text.splitlines() if line.strip()}


def _vpn_local_ip(profile_name: str) -> str | None:
    try:
        addrs = psutil.net_if_addrs()
    except Exception:
        return None
    needle = profile_name.lower()
    fallback = None
    for adapter, entries in addrs.items():
        adapter_lower = adapter.lower()
        ipv4 = next(
            (
                entry.address
                for entry in entries
                if entry.family == socket.AF_INET and not entry.address.startswith("127.")
            ),
            None,
        )
        if not ipv4:
            continue
        if needle in adapter_lower:
            return ipv4
        if fallback is None and "vpn" in adapter_lower:
            fallback = ipv4
    return fallback


def vpn_profiles() -> list[dict]:
    """Perfis VPN do Windows com estado conectado/desconectado e IP local."""
    active = _rasdial_active_names()
    seen: dict[str, dict] = {}
    for origin, path in _vpn_pbk_paths():
        for entry in _parse_pbk(path):
            key = entry["name"].lower()
            if key in seen:
                continue
            connected = key in active
            seen[key] = {
                "name": entry["name"],
                "server": entry["host"] or "",
                "origin": origin,
                "connected": connected,
                "ip": _vpn_local_ip(entry["name"]) if connected else None,
            }
    return sorted(seen.values(), key=lambda item: item["name"].lower())


def vpn_connect(name: str) -> dict:
    """Conecta um perfil existente via rasdial (usa as credenciais do Windows)."""
    name = str(name or "").strip()
    if not name:
        return {"ok": False, "message": "Informe o nome da conexão VPN."}
    known = {profile["name"].lower() for profile in vpn_profiles()}
    if name.lower() not in known:
        return {"ok": False, "message": f"A conexão VPN '{name}' não está configurada no Windows."}
    try:
        result = _run_hidden(["rasdial", name], timeout=60)
    except subprocess.TimeoutExpired:
        return {"ok": False, "message": "A conexão demorou demais para responder."}
    if result.returncode != 0:
        output = " ".join((_decode_output(result.stdout) + " " + _decode_output(result.stderr)).split())
        return {
            "ok": False,
            "message": (
                f"Não foi possível conectar ({output[:180] or result.returncode}). "
                "Se faltar login, conecte pelo Windows: as credenciais salvas do sistema são usadas "
                "e o OpenOptimizer nunca armazena senha."
            ),
        }
    return {"ok": True, "message": f"Conectado à VPN '{name}'."}


def vpn_disconnect(name: str) -> dict:
    name = str(name or "").strip()
    if not name:
        return {"ok": False, "message": "Informe o nome da conexão VPN."}
    try:
        result = _run_hidden(["rasdial", name, "/disconnect"], timeout=30)
    except subprocess.TimeoutExpired:
        return {"ok": False, "message": "A desconexão demorou demais para responder."}
    if result.returncode != 0:
        output = " ".join((_decode_output(result.stdout) + " " + _decode_output(result.stderr)).split())
        return {"ok": False, "message": f"Não foi possível desconectar: {output[:180] or result.returncode}"}
    return {"ok": True, "message": f"VPN '{name}' desconectada."}


def vpn_clients() -> list[dict]:
    """Clientes VPN conhecidos: instalado? em execução?"""
    running: dict[str, str] = {}
    for proc in psutil.process_iter(["name", "exe"]):
        try:
            name = (proc.info.get("name") or "").lower()
            exe = proc.info.get("exe") or ""
        except psutil.Error:
            continue
        if name:
            running[name] = exe
    items = []
    for client in VPN_CLIENTS:
        found = next((path for path in client["paths"] if os.path.isfile(path)), None)
        process_exe = next(
            (exe for name, exe in running.items() if client["process"] in name), None
        )
        items.append(
            {
                "key": client["key"],
                "name": client["name"],
                "installed": bool(found or process_exe),
                "running": bool(process_exe),
                "exe": found or process_exe,
            }
        )
    return items


def open_vpn_client(key: str) -> str:
    key = str(key or "").strip().lower()
    for client in vpn_clients():
        if client["key"] != key:
            continue
        if not client["installed"] or not client["exe"]:
            raise OSError(f"O {client['name']} não está instalado nesta máquina.")
        subprocess.Popen(
            [client["exe"]],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=_CREATE_NO_WINDOW,
        )
        return f"{client['name']} aberto."
    raise OSError("Cliente VPN desconhecido.")


def open_vpn_settings() -> str:
    _shell_open("ms-settings:network-vpn")
    return "Configurações de VPN do Windows abertas."


def open_new_vpn_connection() -> str:
    """Abre o assistente de nova conexão VPN do próprio Windows."""
    if not IS_WINDOWS:
        raise OSError("Disponível apenas no Windows.")
    subprocess.Popen(
        ["rasphone.exe", "-a"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=_CREATE_NO_WINDOW,
    )
    return "Assistente de nova conexão VPN do Windows aberto."


# ---------------------------------------------------------------------------
# Memória detalhada (psutil + GlobalMemoryStatusEx) e processos
# ---------------------------------------------------------------------------
class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_uint32),
        ("dwMemoryLoad", ctypes.c_uint32),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


def memory_info() -> dict:
    """RAM, swap/pagefile e commit charge com um indicador de pressão."""
    vm = psutil.virtual_memory()
    swap = psutil.swap_memory()
    commit_total = None
    commit_used = None
    if IS_WINDOWS:
        try:
            status = _MEMORYSTATUSEX()
            status.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if _kernel32().GlobalMemoryStatusEx(ctypes.byref(status)):
                commit_total = int(status.ullTotalPageFile)
                commit_used = int(status.ullTotalPageFile - status.ullAvailPageFile)
        except Exception:
            pass
    percent = float(vm.percent)
    if percent >= 85:
        pressure = "alta"
    elif percent >= 65:
        pressure = "moderada"
    else:
        pressure = "normal"
    return {
        "total": int(vm.total),
        "used": int(vm.used),
        "available": int(vm.available),
        "percent": percent,
        "swap_total": int(swap.total),
        "swap_used": int(swap.used),
        "swap_percent": float(swap.percent),
        "commit_total": commit_total,
        "commit_used": commit_used,
        "pressure": pressure,
        "error": None,
    }


class _TOKEN_ELEVATION(ctypes.Structure):
    _fields_ = [("TokenIsElevated", ctypes.c_uint32)]


def process_elevated(pid: int) -> bool | None:
    """True/False se o token do processo é elevado; None quando sem acesso."""
    if not IS_WINDOWS:
        return None
    try:
        kernel32 = _kernel32()
        advapi32 = _advapi32()
        handle = kernel32.OpenProcess(0x1000, False, int(pid))  # QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            token = ctypes.c_void_p()
            if not advapi32.OpenProcessToken(handle, 0x8, ctypes.byref(token)):  # TOKEN_QUERY
                return None
            try:
                elevation = _TOKEN_ELEVATION()
                returned = ctypes.c_uint32()
                ok = advapi32.GetTokenInformation(
                    token,
                    20,  # TokenElevation
                    ctypes.byref(elevation),
                    ctypes.sizeof(elevation),
                    ctypes.byref(returned),
                )
                return bool(elevation.TokenIsElevated) if ok else None
            finally:
                kernel32.CloseHandle(token)
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return None


def is_suspicious_executable(path: str | None) -> bool:
    """Executável rodando de %TEMP%/AppData (suspeito, não veredito)."""
    if not path:
        return False
    real = os.path.normcase(os.path.realpath(path))
    return any(
        _path_inside(root, real) for root in (_temp_roots() + _appdata_roots())
    )


def _safe(read, default=None):
    try:
        return read()
    except (psutil.Error, OSError):
        return default


def process_details(pid: int) -> dict:
    """Detalhes de um processo (somente leitura) para o painel da interface."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        raise ValueError("PID inválido.")
    proc = psutil.Process(pid)
    with proc.oneshot():
        name = _safe(proc.name) or f"PID {pid}"
        exe = _safe(proc.exe)
        cmdline = _safe(proc.cmdline) or []
        username = _safe(proc.username)
        threads = _safe(proc.num_threads)
        create_time = _safe(proc.create_time)
        status = _safe(proc.status)
        memory = _safe(proc.memory_info)
        memory_percent = _safe(lambda: round(proc.memory_percent(), 1))
        cpu_percent = _safe(lambda: round(proc.cpu_percent(interval=0.08), 1), 0.0)
    command = " ".join(cmdline)
    if len(command) > 400:
        command = command[:397] + "…"
    reason = terminate_block_reason(name, pid)
    return {
        "pid": pid,
        "name": name,
        "exe": exe,
        "command": command,
        "username": username,
        "threads": threads,
        "status": status,
        "create_time": create_time,
        "uptime_seconds": int(time.time() - create_time) if create_time else None,
        "rss": int(memory.rss) if memory else None,
        "memory_percent": memory_percent,
        "cpu_percent": cpu_percent,
        "elevated": process_elevated(pid),
        "protected": reason is not None,
        "protected_reason": reason,
        "suspicious": is_suspicious_executable(exe),
        "error": None,
    }


def file_signature(path: str) -> dict:
    """Empresa, descrição e assinatura Authenticode de um arquivo (leitura)."""
    path = os.path.abspath(str(path or ""))
    if not os.path.isfile(path):
        raise OSError("O arquivo não existe mais.")
    quoted = path.replace("'", "''")
    script = (
        f"$item = Get-Item -LiteralPath '{quoted}' -ErrorAction Stop; "
        "$sig = Get-AuthenticodeSignature -LiteralPath $item.FullName -ErrorAction SilentlyContinue; "
        "[pscustomobject]@{ company = $item.VersionInfo.CompanyName; product = $item.VersionInfo.ProductName; "
        "description = $item.VersionInfo.FileDescription; version = $item.VersionInfo.FileVersion; "
        "signature = $(if ($sig) { [string]$sig.Status } else { 'Desconhecida' }); "
        "signer = $(if ($sig -and $sig.SignerCertificate) { $sig.SignerCertificate.Subject } else { '' }) } | "
        "ConvertTo-Json -Compress"
    )
    data = _powershell_json(script, timeout=30) or {}
    if not isinstance(data, dict):
        data = {}
    return {
        "path": path,
        "company": data.get("company") or "",
        "product": data.get("product") or "",
        "description": data.get("description") or "",
        "version": data.get("version") or "",
        "signature": data.get("signature") or "Desconhecida",
        "signer": data.get("signer") or "",
        "error": None,
    }


def open_file_location(path: str) -> str:
    """Abre o Explorador com o arquivo selecionado (ou a pasta dele)."""
    if not IS_WINDOWS:
        raise OSError("Disponível apenas no Windows.")
    path = os.path.abspath(str(path or ""))
    if os.path.isfile(path):
        subprocess.Popen(
            ["explorer.exe", f"/select,{path}"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=_CREATE_NO_WINDOW,
        )
        return f"Explorador aberto em: {path}"
    folder = os.path.dirname(path)
    if folder and os.path.isdir(folder):
        _shell_open(folder)
        return f"Pasta aberta: {folder}"
    raise OSError("O arquivo e a pasta não existem mais.")


def free_process_working_set(pid: int) -> dict:
    """EmptyWorkingSet apenas para um PID, respeitando a lista negra."""
    if not IS_WINDOWS:
        raise OSError("A liberação de RAM só está disponível no Windows.")
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return {"ok": False, "message": "PID inválido."}
    try:
        proc = psutil.Process(pid)
        name = proc.name()
    except psutil.NoSuchProcess:
        return {"ok": False, "message": f"O processo {pid} já não existe."}
    except psutil.AccessDenied:
        return {"ok": False, "message": f"Sem acesso ao processo {pid}."}
    reason = terminate_block_reason(name, pid)
    if reason:
        return {"ok": False, "message": f"Recusado: {reason}."}
    kernel32 = _kernel32()
    handle = kernel32.OpenProcess(0x0100 | 0x0400, False, pid)
    if not handle:
        return {"ok": False, "message": f"Sem acesso ao processo '{name}' (PID {pid})."}
    try:
        rss_before = _safe(proc.memory_info)
        rss_before = int(rss_before.rss) if rss_before else 0
        success = bool(_psapi().EmptyWorkingSet(handle))
        rss_after = _safe(proc.memory_info)
        rss_after = int(rss_after.rss) if rss_after else 0
    finally:
        kernel32.CloseHandle(handle)
    if not success:
        return {"ok": False, "message": f"O Windows recusou otimizar '{name}'."}
    freed = max(0, rss_before - rss_after)
    return {
        "ok": True,
        "message": f"Working set de '{name}' reduzido em {format_bytes(freed)}.",
        "freed_bytes": freed,
    }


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
