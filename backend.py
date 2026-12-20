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

import base64
import ctypes
import fnmatch
import hashlib
import json
import multiprocessing
import os
import platform
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections import deque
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


def free_working_sets(protected_pids: set[int] | None = None) -> dict:
    """Chama EmptyWorkingSet nos processos acessíveis e mede o ganho.

    A operação é segura (o sistema recarrega as páginas quando precisar),
    mas sem privilégio de administrador só os processos do próprio
    usuário podem ser otimizados. ``protected_pids`` ficam de fora
    (ex.: o app em primeiro plano).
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
        if protected_pids and pid in protected_pids:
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


def _enable_privilege(name: str) -> bool:
    """Habilita um privilégio no token do processo atual (ex.: para admin)."""
    try:
        from ctypes import wintypes

        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32 = _kernel32()

        class LUID(ctypes.Structure):
            _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", ctypes.c_long)]

        class LUID_AND_ATTRIBUTES(ctypes.Structure):
            _fields_ = [("Luid", LUID), ("Attributes", wintypes.DWORD)]

        class TOKEN_PRIVILEGES(ctypes.Structure):
            _fields_ = [("PrivilegeCount", wintypes.DWORD),
                        ("Privileges", LUID_AND_ATTRIBUTES * 1)]

        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(
            kernel32.GetCurrentProcess(), 0x0020 | 0x0008, ctypes.byref(token)
        ):
            return False
        try:
            luid = LUID()
            if not advapi32.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
                return False
            privileges = TOKEN_PRIVILEGES()
            privileges.PrivilegeCount = 1
            privileges.Privileges[0].Luid = luid
            privileges.Privileges[0].Attributes = 0x0002  # SE_PRIVILEGE_ENABLED
            if not advapi32.AdjustTokenPrivileges(
                token, False, ctypes.byref(privileges), 0, None, None
            ):
                return False
            return ctypes.get_last_error() == 0
        finally:
            kernel32.CloseHandle(token)
    except Exception:
        return False


def purge_standby_list() -> dict:
    """Esvazia a lista standby do Windows (páginas em espera). Requer admin."""
    if not IS_WINDOWS:
        raise OSError("A limpeza da lista standby só está disponível no Windows.")
    if not is_admin():
        return {
            "ok": False,
            "admin": False,
            "message": "Precisa de administrador para esvaziar a lista standby.",
        }
    _enable_privilege("SeProfileSingleProcessPrivilege")
    available_before = psutil.virtual_memory().available
    ntdll = ctypes.WinDLL("ntdll")
    command = ctypes.c_int(4)  # MemoryPurgeStandbyList
    status = ntdll.NtSetSystemInformation(
        80, ctypes.byref(command), ctypes.sizeof(command)  # SystemMemoryListInformation
    )
    available_after = psutil.virtual_memory().available
    ok = status == 0
    return {
        "ok": ok,
        "admin": True,
        "available_before": available_before,
        "available_after": available_after,
        "available_delta_bytes": available_after - available_before,
        "message": (
            "Lista standby esvaziada."
            if ok
            else f"O Windows recusou a operação (status 0x{status & 0xffffffff:08x})."
        ),
    }


def clear_system_file_cache() -> dict:
    """Limpa o cache de arquivos do sistema. Requer admin."""
    if not IS_WINDOWS:
        raise OSError("A limpeza do cache de arquivos só está disponível no Windows.")
    if not is_admin():
        return {
            "ok": False,
            "admin": False,
            "message": "Precisa de administrador para limpar o cache de arquivos.",
        }
    _enable_privilege("SeIncreaseQuotaPrivilege")
    available_before = psutil.virtual_memory().available
    kernel32 = _kernel32()
    kernel32.SetSystemFileCacheSize.argtypes = [
        ctypes.c_size_t,
        ctypes.c_size_t,
        ctypes.c_ulong,
    ]
    ok = bool(
        kernel32.SetSystemFileCacheSize(
            ctypes.c_size_t(-1), ctypes.c_size_t(-1), 0
        )
    )
    available_after = psutil.virtual_memory().available
    return {
        "ok": ok,
        "admin": True,
        "available_before": available_before,
        "available_after": available_after,
        "available_delta_bytes": available_after - available_before,
        "message": (
            "Cache de arquivos do sistema limpo."
            if ok
            else "Não foi possível limpar o cache de arquivos."
        ),
    }


# ---------------------------------------------------------------------------
# Perfis de RAM
# ---------------------------------------------------------------------------
RAM_PROFILES = {
    "equilibrado": {
        "label": "Equilibrado",
        "description": "Só reduz o working set dos processos acessíveis. "
                       "O mais seguro para o dia a dia.",
        "purge_standby": False,
        "clear_cache": False,
        "high_performance": False,
        "protect_foreground": False,
    },
    "economia": {
        "label": "Economia de memória",
        "description": "Working set + lista standby + cache de arquivos "
                       "(exige admin). Mais agressivo: apps podem demorar "
                       "um pouco mais para reabrir.",
        "purge_standby": True,
        "clear_cache": True,
        "high_performance": False,
        "protect_foreground": False,
    },
    "jogos": {
        "label": "Jogos",
        "description": "Reduz o working set dos outros processos e ativa o "
                       "plano de energia de alto desempenho, mantendo o "
                       "cache de arquivos para os assets do jogo.",
        "purge_standby": False,
        "clear_cache": False,
        "high_performance": True,
        "protect_foreground": True,
    },
    "multitarefa": {
        "label": "Multitarefa",
        "description": "Reduz o working set sem tocar no processo em "
                       "primeiro plano (o app que você está usando).",
        "purge_standby": False,
        "clear_cache": False,
        "high_performance": False,
        "protect_foreground": True,
    },
}


def foreground_pid() -> int | None:
    """PID da janela em primeiro plano (None quando não há)."""
    if not IS_WINDOWS:
        return None
    try:
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value) or None
    except Exception:
        return None


def apply_ram_profile(name: str) -> dict:
    """Aplica um perfil de RAM combinando operações seguras e mensuráveis."""
    profile = RAM_PROFILES.get(name)
    if profile is None:
        raise ValueError(
            f"Perfil de memória desconhecido: {name!r}. "
            f"Opções: {', '.join(RAM_PROFILES)}."
        )
    vm_before = psutil.virtual_memory()
    steps: list[str] = []
    protected: set[int] = set()
    if profile["protect_foreground"]:
        pid = foreground_pid()
        if pid:
            protected.add(pid)
    trimmed = free_working_sets(protected_pids=protected or None)
    steps.append(
        f"Working set: {format_bytes(trimmed['working_set_bytes'])} reduzidos "
        f"em {trimmed['optimized']} processo(s)."
    )
    if profile["purge_standby"]:
        steps.append(purge_standby_list().get("message") or "")
    if profile["clear_cache"]:
        steps.append(clear_system_file_cache().get("message") or "")
    if profile["high_performance"]:
        try:
            plan = set_power_plan("SCHEME_MIN")
            steps.append(plan.get("message") or "Plano de energia: alto desempenho.")
        except OSError as exc:
            steps.append(f"Plano de energia não alterado: {exc}")
    vm_after = psutil.virtual_memory()
    return {
        "ok": True,
        "profile": name,
        "label": profile["label"],
        "description": profile["description"],
        "message": (
            f"Perfil {profile['label']} aplicado: "
            f"{format_bytes(vm_before.available)} → "
            f"{format_bytes(vm_after.available)} disponíveis."
        ),
        "available_before": vm_before.available,
        "available_after": vm_after.available,
        "percent_before": vm_before.percent,
        "percent_after": vm_after.percent,
        "working_set_bytes": trimmed["working_set_bytes"],
        "optimized": trimmed["optimized"],
        "steps": [step for step in steps if step],
        "admin": is_admin(),
    }


# ---------------------------------------------------------------------------
# Modo jogo: detecção do jogo em primeiro plano e sessão de monitoramento
# ---------------------------------------------------------------------------
_NON_GAME_PROCESSES = {
    "explorer.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe",
    "opera gx.exe", "brave.exe", "code.exe", "opencode.exe",
    "opencode-desktop.exe", "msedgewebview2.exe", "python.exe",
    "pythonw.exe", "powershell.exe", "cmd.exe", "windowsterminal.exe",
    "open.exe", "openoptimizer.exe", "discord.exe", "spotify.exe",
    "notepad.exe", "laren.exe", "steam.exe", "steamwebhelper.exe",
    "epicgameslauncher.exe", "eadesktop.exe", "hydra neo.exe",
    "searchhost.exe", "startmenuexperiencehost.exe",
    "applicationframehost.exe", "systemsettings.exe",
}

_GAME_SESSION: dict = {"active": False, "name": None, "started": None,
                       "cpu": [], "ram": []}


def _is_game_process(name: str, exe: str | None) -> bool:
    """Heurística honesta de "é um jogo": janela do usuário fora do sistema."""
    lowered = (name or "").lower()
    if not lowered or lowered in _NON_GAME_PROCESSES:
        return False
    if exe:
        system_root = (os.environ.get("SystemRoot") or r"C:\Windows").lower()
        if exe.lower().startswith(system_root):
            return False
    return True


def gaming_status() -> dict:
    """Jogo em primeiro plano (heurística) + métricas ao vivo.

    Também amostra a sessão ativa, se houver (CPU/RAM).
    """
    pid = foreground_pid()
    game = None
    if pid:
        try:
            proc = psutil.Process(pid)
            name = proc.name()
            exe = _safe(lambda: proc.exe())
            if _is_game_process(name, exe):
                game = {"pid": pid, "name": name, "exe": exe}
        except psutil.Error:
            game = None
    cpu = float(psutil.cpu_percent(interval=0.2))
    ram = float(psutil.virtual_memory().percent)
    if _GAME_SESSION["active"]:
        _GAME_SESSION["cpu"].append(cpu)
        _GAME_SESSION["ram"].append(ram)
        _GAME_SESSION["cpu"] = _GAME_SESSION["cpu"][-600:]
        _GAME_SESSION["ram"] = _GAME_SESSION["ram"][-600:]
    return {
        "game": game,
        "detected": game is not None,
        "cpu_percent": cpu,
        "ram_percent": ram,
        "session_active": _GAME_SESSION["active"],
        "session_samples": len(_GAME_SESSION["cpu"]),
        "timestamp": time.time(),
        "error": None,
    }


def gaming_session(action: str) -> dict:
    """Inicia/encerra a sessão de monitoramento e devolve o relatório."""
    global _GAME_SESSION
    action = str(action or "status").lower()
    if action == "start":
        pid = foreground_pid()
        name = None
        if pid:
            try:
                name = psutil.Process(pid).name()
            except psutil.Error:
                name = None
        _GAME_SESSION = {"active": True, "name": name or "jogo",
                         "started": time.time(), "cpu": [], "ram": []}
        return {"ok": True, "active": True, "name": _GAME_SESSION["name"],
                "message": f"Monitorando: {_GAME_SESSION['name']}. Jogue e depois pare para ver o relatório."}
    if action == "stop":
        session = _GAME_SESSION
        _GAME_SESSION = {"active": False, "name": None, "started": None,
                         "cpu": [], "ram": []}
        if not session["active"]:
            return {"ok": False, "active": False,
                    "message": "Nenhuma sessão ativa para encerrar."}
        cpu = session["cpu"] or [0.0]
        ram = session["ram"] or [0.0]
        duration = int(time.time() - (session["started"] or time.time()))
        cpu_avg = sum(cpu) / len(cpu)
        ram_avg = sum(ram) / len(ram)
        return {
            "ok": True,
            "active": False,
            "name": session["name"],
            "duration_seconds": duration,
            "samples": len(session["cpu"]),
            "cpu_avg": round(cpu_avg, 1),
            "cpu_max": round(max(cpu), 1),
            "ram_avg": round(ram_avg, 1),
            "ram_max": round(max(ram), 1),
            "message": (
                f"Sessão de {session['name']}: {duration}s, {len(session['cpu'])} amostra(s) - "
                f"CPU média {cpu_avg:.0f}% (máx {max(cpu):.0f}%), "
                f"RAM média {ram_avg:.0f}% (máx {max(ram):.0f}%)."
            ),
        }
    return {"ok": True, "active": _GAME_SESSION["active"],
            "name": _GAME_SESSION["name"], "samples": len(_GAME_SESSION["cpu"])}


# ---------------------------------------------------------------------------
# Perfis por jogo (presets salvos por executável)
# ---------------------------------------------------------------------------
GAME_PROFILE_PRESETS = {
    "turbo": "Turbo (RAM + energia + Game Mode)",
    "monitor": "Só monitorar (nada é alterado)",
    "priority": "Alta prioridade para o jogo",
}


def game_profiles_path() -> Path:
    return settings_path().parent / "game_profiles.json"


def _load_game_profiles() -> dict:
    try:
        data = json.loads(game_profiles_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_game_profiles(data: dict) -> None:
    path = game_profiles_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def game_profiles() -> dict:
    """Perfis salvos por jogo (exe em minúsculas → preset) e o jogo aberto."""
    profiles = _load_game_profiles()
    status = gaming_status()
    return {
        "profiles": [
            {"exe": exe, "preset": preset,
             "label": GAME_PROFILE_PRESETS.get(preset, preset)}
            for exe, preset in sorted(profiles.items())
        ],
        "presets": [{"id": key, "label": label}
                    for key, label in GAME_PROFILE_PRESETS.items()],
        "current": status.get("game"),
    }


def save_game_profile(exe: str, preset: str) -> dict:
    """Salva um preset para um executável (usa o jogo aberto se vazio)."""
    exe = str(exe or "").strip().lower()
    if not exe:
        game = gaming_status().get("game") or {}
        exe = str(game.get("name") or "").lower()
    if not exe:
        raise ValueError("Nenhum jogo detectado: abra o jogo ou informe o executável.")
    if preset not in GAME_PROFILE_PRESETS:
        raise ValueError(f"Preset desconhecido: {preset!r}.")
    profiles = _load_game_profiles()
    profiles[exe] = preset
    _save_game_profiles(profiles)
    return {"ok": True,
            "message": f"Perfil '{GAME_PROFILE_PRESETS[preset]}' salvo para {exe}."}


def apply_game_profile(exe: str | None = None) -> dict:
    """Aplica o perfil salvo para o jogo aberto (ou para o exe informado)."""
    exe = str(exe or "").strip().lower()
    game = gaming_status().get("game") or {}
    exe = exe or str(game.get("name") or "").lower()
    if not exe:
        raise ValueError("Nenhum jogo detectado em primeiro plano.")
    preset = _load_game_profiles().get(exe)
    if not preset:
        raise ValueError(f"Não há perfil salvo para {exe}.")
    steps: list[str] = []
    if preset == "monitor":
        steps.append("Só monitorar: nada foi alterado.")
    elif preset == "turbo":
        trimmed = free_working_sets()
        steps.append(f"RAM: {format_bytes(trimmed['working_set_bytes'])} "
                     f"reduzidos em {trimmed['optimized']} processo(s).")
        try:
            plan = set_power_plan("SCHEME_MIN")
            steps.append(plan.get("message") or "Energia: alto desempenho.")
        except OSError as exc:
            steps.append(f"Energia não alterada: {exc}")
        mode = set_game_mode(True)
        steps.append(mode.get("message") or "Game Mode ligado.")
    elif preset == "priority":
        pid = game.get("pid")
        if pid:
            result = set_process_priority(int(pid), "high")
            steps.append(result.get("message") or f"Prioridade alta no PID {pid}.")
        else:
            steps.append("Jogo não detectado: prioridade não aplicada.")
    return {
        "ok": True,
        "exe": exe,
        "preset": preset,
        "steps": steps,
        "message": f"Perfil aplicado: {GAME_PROFILE_PRESETS.get(preset, preset)}.",
    }


# ---------------------------------------------------------------------------
# Armazenamento: saúde dos discos físicos e maiores pastas (somente leitura)
# ---------------------------------------------------------------------------
def storage_health() -> dict:
    """Saúde e tipo dos discos físicos (SMART quando o Windows expõe)."""
    script = (
        "$disks = @(Get-PhysicalDisk -ErrorAction SilentlyContinue | ForEach-Object { "
        "$r = $_ | Get-StorageReliabilityCounter -ErrorAction SilentlyContinue; "
        "[pscustomobject]@{ friendly = $_.FriendlyName; media = [string]$_.MediaType; "
        "bus = [string]$_.BusType; size = [double]$_.Size; health = [string]$_.HealthStatus; "
        "temperature = $r.Temperature; powerOnHours = $r.PowerOnHours; "
        "readErrors = $r.ReadErrorsTotal; writeErrors = $r.WriteErrorsTotal; wear = $r.Wear } }); "
        "$disks | ConvertTo-Json -Compress"
    )
    try:
        data = _powershell_json(script, timeout=60) or []
    except OSError as exc:
        return {"disks": [], "error": str(exc)}
    if isinstance(data, dict):
        data = [data]
    disks = []
    for raw in data if isinstance(data, list) else []:
        if not isinstance(raw, dict):
            continue
        disks.append({
            "name": raw.get("friendly"),
            "media": raw.get("media"),
            "bus": raw.get("bus"),
            "size": int(raw.get("size") or 0),
            "health": raw.get("health"),
            "temperature": raw.get("temperature"),
            "power_on_hours": raw.get("powerOnHours"),
            "read_errors": raw.get("readErrors"),
            "write_errors": raw.get("writeErrors"),
            "wear": raw.get("wear"),
        })
    return {"disks": disks, "error": None}


def largest_folders(root: str | None = None, limit: int = 6,
                    budget_seconds: float = 8.0) -> dict:
    """Maiores subpastas de um diretório, com orçamento de tempo.

    Padrão: %LOCALAPPDATA% (dados de apps) - nunca documentos pessoais.
    Somente leitura: nada é apagado.
    """
    root_path = Path(root or os.environ.get("LOCALAPPDATA") or "")
    deadline = time.monotonic() + max(1.0, float(budget_seconds))
    try:
        children = [child for child in root_path.iterdir() if child.is_dir()]
    except OSError:
        return {"root": str(root_path), "items": [], "partial": False}
    entries = []
    partial = False
    for child in children:
        if time.monotonic() > deadline:
            partial = True
            break
        try:
            if child.is_symlink():
                continue
        except OSError:
            continue
        size, files = dir_size(str(child), deadline=deadline)
        if time.monotonic() > deadline:
            partial = True
        entries.append({"name": child.name, "path": str(child),
                        "size": size, "files": files})
    entries.sort(key=lambda item: item["size"], reverse=True)
    return {"root": str(root_path), "items": entries[:limit],
            "partial": partial}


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
    _track_rss(items)
    return items


# Histórico curto de RSS para detectar crescimento suspeito (possível vazamento).
_RSS_HISTORY: dict[int, list[int]] = {}
_RSS_HISTORY_LEN = 30
_LEAK_GROWTH_BYTES = 200 * 1024 * 1024  # ~200 MB em ~1 min de amostras


def _track_rss(items: list[dict]) -> None:
    alive = set()
    for item in items:
        try:
            pid = int(item["pid"])
            rss = int(item.get("rss") or 0)
        except (KeyError, TypeError, ValueError):
            continue
        alive.add(pid)
        history = _RSS_HISTORY.setdefault(pid, [])
        history.append(rss)
        del history[:-_RSS_HISTORY_LEN]
    for pid in list(_RSS_HISTORY):
        if pid not in alive:
            del _RSS_HISTORY[pid]


def memory_leak_suspects() -> list[dict]:
    """Processos cujo RSS cresceu muito nas últimas amostras.

    É só um aviso heurístico - nunca encerra nada.
    """
    suspects = []
    for pid, history in _RSS_HISTORY.items():
        if len(history) < _RSS_HISTORY_LEN:
            continue
        growth = history[-1] - history[0]
        if growth < _LEAK_GROWTH_BYTES:
            continue
        drops = sum(1 for a, b in zip(history, history[1:]) if b < a)
        try:
            name = psutil.Process(pid).name()
        except psutil.Error:
            name = f"PID {pid}"
        suspects.append({
            "pid": pid,
            "name": name,
            "growth": growth,
            "steady": drops <= 2,
        })
    suspects.sort(key=lambda item: item["growth"], reverse=True)
    return suspects[:5]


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


def dir_size(path: str, deadline: float | None = None) -> tuple[int, int]:
    """Soma o tamanho dos arquivos de uma pasta: (bytes, arquivos).

    Nunca segue symlinks/junctions. ``deadline`` (time.monotonic) limita
    a varredura em pastas gigantes.
    """
    total = 0
    files = 0
    stack = [path]
    while stack:
        if deadline is not None and time.monotonic() > deadline:
            break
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


def _clean_temp_folder(root: str, progress=None,
                       allowed_roots: list[str] | None = None) -> dict:
    """Apaga somente o conteúdo de `root` (uma pasta temporária permitida).

    Nunca segue links/junctions, nunca remove a própria pasta raiz e ignora
    arquivos em uso, sem permissão ou recém-criados. ``allowed_roots`` permite
    reutilizar as mesmas travas para outras pastas (ex.: cache de navegador).
    """
    root = os.path.abspath(root)
    root_real = os.path.realpath(root)
    roots = allowed_roots if allowed_roots is not None else temp_directories()
    allowed = {os.path.normcase(os.path.realpath(path)) for path in roots}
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


def browser_cache_directories() -> list[dict]:
    """Pastas de cache conhecidas dos navegadores (nunca perfis inteiros)."""
    local = Path(os.environ.get("LOCALAPPDATA") or "")
    roaming = Path(os.environ.get("APPDATA") or "")
    found: list[dict] = []

    def add(browser: str, path: Path) -> None:
        try:
            if path.is_dir():
                found.append({"browser": browser, "path": str(path)})
        except OSError:
            pass

    cache_names = ("Cache", "Code Cache", "GPUCache", "DawnCache")
    for browser, base in (
        ("Chrome", local / "Google/Chrome/User Data"),
        ("Edge", local / "Microsoft/Edge/User Data"),
        ("Brave", local / "BraveSoftware/Brave-Browser/User Data"),
        ("Opera GX", roaming / "Opera Software/Opera GX Stable"),
    ):
        try:
            profiles = [entry for entry in base.iterdir() if entry.is_dir()]
        except OSError:
            continue
        for profile in profiles:
            if profile.name != "Default" and not profile.name.startswith("Profile"):
                continue
            for cache_name in cache_names:
                add(browser, profile / cache_name)

    try:
        for profile in (roaming / "Mozilla/Firefox/Profiles").iterdir():
            if profile.is_dir():
                add("Firefox", profile / "cache2")
    except OSError:
        pass
    return found


def browser_cache_overview() -> list[dict]:
    """Tamanho do cache de cada navegador detectado."""
    grouped: dict[str, dict] = {}
    for item in browser_cache_directories():
        size, files = dir_size(item["path"])
        entry = grouped.setdefault(
            item["browser"],
            {"browser": item["browser"], "size": 0, "files": 0, "paths": []},
        )
        entry["size"] += size
        entry["files"] += files
        entry["paths"].append(item["path"])
    return sorted(grouped.values(), key=lambda entry: entry["size"], reverse=True)


def clean_browser_cache(browsers=None, progress=None) -> dict:
    """Limpa só os caches permitidos dos navegadores escolhidos.

    Com ``browsers`` None limpa todos; com lista vazia não limpa nada.
    Usa as mesmas travas do clean_temp: raiz validada, sem seguir links,
    ignorando arquivos em uso ou recém-criados.
    """
    selected = None if browsers is None else {str(browser) for browser in browsers}
    directories = browser_cache_directories()
    allowed = [item["path"] for item in directories]
    aggregate = {"removed_files": 0, "removed_bytes": 0, "ignored": 0,
                 "details": []}
    for item in directories:
        if selected is not None and item["browser"] not in selected:
            continue
        result = _clean_temp_folder(item["path"], progress=progress,
                                    allowed_roots=allowed)
        aggregate["removed_files"] += result["removed_files"]
        aggregate["removed_bytes"] += result["removed_bytes"]
        aggregate["ignored"] += result["ignored"]
        aggregate["details"].append({**result, "browser": item["browser"]})
    return aggregate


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


PING_TARGETS = (
    ("Cloudflare", "1.1.1.1"),
    ("Google", "8.8.8.8"),
    ("Quad9", "9.9.9.9"),
    ("OpenDNS", "208.67.222.222"),
)


def ping_stats(samples: int = 3, timeout: float = 0.8) -> dict:
    """Ping TCP multi-alvo (porta 53): média, mínima, máxima e jitter.

    Usa o mesmo método do ping_latency (conexão TCP cronometrada), agora
    repetido em vários alvos públicos. Levanta OSError se nada responder.
    """
    samples = max(1, min(int(samples or 3), 5))
    targets: list[dict] = []
    everything: list[float] = []
    deltas: list[float] = []
    for name, host in PING_TARGETS:
        values: list[float] = []
        for _ in range(samples):
            start = time.perf_counter()
            try:
                with socket.create_connection((host, 53), timeout=timeout):
                    values.append((time.perf_counter() - start) * 1000.0)
            except OSError:
                continue
        if not values:
            continue
        for index in range(1, len(values)):
            deltas.append(abs(values[index] - values[index - 1]))
        everything.extend(values)
        targets.append(
            {
                "name": name,
                "host": host,
                "avg_ms": round(sum(values) / len(values), 1),
                "min_ms": round(min(values), 1),
                "max_ms": round(max(values), 1),
            }
        )
    if not everything:
        raise OSError("Sem conexão: nenhum alvo respondeu.")
    return {
        "targets": targets,
        "samples": len(everything),
        "avg_ms": round(sum(everything) / len(everything), 1),
        "min_ms": round(min(everything), 1),
        "max_ms": round(max(everything), 1),
        "jitter_ms": round(sum(deltas) / len(deltas), 1) if deltas else 0.0,
    }


_PING_HISTORY: list[dict] = []


def packet_loss_test(target: str = "8.8.8.8", count: int = 10) -> dict:
    """Perda de pacotes e jitter via ping do sistema (ICMP).

    Tolera bloqueio de ICMP: devolve ``ok=False`` com o motivo real em
    ``error`` em vez de inventar números.
    """
    target = str(target or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9.\-]+", target) or len(target) > 253:
        raise ValueError(f"Alvo inválido: {target!r}")
    count = max(4, min(int(count or 10), 20))
    try:
        result = _run_hidden(
            ["ping", "-n", str(count), "-w", "1000", target],
            timeout=count * 2 + 10,
        )
    except OSError as exc:
        raise OSError(f"Não foi possível executar o ping: {exc}") from exc
    text = _decode_output(result.stdout) + "\n" + _decode_output(result.stderr)

    sent = received = lost = None
    match = re.search(
        r"(?:Enviados|Sent)\s*=\s*(\d+)[^\d]+(?:Recebidos|Received)\s*=\s*(\d+)"
        r"[^\d]+(?:Perdidos|Lost)\s*=\s*(\d+)",
        text,
    )
    if match:
        sent, received, lost = (int(value) for value in match.groups())

    times = [
        float(value.replace(",", "."))
        for value in re.findall(r"(?:tempo|time)[=<]([\d,\.]+)\s*ms", text,
                               re.IGNORECASE)
    ]

    if sent is None:
        return {
            "ok": False,
            "target": target,
            "error": "O ping não respondeu - o ICMP pode estar bloqueado "
                     "nesta rede ou no alvo.",
            "packet_loss": None,
            "jitter": None,
            "samples": [],
        }

    packet_loss = round(lost / sent * 100, 1) if sent else None
    jitter = None
    if len(times) >= 2:
        diffs = [abs(b - a) for a, b in zip(times, times[1:])]
        jitter = round(sum(diffs) / len(diffs), 1)
    entry = {
        "ok": True,
        "target": target,
        "sent": sent,
        "received": received,
        "lost": lost,
        "packet_loss": packet_loss,
        "min_ms": round(min(times), 1) if times else None,
        "max_ms": round(max(times), 1) if times else None,
        "avg_ms": round(sum(times) / len(times), 1) if times else None,
        "jitter": jitter,
        "samples": [round(value, 1) for value in times[:20]],
        "error": None,
    }
    _PING_HISTORY.append({
        key: entry[key]
        for key in ("target", "packet_loss", "jitter", "avg_ms", "min_ms", "max_ms")
    })
    del _PING_HISTORY[:-10]
    return entry


def ping_history() -> list[dict]:
    """Últimos testes de rede, do mais recente para o mais antigo."""
    return list(reversed(_PING_HISTORY))


def network_recommendations(result: dict) -> list[str]:
    """Dicas honestas a partir de um teste - nada de prometer ping menor."""
    result = result if isinstance(result, dict) else {}
    if result.get("error"):
        return [
            "Sem resposta: o ICMP pode estar bloqueado aqui. Tente outro "
            "alvo ou confira a conexão no navegador."
        ]
    tips: list[str] = []
    loss = result.get("packet_loss")
    jitter = result.get("jitter")
    avg = result.get("avg_ms")
    if isinstance(loss, (int, float)) and loss > 0:
        tips.append(
            f"Perda de {loss}%: Wi-Fi instável ou rota congestionada - "
            "prefira cabo e reinicie o roteador."
        )
    if isinstance(jitter, (int, float)) and jitter > 30:
        tips.append(
            f"Jitter alto ({jitter} ms): pode travar jogos e chamadas "
            "mesmo com ping médio bom."
        )
    if isinstance(avg, (int, float)) and avg > 100:
        tips.append(
            "Ping médio alto: servidor distante ou rede carregada - "
            "teste outro alvo para comparar."
        )
    if not tips:
        tips.append("Rede saudável neste alvo: sem perda e jitter baixo.")
    return tips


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


_DNS_TEST_SERVERS = (
    ("Cloudflare", "1.1.1.1"),
    ("Google", "8.8.8.8"),
    ("Quad9", "9.9.9.9"),
    ("OpenDNS", "208.67.222.222"),
)


def _dns_query_ms(server: str, domain: str = "www.microsoft.com", timeout: float = 1.0) -> float | None:
    """Tempo (ms) de uma consulta A via UDP direto ao servidor DNS.

    Pacote DNS mínimo montado à mão (sem dependências externas). Retorna None
    quando o servidor não responde dentro do tempo limite.
    """
    transaction = os.urandom(2)
    header = transaction + b"\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00"
    qname = (
        b"".join(bytes([len(part)]) + part.encode("ascii") for part in domain.split(".") if part)
        + b"\x00"
    )
    packet = header + qname + b"\x00\x01\x00\x01"  # QTYPE A, QCLASS IN
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(timeout)
        start = time.perf_counter()
        sock.sendto(packet, (server, 53))
        data, _address = sock.recvfrom(512)
        elapsed = (time.perf_counter() - start) * 1000.0
        if len(data) < 12 or data[:2] != transaction:
            return None
        return elapsed
    except OSError:
        return None
    finally:
        sock.close()


def dns_benchmark(samples: int = 2) -> dict:
    """Compara a latência de resolução dos DNS públicos mais usados."""
    samples = max(1, min(int(samples or 2), 3))
    items: list[dict] = []
    for name, server in _DNS_TEST_SERVERS:
        values: list[float] = []
        for _ in range(samples):
            value = _dns_query_ms(server)
            if value is not None:
                values.append(value)
        items.append(
            {
                "name": name,
                "server": server,
                "ms": round(min(values), 1) if values else None,
            }
        )
    reachable = sorted((item for item in items if item["ms"] is not None), key=lambda item: item["ms"])
    return {"items": items, "fastest": reachable[0] if reachable else None}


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


def _blacklist_reason(name: str | None) -> str | None:
    lowered = (name or "").lower()
    for protected in PROTECTED_PROCESS_NAMES:
        if protected in lowered:
            return f"'{name}' está na lista negra de proteção"
    return None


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
    return _blacklist_reason(name)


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


def launch_program(args: list[str]) -> str:
    """Abre um programa do Windows (ex.: applet do Painel de Controle)."""
    if not IS_WINDOWS:
        raise OSError("Disponível apenas no Windows.")
    subprocess.Popen(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=_CREATE_NO_WINDOW,
    )
    return "Programa do Windows aberto."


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
    "visual_quality": "auto",
    "text_scale": "normal",
    "virustotal_api_key": "",
    "power_backup_guid": "",
    "hydra_db_path": "",
    "mullvad_connect_on_start": False,
    "performance_mode": False,
    "mascot_show": True,
    "mascot_explain": True,
    "game_fps": False,
    "ollama_url": "",
    "ollama_model": "",
    "ct_debloat_checklist": [],
    "accent_custom": "#e11d48",
    "text_color": "",
    "mascot_x": -1,
    "mascot_y": -1,
}
ACCENT_OPTIONS = (
    "vermelho",
    "azul",
    "verde",
    "roxo",
    "rosa",
    "laranja",
    "amarelo",
    "ciano",
    "teal",
    "personalizado",
)
REFRESH_OPTIONS = (1, 2, 5)
DENSITY_OPTIONS = ("confortavel", "compacto")
GLASS_OPTIONS = ("leve", "forte", "ultra")
QUALITY_OPTIONS = ("auto", "ultra", "equilibrado", "leve", "minimo")
TEXT_SCALE_OPTIONS = ("normal", "grande", "maior")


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
    for flag in (
        "confirm_destructive",
        "show_ping",
        "mullvad_connect_on_start",
        "performance_mode",
        "mascot_show",
        "mascot_explain",
        "game_fps",
    ):
        if flag in raw:
            data[flag] = bool(raw[flag])
    if raw.get("density") in DENSITY_OPTIONS:
        data["density"] = raw["density"]
    if raw.get("glass") in GLASS_OPTIONS:
        data["glass"] = raw["glass"]
    if raw.get("visual_quality") in QUALITY_OPTIONS:
        data["visual_quality"] = raw["visual_quality"]
    if raw.get("text_scale") in TEXT_SCALE_OPTIONS:
        data["text_scale"] = raw["text_scale"]
    for text_key, text_limit in (
        ("virustotal_api_key", 200),
        ("power_backup_guid", 64),
        ("hydra_db_path", 500),
        ("ollama_url", 200),
        ("ollama_model", 100),
        ("accent_custom", 7),
        ("text_color", 7),
    ):
        value = raw.get(text_key)
        if isinstance(value, str):
            data[text_key] = value.strip()[:text_limit]
    checklist = raw.get("ct_debloat_checklist")
    if isinstance(checklist, list):
        cleaned: list[str] = []
        for item in checklist[:50]:
            key = str(item)[:80]
            if key and key not in cleaned:
                cleaned.append(key)
        data["ct_debloat_checklist"] = cleaned
    for key in ("mascot_x", "mascot_y"):
        try:
            value = int(raw.get(key))
        except (TypeError, ValueError):
            value = -1
        data[key] = value if 0 <= value <= 20000 else -1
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
        "Open - Relatório de diagnóstico",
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
    name = f"Open-relatorio-{datetime.now().strftime('%Y%m%d-%H%M%S')}.txt"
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


# ---------------------------------------------------------------------------
# Boost do sistema: efeitos visuais do Windows com backup reversível
# ---------------------------------------------------------------------------
# Só estas três chaves são alteradas (todas em HKCU, reversíveis):
# - VisualFXSetting: 2 = "Ajustar para obter melhor desempenho";
# - MinAnimate: animações de minimizar/maximizar desligadas;
# - EnableAeroPeek: espiada da área de trabalho (Aero Peek) desligada.
BOOST_VISUAL_VALUES = (
    (
        r"Software\Microsoft\Windows\CurrentVersion\Explorer\VisualEffects",
        "VisualFXSetting",
        "dword",
        2,
    ),
    (r"Control Panel\Desktop\WindowMetrics", "MinAnimate", "sz", "0"),
    (r"Software\Microsoft\Windows\DWM", "EnableAeroPeek", "dword", 0),
)


def boost_backup_path() -> Path:
    return settings_path().parent / "boost_backup.json"


def _load_boost_backup() -> dict | None:
    try:
        data = json.loads(boost_backup_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _save_boost_backup(data: dict) -> None:
    path = boost_backup_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def _reg_read(hive, subkey: str, name: str) -> dict:
    winreg = _winreg()
    try:
        with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ) as key:
            value, kind = winreg.QueryValueEx(key, name)
            if not isinstance(value, (int, str)):
                value = str(value)
            return {"exists": True, "type": int(kind), "value": value}
    except OSError:
        return {"exists": False, "type": None, "value": None}


def _reg_write(hive, subkey: str, name: str, kind: int, value) -> None:
    winreg = _winreg()
    with winreg.CreateKeyEx(hive, subkey, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, name, 0, kind, value)


# ---------------------------------------------------------------------------
# Privacidade: ajustes reversíveis com backup
# ---------------------------------------------------------------------------
PRIVACY_BACKUP_PATH = settings_path().parent / "privacy_backup.json"

PRIVACY_TWEAKS = (
    {
        "id": "background_apps",
        "name": "Apps em segundo plano",
        "description": "Impede que apps da Store continuem rodando em segundo plano.",
        "values": [
            {"subkey": r"Software\Microsoft\Windows\CurrentVersion\BackgroundAccessApplications",
             "name": "GlobalUserDisabled", "off": 1, "on": 0},
        ],
    },
    {
        "id": "ads_id",
        "name": "ID de publicidade",
        "description": "Desliga o identificador usado para anúncios personalizados.",
        "values": [
            {"subkey": r"Software\Microsoft\Windows\CurrentVersion\AdvertisingInfo",
             "name": "Enabled", "off": 0, "on": 1},
        ],
    },
    {
        "id": "tips",
        "name": "Dicas e sugestões do Windows",
        "description": "Desliga anúncios e sugestões dentro do Windows.",
        "values": [
            {"subkey": r"Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager",
             "name": "SubscribedContent-338389Enabled", "off": 0, "on": 1},
            {"subkey": r"Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager",
             "name": "SystemPaneSuggestionsEnabled", "off": 0, "on": 1},
        ],
    },
    {
        "id": "activity",
        "name": "Histórico de atividades",
        "description": "Para de registrar o que você abriu para o Timeline.",
        "values": [
            {"subkey": r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced",
             "name": "Start_TrackDocs", "off": 0, "on": 1},
        ],
    },
)


def _load_privacy_backup() -> dict:
    try:
        return json.loads(PRIVACY_BACKUP_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_privacy_backup(data: dict) -> None:
    PRIVACY_BACKUP_PATH.parent.mkdir(parents=True, exist_ok=True)
    PRIVACY_BACKUP_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _privacy_tweak(tweak_id: str) -> dict:
    tweak = next((item for item in PRIVACY_TWEAKS if item["id"] == tweak_id), None)
    if tweak is None:
        raise ValueError(f"Ajuste de privacidade desconhecido: {tweak_id!r}")
    return tweak


def privacy_status() -> list[dict]:
    """Estado de cada ajuste de privacidade (somente leitura)."""
    winreg = _winreg()
    backup = _load_privacy_backup()
    items = []
    for tweak in PRIVACY_TWEAKS:
        states = []
        for value in tweak["values"]:
            current = _reg_read(winreg.HKEY_CURRENT_USER, value["subkey"],
                                value["name"])
            if not current["exists"]:
                states.append(False)  # sem valor = padrão do Windows (ligado)
            else:
                states.append(int(current["value"] or 0) == int(value["off"]))
        items.append({
            "id": tweak["id"],
            "name": tweak["name"],
            "description": tweak["description"],
            "disabled": all(states),
            "backed_up": tweak["id"] in backup,
        })
    return items


def privacy_apply(tweak_id: str) -> dict:
    """Aplica um ajuste de privacidade guardando os valores anteriores."""
    tweak = _privacy_tweak(tweak_id)
    winreg = _winreg()
    backup = _load_privacy_backup()
    if tweak_id not in backup:
        saved = []
        for value in tweak["values"]:
            current = _reg_read(winreg.HKEY_CURRENT_USER, value["subkey"],
                                value["name"])
            saved.append({**value, **current})
        backup[tweak_id] = saved
        _save_privacy_backup(backup)
    for value in tweak["values"]:
        _reg_write(winreg.HKEY_CURRENT_USER, value["subkey"], value["name"],
                   winreg.REG_DWORD, int(value["off"]))
    return {"ok": True, "message": f"{tweak['name']}: desativado.",
            "items": privacy_status()}


def privacy_restore(tweak_id: str) -> dict:
    """Desfaz um ajuste de privacidade usando o backup."""
    tweak = _privacy_tweak(tweak_id)
    backup = _load_privacy_backup()
    saved = backup.get(tweak_id)
    if not saved:
        raise ValueError(f"Não há backup do ajuste: {tweak_id!r}")
    winreg = _winreg()
    for entry in saved:
        if entry.get("exists"):
            _reg_write(winreg.HKEY_CURRENT_USER, entry["subkey"],
                       entry["name"], int(entry.get("type") or winreg.REG_DWORD),
                       entry.get("value"))
        else:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, entry["subkey"],
                                    0, winreg.KEY_SET_VALUE) as key:
                    winreg.DeleteValue(key, entry["name"])
            except OSError:
                pass
    backup.pop(tweak_id, None)
    _save_privacy_backup(backup)
    return {"ok": True,
            "message": f"{tweak['name']}: valores anteriores restaurados.",
            "items": privacy_status()}


def boost_system_status() -> dict:
    """Estado atual dos ajustes do Boost do sistema (somente leitura)."""
    winreg = _winreg()
    visuals = []
    for subkey, name, _kind, _target in BOOST_VISUAL_VALUES:
        current = _reg_read(winreg.HKEY_CURRENT_USER, subkey, name)
        visuals.append({"subkey": subkey, "name": name, **current})
    power = power_plan()
    game_mode = game_mode_status()
    stored = load_settings()
    return {
        "visuals": visuals,
        "power": power,
        "game_mode": game_mode,
        "has_backup": _load_boost_backup() is not None,
        "has_power_backup": bool(stored.get("power_backup_guid")),
        "has_game_mode_backup": bool(game_mode.get("has_backup")),
        "admin": is_admin(),
        "error": None,
    }


def boost_system_apply() -> dict:
    """Aplica o Boost do sistema com backup reversível.

    Efeitos visuais (HKCU), plano Alto desempenho (guardando o anterior em
    settings.json) e Game Mode (guardando o valor anterior).
    """
    winreg = _winreg()
    messages: list[str] = []
    if _load_boost_backup() is None:
        _save_boost_backup(
            {
                "applied_at": datetime.now().isoformat(timespec="seconds"),
                "values": [
                    {
                        "subkey": subkey,
                        "name": name,
                        **_reg_read(winreg.HKEY_CURRENT_USER, subkey, name),
                    }
                    for subkey, name, _kind, _target in BOOST_VISUAL_VALUES
                ],
            }
        )
        messages.append("Efeitos visuais: valores atuais salvos em backup.")
    else:
        messages.append("Efeitos visuais: backup existente mantido (nada é sobrescrito).")
    for subkey, name, kind, target in BOOST_VISUAL_VALUES:
        try:
            _reg_write(
                winreg.HKEY_CURRENT_USER,
                subkey,
                name,
                winreg.REG_DWORD if kind == "dword" else winreg.REG_SZ,
                target,
            )
        except OSError as exc:
            messages.append(f"{name}: falhou ({exc}).")
    plan = power_plan()
    if plan.get("guid") and not load_settings().get("power_backup_guid"):
        save_settings({"power_backup_guid": plan["guid"]})
    change = set_power_plan("SCHEME_MIN")
    messages.append(change.get("message") or "Energia: falhou.")
    mode = game_mode_status()
    if not mode.get("enabled"):
        result = set_game_mode(True)
        messages.append(result.get("message") or "Game Mode atualizado.")
    else:
        messages.append("Game Mode já estava ligado.")
    return {"ok": True, "message": " · ".join(messages), "status": boost_system_status()}


def boost_system_restore() -> dict:
    """Desfaz o Boost do sistema usando os backups salvos."""
    winreg = _winreg()
    messages: list[str] = []
    backup = _load_boost_backup()
    if backup:
        for entry in backup.get("values") or []:
            if not isinstance(entry, dict):
                continue
            subkey = str(entry.get("subkey") or "")
            name = str(entry.get("name") or "")
            if not subkey or not name:
                continue
            try:
                if entry.get("exists") and entry.get("type") is not None:
                    _reg_write(
                        winreg.HKEY_CURRENT_USER,
                        subkey,
                        name,
                        int(entry["type"]),
                        entry.get("value"),
                    )
                else:
                    with winreg.OpenKey(
                        winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE
                    ) as key:
                        winreg.DeleteValue(key, name)
            except OSError:
                continue
        try:
            os.remove(boost_backup_path())
        except OSError:
            pass
        messages.append("Efeitos visuais: valores anteriores restaurados.")
    else:
        messages.append("Efeitos visuais: nenhum backup salvo.")
    guid = load_settings().get("power_backup_guid")
    if guid:
        result = _run_hidden(["powercfg", "/setactive", str(guid)], timeout=20)
        messages.append(
            f"Energia: plano anterior {'restaurado' if result.returncode == 0 else 'não restaurado'}."
        )
        save_settings({"power_backup_guid": ""})
    else:
        messages.append("Energia: nenhum backup salvo.")
    restored = restore_game_mode()
    messages.append(restored.get("message") or "Game Mode sem backup.")
    return {"ok": True, "message": " · ".join(messages), "status": boost_system_status()}


# ---------------------------------------------------------------------------
# Central de restauração: reúne todos os backups reversíveis
# ---------------------------------------------------------------------------
def restore_center_status() -> dict:
    """Inventário (somente leitura) do que pode ser restaurado ao estado anterior."""
    items: list[dict] = []
    boost = _load_boost_backup()
    game_mode = _load_game_mode_backup()
    power = load_settings().get("power_backup_guid") or ""
    if boost is not None or power or game_mode is not None:
        parts = []
        if boost is not None:
            parts.append(f"{len(boost.get('values') or [])} valor(es) de efeitos visuais")
        if power:
            parts.append("plano de energia")
        if game_mode is not None:
            parts.append("Game Mode")
        items.append({
            "id": "boost",
            "name": "Boost do sistema",
            "detail": "backup: " + ", ".join(parts),
            "admin": False,
        })
    for tweak_id in _load_privacy_backup():
        name = next((item["name"] for item in PRIVACY_TWEAKS
                     if item["id"] == tweak_id), tweak_id)
        items.append({
            "id": f"privacy:{tweak_id}",
            "name": f"Privacidade: {name}",
            "detail": "valores anteriores em backup",
            "admin": False,
        })
    for entry in quarantined_entries():
        origin = str(entry.get("origin", ""))
        name = str(entry.get("name", ""))
        items.append({
            "id": f"startup:{origin}:{name}",
            "name": f"Inicialização: {name}",
            "detail": f"{origin} · quarentena reversível",
            "admin": origin.upper() == "HKLM",
        })
    return {"items": items, "count": len(items), "admin": is_admin()}


def restore_center_item(item_id: str) -> dict:
    """Restaura um item pelo id devolvido por restore_center_status()."""
    item_id = str(item_id or "")
    if item_id == "boost":
        return boost_system_restore()
    if item_id.startswith("privacy:"):
        return privacy_restore(item_id.split(":", 1)[1])
    if item_id.startswith("startup:"):
        parts = item_id.split(":", 2)
        if len(parts) == 3 and parts[1] and parts[2]:
            return restore_startup_entry(parts[1], parts[2])
    raise ValueError(f"Item de restauração desconhecido: {item_id!r}")


# ---------------------------------------------------------------------------
# Otimizador automático: plano somente leitura com recomendações
# ---------------------------------------------------------------------------
AUTO_ACTIONS = ("free_ram", "clean_temp", "empty_trash", "set_high_performance", "goto")


def auto_optimize_plan() -> dict:
    """Analisa o PC e sugere otimizações priorizadas (NUNCA aplica nada).

    Cada recomendação aponta para uma ação que já existe na interface e só
    roda depois de aprovada pelo usuário.
    """
    recommendations: list[dict] = []

    def add(rec_id, title, detail, action, page, risk, impact):
        if action not in AUTO_ACTIONS:
            raise ValueError(f"Ação fora do plano: {action!r}")
        priority = {"alto": 5, "medio": 3, "baixo": 1}[impact]
        priority += {"baixo": 1, "medio": 0, "alto": -1}[risk]
        recommendations.append({
            "id": rec_id,
            "title": title,
            "detail": detail,
            "action": action,
            "page": page,
            "risk": risk,
            "impact": impact,
            "priority": max(1, min(5, priority)),
        })

    try:
        vm = psutil.virtual_memory()
        if vm.percent >= 70:
            add("ram", "Liberar RAM",
                f"{format_percent(vm.percent)} da RAM em uso "
                f"({format_bytes(vm.available)} disponíveis).",
                "free_ram", "memoria", "baixo",
                "alto" if vm.percent >= 85 else "medio")
    except Exception:
        pass

    try:
        junk = sum(folder["size"] for folder in temp_overview())
        if junk >= 300 * MB:
            add("temp", "Limpar temporários",
                f"{format_bytes(junk)} em arquivos temporários.",
                "clean_temp", "limpeza", "baixo",
                "alto" if junk >= 1024 * MB else "medio")
    except Exception:
        pass

    try:
        size, items = recycle_bin_info()
        if size >= 100 * MB:
            add("trash", "Esvaziar a lixeira",
                f"{format_bytes(size)} em {items} item(ns).",
                "empty_trash", "limpeza", "medio", "medio")
    except Exception:
        pass

    try:
        disks = list_disks()
        worst = max(disks, key=lambda disk: disk.percent, default=None)
        if worst is not None and worst.percent >= 85:
            add("disk", "Disco quase cheio",
                f"{worst.mountpoint} com {format_percent(worst.percent)} usado "
                f"({format_bytes(worst.free)} livres).",
                "goto", "limpeza", "baixo", "alto")
    except Exception:
        pass

    try:
        count = len(startup_entries())
        if count > 5:
            add("startup", "Revisar inicialização",
                f"{count} programas abrem junto com o Windows.",
                "goto", "inicializacao", "medio", "medio")
    except Exception:
        pass

    try:
        plan = power_plan()
        if str(plan.get("guid") or "").lower() != _HIGH_PERFORMANCE_GUID:
            add("power", "Plano de energia",
                f"Plano atual: {plan.get('name') or '?'}. O alto desempenho "
                "evita economias agressivas de energia.",
                "set_high_performance", "desempenho", "baixo", "baixo")
    except Exception:
        pass

    recommendations.sort(key=lambda rec: rec["priority"], reverse=True)
    summary = (
        f"{len(recommendations)} recomendação(ões) - a mais urgente: "
        f"{recommendations[0]['title']}."
        if recommendations
        else "Nada urgente agora: o PC está em boa forma."
    )
    return {
        "recommendations": recommendations,
        "count": len(recommendations),
        "summary": summary,
        "admin": is_admin(),
    }


# ---------------------------------------------------------------------------
# Assistente do Open: respostas a partir dos dados reais (regras locais)
# ---------------------------------------------------------------------------
# O motor de regras é determinístico e testável: recebe a pergunta + um
# contexto com os números medidos pelo app e devolve texto curto em pt-BR
# mais sugestões de ações que já existem na interface.
ASSISTANT_CONTEXT_KEYS = (
    "score",
    "ram",
    "disks",
    "processes",
    "trash",
    "temp",
    "startup",
    "defender",
    "power",
    "game_mode",
    "vpn",
    "ping",
    "dns",
)


def assistant_context(precomputed: dict | None = None) -> dict:
    """Retrato somente leitura da máquina para o assistente.

    Valores prontos (por exemplo os caches do app.py) são reaproveitados para
    não repetir medições caras; o resto é medido aqui.
    """
    precomputed = precomputed if isinstance(precomputed, dict) else {}
    context: dict = {"errors": []}
    for key in ASSISTANT_CONTEXT_KEYS:
        if key in precomputed:
            context[key] = precomputed[key]

    def fill(key: str, measure) -> None:
        if key in context:
            return
        try:
            context[key] = measure()
        except Exception as exc:
            context[key] = None
            context["errors"].append(f"{key}: {exc}")

    fill("ram", memory_info)
    fill(
        "disks",
        lambda: [
            {
                "mountpoint": disk.mountpoint,
                "percent": disk.percent,
                "total": disk.total,
                "used": disk.used,
                "free": disk.free,
            }
            for disk in list_disks()
        ],
    )
    fill("processes", lambda: top_ram_processes(5))
    fill(
        "trash",
        lambda: dict(zip(("bytes", "items"), recycle_bin_info())),
    )
    fill(
        "temp",
        lambda: {
            "bytes": sum(folder["size"] for folder in temp_overview()),
            "files": sum(folder["files"] for folder in temp_overview()),
            "folders": temp_overview(),
        },
    )
    fill("startup", lambda: {"count": len(startup_entries())})
    fill("defender", defender_status)
    fill("power", power_plan)
    fill("game_mode", game_mode_status)
    fill("vpn", lambda: {"mullvad": mullvad_status(), "warp": warp_status()})
    fill("ping", lambda: {"ok": True, "ms": round(ping_latency(), 1)})
    fill("dns", dns_servers)
    fill("score", performance_score)
    return context


def _assistant_norm(text: str) -> str:
    """Minúsculas sem acentos (para casar palavras-chave)."""
    lowered = str(text or "").strip().lower()
    return "".join(
        char
        for char in unicodedata.normalize("NFD", lowered)
        if unicodedata.category(char) != "Mn"
    )


_ASSISTANT_INTENTS = (
    ("nota", ("nota", "pontuacao", "score", "eixo", "eixos", "avaliacao", "baixa", "notas")),
    ("seguranca", ("seguranca", "antivirus", "defender", "virus", "ameaca", "malware", "protecao", "hackeado", "invasao")),
    ("fps", ("fps", "jogo", "jogos", "jogar", "desempenho", "game", "quadros", "ms")),
    ("internet", ("internet", "ping", "dns", "latencia", "rede", "wifi", "conexao", "vpn", "download", "upload")),
    ("limpeza", ("limpar", "limpeza", "lixo", "lixeira", "temporario", "temporarios", "cache", "espaco livre")),
    ("ram", ("ram", "memoria", "memory", "swap", "pagefile", "consumindo", "pesando", "pesado", "pesada")),
    ("disco", ("disco", "hd", "ssd", "armazenamento", "cheio", "cheia", "sem espaco")),
    ("processos", ("processo", "processos", "programa", "programas", "background")),
    ("lentidao", ("lento", "lenta", "lentidao", "travando", "trava", "engasgando", "engasga", "devagar", "demora", "lag")),
    ("ajuda", ("ajuda", "help", "como usar", "guia", "tutorial", "o que voce sabe", "o que voce faz", "comandos")),
)


def _levenshtein(left: str, right: str, limit: int) -> int:
    """Distância de edição limitada (devolve limit+1 quando passa do limite)."""
    if abs(len(left) - len(right)) > limit:
        return limit + 1
    previous = list(range(len(right) + 1))
    for i, char_left in enumerate(left, start=1):
        current = [i]
        best = i
        for j, char_right in enumerate(right, start=1):
            cost = 0 if char_left == char_right else 1
            value = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost)
            current.append(value)
            best = min(best, value)
        if best > limit:
            return limit + 1
        previous = current
    return previous[-1]


def _assistant_keyword_hit(keyword: str, question: str, words: list[str]) -> bool:
    """Palavra-chave exata ou com typo leve (1-2 letras, conforme o tamanho)."""
    if keyword in question:
        return True
    if len(keyword) < 5 or " " in keyword:
        return False
    limit = 1 if len(keyword) < 9 else 2
    return any(
        abs(len(word) - len(keyword)) <= limit
        and _levenshtein(keyword, word, limit) <= limit
        for word in words
    )


def _assistant_intents(question: str) -> list[tuple[str, int]]:
    """Todas as intenções que casaram, da mais forte para a mais fraca."""
    words = re.findall(r"[a-z0-9]+", question)
    scored = []
    for intent, keywords in _ASSISTANT_INTENTS:
        hits = sum(1 for keyword in keywords if _assistant_keyword_hit(keyword, question, words))
        if hits:
            scored.append((intent, hits))
    scored.sort(key=lambda item: item[1], reverse=True)
    return scored


def _assistant_intent(question: str) -> str | None:
    scored = _assistant_intents(question)
    return scored[0][0] if scored else None


def _assistant_trash_text(context: dict) -> str:
    trash = context.get("trash") or {}
    if trash.get("pending") or trash.get("bytes") is None:
        return "lixeira ainda sendo medida"
    return f"{format_bytes(trash.get('bytes') or 0)} na lixeira ({int(trash.get('items') or 0)} item(ns))"


def _assistant_temp_text(context: dict) -> str:
    temp = context.get("temp") or {}
    if temp.get("pending") or temp.get("bytes") is None:
        return "temporários ainda sendo medidos"
    return f"{format_bytes(temp.get('bytes') or 0)} em temporários ({int(temp.get('files') or 0)} arquivo(s))"


def _assistant_reply_score(context: dict) -> tuple[str, list[dict]]:
    score = context.get("score") or {}
    axes = [axis for axis in score.get("axes") or [] if isinstance(axis, dict)]
    if not axes:
        return (
            "Ainda não consegui medir a pontuação. Abra o Dashboard e clique em Reanalisar.",
            [{"action": "reanalyze", "label": "Reanalisar"}],
        )
    weakest = sorted(axes, key=lambda axis: axis.get("value") or 0)[:3]
    lines = [
        f"Sua nota agora é {score.get('score')}/100 ({score.get('grade')}). "
        "Cada eixo vale de 0 a 100 e a nota final é a média ponderada deles.",
        "Os eixos mais fracos:",
    ]
    for axis in weakest:
        weight = axis.get("weight")
        weight_text = f", peso {weight:.0%}" if isinstance(weight, (int, float)) else ""
        lines.append(
            f"• {axis.get('label')}: {axis.get('value')}/100{weight_text} - {axis.get('detail')}"
        )
    lines.append("Posso detalhar um eixo: pergunte por memória, disco, segurança ou inicialização.")
    keys = {axis.get("key") for axis in weakest}
    suggestions: list[dict] = []
    if "memoria" in keys:
        suggestions.append({"action": "free_ram", "label": "Liberar RAM"})
    if "limpeza" in keys:
        suggestions.append({"action": "clean_temp", "label": "Limpar temporários"})
    if "disco" in keys:
        suggestions.append({"action": "empty_trash", "label": "Esvaziar lixeira"})
    if "inicializacao" in keys:
        suggestions.append({"goto": "inicializacao", "label": "Ver inicialização"})
    if not suggestions:
        suggestions.append({"action": "reanalyze", "label": "Reanalisar"})
    return "\n".join(lines), suggestions


def _assistant_reply_ram(context: dict) -> tuple[str, list[dict]]:
    ram = context.get("ram") or {}
    if not ram:
        return "Não consegui ler a memória agora.", []
    percent = float(ram.get("percent") or 0)
    lines = [
        f"A RAM está em {format_percent(percent)} de {format_bytes(ram.get('total') or 0)} - "
        f"{format_bytes(ram.get('used') or 0)} em uso, {format_bytes(ram.get('available') or 0)} disponível "
        f"(pressão {ram.get('pressure') or 'normal'})."
    ]
    if ram.get("swap_total"):
        lines.append(
            f"Swap/pagefile: {format_bytes(ram.get('swap_used') or 0)} de "
            f"{format_bytes(ram.get('swap_total') or 0)} "
            f"({format_percent(ram.get('swap_percent') or 0)})."
        )
    processes = context.get("processes") or []
    if processes:
        top = ", ".join(
            f"{item.get('name')} ({format_bytes(item.get('rss') or 0)})"
            for item in processes[:3]
        )
        lines.append(f"Quem mais consome agora: {top}.")
    if percent >= 75:
        lines.append(
            'Dica: feche programas grandes ou use "Liberar RAM" - reduz o working set sem encerrar nada.'
        )
        suggestions = [
            {"action": "free_ram", "label": "Liberar RAM"},
            {"goto": "memoria", "label": "Ver Memória"},
        ]
    else:
        lines.append("Está em um nível tranquilo; nada urgente para fazer agora.")
        suggestions = [{"goto": "memoria", "label": "Ver Memória"}]
    return "\n".join(lines), suggestions


def _assistant_reply_disk(context: dict) -> tuple[str, list[dict]]:
    disks = context.get("disks") or []
    if not disks:
        return "Não consegui listar os discos agora.", []
    lines = ["Uso dos discos:"]
    for disk in disks[:3]:
        lines.append(
            f"• {disk.get('mountpoint')}: {format_percent(disk.get('percent') or 0)} em uso - "
            f"{format_bytes(disk.get('free') or 0)} livres de {format_bytes(disk.get('total') or 0)}"
        )
    worst = max(disks, key=lambda disk: disk.get("percent") or 0)
    suggestions = [{"goto": "limpeza", "label": "Ir para Limpeza"}]
    if (worst.get("percent") or 0) >= 85:
        lines.append(
            f"O {worst.get('mountpoint')} está quase cheio. Para liberar espaço: "
            f"{_assistant_temp_text(context)} e {_assistant_trash_text(context)}."
        )
        suggestions.insert(0, {"action": "clean_temp", "label": "Limpar temporários"})
        suggestions.insert(1, {"action": "empty_trash", "label": "Esvaziar lixeira"})
    else:
        lines.append("Há espaço livre razoável; monitore se ficar acima de 85%.")
    return "\n".join(lines), suggestions


def _assistant_reply_processes(context: dict) -> tuple[str, list[dict]]:
    processes = context.get("processes") or []
    if not processes:
        return "Nenhum processo medido agora.", []
    lines = ["Os processos que mais usam RAM neste momento:"]
    for item in processes[:5]:
        cpu = item.get("cpu")
        cpu_text = f" · CPU {cpu}%" if isinstance(cpu, (int, float)) else ""
        lines.append(f"• {item.get('name')} (PID {item.get('pid')}): {format_bytes(item.get('rss') or 0)}{cpu_text}")
    lines.append("Encerrar processos pode perder dados: prefira fechar pelo próprio programa.")
    return "\n".join(lines), [
        {"goto": "processos", "label": "Ver Processos"},
        {"action": "free_ram", "label": "Liberar RAM"},
    ]


def _assistant_reply_clean(context: dict) -> tuple[str, list[dict]]:
    return (
        f"Estado da limpeza: {_assistant_trash_text(context)}; {_assistant_temp_text(context)}. "
        "As ações pedem confirmação e só tocam a lixeira, %TEMP% e C:\\Windows\\Temp.",
        [
            {"action": "empty_trash", "label": "Esvaziar lixeira"},
            {"action": "clean_temp", "label": "Limpar temporários"},
            {"goto": "limpeza", "label": "Ir para Limpeza"},
        ],
    )


def _assistant_reply_security(context: dict) -> tuple[str, list[dict]]:
    defender = context.get("defender") or {}
    if not defender.get("available"):
        text = "Não consegui consultar o Defender agora (pode exigir administrador ou estar desligado)."
    else:
        text = (
            f"Defender: {'ativo' if defender.get('enabled') else 'desligado'}; "
            f"tempo real {'ligado' if defender.get('realtime') else 'desligado'}; "
            f"assinaturas com {defender.get('signature_age_days', '?')} dia(s)."
        )
    text += " O Open não é antivírus: ele mostra e usa o que já existe na máquina."
    return text, [
        {"goto": "seguranca", "label": "Ver Segurança"},
        {"action": "heuristic_scan", "label": "Verificar sinais"},
    ]


def _assistant_reply_fps(context: dict) -> tuple[str, list[dict]]:
    power = context.get("power") or {}
    game_mode = context.get("game_mode") or {}
    ram = context.get("ram") or {}
    lines = [
        "Para FPS eu olho o que dá para ajustar sem prometer milagre:",
        f"• Energia: {power.get('name') or 'desconhecido'}"
        + (" (já em Alto desempenho)" if power.get("high_performance") else " - o Alto desempenho ajuda na consistência"),
        f"• Game Mode: {'ligado' if game_mode.get('enabled') else 'desligado'}",
        f"• RAM em {format_percent(ram.get('percent') or 0)}"
        + (" - fechar apps em segundo plano libera memória" if float(ram.get("percent") or 0) >= 70 else ""),
        "Na página Boost há ajustes reversíveis (efeitos visuais, energia) e a medição de FPS da interface. Nenhum ajuste garante mais FPS nos jogos.",
    ]
    return "\n".join(lines), [
        {"goto": "boost", "label": "Abrir Boost"},
        {"goto": "desempenho", "label": "Ver Desempenho"},
        {"goto": "jogos", "label": "Ver Jogos"},
    ]


def _assistant_reply_internet(context: dict) -> tuple[str, list[dict]]:
    ping = context.get("ping") or {}
    dns = context.get("dns") or []
    vpn = context.get("vpn") or {}
    lines = []
    if ping.get("ok") and ping.get("ms") is not None:
        lines.append(f"Latência TCP agora: {ping['ms']} ms para hosts públicos.")
    else:
        lines.append("Não consegui medir a latência agora (sem conexão ou rede bloqueando).")
    dns_text = "; ".join(f"{item.get('adapter')}: {item.get('servers')}" for item in dns[:3])
    if dns_text:
        lines.append(f"DNS configurado: {dns_text}.")
    mullvad = vpn.get("mullvad") or {}
    warp = vpn.get("warp") or {}
    if mullvad.get("installed") or warp.get("installed"):
        mullvad_where = f" ({mullvad['location']})" if mullvad.get("location") else ""
        lines.append(
            f"VPN - Mullvad: {'conectado' if mullvad.get('connected') else 'desconectado'}{mullvad_where}; "
            f"WARP: {'conectado' if warp.get('connected') else 'desconectado'}."
        )
    lines.append("Se a internet estiver lenta: teste outro DNS na página Boost, limpe o cache DNS e veja se o ping melhora.")
    return "\n".join(lines), [
        {"action": "flush_dns", "label": "Limpar cache DNS"},
        {"goto": "boost", "label": "Medir DNS"},
        {"goto": "rede", "label": "Ver Rede"},
    ]


APP_GUIDE = (
    {
        "key": "dashboard",
        "name": "Dashboard",
        "short": "Visão geral do PC: nota, CPU, RAM, disco, ping e ações rápidas.",
        "summary": (
            "O Dashboard mostra a nota de desempenho (0-100) com os 6 eixos, o radar, os medidores ao vivo "
            "de CPU/RAM/disco/ping, o histórico em barras, os top processos, a lixeira/temporários e o log. "
            "Use 'Reanalisar' para medir de novo."
        ),
        "safe": "Reanalisar a nota e usar as ações rápidas (cada uma pede confirmação).",
        "admin": "Algumas ações rápidas (limpeza, plano de energia) podem exigir administrador.",
        "readonly": "Medidores, gráficos e histórico são somente leitura.",
        "keywords": ("dashboard", "tela inicial", "visao geral"),
    },
    {
        "key": "limpeza",
        "name": "Limpeza",
        "short": "Esvazia a lixeira, limpa temporários, miniaturas e cache DNS.",
        "summary": (
            "A Limpeza esvazia a lixeira, remove o conteúdo de %TEMP% e C:\\Windows\\Temp, limpa o cache de "
            "miniaturas/ícones e o cache DNS. Tem travas: só as pastas permitidas, nunca segue links e nunca "
            "remove a raiz."
        ),
        "safe": "Todas as ações pedem confirmação e mostram o tamanho medido antes.",
        "admin": "Limpar C:\\Windows\\Temp e o cache DNS pode exigir administrador.",
        "readonly": "Os tamanhos exibidos são somente leitura até você clicar.",
        "keywords": ("limpeza",),
    },
    {
        "key": "memoria",
        "name": "Memória",
        "short": "RAM, swap/pagefile e liberação de memória por processo.",
        "summary": (
            "A página Memória mostra RAM, swap/pagefile e commit, a pressão de memória, e permite 'Liberar RAM' "
            "global ou por processo: reduz o working set e nunca encerra nada."
        ),
        "safe": "Liberar RAM é seguro; nada é encerrado nesta página.",
        "admin": "Para atingir processos de outros usuários pode exigir administrador.",
        "readonly": "Medidores e listas são somente leitura.",
        "keywords": ("memoria", "pagina memoria"),
    },
    {
        "key": "processos",
        "name": "Processos",
        "short": "Lista processos com CPU, RAM, detalhes e encerramento seguro.",
        "summary": (
            "Processos mostra a lista completa com busca, ordenação e agrupamento, detalhes (assinatura, empresa, "
            "linha de comando) e encerramento com confirmação dupla e lista negra de processos protegidos."
        ),
        "safe": "Encerrar um processo pede confirmação dupla e pode perder dados não salvos - prefira fechar pelo programa.",
        "admin": "Processos de outros usuários/sistema exigem administrador (e os protegidos nunca são encerrados).",
        "readonly": "A lista e os detalhes são somente leitura.",
        "keywords": ("processos", "encerrar processo"),
    },
    {
        "key": "desempenho",
        "name": "Desempenho",
        "short": "Energia, Game Mode, vídeo e prioridade de processos.",
        "summary": (
            "Desempenho mostra a resolução/taxa do monitor, o plano de energia, o Game Mode (com backup e "
            "restauração) e permite dar prioridade alta a processos com janela visível."
        ),
        "safe": "Alternar Game Mode e prioridade são reversíveis; o valor anterior é guardado.",
        "admin": "Mudar o plano de energia normalmente exige administrador.",
        "readonly": "Vídeo e a lista de processos são somente leitura.",
        "keywords": ("desempenho",),
    },
    {
        "key": "boost",
        "name": "Boost",
        "short": "Modo desempenho da interface, latência/DNS e Boost do sistema reversível.",
        "summary": (
            "Boost tem três partes: modo desempenho da interface (desliga blur/animações e mede FPS antes/depois), "
            "medição de latência multi-alvo com ranking de DNS, e Boost do sistema reversível (efeitos visuais com "
            "backup, Alto desempenho e Game Mode) com 'Restaurar padrão'."
        ),
        "safe": "Tudo é reversível; 'Restaurar padrão' desfaz usando os backups.",
        "admin": "Mudar o plano de energia pode exigir administrador.",
        "readonly": "As medições de FPS, ping e DNS são somente leitura.",
        "keywords": ("boost",),
    },
    {
        "key": "jogos",
        "name": "Jogos",
        "short": "Biblioteca do Hydra Launcher (leitura) e Turbo reversível.",
        "summary": (
            "Jogos lê a biblioteca do Hydra Launcher (LevelDB copiado, nada é escrito no Hydra), inicia jogos com "
            "prioridade alta e tem o Turbo reversível (energia + Game Mode + RAM)."
        ),
        "safe": "O Turbo guarda o estado anterior e pode ser restaurado.",
        "admin": "Algumas ações do Turbo podem exigir administrador.",
        "readonly": "A biblioteca do Hydra é somente leitura.",
        "keywords": ("jogos", "hydra"),
    },
    {
        "key": "steam-fps",
        "name": "Steam - estimativa de FPS",
        "goto": "jogos",
        "short": "Estima o FPS dos jogos da Steam pelas suas peças.",
        "summary": (
            "Na página Jogos, a plataforma Steam lista os jogos instalados (libraryfolders.vdf + "
            "appmanifest) e, ao clicar num jogo, mostra uma ESTIMATIVA de FPS em 3 presets "
            "(Baixo/Médio/Alto), calculada pelo hardware real e pelo benchmark interno. É estimativa, "
            "não garantia - o FPS real pode ser medido com o Game Bar (Win+G)."
        ),
        "safe": "Abrir o jogo (steam://rungameid) e o Turbo são ações suas; a estimativa só lê.",
        "admin": "Não exige administrador.",
        "readonly": "A listagem e a estimativa são somente leitura.",
        "keywords": ("steam", "estimativa de fps", "fps estimado"),
    },
    {
        "key": "fps-capture",
        "name": "Captura de FPS real",
        "goto": "jogos",
        "short": "Mede o FPS real do jogo com o PresentMon e um overlay.",
        "summary": (
            "O botão 'Jogar com FPS' inicia o jogo e mede o FPS real pelo PresentMon (ETW), sem injetar "
            "nada no jogo. Um overlay sempre-no-topo mostra FPS, 1% low, CPU e RAM, e ao fechar o jogo o "
            "resumo (média, 1% low, tempo) volta para o app. Se o PresentMon exigir administrador, use o "
            "Game Bar (Win+G)."
        ),
        "safe": "A medição é passiva; o jogo é aberto por você.",
        "admin": "A captura ETW do PresentMon pode exigir administrador.",
        "readonly": "O overlay só mostra números.",
        "keywords": ("fps real", "presentmon", "overlay", "captura de fps"),
    },
    {
        "key": "filmes",
        "name": "Filmes",
        "short": "Abre a busca de filmes no serviço escolhido (ou no Nuvio).",
        "summary": (
            "Filmes deixa você escolher um serviço (Netflix, Prime Video, Disney+, Max, YouTube, Globoplay, "
            "Star+, Navegador ou Nuvio), escrever o nome de um filme e o Laren abre a busca - no app instalado, "
            "numa janela dentro do Open ou no navegador. O Nuvio copia o nome e abre o app (ou a Play Store)."
        ),
        "safe": "Só abre buscas; nada é baixado nem assistido pelo Open.",
        "admin": "Não exige administrador.",
        "readonly": "O histórico das últimas buscas fica em memória.",
        "keywords": (
            "filmes",
            "filme",
            "serie",
            "series",
            "nuvio",
            "netflix",
            "prime video",
            "disney",
            "youtube",
            "globoplay",
        ),
    },
    {
        "key": "rede",
        "name": "Rede",
        "short": "Adaptadores, DNS configurado, latência e limpeza do cache DNS.",
        "summary": (
            "Rede lista os adaptadores ativos (IPv4, MAC, velocidade), os servidores DNS por adaptador, mede a "
            "latência TCP e limpa o cache DNS."
        ),
        "safe": "Limpar o cache DNS é seguro.",
        "admin": "O flush DNS pode exigir administrador.",
        "readonly": "Adaptadores e DNS são somente leitura.",
        "keywords": ("rede", "adaptadores"),
    },
    {
        "key": "disco",
        "name": "Disco",
        "short": "Uso de todas as unidades fixas e removíveis.",
        "summary": "Disco mostra cada unidade com total, usado, livre e porcentagem.",
        "safe": "Nada para executar: é informativo.",
        "admin": "Não exige administrador.",
        "readonly": "Tudo somente leitura.",
        "keywords": ("pagina disco", "unidades"),
    },
    {
        "key": "apps",
        "name": "Apps",
        "short": "Programas instalados (registro Uninstall, somente leitura).",
        "summary": (
            "Apps lista os programas instalados com versão, editor e tamanho, e permite abrir o local do executável."
        ),
        "safe": "Nada é desinstalado pelo Open.",
        "admin": "Não exige administrador.",
        "readonly": "Somente leitura.",
        "keywords": ("apps", "programas instalados"),
    },
    {
        "key": "sistema",
        "name": "Sistema",
        "short": "Hardware, BIOS, Windows e tela (somente leitura).",
        "summary": (
            "Sistema mostra fabricante, modelo, CPU, placa-mãe, BIOS, versão do Windows, tempo ligado e informações de vídeo."
        ),
        "safe": "Informativo.",
        "admin": "Não exige administrador.",
        "readonly": "Somente leitura.",
        "keywords": ("pagina sistema", "hardware", "bios"),
    },
    {
        "key": "debloat",
        "name": "Debloat",
        "short": "Pacotes opcionais do Windows (Appx), somente leitura.",
        "summary": (
            "Debloat lista pacotes Appx opcionais do usuário; o Open não desinstala nada - use as Configurações "
            "do Windows se quiser remover algo."
        ),
        "safe": "Nada é removido.",
        "admin": "Não exige administrador.",
        "readonly": "Somente leitura.",
        "keywords": ("debloat", "appx"),
    },
    {
        "key": "ctdebloat",
        "name": "CT Debloat",
        "short": "Guia do CTT WinUtil com aviso de risco e checklist.",
        "summary": (
            "CT Debloat ensina a usar o CTT WinUtil (Chris Titus Tech): abre o site oficial, copia o comando do "
            "PowerShell (o Open nunca executa), explica as abas Install/Tweaks/Features/Update, tem checklist "
            "salvo e um botão para criar ponto de restauração antes de qualquer mudança."
        ),
        "safe": "Abrir o site e copiar o comando são seguros; rodar o script é por sua conta e risco.",
        "admin": "Rodar o CTT exige PowerShell como administrador; o ponto de restauração também pode exigir.",
        "readonly": "O checklist é só o seu controle pessoal.",
        "keywords": ("ct debloat", "ctt", "winutil", "christitus"),
    },
    {
        "key": "atualizacoes",
        "name": "Atualizações",
        "short": "Últimas atualizações do Windows e reinício pendente.",
        "summary": (
            "Atualizações lista as últimas atualizações instaladas (Win32_QuickFixEngineering) e se há reinício pendente."
        ),
        "safe": "Informativo; use o Windows Update para atualizar.",
        "admin": "Não exige administrador.",
        "readonly": "Somente leitura.",
        "keywords": ("atualizacoes", "windows update"),
    },
    {
        "key": "inicializacao",
        "name": "Inicialização",
        "short": "Programas que iniciam com o Windows (Run) e quarentena reversível.",
        "summary": (
            "Inicialização lista as entradas Run de HKCU e HKLM e permite desativar uma entrada movendo-a para "
            "uma chave de backup reversível (nada é apagado)."
        ),
        "safe": "Desativar é reversível; a entrada pode ser restaurada depois.",
        "admin": "Algumas entradas de HKLM podem exigir administrador.",
        "readonly": "A lista é somente leitura até você clicar.",
        "keywords": ("inicializacao", "startup"),
    },
    {
        "key": "seguranca",
        "name": "Segurança",
        "short": "Defender, Malwarebytes, ameaças, suspeitos e VirusTotal.",
        "summary": (
            "Segurança mostra o estado do Defender, detecta o Malwarebytes, lista ameaças recentes e itens "
            "suspeitos, roda a verificação heurística e consulta o VirusTotal por hash. O Open não é antivírus."
        ),
        "safe": "Verificações heurísticas e consultas por hash são seguras.",
        "admin": "Verificações do Defender podem exigir administrador.",
        "readonly": "As listas são somente leitura.",
        "keywords": ("seguranca",),
    },
    {
        "key": "certificado",
        "name": "Certificado de integridade",
        "goto": "seguranca",
        "short": "SHA-256 do EXE em execução + resultado público no VirusTotal.",
        "summary": (
            "Na página Segurança, o Certificado de integridade mostra o arquivo em execução, a versão, "
            "a data de build e o SHA-256 completo (copiável) do EXE, com link para o relatório público "
            "no VirusTotal. Se houver chave de API salva, consulta o hash e mostra quantos mecanismos "
            "acusaram. Não existe certificado oficial de limpeza - é um fingerprint honesto."
        ),
        "safe": "Copiar o hash e abrir o relatório são seguros.",
        "admin": "Não exige administrador.",
        "readonly": "Somente leitura.",
        "keywords": ("certificado", "integridade", "hash", "sha", "fingerprint"),
    },
    {
        "key": "vpn",
        "name": "VPN",
        "short": "Mullvad e Open VPN (WARP) controlados de verdade + perfis do Windows.",
        "summary": (
            "VPN controla o Mullvad (status, conectar/desconectar, país do relay, lockdown só leitura) e o "
            "Cloudflare WARP/'Open VPN (grátis)' pelo CLI oficial, além dos perfis VPN do Windows e clientes "
            "instalados. Nenhuma senha ou dado de conta é guardado."
        ),
        "safe": "Conectar/desconectar só acontece pelo clique; nada roda sozinho.",
        "admin": "Normalmente não exige administrador (os serviços dos apps rodam em segundo plano).",
        "readonly": "Status, localização e perfis são somente leitura.",
        "keywords": ("vpn", "mullvad", "warp", "open vpn"),
    },
    {
        "key": "melhoria",
        "name": "Melhoria",
        "short": "Inventário de hardware e recomendações de upgrade.",
        "summary": (
            "Melhoria analisa CPU, GPU, RAM e disco e sugere upgrades priorizados com faixas de preço estimadas e buscas nas lojas."
        ),
        "safe": "Apenas análise; nada é comprado.",
        "admin": "Não exige administrador.",
        "readonly": "Somente leitura.",
        "keywords": ("melhoria", "upgrade"),
    },
    {
        "key": "benchmark",
        "name": "Benchmark",
        "short": "Informações de CPU/GPU, benchmark e stress controlado.",
        "summary": (
            "Benchmark mostra informações estilo CPU-Z, roda benchmark single/multi de CPU, stress de CPU com "
            "parada garantida e benchmark/stress de GPU via WebGL."
        ),
        "safe": "O stress termina sozinho (até 5 minutos) e há botão Parar; ele esquenta o PC.",
        "admin": "Não exige administrador.",
        "readonly": "As informações são somente leitura; os testes são iniciados por você.",
        "keywords": ("benchmark", "stress"),
    },
    {
        "key": "assistente",
        "name": "Assistente",
        "short": "Eu: respostas sobre o app e o seu PC, com dados reais.",
        "summary": (
            "O Assistente (eu) responde perguntas sobre o Open e sobre o estado do seu PC usando a base do app e "
            "dados reais; com Ollama configurado, perguntas livres vão para o modelo local. O botão 'Ensina' faz "
            "um tour guiado pelas páginas."
        ),
        "safe": "Perguntar é sempre seguro; eu nunca executo nada sem você clicar.",
        "admin": "Não exige administrador.",
        "readonly": "Somente leitura.",
        "keywords": ("assistente", "macaquinho", "agente"),
    },
    {
        "key": "personalizacao",
        "name": "Personalização",
        "short": "Cor de destaque, densidade e intensidade do vidro.",
        "summary": (
            "Personalização muda a cor de destaque, a densidade e o vidro (persistidos em settings.json)."
        ),
        "safe": "Ajustes visuais reversíveis.",
        "admin": "Não exige administrador.",
        "readonly": "Nada de sistema é alterado.",
        "keywords": ("personalizacao", "tema", "cor de destaque"),
    },
    {
        "key": "configuracoes",
        "name": "Configurações",
        "short": "Comportamento, energia, Ollama e relatório de diagnóstico.",
        "summary": (
            "Configurações ajusta intervalo de atualização, confirmação de ações destrutivas, ping, plano de "
            "energia, servidor/modelo do Ollama e exporta o relatório de diagnóstico."
        ),
        "safe": "Tudo é salvo em settings.json e pode ser mudado de volta.",
        "admin": "Mudar o plano de energia pode exigir administrador.",
        "readonly": "O relatório de diagnóstico é um arquivo gerado por você.",
        "keywords": ("configuracoes", "ajustes"),
    },
    {
        "key": "update-check",
        "name": "Verificar atualizações",
        "goto": "configuracoes",
        "short": "Compara o app com a última release do GitHub e baixa o novo EXE.",
        "summary": (
            "Em Configurações > Atualizações, o botão 'Verificar atualizações' consulta a API pública "
            "do GitHub (com cache de 30 min), compara a tag com a versão atual e mostra as notas da "
            "release. Se houver versão nova, dá para baixar o .exe em Downloads ou abrir a página da "
            "release - o Open nunca substitui o EXE em execução sozinho."
        ),
        "safe": "Verificar e baixar são seguros; substituir o EXE é feito por você com o app fechado.",
        "admin": "Não exige administrador.",
        "readonly": "A verificação é somente leitura.",
        "keywords": ("verificar atualizacoes", "atualizacoes do app", "github", "atualizar"),
    },
    {
        "key": "sobre",
        "name": "Sobre",
        "short": "Informações, segurança e versão do Open.",
        "summary": "Sobre mostra as informações do app, os princípios de segurança e a versão.",
        "safe": "Informativo.",
        "admin": "Não exige administrador.",
        "readonly": "Somente leitura.",
        "keywords": ("pagina sobre", "creditos", "versao do app"),
    },
)

_ASSISTANT_LEARNING_CUES = (
    "o que e",
    "como usar",
    "para que serve",
    "explica",
    "ensina",
    "pergunta sobre",
    "pagina",
    "fala sobre",
    "me fala",
    "como funciona",
)


def assistant_guide() -> list[dict]:
    """Base de conhecimento do app (usada pelo chat, bolhas e tour)."""
    return [
        {
            "key": page["key"],
            "name": page["name"],
            "short": page["short"],
            "summary": page["summary"],
            "safe": page["safe"],
            "admin": page["admin"],
            "readonly": page["readonly"],
        }
        for page in APP_GUIDE
    ]


def _assistant_page_match(question: str) -> dict | None:
    """Página citada na pergunta (a palavra-chave mais longa vence)."""
    best = None
    best_length = 0
    for page in APP_GUIDE:
        for keyword in page["keywords"]:
            if keyword in question and len(keyword) > best_length:
                best = page
                best_length = len(keyword)
    return best


def _assistant_reply_page(page: dict) -> tuple[str, list[dict]]:
    lines = [
        f"{page['name']}: {page['summary']}",
        f"Seguro: {page['safe']}",
        f"Admin: {page['admin']}",
        f"Leitura: {page['readonly']}",
    ]
    return "\n".join(lines), [
        {"goto": page.get("goto") or page["key"], "label": f"Abrir {page['name']}"},
        {"prompt": "ajuda", "label": "Ver todas as páginas"},
    ]


def _assistant_reply_help() -> tuple[str, list[dict]]:
    lines = ["Guia do Open - todas as páginas:"]
    for page in APP_GUIDE:
        lines.append(f"• {page['name']}: {page['short']}")
    lines.append(
        "Pergunte sobre uma página específica (ex.: 'o que é Debloat?', 'pergunta sobre Memória') "
        "ou peça ajuda com um problema (nota, RAM, disco, FPS, internet)."
    )
    return "\n".join(lines), [
        {"action": "assistant_tour", "label": "Tour guiado"},
        {"prompt": "Por que minha nota está baixa?", "label": "Minha nota"},
        {"prompt": "Minha internet está lenta", "label": "Internet"},
    ]


def _assistant_reply_unknown(question: str = "") -> tuple[str, list[dict]]:
    related = _assistant_related_questions(question)
    text = (
        "Só sei sobre o Open por enquanto - eu respondo sobre as páginas do app e sobre o estado "
        "do seu PC (nota, RAM, disco, processos, limpeza, segurança, FPS, internet).\n"
        "Pergunte sobre uma página (ex.: 'o que é Debloat?'), digite ajuda para o guia completo "
        "ou tente uma destas:"
    )
    return text, [{"prompt": item, "label": item} for item in related]


def _assistant_reply_greeting() -> tuple[str, list[dict]]:
    return (
        "Oi! Eu sou o macaquinho do Open. Pergunte sobre uma página ou sobre o seu PC - "
        "ou digite ajuda para o guia completo.",
        [
            {"prompt": "ajuda", "label": "Guia do app"},
            {"prompt": "O que está pesando?", "label": "O que está pesando?"},
        ],
    )


def _assistant_reply_slow(context: dict) -> tuple[str, list[dict]]:
    ram = context.get("ram") or {}
    disks = context.get("disks") or []
    processes = context.get("processes") or []
    startup = context.get("startup") or {}
    power = context.get("power") or {}
    lines = ["Se o PC está lento, estes são os suspeitos medidos agora:"]
    if ram:
        lines.append(
            f"• RAM: {format_percent(ram.get('percent') or 0)} em uso "
            f"({format_bytes(ram.get('available') or 0)} livres)."
        )
    if disks:
        worst = max(disks, key=lambda disk: disk.get("percent") or 0)
        lines.append(
            f"• Disco {worst.get('mountpoint')}: {format_percent(worst.get('percent') or 0)} em uso."
        )
    if processes:
        top = ", ".join(
            f"{item.get('name')} ({format_bytes(item.get('rss') or 0)})" for item in processes[:3]
        )
        lines.append(f"• Top processos por RAM: {top}.")
    if startup.get("count") is not None:
        lines.append(f"• Inicialização: {startup.get('count')} programa(s) abrindo com o Windows.")
    if power.get("name"):
        lines.append(f"• Energia: {power.get('name')}.")
    lines.append(
        "Ordem sugerida: liberar RAM, limpar temporários/lixeira, revisar a inicialização e conferir o disco."
    )
    return "\n".join(lines), [
        {"action": "free_ram", "label": "Liberar RAM"},
        {"action": "clean_temp", "label": "Limpar temporários"},
        {"goto": "inicializacao", "label": "Revisar inicialização"},
    ]


# FAQ curta do app (respondida antes das páginas).
_ASSISTANT_FAQ = (
    {
        "key": "laren",
        "keywords": ("laren", "macaquinho", "quem e voce", "o que voce e"),
        "text": (
            "Eu sou o Laren, o macaquinho assistente do Open: leio os dados reais da sua máquina e "
            "explico as páginas do app. Meu motor de regras roda no backend em Python e, se você "
            "configurar o Ollama, posso usar um modelo local para perguntas livres."
        ),
        "suggestions": [{"prompt": "ajuda", "label": "Guia do app"}],
    },
    {
        "key": "criador",
        "keywords": ("quem criou", "criador", "autor", "fez o app", "davi"),
        "text": (
            "O Open foi criado por Davi Nunes Oliveira - ele fez o app para os amigos Vittor, Davi, "
            "João e Luís. O projeto é o openoptimizer no GitHub."
        ),
        "suggestions": [{"prompt": "ajuda", "label": "Ver páginas"}],
    },
    {
        "key": "atualizar",
        "keywords": ("como atualizo", "atualizar o app", "atualizacao do app", "nova versao", "ultima versao"),
        "text": (
            "Para atualizar o Open: abra Configurações > Atualizações e clique em 'Verificar "
            "atualizações'. Se houver versão nova, baixe com 'Baixar atualização', feche o app e "
            "substitua o Open.exe pelo novo. A página da release no GitHub também tem o arquivo."
        ),
        "suggestions": [{"goto": "configuracoes", "label": "Abrir Configurações"}],
    },
    {
        "key": "desinstalar",
        "keywords": ("como desinstalo", "desinstalar", "remover o app", "desinstalacao"),
        "text": (
            "O Open é um executável portátil: feche o app e apague o Open.exe (e o atalho, se "
            "houver). Seus dados ficam em %APPDATA%\\OtimizadorPC (settings.json e backups) - "
            "apague essa pasta se quiser remover tudo. Nada é instalado em serviços."
        ),
        "suggestions": [],
    },
    {
        "key": "perfis-ram",
        "keywords": ("perfil de ram", "perfis de ram", "perfil jogos", "perfil economia",
                     "economia de memoria", "multitarefa", "perfil equilibrado"),
        "text": (
            "Os perfis de RAM ficam na página Memória: Equilibrado (só reduz o working set), "
            "Economia (working set + lista standby + cache de arquivos, exige admin), "
            "Jogos (protege o app em primeiro plano e ativa alto desempenho mantendo o cache "
            "para o jogo) e Multitarefa (não mexe no app que você está usando). "
            "Nenhum encerra processos; o resultado mostra a memória disponível antes e depois."
        ),
        "suggestions": [{"goto": "memoria", "label": "Abrir Memória"}],
    },
    {
        "key": "restauracao",
        "keywords": ("restaurar", "restauracao", "desfazer", "desfaco", "desfaço",
                     "rollback", "voltar ao padrao"),
        "text": (
            "A Central de restauração fica na página Boost: ela lista tudo que o Open mudou e "
            "guardou backup (efeitos visuais, plano de energia, Game Mode e inicializações em "
            "quarentena) e restaura item por item, com confirmação. Depois de restaurar, o item "
            "some da lista. Nada é apagado sem backup reversível."
        ),
        "suggestions": [{"goto": "boost", "label": "Abrir Boost"}],
    },
    {
        "key": "otimizacao-automatica",
        "keywords": ("otimizacao automatica", "recomendacao", "recomendacoes",
                     "plano de otimizacao", "otimizar automatico"),
        "text": (
            "A Otimização automática fica no Dashboard e é só um plano: o Open mede RAM, "
            "temporários, lixeira, disco, inicialização e energia, e sugere o que faz sentido "
            "com risco e prioridade. Nada é aplicado sozinho - cada sugestão reusa uma ação "
            "existente e você confirma antes."
        ),
        "suggestions": [{"goto": "dashboard", "label": "Abrir Dashboard"}],
    },
    {
        "key": "gpu",
        "keywords": ("gpu", "placa de video", "memoria de video"),
        "text": (
            "O cartão GPU fica na página Desempenho: mostra nome, driver, memória quando o "
            "Windows informa e o uso da GPU pelos contadores do sistema. GPU integrada roda "
            "bem o básico, mas limita jogos pesados; dedicada (NVIDIA/AMD/Intel Arc) aguenta "
            "muito mais. Eu nunca instalo driver - atualize pelo site do fabricante."
        ),
        "suggestions": [{"goto": "desempenho", "label": "Abrir Desempenho"}],
    },
    {
        "key": "estilo",
        "keywords": ("qualidade visual", "transparencia", "transparente", "vidro",
                     "cor das letras", "cor do app", "personalizacao"),
        "text": (
            "Na página Personalização você muda a cor de destaque do app, a cor das letras, a "
            "densidade, o vidro (leve/forte/ultra transparente) e a qualidade visual "
            "(automática, ultra, equilibrada, leve ou efeitos mínimos). Em PCs mais fracos, "
            "'leve' ou 'mínima' deixam a interface mais rápida; as escolhas ficam salvas."
        ),
        "suggestions": [{"goto": "personalizacao", "label": "Abrir Personalização"}],
    },
)


def _assistant_faq_match(question: str) -> dict | None:
    words = re.findall(r"[a-z0-9]+", question)
    for item in _ASSISTANT_FAQ:
        if any(_assistant_keyword_hit(keyword, question, words) for keyword in item["keywords"]):
            return item
    return None


# Perguntas de continuação reaproveitam o tema da conversa recente.
_ASSISTANT_FOLLOW_UPS = (
    "por que",
    "porque",
    "como resolvo",
    "como resolver",
    "mostra mais",
    "detalha",
    "explica melhor",
    "e agora",
    "continua",
    "mais detalhes",
)


def _assistant_follow_up(question: str, history: list[dict] | None) -> str | None:
    if not history:
        return None
    if not any(cue in question for cue in _ASSISTANT_FOLLOW_UPS):
        return None
    for message in reversed(history[-6:]):
        if str(message.get("role")) != "user":
            continue
        intent = _assistant_intent(_assistant_norm(message.get("text") or ""))
        if intent and intent != "ajuda":
            return intent
    return None


# Sugestões do fallback, por assunto detectado na pergunta.
_ASSISTANT_RELATED = (
    ("ram", ("ram", "memoria", "lento", "pesado"), "O que está pesando?"),
    ("disco", ("disco", "espaco", "cheio", "armazenamento"), "Meu disco está cheio, e agora?"),
    ("fps", ("jogo", "fps", "desempenho", "travar"), "Como melhorar FPS?"),
    ("internet", ("internet", "ping", "dns", "rede", "wifi"), "Minha internet está lenta"),
    ("nota", ("nota", "score", "pontuacao"), "Por que minha nota está baixa?"),
    ("seguranca", ("virus", "antivirus", "defender", "seguranca"), "A segurança está em dia?"),
    ("limpeza", ("limpar", "lixo", "lixeira", "temporario"), "O que dá para limpar agora?"),
)
_ASSISTANT_DEFAULT_SUGGESTIONS = (
    "Por que minha nota está baixa?",
    "O que está pesando?",
    "Como melhorar FPS?",
)


def _assistant_related_questions(question: str) -> list[str]:
    """3 perguntas relacionadas ao que o usuário mencionou (fallback)."""
    picked: list[str] = []
    for _key, words, suggestion in _ASSISTANT_RELATED:
        if any(word in question for word in words) and suggestion not in picked:
            picked.append(suggestion)
    for suggestion in _ASSISTANT_DEFAULT_SUGGESTIONS:
        if suggestion not in picked:
            picked.append(suggestion)
    return picked[:3]


def _assistant_reply_composed(context: dict, intents: list[str]) -> tuple[str, list[dict]]:
    parts: list[str] = []
    suggestions: list[dict] = []
    for intent in intents[:2]:
        handler = _ASSISTANT_REPLIES.get(intent)
        if handler is None:
            continue
        text, items = handler(context)
        parts.append(text)
        suggestions.extend(items)
    return "\n\n".join(parts), suggestions


_ASSISTANT_REPLIES = {
    "nota": _assistant_reply_score,
    "ram": _assistant_reply_ram,
    "disco": _assistant_reply_disk,
    "processos": _assistant_reply_processes,
    "limpeza": _assistant_reply_clean,
    "seguranca": _assistant_reply_security,
    "fps": _assistant_reply_fps,
    "internet": _assistant_reply_internet,
    "lentidao": _assistant_reply_slow,
}


def assistant_answer(
    question: str,
    context: dict | None = None,
    history: list[dict] | None = None,
) -> dict:
    """Resposta curta em pt-BR: FAQ, base do app, dados reais e fallback.

    ``history`` são as últimas mensagens (role/text) para continuar o assunto.
    Devolve ``text``, ``intent``, ``source`` ("rules"), ``known`` e
    ``suggestions`` (``action``, ``goto`` ou ``prompt``). Nunca executa nada.
    """
    context = context if isinstance(context, dict) else assistant_context()
    normalized = _assistant_norm(question)
    intent: str | None = None
    known = True
    if re.match(r"^(oi|ola|opa|bom dia|boa tarde|boa noite|e ai)\b", normalized):
        text, suggestions = _assistant_reply_greeting()
        intent = "saudacao"
    else:
        faq = _assistant_faq_match(normalized)
        page = _assistant_page_match(normalized)
        scored = _assistant_intents(normalized)
        data_intents = [name for name, _hits in scored if name != "ajuda"]
        # "lentidão" é sintoma geral: só entra sozinho, senão o tema específico manda.
        if "lentidao" in data_intents and len(data_intents) > 1:
            data_intents.remove("lentidao")
        learning = any(cue in normalized for cue in _ASSISTANT_LEARNING_CUES)
        if faq is not None:
            text, suggestions = faq["text"], list(faq["suggestions"])
            intent = f"faq:{faq['key']}"
        elif page is not None and (learning or not scored or scored[0][0] == "ajuda"):
            text, suggestions = _assistant_reply_page(page)
            intent = f"pagina:{page['key']}"
        elif len(data_intents) >= 2:
            text, suggestions = _assistant_reply_composed(context, data_intents)
            intent = "+".join(data_intents[:2])
        elif data_intents:
            text, suggestions = _ASSISTANT_REPLIES[data_intents[0]](context)
            intent = data_intents[0]
        elif scored and scored[0][0] == "ajuda":
            text, suggestions = _assistant_reply_help()
            intent = "ajuda"
        else:
            continuation = _assistant_follow_up(normalized, history)
            if continuation:
                text, suggestions = _ASSISTANT_REPLIES[continuation](context)
                intent = f"continuacao:{continuation}"
            else:
                text, suggestions = _assistant_reply_unknown(normalized)
                intent = None
                known = False
    seen: set[str] = set()
    unique: list[dict] = []
    for suggestion in suggestions:
        key = str(
            suggestion.get("action")
            or suggestion.get("goto")
            or suggestion.get("prompt")
            or suggestion.get("label")
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(suggestion)
    return {
        "text": text,
        "intent": intent,
        "source": "rules",
        "known": known,
        "suggestions": unique[:3],
    }


# ---------------------------------------------------------------------------
# Ollama (LLM local opcional): detecção curta e conversa com o contexto
# ---------------------------------------------------------------------------
_OLLAMA_URL_RE = re.compile(r"^https?://[^\s]+$", re.IGNORECASE)


def _ollama_base(base_url: str | None) -> str:
    url = str(base_url or "").strip().rstrip("/")
    if not url:
        return ""
    if not _OLLAMA_URL_RE.match(url) or len(url) > 200:
        raise ValueError("Endereço do Ollama inválido: use algo como http://localhost:11434.")
    return url


def ollama_models(base_url: str | None = None, timeout: float = 2.0) -> dict:
    """Modelos do Ollama em ``/api/tags`` (timeout curto; nada é instalado).

    Sem ``base_url`` usa o valor salvo em settings.json. Nunca lança para o
    resto do app: devolve ``ok=False`` com uma explicação.
    """
    try:
        url = _ollama_base(
            base_url if base_url is not None else load_settings().get("ollama_url")
        )
    except ValueError as exc:
        return {"ok": False, "models": [], "error": str(exc)}
    if not url:
        return {"ok": False, "models": [], "error": "Servidor Ollama não configurado."}
    try:
        with urllib.request.urlopen(f"{url}/api/tags", timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8", "replace") or "{}")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {"ok": False, "models": [], "error": f"Ollama indisponível ({exc})"[:200]}
    models = []
    for item in (data.get("models") or []) if isinstance(data, dict) else []:
        if isinstance(item, dict) and item.get("name"):
            models.append({"name": str(item["name"]), "size": item.get("size")})
    models.sort(key=lambda item: item["name"].lower())
    return {"ok": True, "models": models, "error": None}


def _assistant_context_summary(context: dict) -> str:
    """Contexto compacto em texto para o prompt do modelo local."""
    parts: list[str] = []
    score = context.get("score") or {}
    if score:
        axes = ", ".join(
            f"{axis.get('label')} {axis.get('value')}/100"
            for axis in score.get("axes") or []
            if isinstance(axis, dict)
        )
        parts.append(f"Pontuação: {score.get('score')}/100 ({score.get('grade')}). Eixos: {axes}.")
    ram = context.get("ram") or {}
    if ram:
        parts.append(
            f"RAM: {format_percent(ram.get('percent') or 0)} de {format_bytes(ram.get('total') or 0)}; "
            f"swap {format_percent(ram.get('swap_percent') or 0)}."
        )
    processes = context.get("processes") or []
    if processes:
        parts.append(
            "Top processos por RAM: "
            + ", ".join(f"{item.get('name')} {format_bytes(item.get('rss') or 0)}" for item in processes[:3])
            + "."
        )
    disks = context.get("disks") or []
    if disks:
        parts.append(
            "Discos: "
            + ", ".join(f"{disk.get('mountpoint')} {format_percent(disk.get('percent') or 0)}" for disk in disks)
            + "."
        )
    parts.append(f"Limpeza: {_assistant_trash_text(context)}; {_assistant_temp_text(context)}.")
    defender = context.get("defender") or {}
    if defender:
        parts.append(
            f"Defender: ativo={defender.get('enabled')}, tempo real={defender.get('realtime')}, "
            f"assinaturas {defender.get('signature_age_days')} dia(s)."
        )
    ping = context.get("ping") or {}
    if ping.get("ms") is not None:
        parts.append(f"Latência: {ping['ms']} ms.")
    return "\n".join(parts)


def ollama_chat(
    base_url: str,
    model: str,
    question: str,
    context: dict,
    timeout: float = 60.0,
) -> dict:
    """POST /api/chat no Ollama com o contexto do app (sem chave de API)."""
    try:
        url = _ollama_base(base_url)
    except ValueError as exc:
        return {"ok": False, "text": "", "error": str(exc)}
    model = str(model or "").strip()
    if not url or not model:
        return {"ok": False, "text": "", "error": "Servidor ou modelo do Ollama não configurado."}
    system = (
        "Você é o assistente do Open, um otimizador de PC para Windows. "
        "Responda em português do Brasil, curto e direto, usando os dados reais abaixo. "
        "Nunca invente números; se faltar um dado, diga que não sabe. "
        "Não peça senhas nem dados pessoais.\n\nDADOS DO APP:\n"
        + _assistant_context_summary(context)
    )
    body = json.dumps(
        {
            "model": model,
            "stream": False,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": str(question or "")[:1000]},
            ],
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        f"{url}/api/chat",
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8", "replace") or "{}")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {"ok": False, "text": "", "error": f"Ollama não respondeu ({exc})"[:200]}
    message = ((data.get("message") or {}) if isinstance(data, dict) else {}).get("content")
    text = str(message or "").strip()
    if not text:
        return {"ok": False, "text": "", "error": "O modelo não devolveu texto."}
    return {"ok": True, "text": text[:4000], "error": None}


# ---------------------------------------------------------------------------
# Xbox Game Bar e overlay do Turbo (janelinha sempre-no-topo)
# ---------------------------------------------------------------------------
GAME_BAR_KEYS = (
    (r"System\GameConfigStore", "GameDVR_Enabled"),
    (r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled"),
)


def game_bar_status() -> dict:
    """Estado do Xbox Game Bar (registro HKCU + processo), somente leitura."""
    winreg = _winreg()
    values = {}
    for subkey, name in GAME_BAR_KEYS:
        current = _reg_read(winreg.HKEY_CURRENT_USER, subkey, name)
        values[name] = current.get("value") if current.get("exists") else None
    running = False
    for proc in psutil.process_iter(["name"]):
        try:
            if "gamebar" in (proc.info.get("name") or "").lower():
                running = True
                break
        except psutil.Error:
            continue
    return {
        "enabled": values.get("GameDVR_Enabled") not in (0,),
        "values": values,
        "running": running,
        "package": None,
        "error": None,
    }


def game_bar_ensure() -> dict:
    """Tenta ativar o Xbox Game Bar sem admin (registro HKCU) e avisa se faltar.

    Não inicia serviços privilegiados: liga os valores do GameDVR e orienta a
    usar Win+G. Se o app do Game Bar não estiver instalado, avisa.
    """
    if not IS_WINDOWS:
        return {"ok": False, "message": "Disponível apenas no Windows.", "status": None}
    package = ""
    try:
        package = _powershell(
            "Get-AppxPackage Microsoft.XboxGamingOverlay -ErrorAction SilentlyContinue | "
            "Select-Object -First 1 -ExpandProperty Name",
            timeout=25,
        )
    except Exception:
        package = ""
    winreg = _winreg()
    changed: list[str] = []
    try:
        for subkey, name in GAME_BAR_KEYS:
            current = _reg_read(winreg.HKEY_CURRENT_USER, subkey, name)
            if current.get("exists") and current.get("value"):
                continue
            _reg_write(winreg.HKEY_CURRENT_USER, subkey, name, winreg.REG_DWORD, 1)
            changed.append(name)
    except OSError as exc:
        return {
            "ok": False,
            "message": f"Não foi possível ativar o Game Bar: {exc}. Pode exigir administrador.",
            "status": game_bar_status(),
        }
    status = game_bar_status()
    status["package"] = package or None
    if not package:
        message = (
            "O Xbox Game Bar não foi encontrado (instale pela Microsoft Store - pode exigir admin). "
            "O overlay do Laren continua funcionando."
        )
    elif changed:
        message = (
            f"Xbox Game Bar ativado ({', '.join(changed)}). Pressione Win+G durante o jogo; "
            "o FPS real do jogo aparece no Game Bar."
        )
    else:
        message = "Xbox Game Bar já estava ativado. Pressione Win+G durante o jogo."
    return {"ok": bool(package), "message": message, "status": status}


_OVERLAY_LOCK = threading.Lock()
_OVERLAY: dict = {
    "thread": None,
    "stop": None,
    "fps": None,
    "latency": None,
    "error": None,
}


def overlay_active() -> bool:
    with _OVERLAY_LOCK:
        thread = _OVERLAY.get("thread")
    return bool(thread and thread.is_alive())


def overlay_fps_update(fps) -> dict:
    """Guarda o FPS medido pela interface (rAF) e diz se o overlay está aberto."""
    try:
        value = max(0.0, min(float(fps), 1000.0))
    except (TypeError, ValueError):
        value = None
    with _OVERLAY_LOCK:
        _OVERLAY["fps"] = value
    return {"active": overlay_active()}


def _overlay_latency_worker(stop_event: threading.Event) -> None:
    while not stop_event.wait(3.0):
        try:
            value = round(ping_latency(timeout=0.5), 1)
        except OSError:
            value = None
        with _OVERLAY_LOCK:
            _OVERLAY["latency"] = value


def _overlay_main(stop_event: threading.Event, started: threading.Event) -> None:
    """Janela tkinter 220x70, sempre no topo, arrastável, com × para fechar."""
    try:
        import tkinter as tk
    except Exception as exc:  # pragma: no cover - depende do ambiente
        with _OVERLAY_LOCK:
            _OVERLAY["error"] = f"tkinter indisponível: {exc}"
        started.set()
        return
    root = None
    try:
        root = tk.Tk()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.attributes("-alpha", 0.92)
        width, height = 220, 70
        screen = root.winfo_screenwidth()
        root.geometry(f"{width}x{height}+{max(10, screen - width - 24)}+18")
        frame = tk.Frame(root, bg="#0b0e14", highlightthickness=1, highlightbackground="#2a3348")
        frame.pack(fill="both", expand=True)
        title = tk.Label(
            frame, text="Turbo · Laren", fg="#e8edf6", bg="#0b0e14",
            font=("Segoe UI", 8, "bold"), anchor="w",
        )
        title.place(x=10, y=5)
        close = tk.Label(
            frame, text="×", fg="#8b95a7", bg="#0b0e14",
            font=("Segoe UI", 10, "bold"), cursor="hand2",
        )
        close.place(x=width - 24, y=3)
        close.bind("<Button-1>", lambda _event: stop_event.set())
        stats = tk.Label(
            frame, text="…", fg="#9fb0c9", bg="#0b0e14",
            font=("Consolas", 8), justify="left", anchor="w",
        )
        stats.place(x=10, y=23)
        drag_state = {"x": 0, "y": 0}

        def press(event):
            drag_state["x"], drag_state["y"] = event.x, event.y

        def drag(event):
            root.geometry(f"+{event.x_root - drag_state['x']}+{event.y_root - drag_state['y']}")

        for widget in (frame, title, stats):
            widget.bind("<ButtonPress-1>", press)
            widget.bind("<B1-Motion>", drag)

        def tick() -> None:
            if stop_event.is_set():
                root.destroy()
                return
            with _OVERLAY_LOCK:
                fps = _OVERLAY.get("fps")
                latency = _OVERLAY.get("latency")
            cpu = psutil.cpu_percent(interval=None)
            ram = psutil.virtual_memory().percent
            fps_text = f"{fps:.0f}" if isinstance(fps, (int, float)) else "–"
            latency_text = f"{latency:.0f}" if isinstance(latency, (int, float)) else "–"
            stats.config(
                text=f"FPS app {fps_text}   CPU {cpu:.0f}%   RAM {ram:.0f}%\n"
                f"Latência {latency_text} ms"
            )
            root.after(1000, tick)

        threading.Thread(
            target=_overlay_latency_worker, args=(stop_event,), daemon=True
        ).start()
        started.set()
        tick()
        root.mainloop()
    except Exception as exc:  # pragma: no cover - depende do ambiente
        with _OVERLAY_LOCK:
            _OVERLAY["error"] = str(exc)[:200]
        started.set()
        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass
    finally:
        with _OVERLAY_LOCK:
            _OVERLAY["thread"] = None
            _OVERLAY["stop"] = None


def overlay_start() -> dict:
    """Abre a janelinha do Turbo (220x70, sempre no topo, arrastável)."""
    if not IS_WINDOWS:
        return {"ok": False, "message": "O overlay está disponível apenas no Windows."}
    with _OVERLAY_LOCK:
        thread = _OVERLAY.get("thread")
        if thread and thread.is_alive():
            return {"ok": True, "message": "O overlay do Turbo já está aberto."}
        stop_event = threading.Event()
        started = threading.Event()
        _OVERLAY.update(
            {"stop": stop_event, "fps": None, "latency": None, "error": None}
        )
        thread = threading.Thread(
            target=_overlay_main,
            args=(stop_event, started),
            daemon=True,
            name="turbo-overlay",
        )
        _OVERLAY["thread"] = thread
        thread.start()
    started.wait(timeout=3.0)
    with _OVERLAY_LOCK:
        error = _OVERLAY.get("error")
    if error:
        return {"ok": False, "message": f"Não foi possível abrir o overlay: {error}"}
    if not overlay_active():
        return {"ok": False, "message": "O overlay não iniciou (a janela não abriu)."}
    return {"ok": True, "message": "Overlay do Turbo aberto (arraste para mover, × fecha)."}


def overlay_stop() -> dict:
    with _OVERLAY_LOCK:
        stop_event = _OVERLAY.get("stop")
    if stop_event is None:
        return {"ok": True, "message": "O overlay não estava aberto."}
    stop_event.set()
    return {"ok": True, "message": "Overlay do Turbo fechado."}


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
        "controlled_folder_access": None,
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
        "$p = Get-MpPreference -ErrorAction SilentlyContinue; "
        "[pscustomobject]@{ enabled = [bool]$s.AntivirusEnabled; realtime = [bool]$s.RealTimeProtectionEnabled; "
        "cfa = $(if ($p) { [int]$p.EnableControlledFolderAccess } else { -1 }); "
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
    cfa_raw = data.get("cfa")
    try:
        cfa = int(cfa_raw) if cfa_raw is not None else -1
    except (TypeError, ValueError):
        cfa = -1
    cfa_names = {0: "inativo", 1: "ativo", 2: "auditoria"}
    return {
        "available": True,
        "enabled": bool(data.get("enabled")),
        "realtime": bool(data.get("realtime")),
        "controlled_folder_access": cfa_names.get(cfa, "–"),
        "signature_version": data.get("signatureVersion"),
        "signature_age_days": data.get("signatureAge"),
        "last_quick_scan": data.get("lastQuickScan") or None,
        "last_full_scan": data.get("lastFullScan") or None,
        "error": None,
    }


def recent_threats(limit: int = 8) -> list[dict]:
    """Detecções recentes do Defender (nome, severidade, hora e caminho)."""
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
        "files = $(if ($_.Resources) { ($_.Resources -join '; ') } else { '' }); "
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
        files = str(entry.get("files") or "")
        items.append(
            {
                "name": str(entry.get("name") or ""),
                "severity": severity_names.get(severity_id, "Desconhecida"),
                "severity_id": severity_id,
                "time": str(entry.get("time") or ""),
                "files": files[:300],
                "action": str(entry.get("action") or ""),
            }
        )
    return items


def defender_full_scan() -> dict:
    """Dispara a verificação completa do Defender (demorada; pode exigir admin)."""
    if not IS_WINDOWS:
        raise OSError("Disponível apenas no Windows.")
    result = _run_hidden(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "Start-MpScan -ScanType FullScan",
        ],
        timeout=3600,
    )
    if result.returncode != 0:
        detail = " ".join(
            (_decode_output(result.stderr) + " " + _decode_output(result.stdout)).split()
        )[:200]
        hint = "" if is_admin() else " Execute o OpenOptimizer como administrador."
        return {"ok": False, "message": f"Não foi possível concluir a verificação completa.{hint} {detail}".strip()}
    return {"ok": True, "message": "Verificação completa do Defender concluída."}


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
    service = None
    try:
        service = psutil.win_service_get("MBAMService").status()
    except Exception:
        service = None
    return {
        "installed": installed,
        "running": running,
        "version": version,
        "registered": bool(registered),
        "exe": _find_malwarebytes_exe(location),
        "service": service,
    }


def open_malwarebytes_scan() -> str:
    """Abre o Malwarebytes para o usuário iniciar o scan na própria janela."""
    message = open_malwarebytes()
    return message + " Use o Scanner na janela do Malwarebytes para verificar o PC."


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
# Mullvad VPN: controle real pelo CLI oficial
# ---------------------------------------------------------------------------
# Ações (conectar/desconectar/mudar país) só acontecem por clique do usuário;
# o autoteste apenas LÊ o estado. Nenhum dado de conta é lido ou registrado.
MULLVAD_CLI_CANDIDATES = (
    r"C:\Program Files\Mullvad VPN\resources\mullvad.exe",
    r"C:\Program Files (x86)\Mullvad VPN\resources\mullvad.exe",
)
MULLVAD_TIMEOUT = 10.0  # consultas e mudanças de relay
MULLVAD_ACTION_TIMEOUT = 20.0  # conectar/desconectar
_MULLVAD_COUNTRY_RE = re.compile(r"^[a-z]{2}$")
# Números de conta do Mullvad têm 16 dígitos: nunca vão para a interface/log.
_MULLVAD_ACCOUNT_RE = re.compile(r"\b\d{16}\b")

MULLVAD_COUNTRIES = (
    {"code": "br", "name": "Brasil"},
    {"code": "us", "name": "EUA"},
    {"code": "de", "name": "Alemanha"},
    {"code": "gb", "name": "Reino Unido"},
    {"code": "ca", "name": "Canadá"},
    {"code": "jp", "name": "Japão"},
    {"code": "se", "name": "Suécia"},
    {"code": "nl", "name": "Países Baixos"},
    {"code": "fr", "name": "França"},
    {"code": "ch", "name": "Suíça"},
)

_MULLVAD_STATE_LABELS = {
    "connected": "Conectado",
    "connecting": "Conectando",
    "disconnecting": "Desconectando",
    "disconnected": "Desconectado",
    "blocked": "Bloqueado (lockdown)",
    "error": "Erro",
    "unknown": "Desconhecido",
}


def mullvad_cli_path() -> str | None:
    """Caminho do CLI oficial do Mullvad (None quando não está instalado)."""
    for candidate in MULLVAD_CLI_CANDIDATES:
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


def _mullvad_redact(text: str) -> str:
    """Oculta possíveis números de conta do Mullvad em mensagens."""
    return _MULLVAD_ACCOUNT_RE.sub("••••••••••••••••", str(text or ""))


def _mullvad_run(args: list[str], timeout: float = MULLVAD_TIMEOUT) -> subprocess.CompletedProcess:
    """Executa o CLI do Mullvad escondido, com timeout e erros amigáveis."""
    exe = mullvad_cli_path()
    if not exe:
        raise OSError("O Mullvad VPN não está instalado nesta máquina (mullvad.net).")
    try:
        return _run_hidden([exe, *args], timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise OSError(
            "O Mullvad não respondeu a tempo; verifique se o serviço está rodando."
        ) from exc
    except OSError as exc:
        raise OSError(f"Não foi possível executar o Mullvad: {exc}") from exc


def _mullvad_output(result: subprocess.CompletedProcess) -> str:
    return " ".join(
        (_decode_output(result.stdout) + " " + _decode_output(result.stderr)).split()
    )


def _mullvad_error(result: subprocess.CompletedProcess) -> str:
    text = _mullvad_redact(_mullvad_output(result))
    return text[:200] or f"código {result.returncode}"


def _mullvad_status_base() -> dict:
    return {
        "state": "unknown",
        "state_label": _MULLVAD_STATE_LABELS["unknown"],
        "connected": False,
        "connecting": False,
        "relay": None,
        "location": None,
        "ip": None,
        "lockdown": None,
        "detail": None,
    }


def _mullvad_place(country: str, city: str) -> str | None:
    parts = [part for part in (str(country or "").strip(), str(city or "").strip()) if part]
    return ", ".join(parts) or None


def _parse_mullvad_status_json(text: str) -> dict | None:
    """Primeira linha JSON válida de ``mullvad status -j`` (tolerante)."""
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("state"):
            return data
    return None


def _mullvad_status_from_data(data: dict) -> dict:
    """Normaliza o JSON do status (mesmo formato em conectado/desconectado)."""
    info = _mullvad_status_base()
    state = str(data.get("state") or "").lower() or "unknown"
    details = data.get("details") if isinstance(data.get("details"), dict) else {}
    location = details.get("location") if isinstance(details.get("location"), dict) else {}
    exit_ip = bool(location.get("mullvad_exit_ip"))
    ipv4 = str(location.get("ipv4") or "").strip() or None
    info.update(
        {
            "state": state,
            "state_label": _MULLVAD_STATE_LABELS.get(state, state.title()),
            "connected": state == "connected",
            "connecting": state == "connecting",
            "relay": str(location.get("hostname") or "").strip() or None,
            "location": _mullvad_place(location.get("country"), location.get("city")),
            # O IP só é mostrado quando é o IP de saída da VPN.
            "ip": ipv4 if exit_ip else None,
            "lockdown": details.get("locked_down")
            if isinstance(details.get("locked_down"), bool)
            else None,
        }
    )
    if state == "error":
        cause = details.get("cause") if isinstance(details.get("cause"), dict) else {}
        info["detail"] = str(cause.get("reason") or "").strip() or None
    return info


def _parse_mullvad_status_text(text: str) -> dict:
    """Leitura tolerante da saída antiga em texto puro do ``mullvad status``."""
    info = _mullvad_status_base()
    lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]
    first = (lines[0] if lines else "").lower()
    if first.startswith("connected"):
        state = "connected"
    elif first.startswith("connecting"):
        state = "connecting"
    elif first.startswith("disconnecting"):
        state = "disconnecting"
    elif first.startswith("blocked"):
        state = "blocked"
    elif first.startswith("disconnected"):
        state = "blocked" if "lockdown" in first or "blocked" in first else "disconnected"
    elif first.startswith("error"):
        state = "error"
    else:
        state = "unknown"
    joined = " ".join(lines)
    hostname = re.search(r"\b([a-z]{2}-[a-z]{3}-[a-z]+-\d+)\b", joined, re.IGNORECASE)
    place = re.search(r"Visible location:\s*([^\.]+)\.", joined, re.IGNORECASE)
    ipv4 = re.search(r"IPv4:\s*([0-9.]+)", joined)
    info.update(
        {
            "state": state,
            "state_label": _MULLVAD_STATE_LABELS.get(state, state.title()),
            "connected": state == "connected",
            "connecting": state == "connecting",
            "relay": hostname.group(1).lower() if hostname else None,
            "location": place.group(1).strip() if place else None,
            "ip": ipv4.group(1) if ipv4 and state in ("connected", "connecting") else None,
        }
    )
    return info


def _parse_mullvad_relay_constraint(text: str) -> str | None:
    """Código do país configurado em ``mullvad relay get`` (ou "any")."""
    match = re.search(r"Location:\s*(.+)", str(text or ""), re.IGNORECASE)
    if not match:
        return None
    value = match.group(1).strip().lower()
    if value.startswith("any"):
        return "any"
    country = re.search(r"\bcountry\s+([a-z]{2})\b", value)
    if country:
        return country.group(1)
    if re.fullmatch(r"[a-z]{2}", value):
        return value
    return None


def mullvad_status() -> dict:
    """Estado do Mullvad (SOMENTE LEITURA): nunca conecta nem desconecta.

    Usa ``mullvad status -j`` (JSON estável) com queda para o texto puro em
    versões antigas do CLI. Também lê o país configurado (``relay get``).
    """
    base = {
        "installed": False,
        "available": False,
        **(_mullvad_status_base()),
        "relay_constraint": None,
        "error": None,
    }
    if not mullvad_cli_path():
        return {**base, "error": "Mullvad VPN não instalado."}
    try:
        result = _mullvad_run(["status", "-j"])
    except OSError as exc:
        return {**base, "installed": True, "error": str(exc)[:200]}
    if result.returncode != 0:
        return {
            **base,
            "installed": True,
            "error": f"O Mullvad retornou um erro: {_mullvad_error(result)}",
        }
    data = _parse_mullvad_status_json(_decode_output(result.stdout))
    info = (
        _mullvad_status_from_data(data)
        if data is not None
        else _parse_mullvad_status_text(_decode_output(result.stdout))
    )
    relay_constraint = None
    try:
        relay_result = _mullvad_run(["relay", "get"])
        if relay_result.returncode == 0:
            relay_constraint = _parse_mullvad_relay_constraint(
                _decode_output(relay_result.stdout) + _decode_output(relay_result.stderr)
            )
    except OSError:
        pass
    return {
        **base,
        **info,
        "installed": True,
        "available": True,
        "relay_constraint": relay_constraint,
    }


def mullvad_connect() -> dict:
    """Conecta o Mullvad - chamado apenas por clique do usuário."""
    try:
        result = _mullvad_run(["connect"], timeout=MULLVAD_ACTION_TIMEOUT)
    except OSError as exc:
        return {"ok": False, "message": f"Não foi possível conectar: {exc}", "status": mullvad_status()}
    if result.returncode != 0:
        return {
            "ok": False,
            "message": f"Não foi possível conectar: {_mullvad_error(result)}",
            "status": mullvad_status(),
        }
    status = mullvad_status()
    if status.get("connected"):
        where = status.get("location") or status.get("relay") or "relay"
        message = f"Conectado ao Mullvad ({where})."
    elif status.get("connecting"):
        message = "Conectando ao Mullvad…"
    else:
        message = "O Mullvad recebeu o pedido de conexão."
    return {"ok": True, "message": message, "status": status}


def mullvad_disconnect() -> dict:
    """Desconecta o Mullvad - chamado apenas por clique do usuário."""
    try:
        result = _mullvad_run(["disconnect"], timeout=MULLVAD_ACTION_TIMEOUT)
    except OSError as exc:
        return {"ok": False, "message": f"Não foi possível desconectar: {exc}", "status": mullvad_status()}
    if result.returncode != 0:
        return {
            "ok": False,
            "message": f"Não foi possível desconectar: {_mullvad_error(result)}",
            "status": mullvad_status(),
        }
    return {"ok": True, "message": "Mullvad desconectado.", "status": mullvad_status()}


def mullvad_set_location(codigo_pais: str) -> dict:
    """Define o país do relay (ex.: "br"): ``mullvad relay set location <código>``."""
    code = str(codigo_pais or "").strip().lower()
    if not _MULLVAD_COUNTRY_RE.match(code):
        return {
            "ok": False,
            "message": "Código de país inválido: use duas letras minúsculas (ex.: br, us).",
        }
    try:
        result = _mullvad_run(["relay", "set", "location", code])
    except OSError as exc:
        return {"ok": False, "message": f"Não foi possível mudar o país: {exc}"}
    if result.returncode != 0:
        return {"ok": False, "message": f"Não foi possível mudar o país: {_mullvad_error(result)}"}
    name = next((item["name"] for item in MULLVAD_COUNTRIES if item["code"] == code), code.upper())
    return {
        "ok": True,
        "message": f"Servidor do Mullvad definido para {name} ({code}).",
        "country": code,
    }


def mullvad_lockdown(ativo: bool | None = None) -> dict:
    """Estado do lockdown mode - SOMENTE LEITURA (``mullvad lockdown-mode get``).

    ``ativo`` só serve de conferência: o OpenOptimizer nunca altera o lockdown
    sem um botão dedicado e confirmação explícita do usuário.
    """
    try:
        result = _mullvad_run(["lockdown-mode", "get"])
    except OSError as exc:
        return {"available": False, "enabled": None, "changed": False, "message": str(exc)[:200]}
    if result.returncode != 0:
        return {
            "available": False,
            "enabled": None,
            "changed": False,
            "message": _mullvad_error(result),
        }
    text = _mullvad_output(result).lower().rstrip(".")
    enabled = text.endswith("on") or text.endswith("ativado")
    if ativo is not None and bool(ativo) != enabled:
        return {
            "available": True,
            "enabled": enabled,
            "changed": False,
            "message": "O lockdown mode não é alterado pelo OpenOptimizer (somente leitura).",
        }
    return {
        "available": True,
        "enabled": enabled,
        "changed": False,
        "message": f"Lockdown mode: {'ligado' if enabled else 'desligado'}.",
    }


# ---------------------------------------------------------------------------
# Cloudflare WARP ("Open VPN" grátis): controle pelo warp-cli
# ---------------------------------------------------------------------------
# Igual ao Mullvad: ações só por clique do usuário; o autoteste só lê.
WARP_CLI_CANDIDATES = (
    r"C:\Program Files\Cloudflare\Cloudflare WARP\warp-cli.exe",
    r"C:\Program Files (x86)\Cloudflare\Cloudflare WARP\warp-cli.exe",
)
WARP_TIMEOUT = 10.0
WARP_ACTION_TIMEOUT = 20.0

_WARP_STATE_LABELS = {
    "connected": "Conectado",
    "connecting": "Conectando",
    "disconnecting": "Desconectando",
    "disconnected": "Desconectado",
    "unknown": "Desconhecido",
}


def warp_cli_path() -> str | None:
    """Caminho do warp-cli.exe (None quando o WARP não está instalado)."""
    for candidate in WARP_CLI_CANDIDATES:
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


def _warp_run(args: list[str], timeout: float = WARP_TIMEOUT) -> subprocess.CompletedProcess:
    exe = warp_cli_path()
    if not exe:
        raise OSError("O Cloudflare WARP não está instalado nesta máquina (one.one.one.one).")
    try:
        return _run_hidden([exe, *args], timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise OSError(
            "O WARP não respondeu a tempo; verifique se o serviço está rodando."
        ) from exc
    except OSError as exc:
        raise OSError(f"Não foi possível executar o WARP: {exc}") from exc


def _warp_error(result: subprocess.CompletedProcess) -> str:
    text = " ".join(
        (_decode_output(result.stdout) + " " + _decode_output(result.stderr)).split()
    )
    return text[:200] or f"código {result.returncode}"


def _parse_warp_status(text: str) -> dict:
    """Interpreta ``warp-cli status`` ("Status update: ..." + "Reason: ...")."""
    state_match = re.search(r"Status update:\s*(.+)", str(text or ""), re.IGNORECASE)
    reason_match = re.search(r"Reason:\s*(.+)", str(text or ""), re.IGNORECASE)
    raw = state_match.group(1).strip() if state_match else ""
    lowered = raw.lower()
    if lowered.startswith("connected"):
        state = "connected"
    elif lowered.startswith("connecting"):
        state = "connecting"
    elif lowered.startswith("disconnected"):
        state = "disconnected"
    elif lowered.startswith("disconnecting"):
        state = "disconnecting"
    else:
        state = "unknown"
    return {
        "state": state,
        "state_label": _WARP_STATE_LABELS.get(state, raw or "Desconhecido"),
        "raw_state": raw or None,
        "connected": state == "connected",
        "connecting": state == "connecting",
        "reason": reason_match.group(1).strip() if reason_match else None,
    }


def warp_status() -> dict:
    """Estado do Cloudflare WARP (SOMENTE LEITURA): nunca conecta sozinho."""
    base = {
        "installed": False,
        "available": False,
        "state": "unknown",
        "state_label": "Desconhecido",
        "raw_state": None,
        "connected": False,
        "connecting": False,
        "reason": None,
        "error": None,
    }
    if not warp_cli_path():
        return {**base, "error": "Cloudflare WARP não instalado."}
    try:
        result = _warp_run(["status"])
    except OSError as exc:
        return {**base, "installed": True, "error": str(exc)[:200]}
    text = _decode_output(result.stdout) + " " + _decode_output(result.stderr)
    if result.returncode != 0:
        return {**base, "installed": True, "error": f"O WARP retornou um erro: {_warp_error(result)}"}
    return {**base, "installed": True, "available": True, **_parse_warp_status(text)}


def warp_connect() -> dict:
    """Conecta o WARP - chamado apenas por clique do usuário."""
    try:
        result = _warp_run(["connect"], timeout=WARP_ACTION_TIMEOUT)
    except OSError as exc:
        return {"ok": False, "message": f"Não foi possível conectar: {exc}", "status": warp_status()}
    if result.returncode != 0:
        return {
            "ok": False,
            "message": f"Não foi possível conectar: {_warp_error(result)}",
            "status": warp_status(),
        }
    status = warp_status()
    if status.get("connected"):
        message = "Conectado ao Cloudflare WARP."
    elif status.get("connecting"):
        message = "Conectando ao Cloudflare WARP…"
    else:
        message = "O WARP recebeu o pedido de conexão."
    return {"ok": True, "message": message, "status": status}


def warp_disconnect() -> dict:
    """Desconecta o WARP - chamado apenas por clique do usuário."""
    try:
        result = _warp_run(["disconnect"], timeout=WARP_ACTION_TIMEOUT)
    except OSError as exc:
        return {"ok": False, "message": f"Não foi possível desconectar: {exc}", "status": warp_status()}
    if result.returncode != 0:
        return {
            "ok": False,
            "message": f"Não foi possível desconectar: {_warp_error(result)}",
            "status": warp_status(),
        }
    return {"ok": True, "message": "Cloudflare WARP desconectado.", "status": warp_status()}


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
        "possible_leaks": memory_leak_suspects(),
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
# Verificador heurístico (NÃO substitui um antivírus)
# ---------------------------------------------------------------------------
RISK_ORDER = {"alto": 0, "medio": 1, "info": 2}


def _signature_statuses(paths: list[str]) -> dict[str, dict]:
    """Authenticode de vários arquivos em uma única chamada do PowerShell."""
    unique: list[str] = []
    for path in paths:
        text = os.path.expandvars(str(path or "").strip())
        if text and text not in unique:
            unique.append(text)
    unique = unique[:24]
    if not unique:
        return {}
    quoted = ", ".join("'" + path.replace("'", "''") + "'" for path in unique)
    script = (
        "$paths = @(" + quoted + "); "
        "$items = $paths | Where-Object { Test-Path -LiteralPath $_ } | ForEach-Object { "
        "$sig = Get-AuthenticodeSignature -LiteralPath $_ -ErrorAction SilentlyContinue; "
        "[pscustomobject]@{ path = $_; status = $(if ($sig) { [string]$sig.Status } else { 'Desconhecida' }); "
        "signer = $(if ($sig -and $sig.SignerCertificate) { $sig.SignerCertificate.Subject } else { '' }) } }; "
        "ConvertTo-Json -InputObject @($items) -Compress -Depth 3"
    )
    data = _as_list(_powershell_json(script, timeout=90))
    result: dict[str, dict] = {}
    for entry in data:
        if not isinstance(entry, dict):
            continue
        path = str(entry.get("path") or "")
        result[path] = {
            "status": str(entry.get("status") or ""),
            "signer": str(entry.get("signer") or ""),
        }
    return result


def _suspicious_tasks() -> list[dict]:
    """Tarefas agendadas cujas ações apontam para pastas temporárias."""
    script = (
        "$items = @(); Get-ScheduledTask -ErrorAction SilentlyContinue | ForEach-Object { "
        "$task = $_; $task.Actions | ForEach-Object { "
        "$exec = [string]$_.Execute; "
        "if ($exec -and ($exec -like '*\\Temp\\*' -or $exec -like '*\\AppData\\*' -or $exec -like '*\\Downloads\\*')) { "
        "$items += [pscustomobject]@{ task = $task.TaskName; folder = $task.TaskPath; "
        "state = [string]$task.State; execute = $exec; arguments = [string]$_.Arguments } } } }; "
        "ConvertTo-Json -InputObject @($items) -Compress -Depth 3"
    )
    data = _as_list(_powershell_json(script, timeout=90))
    tasks = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        tasks.append(
            {
                "task": str(entry.get("task") or ""),
                "folder": str(entry.get("folder") or ""),
                "state": str(entry.get("state") or ""),
                "execute": str(entry.get("execute") or ""),
                "arguments": str(entry.get("arguments") or ""),
            }
        )
    return tasks


def _hosts_findings() -> list[dict]:
    """Linhas ativas do arquivo hosts além do padrão (localhost)."""
    path = os.path.join(
        os.environ.get("SystemRoot") or r"C:\Windows", "System32", "drivers", "etc", "hosts"
    )
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    active = []
    for line in text.splitlines():
        stripped = line.split("#", 1)[0].strip()
        if not stripped:
            continue
        parts = stripped.split()
        if len(parts) < 2:
            continue
        ip, names = parts[0], [name.lower() for name in parts[1:]]
        if ip in {"127.0.0.1", "::1"} and all(name == "localhost" for name in names):
            continue
        active.append(stripped)
    if not active:
        return []
    return [
        {
            "risk": "medio",
            "category": "Arquivo hosts",
            "title": f"{len(active)} entrada(s) ativa(s) no hosts além do padrão",
            "detail": "; ".join(active[:5]) + (" …" if len(active) > 5 else "")
            + " - pode ser um bloqueador de anúncios legítimo ou desvio de domínios por malware.",
            "path": path,
            "pid": None,
        }
    ]


def _suspicious_connections(processes: list[dict]) -> list[dict]:
    """Conexões ESTABLISHED de processos marcados como suspeitos."""
    findings: list[dict] = []
    seen: set[tuple[int, str]] = set()
    for item in processes[:25]:
        pid = item.get("pid")
        try:
            proc = psutil.Process(int(pid))
            connections = proc.net_connections(kind="inet")
        except (psutil.Error, OSError, TypeError, ValueError):
            continue
        for connection in connections:
            if connection.status != psutil.CONN_ESTABLISHED or not connection.raddr:
                continue
            remote = f"{connection.raddr.ip}:{connection.raddr.port}"
            key = (int(pid), remote)
            if key in seen:
                continue
            seen.add(key)
            findings.append(
                {
                    "risk": "medio",
                    "category": "Conexão de rede",
                    "title": f"{item.get('name')} (PID {pid}) conectado a {remote}",
                    "detail": f"Processo rodando de pasta de usuário/temporária com conexão estabelecida para {remote}.",
                    "path": item.get("path") or "",
                    "pid": int(pid),
                }
            )
    return findings


def _service_executable(path_name: str) -> str:
    """Extrai o executável de um PathName de serviço (com ou sem aspas)."""
    text = str(path_name or "").strip()
    if not text:
        return ""
    if text.startswith('"'):
        end = text.find('"', 1)
        if end > 1:
            return text[1:end]
    match = re.match(r"^(.+?\.(?:exe|sys|dll|com))(\s|$)", text, re.IGNORECASE)
    if match:
        return match.group(1)
    return text.split(" ")[0]


def _service_findings() -> list[dict]:
    """Serviços cujo binário fica fora dos diretórios usuais."""
    script = (
        "$items = Get-CimInstance Win32_Service -ErrorAction SilentlyContinue | "
        "Where-Object { $_.PathName } | ForEach-Object { "
        "[pscustomobject]@{ name = $_.Name; display = $_.DisplayName; state = $_.State; "
        "start = $_.StartMode; path = [string]$_.PathName } }; "
        "ConvertTo-Json -InputObject @($items) -Compress -Depth 3"
    )
    data = _as_list(_powershell_json(script, timeout=90))
    allowed = []
    for value in (
        os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32"),
        os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "SysWOW64"),
        os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "WinSxS"),
        os.environ.get("SystemRoot"),
        os.environ.get("ProgramFiles"),
        os.environ.get("ProgramFiles(x86)"),
        os.environ.get("ProgramData"),
    ):
        if value:
            allowed.append(os.path.normcase(os.path.realpath(value)))
    findings: list[dict] = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        raw_path = _service_executable(str(entry.get("path") or ""))
        if not raw_path:
            continue
        expanded = os.path.expandvars(raw_path)
        real = os.path.normcase(os.path.realpath(expanded))
        if any(_path_inside(root, real) for root in allowed):
            continue
        risky = any(_path_inside(root, real) for root in (_temp_roots() + _appdata_roots()))
        findings.append(
            {
                "risk": "alto" if risky else "medio",
                "category": "Serviço",
                "title": f"Serviço '{entry.get('name')}' roda fora dos diretórios usuais",
                "detail": f"{entry.get('display') or entry.get('name')} ({entry.get('state')}, início {entry.get('start')}) → {expanded}",
                "path": expanded,
                "pid": None,
            }
        )
    return findings


def heuristic_scan() -> dict:
    """Sinais heurísticos de risco - NÃO é um veredito de vírus.

    Verifica assinaturas digitais, tarefas agendadas, arquivo hosts,
    conexões de processos suspeitos e serviços fora dos diretórios usuais.
    """
    findings: list[dict] = []
    errors: list[str] = []

    try:
        entries = startup_entries()
    except Exception as exc:
        entries = []
        errors.append(f"inicialização: {exc}")
    signature_targets = []
    for entry in entries:
        exe = _extract_executable(entry.get("command", ""))
        if exe and os.path.isfile(os.path.expandvars(exe)):
            signature_targets.append(os.path.expandvars(exe))

    try:
        suspicious_processes = _suspicious_processes()
    except Exception as exc:
        suspicious_processes = []
        errors.append(f"processos: {exc}")
    for proc in suspicious_processes:
        if proc.get("path") and os.path.isfile(proc["path"]):
            signature_targets.append(proc["path"])

    try:
        statuses = _signature_statuses(signature_targets)
        for path in sorted(statuses):
            status = statuses[path]
            if status["status"].lower() == "valid":
                continue
            risky = is_suspicious_executable(path)
            detail = f"Assinatura: {status['status'] or 'desconhecida'}."
            if status["signer"]:
                detail += f" Assinado por: {status['signer'][:80]}."
            detail += " Executáveis não assinados em inicialização/processos de usuário merecem atenção."
            findings.append(
                {
                    "risk": "alto" if risky else "medio",
                    "category": "Assinatura digital",
                    "title": f"Executável sem assinatura válida: {os.path.basename(path)}",
                    "detail": detail,
                    "path": path,
                    "pid": None,
                }
            )
    except Exception as exc:
        errors.append(f"assinaturas: {exc}")

    try:
        for task in _suspicious_tasks():
            execute = task["execute"].lower()
            findings.append(
                {
                    "risk": "alto" if "temp" in execute else "medio",
                    "category": "Tarefa agendada",
                    "title": f"Tarefa '{task['task']}' aponta para pasta incomum",
                    "detail": f"{task['folder']}{task['task']} ({task['state']}) executa {task['execute']} {task['arguments'][:120]}".strip(),
                    "path": task["execute"],
                    "pid": None,
                }
            )
    except Exception as exc:
        errors.append(f"tarefas: {exc}")

    try:
        findings.extend(_hosts_findings())
    except Exception as exc:
        errors.append(f"hosts: {exc}")

    try:
        findings.extend(_suspicious_connections(suspicious_processes))
    except Exception as exc:
        errors.append(f"conexões: {exc}")

    try:
        findings.extend(_service_findings())
    except Exception as exc:
        errors.append(f"serviços: {exc}")

    findings.sort(key=lambda item: (RISK_ORDER.get(item["risk"], 3), item["category"]))
    counts = {risk: sum(1 for item in findings if item["risk"] == risk) for risk in ("alto", "medio", "info")}
    return {
        "findings": findings[:120],
        "counts": counts,
        "errors": errors,
        "scanned_at": datetime.now().isoformat(timespec="seconds"),
        "note": "Heurística: sinais indicam atenção, não confirmam malware.",
    }


# ---------------------------------------------------------------------------
# Quarentena reversível de entradas Run (mover com backup, nunca apagar)
# ---------------------------------------------------------------------------
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
QUARANTINE_BACKUP_KEY = RUN_KEY + "-Backup-OpenOptimizer"


def quarantine_record_path() -> Path:
    return settings_path().parent / "quarantine.json"


def _load_quarantine_records(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save_quarantine_records(records: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def _hive_for(origin: str):
    winreg = _winreg()
    origin = str(origin or "").upper()
    if origin == "HKCU":
        return winreg.HKEY_CURRENT_USER
    if origin == "HKLM":
        return winreg.HKEY_LOCAL_MACHINE
    raise ValueError(f"Origem desconhecida: {origin}")


def quarantine_startup_entry(
    origin: str,
    name: str,
    source_subkey: str | None = None,
    backup_subkey: str | None = None,
    record_path: Path | None = None,
) -> dict:
    """Move uma entrada Run para a chave de backup (reversível).

    Os parâmetros de subchave existem para o autoteste usar uma chave de teste.
    """
    winreg = _winreg()
    hive = _hive_for(origin)
    source = source_subkey or RUN_KEY
    backup = backup_subkey or QUARANTINE_BACKUP_KEY
    records_path = record_path or quarantine_record_path()
    name = str(name or "")
    try:
        with winreg.OpenKey(hive, source, 0, winreg.KEY_READ) as key:
            command, kind = winreg.QueryValueEx(key, name)
    except FileNotFoundError:
        return {"ok": False, "message": f"A entrada '{name}' não existe mais."}
    except OSError as exc:
        return {"ok": False, "message": f"Não foi possível ler a entrada: {exc}"}
    try:
        with winreg.CreateKeyEx(hive, backup, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, name, 0, kind, command)
    except OSError as exc:
        hint = "" if is_admin() else " (pode exigir administrador)"
        return {"ok": False, "message": f"Não foi possível criar o backup{hint}: {exc}"}
    try:
        with winreg.OpenKey(hive, source, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, name)
    except OSError as exc:
        try:
            with winreg.OpenKey(hive, backup, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, name)
        except OSError:
            pass
        return {"ok": False, "message": f"Não foi possível remover a entrada original: {exc}"}
    records = _load_quarantine_records(records_path)
    records.append(
        {
            "origin": str(origin).upper(),
            "name": name,
            "command": str(command),
            "quarantined_at": datetime.now().isoformat(timespec="seconds"),
        }
    )
    _save_quarantine_records(records, records_path)
    return {"ok": True, "message": f"Entrada '{name}' desativada com backup reversível."}


def restore_startup_entry(
    origin: str,
    name: str,
    source_subkey: str | None = None,
    backup_subkey: str | None = None,
    record_path: Path | None = None,
) -> dict:
    """Restaura uma entrada da quarentena (sem sobrescrever valor existente)."""
    winreg = _winreg()
    hive = _hive_for(origin)
    source = source_subkey or RUN_KEY
    backup = backup_subkey or QUARANTINE_BACKUP_KEY
    records_path = record_path or quarantine_record_path()
    name = str(name or "")
    try:
        with winreg.OpenKey(hive, backup, 0, winreg.KEY_READ) as key:
            command, kind = winreg.QueryValueEx(key, name)
    except FileNotFoundError:
        return {"ok": False, "message": f"Não há backup para '{name}'."}
    except OSError as exc:
        return {"ok": False, "message": f"Não foi possível ler o backup: {exc}"}
    try:
        with winreg.OpenKey(hive, source, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, name)
        return {
            "ok": False,
            "message": f"Já existe uma entrada '{name}' na inicialização; nada foi sobrescrito.",
        }
    except FileNotFoundError:
        pass
    except OSError as exc:
        return {"ok": False, "message": f"Não foi possível verificar a inicialização: {exc}"}
    try:
        with winreg.CreateKeyEx(hive, source, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, name, 0, kind, command)
    except OSError as exc:
        hint = "" if is_admin() else " (pode exigir administrador)"
        return {"ok": False, "message": f"Não foi possível restaurar{hint}: {exc}"}
    try:
        with winreg.OpenKey(hive, backup, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, name)
    except OSError:
        pass
    records = [
        record
        for record in _load_quarantine_records(records_path)
        if not (str(record.get("origin", "")).upper() == str(origin).upper() and record.get("name") == name)
    ]
    _save_quarantine_records(records, records_path)
    return {"ok": True, "message": f"Entrada '{name}' restaurada na inicialização."}


def quarantined_entries() -> list[dict]:
    """Entradas Run atualmente na quarentena (com data do registro em JSON)."""
    winreg = _winreg()
    records = {
        (str(record.get("origin", "")).upper(), str(record.get("name"))): record
        for record in _load_quarantine_records(quarantine_record_path())
    }
    items: list[dict] = []
    for origin, hive in (
        ("HKCU", winreg.HKEY_CURRENT_USER),
        ("HKLM", winreg.HKEY_LOCAL_MACHINE),
    ):
        try:
            with winreg.OpenKey(hive, QUARANTINE_BACKUP_KEY, 0, winreg.KEY_READ) as key:
                index = 0
                while True:
                    try:
                        name, value, _kind = winreg.EnumValue(key, index)
                    except OSError:
                        break
                    index += 1
                    record = records.get((origin, str(name)), {})
                    items.append(
                        {
                            "origin": origin,
                            "name": str(name),
                            "command": str(value),
                            "quarantined_at": str(record.get("quarantined_at") or ""),
                        }
                    )
        except OSError:
            continue
    items.sort(key=lambda item: item["name"].lower())
    return items


# ---------------------------------------------------------------------------
# Blindagem do sistema (somente leitura)
# ---------------------------------------------------------------------------
def shield_diagnostics(updates: list[dict] | None = None) -> dict:
    """Firewall, UAC, BitLocker, atualizações atrasadas e políticas do Defender."""
    items: list[dict] = []
    try:
        winreg = _winreg()
    except OSError:
        winreg = None

    # Firewall por perfil
    firewall_value = "Não foi possível ler"
    firewall_status = "indisponivel"
    firewall_hint = "Abra o Firewall do Windows para verificar."
    if winreg is not None:
        profiles = [("Domínio", "DomainProfile"), ("Particular", "StandardProfile"), ("Público", "PublicProfile")]
        values: dict[str, int | None] = {}
        for label, subkey in profiles:
            try:
                with winreg.OpenKey(
                    winreg.HKEY_LOCAL_MACHINE,
                    rf"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\{subkey}",
                    0,
                    winreg.KEY_READ,
                ) as key:
                    values[label] = int(winreg.QueryValueEx(key, "EnableFirewall")[0])
            except (OSError, TypeError, ValueError):
                values[label] = None
        known = {label: value for label, value in values.items() if value is not None}
        if known:
            firewall_value = " · ".join(
                f"{label}: {'ativo' if value else 'desligado'}" for label, value in known.items()
            )
            off = [label for label, value in known.items() if value == 0]
            firewall_status = "aviso" if off else "ok"
            firewall_hint = (
                "Ligue o firewall em todos os perfis." if off else "Firewall ativo em todos os perfis."
            )
    items.append(
        {
            "key": "firewall",
            "label": "Firewall",
            "status": firewall_status,
            "value": firewall_value,
            "hint": firewall_hint,
            "fix": "firewall",
        }
    )

    # Defender desligado por política
    policy_disabled = False
    policy_known = False
    if winreg is not None:
        checks = (
            (r"SOFTWARE\Policies\Microsoft\Windows Defender", "DisableAntiSpyware"),
            (
                r"SOFTWARE\Policies\Microsoft\Windows Defender\Real-Time Protection",
                "DisableRealtimeMonitoring",
            ),
        )
        for subkey, value_name in checks:
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey, 0, winreg.KEY_READ) as key:
                    data, _ = winreg.QueryValueEx(key, value_name)
                policy_known = True
                if int(data) == 1:
                    policy_disabled = True
            except (OSError, TypeError, ValueError):
                continue
    items.append(
        {
            "key": "defender-policy",
            "label": "Política do Defender",
            "status": "aviso" if policy_disabled else ("ok" if policy_known else "ok"),
            "value": "Desativado por política" if policy_disabled else "Sem política de desativação",
            "hint": (
                "Uma política do Windows desligou o Defender; revise em Segurança do Windows."
                if policy_disabled
                else "Nenhuma política impedindo o Defender."
            ),
            "fix": "security",
        }
    )

    # UAC
    uac_status = "indisponivel"
    uac_value = "Não foi possível ler"
    uac_hint = "Abra as configurações de UAC."
    if winreg is not None:
        try:
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System",
                0,
                winreg.KEY_READ,
            ) as key:
                enable_lua, _ = winreg.QueryValueEx(key, "EnableLUA")
                try:
                    consent, _ = winreg.QueryValueEx(key, "ConsentPromptBehaviorAdmin")
                except OSError:
                    consent = None
            if int(enable_lua):
                uac_status = "ok"
                uac_value = f"Ativo (nível de aviso: {consent if consent is not None else '–'})"
                uac_hint = "UAC ativo."
            else:
                uac_status = "aviso"
                uac_value = "Desligado"
                uac_hint = "Reative o UAC para pedir confirmação de mudanças do sistema."
        except (OSError, TypeError, ValueError):
            pass
    items.append(
        {"key": "uac", "label": "UAC", "status": uac_status, "value": uac_value, "hint": uac_hint, "fix": "uac"}
    )

    # BitLocker
    try:
        data = _powershell_json(
            "$v = Get-BitLockerVolume -MountPoint $env:SystemDrive -ErrorAction Stop; "
            "[pscustomobject]@{ status = [string]$v.ProtectionStatus; percent = [int]$v.EncryptionPercentage } | "
            "ConvertTo-Json -Compress",
            timeout=30,
        ) or {}
        status_text = str(data.get("status") or "")
        percent = data.get("percent")
        if status_text.lower() == "on":
            items.append(
                {
                    "key": "bitlocker",
                    "label": "BitLocker",
                    "status": "ok",
                    "value": f"Criptografado ({percent}%)",
                    "hint": "Disco do sistema protegido.",
                    "fix": "bitlocker",
                }
            )
        else:
            items.append(
                {
                    "key": "bitlocker",
                    "label": "BitLocker",
                    "status": "aviso",
                    "value": f"Desligado ({status_text or 'desconhecido'})",
                    "hint": "Ative se o notebook sai de casa.",
                    "fix": "bitlocker",
                }
            )
    except Exception:
        items.append(
            {
                "key": "bitlocker",
                "label": "BitLocker",
                "status": "indisponivel",
                "value": "Requer administrador",
                "hint": "Abra as configurações para ver o estado real.",
                "fix": "bitlocker",
            }
        )

    # Atualizações atrasadas
    try:
        entries = updates if updates is not None else recent_updates(1)
        if entries:
            installed = str(entries[0].get("installed") or "")
            parsed = datetime.strptime(installed, "%d/%m/%Y")
            days = (datetime.now() - parsed).days
            items.append(
                {
                    "key": "updates",
                    "label": "Atualizações",
                    "status": "aviso" if days > 45 else "ok",
                    "value": f"Última em {installed} ({days} dia(s))",
                    "hint": "Atualize o Windows." if days > 45 else "Atualizações recentes.",
                    "fix": "updates",
                }
            )
        else:
            items.append(
                {
                    "key": "updates",
                    "label": "Atualizações",
                    "status": "indisponivel",
                    "value": "Sem histórico",
                    "hint": "Abra o Windows Update.",
                    "fix": "updates",
                }
            )
    except Exception:
        items.append(
            {
                "key": "updates",
                "label": "Atualizações",
                "status": "indisponivel",
                "value": "Não foi possível verificar",
                "hint": "Abra o Windows Update.",
                "fix": "updates",
            }
        )

    return {"items": items, "error": None}


# ---------------------------------------------------------------------------
# VirusTotal (consulta por hash; envio só com confirmação e chave opcional)
# ---------------------------------------------------------------------------
_VT_HASH_RE = re.compile(r"^[0-9a-f]{64}$")
_VT_UPLOAD_TIMES: deque = deque()
VT_UPLOAD_LIMIT = 4  # requisições por minuto na API pública
VT_MAX_UPLOAD_BYTES = 32 * MB


def sha256_file(path: str) -> str:
    """SHA-256 em streaming (o arquivo nunca é carregado inteiro na memória)."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(MB), b""):
            digest.update(chunk)
    return digest.hexdigest()


def virustotal_url(sha256: str) -> str:
    sha256 = str(sha256 or "").strip().lower()
    if not _VT_HASH_RE.match(sha256):
        raise ValueError("Hash SHA-256 inválido.")
    return f"https://www.virustotal.com/gui/file/{sha256}"


def open_virustotal(sha256: str) -> str:
    _shell_open(virustotal_url(sha256))
    return "VirusTotal aberto no navegador."


def open_virustotal_upload() -> str:
    _shell_open("https://www.virustotal.com/gui/home/upload")
    return "Página de envio do VirusTotal aberta no navegador."


_CLIPBOARD_CONFIGURED = False


def copy_to_clipboard(text: str) -> str:
    """Copia um texto para a área de transferência (CF_UNICODETEXT)."""
    if not IS_WINDOWS:
        raise OSError("A área de transferência só está disponível no Windows.")
    global _CLIPBOARD_CONFIGURED
    user32 = _user32()
    kernel32 = _kernel32()
    if not _CLIPBOARD_CONFIGURED:
        kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.restype = ctypes.c_int
        kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
        kernel32.GlobalFree.restype = ctypes.c_void_p
        user32.OpenClipboard.argtypes = [ctypes.c_void_p]
        user32.OpenClipboard.restype = ctypes.c_int
        user32.EmptyClipboard.restype = ctypes.c_int
        user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        user32.SetClipboardData.restype = ctypes.c_void_p
        user32.CloseClipboard.restype = ctypes.c_int
        _CLIPBOARD_CONFIGURED = True
    payload = (str(text) + "\x00").encode("utf-16-le")
    handle = kernel32.GlobalAlloc(0x0002, len(payload))  # GMEM_MOVEABLE
    if not handle:
        raise OSError("Falha ao alocar memória para a área de transferência.")
    pointer = kernel32.GlobalLock(handle)
    if not pointer:
        kernel32.GlobalFree(handle)
        raise OSError("Falha ao travar a memória da área de transferência.")
    ctypes.memmove(pointer, payload, len(payload))
    kernel32.GlobalUnlock(handle)
    if not user32.OpenClipboard(None):
        kernel32.GlobalFree(handle)
        raise OSError("Não foi possível abrir a área de transferência.")
    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(13, handle):  # CF_UNICODETEXT
            kernel32.GlobalFree(handle)
            raise OSError("Não foi possível copiar para a área de transferência.")
        handle = None  # a partir daqui o sistema é dono do bloco
    finally:
        user32.CloseClipboard()
        if handle:
            kernel32.GlobalFree(handle)
    return "Copiado para a área de transferência."


def _http_json(
    request: urllib.request.Request, timeout: float = 10.0
) -> tuple[int, object, str | None]:
    """Executa uma requisição HTTP curta devolvendo (status, json, erro amigável)."""
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
            return response.status, json.loads(body.decode("utf-8", "replace") or "{}"), None
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            payload = json.loads(exc.read().decode("utf-8", "replace") or "{}")
            detail = str((payload.get("error") or {}).get("message") or "")
        except Exception:
            detail = ""
        return exc.code, None, detail or f"HTTP {exc.code}"
    except urllib.error.URLError as exc:
        return 0, None, f"Sem conexão ({exc.reason})"
    except (TimeoutError, OSError) as exc:
        return 0, None, f"Falha de rede: {exc}"


def _parse_virustotal_file_response(data: dict) -> dict:
    """Extrai X/Y detecções e nomes dos mecanismos (função pura, testável)."""
    attributes = ((data or {}).get("data") or {}).get("attributes") or {}
    stats = attributes.get("last_analysis_stats") or {}
    results = attributes.get("last_analysis_results") or {}
    detected = int(stats.get("malicious") or 0) + int(stats.get("suspicious") or 0)
    total = detected + int(stats.get("undetected") or 0) + int(stats.get("harmless") or 0)
    engines = []
    for engine, info in results.items():
        if not isinstance(info, dict):
            continue
        if info.get("category") in ("malicious", "suspicious"):
            engines.append(
                {"engine": str(engine), "result": str(info.get("result") or "malware")}
            )
    engines.sort(key=lambda item: item["engine"].lower())
    threat = ""
    classification = attributes.get("popular_threat_classification") or {}
    if isinstance(classification, dict):
        threat = str(classification.get("suggested_threat_label") or "")
    return {
        "detected": detected,
        "total": total,
        "engines": engines[:10],
        "threat": threat,
        "file_type": str(attributes.get("type_description") or ""),
    }


def virustotal_query(api_key: str, sha256: str) -> dict:
    """GET /files/<hash> na API v3 - somente consulta, nunca envia nada."""
    api_key = str(api_key or "").strip()
    sha256 = str(sha256 or "").strip().lower()
    if not api_key:
        return {"ok": False, "error": "Chave de API não configurada."}
    if not _VT_HASH_RE.match(sha256):
        return {"ok": False, "error": "Hash SHA-256 inválido."}
    request = urllib.request.Request(
        f"https://www.virustotal.com/api/v3/files/{sha256}",
        headers={"x-apikey": api_key, "Accept": "application/json"},
    )
    status, data, detail = _http_json(request)
    if status == 200 and isinstance(data, dict):
        return {"ok": True, "known": True, **(_parse_virustotal_file_response(data)), "error": None}
    if status == 404:
        return {
            "ok": True,
            "known": False,
            "detected": 0,
            "total": 0,
            "engines": [],
            "threat": "",
            "error": None,
            "message": "O VirusTotal ainda não conhece este arquivo.",
        }
    if status == 401:
        return {"ok": False, "error": "Chave de API inválida (401)."}
    if status == 429:
        return {"ok": False, "error": "Limite de consultas do VirusTotal atingido (429). Tente em alguns minutos."}
    return {"ok": False, "error": detail or f"HTTP {status}"}


def _multipart_file_body(path: Path) -> tuple[bytes, str]:
    boundary = "----OpenOptimizer" + os.urandom(8).hex()
    safe_name = path.name.replace('"', "_")
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{safe_name}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8")
    tail = f"\r\n--{boundary}--\r\n".encode("utf-8")
    return head + path.read_bytes() + tail, boundary


def virustotal_upload(api_key: str, path: str) -> dict:
    """Envia um arquivo do usuário ao VirusTotal (nunca arquivos do sistema)."""
    file_path = Path(str(path or ""))
    if not file_path.is_file():
        return {"ok": False, "error": "Arquivo não encontrado."}
    real = os.path.normcase(os.path.realpath(file_path))
    windows_root = os.path.normcase(os.path.realpath(os.environ.get("SystemRoot") or r"C:\Windows"))
    if _path_inside(windows_root, real):
        return {"ok": False, "error": "Arquivos do sistema nunca são enviados ao VirusTotal."}
    try:
        size = file_path.stat().st_size
    except OSError as exc:
        return {"ok": False, "error": f"Não foi possível ler o arquivo: {exc}"}
    if size <= 0:
        return {"ok": False, "error": "Arquivo vazio."}
    if size > VT_MAX_UPLOAD_BYTES:
        return {
            "ok": False,
            "error": f"Arquivo maior que {format_bytes(VT_MAX_UPLOAD_BYTES)} (limite da API pública).",
        }
    api_key = str(api_key or "").strip()
    if not api_key:
        return {"ok": False, "error": "Chave de API não configurada."}

    now = time.monotonic()
    while _VT_UPLOAD_TIMES and now - _VT_UPLOAD_TIMES[0] > 60:
        _VT_UPLOAD_TIMES.popleft()
    if len(_VT_UPLOAD_TIMES) >= VT_UPLOAD_LIMIT:
        return {
            "ok": False,
            "error": "Limite local de 4 envios por minuto (API pública). Aguarde um pouco.",
        }
    _VT_UPLOAD_TIMES.append(now)

    body, boundary = _multipart_file_body(file_path)
    request = urllib.request.Request(
        "https://www.virustotal.com/api/v3/files",
        data=body,
        method="POST",
        headers={
            "x-apikey": api_key,
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Accept": "application/json",
        },
    )
    status, data, detail = _http_json(request, timeout=10)
    if status in (200, 201):
        analysis = ((data or {}).get("data") or {}).get("id") if isinstance(data, dict) else None
        return {"ok": True, "message": "Arquivo enviado ao VirusTotal.", "analysis_id": analysis}
    if status == 401:
        return {"ok": False, "error": "Chave de API inválida (401)."}
    if status == 429:
        return {"ok": False, "error": "Limite do VirusTotal atingido (429). Tente novamente em alguns minutos."}
    if status == 413:
        return {"ok": False, "error": "Arquivo grande demais para o VirusTotal (413)."}
    return {"ok": False, "error": detail or f"HTTP {status}"}


# ---------------------------------------------------------------------------
# Hydra Launcher: leitura somente leitura do banco LevelDB
# ---------------------------------------------------------------------------
_LEVELDB_MAGIC = 0xDB4775248B80FB57
_SNAPPY_LIMIT = 64 * MB
HYDRA_GAMES_PREFIX = b"!games!"


def _read_varint(data: bytes, index: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        if index >= len(data) or shift > 63:
            raise ValueError("varint inválido")
        byte = data[index]
        index += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, index
        shift += 7


def _snappy_decompress(data: bytes) -> bytes:
    """Descompressor Snappy mínimo (formato usado pelo LevelDB)."""
    index = 0
    length, index = _read_varint(data, index)
    if length > _SNAPPY_LIMIT:
        raise ValueError("snappy: tamanho exagerado")
    out = bytearray()
    while index < len(data):
        tag = data[index]
        index += 1
        kind = tag & 0x03
        if kind == 0:  # literal
            size = tag >> 2
            if size < 60:
                size += 1
            else:
                extra = size - 59
                size = int.from_bytes(data[index:index + extra], "little") + 1
                index += extra
            out += data[index:index + size]
            index += size
        else:
            if kind == 1:
                copy_length = ((tag >> 2) & 0x07) + 4
                offset = ((tag >> 5) << 8) | data[index]
                index += 1
            elif kind == 2:
                copy_length = (tag >> 2) + 1
                offset = int.from_bytes(data[index:index + 2], "little")
                index += 2
            else:
                copy_length = (tag >> 2) + 1
                offset = int.from_bytes(data[index:index + 4], "little")
                index += 4
            if offset <= 0 or offset > len(out):
                raise ValueError("snappy: deslocamento inválido")
            start = len(out) - offset
            for step in range(copy_length):  # cópia byte a byte (pode sobrepor)
                out.append(out[start + step])
    if len(out) != length:
        raise ValueError("snappy: tamanho não confere")
    return bytes(out)


def _leveldb_handle(data: bytes, index: int) -> tuple[int, int, int]:
    offset, index = _read_varint(data, index)
    size, index = _read_varint(data, index)
    return offset, size, index


def _leveldb_block(data: bytes, offset: int, size: int) -> bytes:
    if offset < 0 or size < 0 or offset + size + 5 > len(data):
        raise ValueError("bloco fora do arquivo")
    raw = data[offset:offset + size]
    compression = data[offset + size]
    if compression == 0:
        return raw
    if compression == 1:
        return _snappy_decompress(raw)
    raise ValueError(f"compressão desconhecida: {compression}")


def _leveldb_block_entries(block: bytes):
    if len(block) < 4:
        return
    restart_count = int.from_bytes(block[-4:], "little")
    end = len(block) - 4 - restart_count * 4
    if end < 0:
        return
    index = 0
    key = b""
    while index < end:
        shared, index = _read_varint(block, index)
        non_shared, index = _read_varint(block, index)
        value_length, index = _read_varint(block, index)
        key = key[:shared] + block[index:index + non_shared]
        index += non_shared
        value = block[index:index + value_length]
        index += value_length
        yield key, value


def _leveldb_sst_records(data: bytes):
    """Percorre um arquivo .ldb/.sst e devolve (chave, tipo, sequência, valor)."""
    if len(data) < 48:
        return
    footer = data[-48:]
    if int.from_bytes(footer[-8:], "little") != _LEVELDB_MAGIC:
        return
    position = 0
    _meta_offset, _meta_size, position = _leveldb_handle(footer, position)
    index_offset, index_size, position = _leveldb_handle(footer, position)
    index_block = _leveldb_block(data, index_offset, index_size)
    for _key, handle in _leveldb_block_entries(index_block):
        offset, size, _ = _leveldb_handle(handle, 0)
        block = _leveldb_block(data, offset, size)
        for internal_key, value in _leveldb_block_entries(block):
            if len(internal_key) < 8:
                continue
            trailer = int.from_bytes(internal_key[-8:], "little")
            yield internal_key[:-8], trailer & 0xFF, trailer >> 8, value


def _leveldb_log_records(data: bytes):
    block_size = 32768
    position = 0
    pending = b""
    while position + 7 <= len(data):
        block_offset = position % block_size
        if block_size - block_offset < 7:
            position += block_size - block_offset
            continue
        length = int.from_bytes(data[position + 4:position + 6], "little")
        kind = data[position + 6]
        payload = data[position + 7:position + 7 + length]
        position += 7 + length
        if kind == 0 or not payload:
            continue
        if kind == 1:
            yield payload
        elif kind == 2:
            pending = payload
        elif kind == 3:
            pending += payload
        elif kind == 4:
            pending += payload
            yield pending
            pending = b""


def _leveldb_batch_entries(batch: bytes):
    if len(batch) < 12:
        return
    sequence = int.from_bytes(batch[:8], "little")
    count = int.from_bytes(batch[8:12], "little")
    index = 12
    for item in range(count):
        if index >= len(batch):
            break
        kind = batch[index]
        index += 1
        key_length, index = _read_varint(batch, index)
        key = batch[index:index + key_length]
        index += key_length
        value = b""
        if kind == 1:
            value_length, index = _read_varint(batch, index)
            value = batch[index:index + value_length]
            index += value_length
        yield key, kind, sequence + item, value


def _leveldb_read(path: str) -> dict[bytes, bytes]:
    """Lê um LevelDB inteiro (sem abrir o banco original) e devolve chave→valor."""
    latest: dict[bytes, tuple[int, int, bytes]] = {}
    folder = Path(path)
    for file in sorted(folder.glob("*.ldb")) + sorted(folder.glob("*.sst")):
        try:
            data = file.read_bytes()
        except OSError:
            continue
        try:
            for key, kind, sequence, value in _leveldb_sst_records(data):
                current = latest.get(key)
                if current is None or sequence > current[0]:
                    latest[key] = (sequence, kind, value)
        except (ValueError, IndexError):
            continue
    for file in sorted(folder.glob("*.log")):
        try:
            data = file.read_bytes()
        except OSError:
            continue
        try:
            for batch in _leveldb_log_records(data):
                for key, kind, sequence, value in _leveldb_batch_entries(batch):
                    current = latest.get(key)
                    if current is None or sequence > current[0]:
                        latest[key] = (sequence, kind, value)
        except (ValueError, IndexError):
            continue
    return {key: value for key, (_sequence, kind, value) in latest.items() if kind == 1}


def hydra_user_data_dirs() -> list[str]:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return []
    return [
        os.path.join(appdata, "hydralauncher-native"),
        os.path.join(appdata, "hydralauncher"),
    ]


def hydra_assets_dir() -> str:
    appdata = os.environ.get("APPDATA") or ""
    return os.path.join(appdata, "hydralauncher-native", "Assets")


def hydra_db_dir(custom: str | None = None) -> str | None:
    """Pasta do banco do Hydra (personalizada ou a padrão encontrada)."""
    if custom:
        path = os.path.abspath(str(custom))
        candidate = os.path.join(path, "hydra-db")
        if os.path.isdir(candidate):
            return candidate
        if os.path.isfile(os.path.join(path, "CURRENT")):
            return path
        return None
    for folder in hydra_user_data_dirs():
        candidate = os.path.join(folder, "hydra-db")
        if os.path.isdir(candidate):
            return candidate
    return None


def hydra_games(custom: str | None = None) -> dict:
    """Jogos da biblioteca do Hydra, lidos em cópia temporária (somente leitura)."""
    db_dir = hydra_db_dir(custom)
    if not db_dir:
        return {"found": False, "games": [], "db_path": None, "error": None}
    games: list[dict] = []
    error = None
    try:
        with tempfile.TemporaryDirectory(prefix="openoptimizer-hydra-") as temp:
            copy = os.path.join(temp, "hydra-db")
            shutil.copytree(db_dir, copy, ignore=shutil.ignore_patterns("LOCK"))
            raw = _leveldb_read(copy)
        assets = hydra_assets_dir()
        for key, value in raw.items():
            if not key.startswith(HYDRA_GAMES_PREFIX):
                continue
            entry_key = key[len(HYDRA_GAMES_PREFIX):].decode("utf-8", "replace")
            try:
                game = json.loads(value.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                continue
            if not isinstance(game, dict) or game.get("isDeleted"):
                continue
            shop = str(game.get("shop") or entry_key.split(":", 1)[0])
            object_id = str(game.get("objectId") or entry_key.split(":", 1)[-1])
            cover = os.path.join(assets, f"{shop}-{object_id}", "icon.ico")
            games.append(
                {
                    "key": entry_key,
                    "title": str(game.get("title") or entry_key),
                    "shop": shop,
                    "object_id": object_id,
                    "executable": str(game.get("executablePath") or ""),
                    "cover": os.path.isfile(cover),
                    "playtime_minutes": int((game.get("playTimeInMilliseconds") or 0) // 60000),
                    "last_played": str(game.get("lastTimePlayed") or ""),
                    "favorite": bool(game.get("favorite")),
                }
            )
    except Exception as exc:
        error = str(exc)[:200]
    games.sort(key=lambda item: item["title"].lower())
    return {"found": True, "games": games, "db_path": db_dir, "error": error}


def hydra_cover(shop: str, object_id: str) -> dict:
    """Ícone local do jogo como data URI (nada é baixado da internet)."""
    folder = os.path.join(hydra_assets_dir(), f"{shop}-{object_id}")
    for name in ("icon.ico", "icon.png", "grid.png", "cover.png", "library.png"):
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            continue
        try:
            if os.path.getsize(path) > 4 * MB:
                continue
            data = Path(path).read_bytes()
        except OSError:
            continue
        mime = "image/x-icon" if name.endswith(".ico") else "image/png"
        return {"found": True, "data_uri": f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"}
    return {"found": False, "data_uri": None}


def find_hydra_executable() -> str | None:
    candidates: list[str] = []
    local = os.environ.get("LOCALAPPDATA")
    appdata = os.environ.get("APPDATA")
    programs = os.environ.get("PROGRAMFILES")
    if local:
        candidates += [
            os.path.join(local, "Programs", "Hydra", "Hydra.exe"),
            os.path.join(local, "Programs", "hydralauncher", "Hydra.exe"),
            os.path.join(local, "Hydra", "Hydra.exe"),
        ]
        try:
            for path in Path(local, "Programs").glob("*Hydra*/Hydra*.exe"):
                if "uninstall" not in path.name.lower():
                    candidates.append(str(path))
        except OSError:
            pass
    if appdata:
        candidates.append(os.path.join(appdata, "hydralauncher", "Hydra.exe"))
    if programs:
        candidates.append(os.path.join(programs, "Hydra", "Hydra.exe"))
    for proc in psutil.process_iter(["name", "exe"]):
        try:
            if "hydra" in (proc.info.get("name") or "").lower() and proc.info.get("exe"):
                candidates.append(proc.info["exe"])
        except psutil.Error:
            continue
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


def open_hydra() -> str:
    exe = find_hydra_executable()
    if not exe:
        raise OSError("Executável do Hydra não encontrado nesta máquina.")
    subprocess.Popen(
        [exe],
        cwd=os.path.dirname(exe),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return f"Hydra aberto ({exe})."


def _monitor_game_process(pid: int, seconds: float = 30.0) -> None:
    """Reaplica prioridade alta no processo e nos filhos por alguns segundos."""
    deadline = time.time() + seconds
    tracked = {pid}
    while time.time() < deadline:
        time.sleep(2)
        try:
            process = psutil.Process(pid)
            candidates = process.children(recursive=True)
            if process.is_running():
                candidates.append(process)
        except psutil.Error:
            candidates = []
        for candidate in candidates:
            if candidate.pid in tracked:
                continue
            tracked.add(candidate.pid)
            try:
                candidate.nice(psutil.HIGH_PRIORITY_CLASS)
            except psutil.Error:
                continue


def hydra_play(executable: str) -> dict:
    """Inicia o jogo, aplica prioridade alta e monitora os filhos por 30 s."""
    path = os.path.abspath(str(executable or ""))
    if not os.path.isfile(path):
        return {"ok": False, "message": "Executável do jogo não encontrado."}
    name = os.path.basename(path)
    reason = _blacklist_reason(name)
    if reason:
        return {"ok": False, "message": f"Não vou iniciar: {reason}."}
    process = subprocess.Popen([path], cwd=os.path.dirname(path), stdin=subprocess.DEVNULL)
    messages = [f"'{name}' iniciado (PID {process.pid})."]
    try:
        psutil.Process(process.pid).nice(psutil.HIGH_PRIORITY_CLASS)
        messages.append("Prioridade alta aplicada.")
    except psutil.Error as exc:
        messages.append(f"Prioridade não aplicada ({exc}).")
    threading.Thread(target=_monitor_game_process, args=(process.pid,), daemon=True).start()
    messages.append("Monitorando por 30 s para reaplicar nos processos filhos.")
    return {"ok": True, "message": " ".join(messages), "pid": process.pid}


def turbo_apply() -> dict:
    """Turbo reversível: energia, Game Mode e RAM (não garante FPS)."""
    messages: list[str] = []
    plan = power_plan()
    stored = load_settings()
    if plan.get("guid") and not stored.get("power_backup_guid"):
        save_settings({"power_backup_guid": plan["guid"]})
    change = set_power_plan("SCHEME_MIN")
    messages.append(change.get("message") or "Energia: falhou.")
    mode = game_mode_status()
    if not mode.get("enabled"):
        result = set_game_mode(True)
        messages.append(result.get("message") or "Game Mode atualizado.")
    else:
        messages.append("Game Mode já estava ligado.")
    try:
        freed = free_working_sets()
        messages.append(
            f"RAM: {freed['optimized']} processo(s), {format_bytes(freed['working_set_bytes'])} reduzidos."
        )
    except Exception as exc:
        messages.append(f"RAM: falhou ({exc}).")
    return {"ok": True, "message": "Turbo: " + " · ".join(messages), "turbo": True}


def turbo_restore() -> dict:
    """Desfaz o plano de energia e o Game Mode guardados pelo Turbo."""
    messages: list[str] = []
    stored = load_settings()
    guid = stored.get("power_backup_guid")
    if guid:
        result = _run_hidden(["powercfg", "/setactive", str(guid)], timeout=20)
        if result.returncode == 0:
            messages.append(f"Plano de energia restaurado ({power_plan()['name']}).")
        else:
            messages.append("Energia: não foi possível restaurar (admin).")
        save_settings({"power_backup_guid": ""})
    else:
        messages.append("Energia: nenhum backup salvo.")
    restored = restore_game_mode()
    messages.append(restored.get("message") or "Game Mode sem backup.")
    return {"ok": True, "message": "Restauração: " + " · ".join(messages)}


# ---------------------------------------------------------------------------
# Melhoria: inventário de hardware, análise e recomendações de upgrade
# ---------------------------------------------------------------------------
# Preços ESTIMADOS em reais (referência dez/2026, tabela estática - não é
# cotação ao vivo). Faixas amplas para não prometer preço exato.
UPGRADE_PRICES = {
    "ssd_nvme_1tb": {
        "title": "SSD NVMe 1 TB",
        "low": 380,
        "high": 550,
        "gain": "Windows, programas e jogos abrem muito mais rápido",
        "search": "SSD NVMe 1TB",
    },
    "ssd_sata_480": {
        "title": "SSD SATA 480 GB",
        "low": 220,
        "high": 320,
        "gain": "Grande ganho de velocidade mesmo sem slot M.2",
        "search": "SSD SATA 480GB",
    },
    "ram_8_ddr4": {
        "title": "Mais 8 GB DDR4 3200 MHz",
        "low": 130,
        "high": 200,
        "gain": "Mais abas e jogos sem travar; ativa o dual-channel",
        "search": "memoria DDR4 8GB 3200MHz",
    },
    "ram_16_ddr4": {
        "title": "Kit 16 GB DDR4 3200 MHz",
        "low": 260,
        "high": 380,
        "gain": "Folga real para jogos e edição",
        "search": "kit memoria DDR4 16GB 3200MHz",
    },
    "ram_16_ddr5": {
        "title": "Kit 16 GB DDR5 5600 MHz",
        "low": 380,
        "high": 520,
        "gain": "Folga real para jogos e edição",
        "search": "kit memoria DDR5 16GB 5600MHz",
    },
    "gpu_entry": {
        "title": "Placa de vídeo de entrada (RTX 3050 / RX 6600)",
        "low": 1200,
        "high": 1600,
        "gain": "Jogos em Full HD com qualidade muito maior",
        "search": "placa de video RTX 3050 RX 6600",
    },
    "cpu_kit": {
        "title": "CPU + placa-mãe (kit de geração recente)",
        "low": 900,
        "high": 1900,
        "gain": "Mais desempenho em jogos e tarefas pesadas",
        "search": "kit upgrade placa mae processador",
    },
    "psu_550": {
        "title": "Fonte 550 W 80+ Bronze",
        "low": 250,
        "high": 350,
        "gain": "Segurança se a placa de vídeo for trocada",
        "search": "fonte 550W 80 plus bronze",
    },
    "pc_entry": {
        "title": "PC novo de entrada",
        "low": 3500,
        "high": 4500,
        "gain": "Base nova quando 3+ peças limitam",
        "search": "pc gamer entrada",
    },
    "pc_value": {
        "title": "PC novo custo-benefício",
        "low": 5500,
        "high": 7000,
        "gain": "Melhor relação preço/desempenho",
        "search": "pc gamer custo beneficio",
    },
}

# Perfis das lojas (opinião rotulada; nada de links de produto inventados).
UPGRADE_STORES = (
    {
        "key": "olx",
        "name": "OLX",
        "profile": "Usado/mais barato",
        "cheap_note": "costuma ser o mais barato no usado (risco maior)",
        "url": "https://www.olx.com.br/brasil?q={term}",
    },
    {
        "key": "shopee",
        "name": "Shopee",
        "profile": "Variedade e cupons",
        "cheap_note": "preço médio, depende do cupom",
        "url": "https://shopee.com.br/search?keyword={term}",
    },
    {
        "key": "aliexpress",
        "name": "AliExpress",
        "profile": "Importado barato, imposto pode encarecer",
        "cheap_note": "às vezes o mais barato mesmo com imposto",
        "url": "https://www.aliexpress.com/wholesale?SearchText={term}",
    },
    {
        "key": "mercadolivre",
        "name": "Mercado Livre",
        "profile": "Preço variado; confira reputação",
        "cheap_note": "varia muito; compare vendedores",
        "url": "https://lista.mercadolivre.com.br/{slug}",
    },
    {
        "key": "pichau",
        "name": "Pichau",
        "profile": "Loja especializada",
        "cheap_note": "boas promoções",
        "url": "https://www.pichau.com.br/search?q={term}",
    },
    {
        "key": "kabum",
        "name": "KaBuM!",
        "profile": "Loja especializada",
        "cheap_note": "promoções e frete rápido",
        "url": "https://www.kabum.com.br/busca/{slug}",
    },
    {
        "key": "terabyte",
        "name": "Terabyte",
        "profile": "Loja especializada em hardware",
        "cheap_note": "promoções",
        "url": "https://www.terabyteshop.com.br/busca?str={term}",
    },
)

_SMBIOS_MEMORY_TYPES = {
    20: "DDR",
    21: "DDR2",
    22: "DDR2 FB-DIMM",
    24: "DDR3",
    26: "DDR4",
    27: "LPDDR",
    28: "LPDDR2",
    29: "LPDDR3",
    30: "LPDDR4",
    34: "DDR5",
    35: "LPDDR5",
}


def _slug(text: str) -> str:
    slug = re.sub(r"[^0-9a-z]+", "-", str(text).lower())
    return slug.strip("-")


def store_search_url(store_key: str, term: str) -> str:
    """URL de BUSCA na loja (nunca um link de produto)."""
    for store in UPGRADE_STORES:
        if store["key"] == store_key:
            template = store["url"]
            term = str(term or "").strip()
            if not term:
                raise ValueError("Termo de busca vazio.")
            if "{slug}" in template:
                return template.format(slug=_slug(term))
            import urllib.parse

            return template.format(term=urllib.parse.quote_plus(term))
    raise ValueError(f"Loja desconhecida: {store_key}")


def store_link(store_key: str, term: str) -> dict:
    store = next((item for item in UPGRADE_STORES if item["key"] == store_key), None)
    if store is None:
        raise ValueError(f"Loja desconhecida: {store_key}")
    return {
        "key": store["key"],
        "name": store["name"],
        "profile": store["profile"],
        "cheap_note": store["cheap_note"],
        "url": store_search_url(store_key, term),
    }


def _is_integrated_gpu(name: str) -> bool:
    lowered = (name or "").lower()
    if "nvidia" in lowered or "geforce" in lowered or "quadro" in lowered:
        return False
    if "radeon" in lowered and ("rx " in lowered or "pro " in lowered):
        return False
    if "intel" in lowered and "arc" in lowered:
        return False
    integrated_tokens = (
        "intel",
        "uhd graphics",
        "hd graphics",
        "iris",
        "radeon graphics",
        "radeon(tm) graphics",
        "microsoft basic",
        "vega 8",
        "vega 7",
        "vega 6",
        "graphics",
    )
    return any(token in lowered for token in integrated_tokens)


def gpu_info() -> dict:
    """GPU(s) reais da máquina: nome, driver, memória e tipo.

    Reaproveita o inventário de hardware (CIM) em vez de repetir a consulta;
    memória só aparece quando o Windows informa um valor válido.
    """
    inventory = hardware_inventory()
    gpus = []
    for raw in inventory.get("gpus") or []:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip() or "GPU desconhecida"
        memory = raw.get("memory")
        gpus.append({
            "name": name,
            "driver": raw.get("driver") or None,
            "memory": int(memory) if isinstance(memory, (int, float)) and memory > 0 else None,
            "integrated": _is_integrated_gpu(name),
        })
    return {"gpus": gpus, "count": len(gpus), "error": inventory.get("error")}


def gpu_utilization() -> dict:
    """Uso médio da GPU pelos contadores do Windows, ou None se indisponível."""
    script = (
        "try { "
        "$samples = (Get-Counter '\\GPU Engine(*)\\Utilization Percentage' "
        "-MaxSamples 1 -ErrorAction Stop).CounterSamples; "
        "$sum = ($samples | Where-Object { $_.InstanceName -match 'engtype_3D' } "
        "| Measure-Object CookedValue -Sum).Sum; "
        "if ($sum -ne $null) { [math]::Round([math]::Min(100, $sum), 1) } else { '' } "
        "} catch { '' }"
    )
    percent = None
    try:
        result = _run_hidden(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            timeout=15,
        )
        text = _decode_output(result.stdout).strip()
        if text:
            percent = float(text.replace(",", "."))
    except (OSError, ValueError):
        percent = None
    return {
        "percent": percent,
        "error": None if percent is not None else "Contadores de GPU indisponíveis nesta máquina.",
    }


def cpu_name() -> str:
    """Nome comercial do processador (registro do Windows; rápido e real)."""
    try:
        winreg = _winreg()
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
        ) as key:
            name = str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).strip()
            if name:
                return name
    except OSError:
        pass
    return os.environ.get("PROCESSOR_IDENTIFIER") or "Processador"


def cpu_temperature() -> dict:
    """Temperatura da CPU quando o Windows expõe o sensor (senão None)."""
    script = (
        "try { $zones = Get-CimInstance -Namespace root/wmi "
        "-ClassName MSAcpi_ThermalZoneTemperature -ErrorAction Stop; "
        "$avg = ($zones | Measure-Object CurrentTemperature -Average).Average; "
        "if ($avg) { [math]::Round($avg / 10 - 273.15, 1) } else { '' } "
        "} catch { '' }"
    )
    celsius = None
    error = None
    try:
        result = _run_hidden(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            timeout=15,
        )
        text = _decode_output(result.stdout).strip()
        if text:
            celsius = float(text.replace(",", "."))
        else:
            error = "Sensor de temperatura não exposto nesta máquina."
    except (OSError, ValueError) as exc:
        error = f"Falha ao ler a temperatura: {exc}"
    return {"celsius": celsius, "error": error}


def cpu_info() -> dict:
    """CPU real: nome, núcleos, frequência, uso e temperatura quando dá."""
    physical = psutil.cpu_count(logical=False)
    logical = psutil.cpu_count(logical=True)
    frequency = None
    try:
        freq = psutil.cpu_freq()
        if freq:
            frequency = {
                "current_mhz": round(float(freq.current)),
                "max_mhz": round(float(freq.max)) or None,
            }
    except Exception:
        frequency = None
    per_core = psutil.cpu_percent(interval=0.3, percpu=True)
    overall = round(sum(per_core) / len(per_core), 1) if per_core else None
    return {
        "model": cpu_name(),
        "architecture": os.environ.get("PROCESSOR_ARCHITECTURE"),
        "physical_cores": physical,
        "logical_cores": logical,
        "frequency": frequency,
        "percent": overall,
        "per_core": per_core,
        "temperature": cpu_temperature(),
        "error": None,
    }


def gpu_processes(limit: int = 6) -> dict:
    """Processos que mais usam a GPU pelos contadores do Windows.

    Somente leitura; devolve lista vazia + motivo quando os contadores
    não existem (nada é inventado).
    """
    script = (
        "try { "
        "$samples = (Get-Counter '\\GPU Engine(*)\\Utilization Percentage' "
        "-MaxSamples 1 -ErrorAction Stop).CounterSamples; "
        "$byPid = @{}; "
        "foreach ($s in $samples) { "
        "if ($s.InstanceName -notmatch 'engtype_3D') { continue }; "
        "if ($s.InstanceName -match 'pid_(\\d+)') { "
        "$procId = [int]$Matches[1]; "
        "if (-not $byPid.ContainsKey($procId)) { $byPid[$procId] = 0.0 }; "
        "$byPid[$procId] += $s.CookedValue } }; "
        "$rows = foreach ($key in $byPid.Keys) { "
        "$proc = Get-Process -Id $key -ErrorAction SilentlyContinue; "
        "[pscustomobject]@{ pid = $key; "
        "name = $(if ($proc) { $proc.ProcessName } else { \"PID $key\" }); "
        "percent = [math]::Round($byPid[$key], 1) } }; "
        "$rows | Sort-Object percent -Descending | ConvertTo-Json -Compress "
        "} catch { '' }"
    )
    try:
        result = _run_hidden(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            timeout=20,
        )
        text = _decode_output(result.stdout).strip()
    except OSError as exc:
        return {"items": [], "error": f"Falha ao consultar a GPU: {exc}"}
    if not text:
        return {"items": [], "error": "Contadores de GPU indisponíveis nesta máquina."}
    try:
        data = json.loads(text)
    except ValueError:
        return {"items": [], "error": "Resposta inesperada dos contadores de GPU."}
    if isinstance(data, dict):
        data = [data]
    items = []
    for raw in data if isinstance(data, list) else []:
        if not isinstance(raw, dict):
            continue
        try:
            percent = round(float(raw.get("percent") or 0), 1)
        except (TypeError, ValueError):
            percent = 0.0
        items.append({
            "pid": raw.get("pid"),
            "name": raw.get("name") or "?",
            "percent": percent,
        })
    items.sort(key=lambda item: item["percent"], reverse=True)
    return {"items": items[:limit], "error": None}


def _cpu_generation(name: str) -> dict:
    """Estimativa por padrões do nome (documentada, não é dado oficial)."""
    lowered = (name or "").lower()
    family = None
    generation = None
    match = re.search(r"i([3579])-(\d{3,5})", lowered)
    if match:
        family = f"Intel Core i{match.group(1)}"
        digits = match.group(2)
        if len(digits) >= 5:
            generation = int(digits[:2])
        elif digits[0] == "1":
            # 10ª a 14ª geração usam 4 dígitos iniciando por 1 (ex.: 1215U).
            generation = int(digits[:2])
        else:
            generation = int(digits[0])
    else:
        match = re.search(r"ryzen\s*([3579])\s*(\d{4})", lowered)
        if match:
            family = f"AMD Ryzen {match.group(1)}"
            generation = int(match.group(2)[0]) * 1000
    old = False
    if family and family.startswith("Intel") and generation is not None:
        old = generation <= 4
    if family and family.startswith("AMD") and generation is not None:
        old = generation <= 2000
    return {"family": family, "generation": generation, "old": old}


def hardware_inventory() -> dict:
    """CPU, GPU, módulos de RAM, placa-mãe e discos (somente leitura via CIM)."""
    inventory: dict = {
        "cpu": {"name": None, "cores": None, "threads": None, "ghz": None},
        "gpus": [],
        "memory": {"total": 0, "modules": [], "type": None, "single_channel": None},
        "board": None,
        "disks": [],
        "system_disk": {"mountpoint": None, "media": None, "health": None},
        "source": "CIM/PowerShell",
        "error": None,
    }
    try:
        script = (
            "$cpu = Get-CimInstance Win32_Processor -ErrorAction SilentlyContinue | Select-Object -First 1; "
            "$gpus = @(Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue | ForEach-Object { "
            "[pscustomobject]@{ name = $_.Name; memory = [double]$_.AdapterRAM; driver = $_.DriverVersion } }); "
            "$mem = @(Get-CimInstance Win32_PhysicalMemory -ErrorAction SilentlyContinue | ForEach-Object { "
            "[pscustomobject]@{ capacity = [double]$_.Capacity; speed = $_.Speed; type = $_.SMBIOSMemoryType; "
            "manufacturer = $_.Manufacturer; slot = $_.DeviceLocator } }); "
            "$board = Get-CimInstance Win32_BaseBoard -ErrorAction SilentlyContinue; "
            "$disk = @(Get-PhysicalDisk -ErrorAction SilentlyContinue | ForEach-Object { "
            "[pscustomobject]@{ friendly = $_.FriendlyName; media = [string]$_.MediaType; size = [double]$_.Size; health = [string]$_.HealthStatus } }); "
            "$systemDrive = @(Get-Partition -DriveLetter $env:SystemDrive.Substring(0,1) -ErrorAction SilentlyContinue | "
            "Get-Disk | ForEach-Object { [pscustomobject]@{ media = [string]$_.MediaType; health = [string]$_.HealthStatus; friendly = $_.FriendlyName } }); "
            "[pscustomobject]@{ cpu = [pscustomobject]@{ name = $cpu.Name; cores = $cpu.NumberOfCores; "
            "threads = $cpu.NumberOfLogicalProcessors; maxClock = $cpu.MaxClockSpeed }; gpus = $gpus; memoryModules = $mem; "
            "board = \"$($board.Manufacturer) $($board.Product)\"; physicalDisks = $disk; systemDisk = $systemDrive } | "
            "ConvertTo-Json -Compress -Depth 5"
        )
        data = _powershell_json(script, timeout=90) or {}
        if not isinstance(data, dict):
            data = {}
        cpu = data.get("cpu") or {}
        clock = cpu.get("maxClock")
        inventory["cpu"] = {
            "name": (cpu.get("name") or "").strip() or None,
            "cores": cpu.get("cores"),
            "threads": cpu.get("threads"),
            "ghz": round(float(clock) / 1000.0, 2) if clock else None,
        }
        inventory["gpus"] = [
            {
                "name": str(gpu.get("name") or ""),
                "memory_bytes": int(gpu.get("memory") or 0),
                "driver": str(gpu.get("driver") or ""),
                "integrated": _is_integrated_gpu(str(gpu.get("name") or "")),
            }
            for gpu in _as_list(data.get("gpus"))
            if isinstance(gpu, dict)
        ]
        modules = []
        for module in _as_list(data.get("memoryModules")):
            if not isinstance(module, dict):
                continue
            modules.append(
                {
                    "capacity": int(module.get("capacity") or 0),
                    "speed": module.get("speed"),
                    "type": _SMBIOS_MEMORY_TYPES.get(int(module.get("type") or 0), "desconhecido")
                    if module.get("type")
                    else "desconhecido",
                    "manufacturer": str(module.get("manufacturer") or "").strip(),
                    "slot": str(module.get("slot") or "").strip(),
                }
            )
        try:
            total = int(psutil.virtual_memory().total)
        except Exception:
            total = sum(module["capacity"] for module in modules)
        memory_type = next((module["type"] for module in modules if module["type"] != "desconhecido"), None)
        inventory["memory"] = {
            "total": total,
            "modules": modules,
            "type": memory_type,
            "single_channel": len(modules) == 1,
        }
        inventory["board"] = (str(data.get("board") or "").strip()) or None
        inventory["disks"] = [
            {
                "friendly": str(disk.get("friendly") or ""),
                "media": str(disk.get("media") or ""),
                "size": int(disk.get("size") or 0),
                "health": str(disk.get("health") or ""),
            }
            for disk in _as_list(data.get("physicalDisks"))
            if isinstance(disk, dict)
        ]
        system = next(
            (item for item in _as_list(data.get("systemDisk")) if isinstance(item, dict)), {}
        )
        try:
            system_mount = os.path.splitdrive(
                os.environ.get("SystemDrive") or os.environ.get("SystemRoot") or "C:"
            )[0] + "\\"
        except Exception:
            system_mount = None
        inventory["system_disk"] = {
            "mountpoint": system_mount,
            "media": str(system.get("media") or "") or None,
            "health": str(system.get("health") or "") or None,
            "friendly": str(system.get("friendly") or "") or None,
        }
        inventory["detected_at"] = datetime.now().isoformat(timespec="seconds")
    except Exception as exc:
        inventory["error"] = str(exc)[:200]
    return inventory


def analyze_upgrade(inventory: dict | None = None) -> dict:
    """Heurísticas de peças antigas + recomendações priorizadas (estimativa)."""
    hardware = inventory if inventory is not None else hardware_inventory()
    issues: list[dict] = []
    recommendations: list[dict] = []
    seen_recommendations: set[str] = set()

    def recommend(price_key: str, severity: str) -> None:
        if price_key in seen_recommendations:
            return
        seen_recommendations.add(price_key)
        price = UPGRADE_PRICES[price_key]
        recommendations.append(
            {
                "key": price_key,
                "title": price["title"],
                "gain": price["gain"],
                "price_low": price["low"],
                "price_high": price["high"],
                "search": price["search"],
                "severity": severity,
                "stores": [store_link(store["key"], price["search"]) for store in UPGRADE_STORES],
            }
        )

    memory = hardware.get("memory") or {}
    total = int(memory.get("total") or 0)
    memory_type = memory.get("type") or "desconhecido"
    if total and total < 8 * 1024**3:
        issues.append(
            {"key": "ram_critica", "title": f"RAM total baixa ({format_bytes(total)})",
             "why": "Com menos de 8 GB o Windows usa o pagefile e tudo engasga.",
             "severity": "alta"}
        )
    elif total and total < 16 * 1024**3:
        issues.append(
            {"key": "ram_limite", "title": f"RAM abaixo do ideal ({format_bytes(total)})",
             "why": "Menos de 16 GB limita jogos e muitas abas.",
             "severity": "media"}
        )
    if memory.get("single_channel"):
        issues.append(
            {"key": "single_channel", "title": "RAM em canal único (1 módulo)",
             "why": "Dois módulos iguais dobram a largura de banda da memória.",
             "severity": "media"}
        )
    if total and total < 16 * 1024**3:
        if memory_type == "DDR5":
            recommend("ram_16_ddr5", "alta" if total < 8 * 1024**3 else "media")
        elif memory_type == "DDR4" and len(memory.get("modules") or []) == 1:
            recommend("ram_8_ddr4", "alta" if total < 8 * 1024**3 else "media")
        else:
            recommend("ram_16_ddr4", "alta" if total < 8 * 1024**3 else "media")

    system_media = ((hardware.get("system_disk") or {}).get("media") or "").lower()
    if "hdd" in system_media:
        issues.append(
            {"key": "hdd_sistema", "title": "HDD como disco do sistema",
             "why": "É o maior gargalo do Windows: tudo fica lento.",
             "severity": "alta"}
        )
        recommend("ssd_nvme_1tb", "alta")
    elif system_media and "ssd" not in system_media:
        issues.append(
            {"key": "disco_desconhecido", "title": "Tipo do disco do sistema desconhecido",
             "why": "Não foi possível confirmar SSD; se for HDD, troque primeiro.",
             "severity": "baixa"}
        )

    gpus = [gpu for gpu in (hardware.get("gpus") or []) if gpu.get("name")]
    dedicated = [gpu for gpu in gpus if not gpu.get("integrated")]
    if gpus and not dedicated:
        issues.append(
            {"key": "gpu_integrada", "title": f"Somente GPU integrada ({gpus[0]['name']})",
             "why": "Vídeo integrado é fraco para jogos e edição.",
             "severity": "media"}
        )
        recommend("gpu_entry", "media")

    cpu = hardware.get("cpu") or {}
    cpu_age = _cpu_generation(cpu.get("name") or "")
    if cpu_age["old"]:
        issues.append(
            {"key": "cpu_antiga", "title": f"CPU antiga ({cpu.get('name')})",
             "why": f"{cpu_age['family']} de geração antiga limita tarefas pesadas.",
             "severity": "media"}
        )
        recommend("cpu_kit", "media")

    if platform.release().startswith("10") or str(platform.version()).startswith("10.0.19"):
        issues.append(
            {"key": "windows_10", "title": "Windows 10 (fim de suporte)",
             "why": "O suporte encerrou em out/2025: sem atualizações de segurança.",
             "severity": "media"}
        )

    issues.append(
        {"key": "fonte", "title": "Fonte (PSU) não é detectável",
         "why": "Nenhum software confiável identifica modelo/potência da fonte; confira a etiqueta física.",
         "severity": "baixa"}
    )
    if recommendations:
        recommend("psu_550", "baixa")

    serious = sum(1 for issue in issues if issue["severity"] in ("alta", "media") and issue["key"] not in ("fonte",))
    order = ["ssd_nvme_1tb", "ssd_sata_480", "ram_16_ddr5", "ram_16_ddr4", "ram_8_ddr4", "gpu_entry", "cpu_kit", "psu_550"]
    recommendations.sort(key=lambda item: order.index(item["key"]) if item["key"] in order else 99)

    new_pc = {"needed": serious >= 3, "options": []}
    if new_pc["needed"]:
        for key in ("pc_entry", "pc_value"):
            price = UPGRADE_PRICES[key]
            new_pc["options"].append(
                {
                    "key": key,
                    "title": price["title"],
                    "gain": price["gain"],
                    "price_low": price["low"],
                    "price_high": price["high"],
                    "search": price["search"],
                    "stores": [store_link(store["key"], price["search"]) for store in UPGRADE_STORES],
                }
            )

    return {
        "issues": issues,
        "recommendations": recommendations,
        "new_pc": new_pc,
        "warnings": [
            "Preços são estimativas estáticas (referência dez/2026), não ao vivo - confira no link da loja.",
            "Compatibilidade precisa ser conferida: soquete da CPU, tipo de DDR, slot M.2, potência da fonte.",
            "Comprar usado (OLX etc.) tem risco: teste a peça e prefira vendedores com reputação.",
            "As classificações são heurísticas por nome/modelo, não um diagnóstico oficial.",
        ],
        "estimate_note": "Estimativa heurística, não é medição de fábrica.",
    }


def improvement_report(inventory: dict | None = None) -> dict:
    hardware = inventory if inventory is not None else hardware_inventory()
    try:
        analysis = analyze_upgrade(hardware)
    except Exception as exc:
        analysis = {
            "issues": [],
            "recommendations": [],
            "new_pc": {"needed": False, "options": []},
            "warnings": [f"Falha na análise: {exc}"],
        }
    return {"hardware": hardware, **analysis, "error": hardware.get("error")}


# ---------------------------------------------------------------------------
# Benchmark & Stress (CPU real; GPU via WebGL na interface)
# ---------------------------------------------------------------------------
_STRESS_LOCK = threading.Lock()
_STRESS: dict = {"processes": [], "stop": None, "started": 0.0, "duration": 0}


def cpu_z_info() -> dict:
    """Informações detalhadas no estilo CPU-Z (somente leitura)."""
    script = (
        "$cpu = Get-CimInstance Win32_Processor -ErrorAction SilentlyContinue | Select-Object -First 1; "
        "$gpus = @(Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue | ForEach-Object { "
        "[pscustomobject]@{ name = $_.Name; memory = [double]$_.AdapterRAM; driver = $_.DriverVersion; "
        "driverDate = $(if ($_.DriverDate) { $_.DriverDate.ToString('dd/MM/yyyy') } else { '' }); "
        "vendor = $_.AdapterCompatibility } }); "
        "$mem = @(Get-CimInstance Win32_PhysicalMemory -ErrorAction SilentlyContinue | ForEach-Object { "
        "[pscustomobject]@{ capacity = [double]$_.Capacity; speed = $_.Speed; type = $_.SMBIOSMemoryType; "
        "manufacturer = $_.Manufacturer; slot = $_.DeviceLocator; part = $_.PartNumber } }); "
        "$board = Get-CimInstance Win32_BaseBoard -ErrorAction SilentlyContinue; "
        "$bios = Get-CimInstance Win32_BIOS -ErrorAction SilentlyContinue; "
        "[pscustomobject]@{ "
        "cpu = [pscustomobject]@{ name = $cpu.Name; manufacturer = $cpu.Manufacturer; cores = $cpu.NumberOfCores; "
        "threads = $cpu.NumberOfLogicalProcessors; maxClock = $cpu.MaxClockSpeed; socket = $cpu.SocketDesignation; "
        "virtualization = $cpu.VirtualizationFirmwareEnabled; architecture = $cpu.Architecture; "
        "l2 = $cpu.L2CacheSize; l3 = $cpu.L3CacheSize }; "
        "gpus = $gpus; memoryModules = $mem; "
        "board = \"$($board.Manufacturer) $($board.Product)\"; "
        "bios = \"$($bios.Manufacturer) $($bios.SMBIOSBIOSVersion) ($(if ($bios.ReleaseDate) { $bios.ReleaseDate.ToString('dd/MM/yyyy') } else { '' }))\"; "
        "biosVersion = $bios.SMBIOSBIOSVersion } | ConvertTo-Json -Compress -Depth 5"
    )
    architecture_names = {0: "x86", 5: "ARM", 9: "x64", 12: "ARM64"}
    try:
        data = _powershell_json(script, timeout=60) or {}
    except Exception as exc:
        return {"error": str(exc)[:200], "cpu": {}, "gpus": [], "memory_modules": [], "board": None, "bios": None}
    if not isinstance(data, dict):
        data = {}
    cpu = data.get("cpu") or {}
    try:
        current_clock = psutil.cpu_freq().current if psutil.cpu_freq() else None
    except Exception:
        current_clock = None
    cpu_info = {
        "name": (cpu.get("name") or "").strip() or None,
        "manufacturer": cpu.get("manufacturer"),
        "cores": cpu.get("cores"),
        "threads": cpu.get("threads"),
        "max_ghz": round(float(cpu.get("maxClock") or 0) / 1000.0, 2) or None,
        "current_ghz": round(float(current_clock) / 1000.0, 2) if current_clock else None,
        "socket": cpu.get("socket") or None,
        "virtualization": bool(cpu.get("virtualization")) if cpu.get("virtualization") is not None else None,
        "architecture": architecture_names.get(int(cpu.get("architecture") or -1), "desconhecida"),
        "l2_bytes": int(cpu.get("l2") or 0) * 1024 or None,
        "l3_bytes": int(cpu.get("l3") or 0) * 1024 or None,
    }
    gpus = []
    for gpu in _as_list(data.get("gpus")):
        if not isinstance(gpu, dict):
            continue
        gpus.append(
            {
                "name": str(gpu.get("name") or ""),
                "vram_bytes": int(gpu.get("memory") or 0) or None,
                "driver": str(gpu.get("driver") or ""),
                "driver_date": str(gpu.get("driverDate") or ""),
                "vendor": str(gpu.get("vendor") or ""),
            }
        )
    modules = []
    for module in _as_list(data.get("memoryModules")):
        if not isinstance(module, dict):
            continue
        modules.append(
            {
                "capacity": int(module.get("capacity") or 0),
                "speed": module.get("speed"),
                "type": _SMBIOS_MEMORY_TYPES.get(int(module.get("type") or 0), "desconhecido") if module.get("type") else "desconhecido",
                "manufacturer": str(module.get("manufacturer") or "").strip(),
                "slot": str(module.get("slot") or "").strip(),
                "part": str(module.get("part") or "").strip(),
            }
        )
    return {
        "cpu": cpu_info,
        "gpus": gpus,
        "memory_modules": modules,
        "board": (str(data.get("board") or "").strip()) or None,
        "bios": (str(data.get("bios") or "").strip()) or None,
        "error": None,
    }


def _benchmark_work(seconds: float) -> int:
    """Carga determinística: matemática + SHA-256 + zlib por um tempo fixo."""
    end = time.perf_counter() + seconds
    iterations = 0
    value = 12345
    digest = hashlib.sha256()
    while time.perf_counter() < end:
        for _ in range(200):
            value = (value * 1103515245 + 12345) & 0x7FFFFFFF
            digest.update(value.to_bytes(4, "little"))
        if iterations % 8 == 0:
            zlib.compress(digest.digest() * 128, 6)
        iterations += 200
    return iterations


def _benchmark_worker(args) -> int:
    seconds = args[0] if args else 1.0
    return _benchmark_work(seconds)


def benchmark_history_path() -> Path:
    return settings_path().parent / "benchmark_history.json"


def _load_benchmark_history() -> dict:
    try:
        data = json.loads(benchmark_history_path().read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {"cpu": list(data.get("cpu") or []), "gpu": list(data.get("gpu") or [])}
    except (OSError, ValueError):
        pass
    return {"cpu": [], "gpu": []}


def save_gpu_benchmark(avg_fps: float, low_fps: float, renderer: str) -> dict:
    """Guarda o resultado do benchmark WebGL no histórico local."""
    history = _load_benchmark_history()
    history["gpu"].append(
        {
            "avg_fps": round(float(avg_fps), 1),
            "low_fps": round(float(low_fps), 1),
            "renderer": str(renderer or "")[:160],
            "at": datetime.now().isoformat(timespec="seconds"),
        }
    )
    history["gpu"] = history["gpu"][-20:]
    try:
        path = benchmark_history_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        pass
    return history


def cpu_benchmark(seconds: float = 1.0) -> dict:
    """Benchmark de CPU single e multi-core (1 processo por núcleo físico)."""
    seconds = max(0.5, min(float(seconds or 1.0), 10.0))
    single_iterations = _benchmark_work(seconds)
    physical = psutil.cpu_count(logical=False) or 1
    workers = max(1, min(physical, 16))
    total_iterations = single_iterations
    if workers > 1:
        context = multiprocessing.get_context("spawn")
        with context.Pool(workers) as pool:
            results = pool.map(_benchmark_worker, [(seconds,)] * workers)
        total_iterations = sum(int(value) for value in results)
    single = int(round(single_iterations / seconds))
    multi = int(round(total_iterations / seconds))
    speedup = round(multi / single, 2) if single else 0.0
    cpu_name = None
    try:
        cpu_name = platform.processor() or None
    except Exception:
        cpu_name = None
    history = _load_benchmark_history()
    previous = history["cpu"][-1] if history["cpu"] else None
    history["cpu"].append(
        {
            "single": single,
            "multi": multi,
            "workers": workers,
            "seconds": seconds,
            "at": datetime.now().isoformat(timespec="seconds"),
        }
    )
    history["cpu"] = history["cpu"][-20:]
    try:
        path = benchmark_history_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        pass
    return {
        "ok": True,
        "single": single,
        "multi": multi,
        "speedup": speedup,
        "workers": workers,
        "seconds": seconds,
        "previous": previous,
        "history": history["cpu"][-10:],
        "cpu": cpu_name,
        "message": f"Single {single} ops/s · Multi {multi} ops/s ({speedup}x com {workers} processos).",
    }


def _stress_worker(stop_event) -> None:
    value = 1
    while not stop_event.is_set():
        value = (value * 48271) % 2147483647


def _stress_watchdog(stop_event, seconds: float, processes: list) -> None:
    stop_event.wait(seconds)
    stop_event.set()
    for process in processes:
        process.join(timeout=3)
        if process.is_alive():
            try:
                process.terminate()
            except Exception:
                pass


def cpu_stress_start(seconds: int = 30) -> dict:
    """Carga em todos os núcleos com parada garantida (máx. 5 minutos)."""
    seconds = max(5, min(int(seconds or 30), 300))
    with _STRESS_LOCK:
        if _STRESS["processes"]:
            return {"ok": False, "message": "Já existe um teste de stress rodando."}
        context = multiprocessing.get_context("spawn")
        stop_event = context.Event()
        workers = max(1, min(psutil.cpu_count(logical=True) or 4, 16))
        processes = []
        for _ in range(workers):
            process = context.Process(target=_stress_worker, args=(stop_event,), daemon=True)
            process.start()
            processes.append(process)
        _STRESS.update(
            {"processes": processes, "stop": stop_event, "started": time.time(), "duration": seconds}
        )
        threading.Thread(
            target=_stress_watchdog, args=(stop_event, seconds, processes), daemon=True
        ).start()
    return {
        "ok": True,
        "message": f"Stress iniciado por até {seconds} s em {workers} processo(s).",
        "duration": seconds,
    }


def cpu_stress_stop() -> dict:
    with _STRESS_LOCK:
        processes = _STRESS["processes"]
        stop_event = _STRESS["stop"]
        _STRESS.update({"processes": [], "stop": None, "started": 0.0, "duration": 0})
    if stop_event is not None:
        stop_event.set()
    for process in processes:
        process.join(timeout=3)
        if process.is_alive():
            try:
                process.terminate()
            except Exception:
                pass
    return {"ok": True, "message": "Stress interrompido."}


def cpu_stress_status() -> dict:
    with _STRESS_LOCK:
        running = bool(_STRESS["processes"])
        started = _STRESS["started"]
        duration = _STRESS["duration"]
    remaining = max(0, int(duration - (time.time() - started))) if running else 0
    return {
        "running": running,
        "remaining": remaining,
        "cpu_percent": psutil.cpu_percent(interval=None),
        "ram_percent": psutil.virtual_memory().percent,
    }


def cpu_temperature() -> dict:
    """Temperatura aproximada via WMI (muitas máquinas não expõem o sensor)."""
    if not IS_WINDOWS:
        return {"available": False, "celsius": None, "error": "Disponível apenas no Windows."}
    try:
        data = _powershell_json(
            "Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature "
            "-ErrorAction Stop | Select-Object -First 1 -ExpandProperty CurrentTemperature | "
            "ConvertTo-Json -Compress",
            timeout=25,
        )
        if data is None:
            return {"available": False, "celsius": None, "error": "Sensor não exposto por esta máquina."}
        celsius = round(float(data) / 10.0 - 273.15, 1)
        if not (-40 <= celsius <= 150):
            return {"available": False, "celsius": None, "error": "Leitura fora do intervalo plausível."}
        return {"available": True, "celsius": celsius, "error": None}
    except Exception as exc:
        return {"available": False, "celsius": None, "error": str(exc)[:200]}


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


# ---------------------------------------------------------------------------
# Certificado de integridade (fingerprint do EXE em execução)
# ---------------------------------------------------------------------------
# O VirusTotal não emite "certificado de limpeza": mostramos o SHA-256 real do
# arquivo em execução e o resultado público dele, sem prometer veredito.
INTEGRITY_EXPLAIN = (
    "O VirusTotal agrega ~70 antivírus; não existe certificado oficial de limpeza. "
    "Este selo mostra o fingerprint do seu arquivo e o resultado público dele."
)


def integrity_info() -> dict:
    """Nome, versão de arquivo, data de build e SHA-256 do EXE em execução."""
    executable = os.path.abspath(sys.executable)
    frozen = bool(getattr(sys, "frozen", False))
    try:
        stat_info = os.stat(executable)
        size = stat_info.st_size
        modified = datetime.fromtimestamp(stat_info.st_mtime)
    except OSError:
        size = None
        modified = None
    digest = sha256_file(executable) if os.path.isfile(executable) else ""
    return {
        "executable": executable,
        "file_name": os.path.basename(executable),
        "frozen": frozen,
        "size_bytes": size,
        "build_date": modified.strftime("%d/%m/%Y %H:%M") if modified else None,
        "sha256": digest,
        "virustotal_url": virustotal_url(digest) if digest else None,
        "explain": INTEGRITY_EXPLAIN,
        "error": None,
    }


def integrity_seal(report: dict | None) -> dict:
    """Estado do selo a partir do relatório do VirusTotal (função pura)."""
    if not report:
        return {
            "status": "unknown",
            "label": "Ainda não consultado",
            "detail": "Use 'Verificar no VirusTotal' para ver o resultado público.",
        }
    if not report.get("ok"):
        return {
            "status": "unknown",
            "label": "Consulta indisponível",
            "detail": str(report.get("error") or "")[:200],
        }
    if not report.get("known"):
        return {
            "status": "unknown",
            "label": "Ainda não analisado no VirusTotal",
            "detail": "Abra o link do VirusTotal e envie o arquivo.",
        }
    detected = int(report.get("detected") or 0)
    total = int(report.get("total") or 0)
    if detected <= 0:
        return {
            "status": "clean",
            "label": "Sem detecções conhecidas",
            "detail": f"0/{total} mecanismos acusaram este hash.",
        }
    return {
        "status": "warn",
        "label": f"{detected}/{total} mecanismos acusaram (provavelmente heurística de EXE empacotado)",
        "detail": "Confira os nomes no relatório: PyInstaller costuma gerar falso positivo.",
    }


# ---------------------------------------------------------------------------
# CT Debloat (CTT WinUtil): ponto de restauração e checklist
# ---------------------------------------------------------------------------
CT_DEBLOAT_COMMAND = "irm christitus.com/win | iex"
CT_DEBLOAT_SITE = "https://christitus.com/win"
CT_RESTORE_POINT_NAME = "Open antes do CT Debloat"

CT_DEBLOAT_STEPS = (
    ("restore-point", "Criei um ponto de restauração (o botão acima ou o do CTT)"),
    ("admin", "Abri o PowerShell como administrador"),
    ("run", "Colei irm christitus.com/win | iex e abri o painel do CTT"),
    ("tweaks", "Na aba Tweaks, marquei Create Restore Point e os ajustes recomendados"),
    ("features", "Conferi a aba Features (só instalei o que preciso)"),
    ("update", "Rodei a aba Update (Winget) para atualizar os apps"),
    ("shutup", "Rodei O&O ShutUp10++ (opcional)"),
    ("reboot", "Reiniciei o PC e testei os apps que uso"),
)


def create_restore_point() -> dict:
    """Cria um ponto de restauração do Windows (pode exigir administrador)."""
    if not IS_WINDOWS:
        return {"ok": False, "message": "Disponível apenas no Windows."}
    script = (
        f'Checkpoint-Computer -Description "{CT_RESTORE_POINT_NAME}" '
        "-RestorePointType MODIFY_SETTINGS"
    )
    try:
        result = _run_hidden(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            timeout=180,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "message": "O Windows demorou demais para criar o ponto de restauração.",
        }
    if result.returncode != 0:
        detail = " ".join(
            (_decode_output(result.stderr) + " " + _decode_output(result.stdout)).split()
        )[:220]
        hint = (
            " Execute o Open como administrador e ligue a Proteção do Sistema."
            if not is_admin()
            else " Verifique se a Proteção do Sistema está ativada."
        )
        return {
            "ok": False,
            "message": f"Não foi possível criar o ponto de restauração.{hint} {detail}".strip(),
        }
    return {
        "ok": True,
        "message": f'Ponto de restauração "{CT_RESTORE_POINT_NAME}" criado.',
    }


# ---------------------------------------------------------------------------
# Filmes: abrir a busca do serviço escolhido (app instalado ou navegador)
# ---------------------------------------------------------------------------
# Nunca baixa nada: só monta a URL de BUSCA e abre o app (deep link) ou o
# navegador padrão. O histórico fica em memória na interface.
MOVIE_SERVICES = (
    {
        "key": "netflix",
        "name": "Netflix",
        "color": "#e50914",
        "initial": "N",
        "scheme": "netflix",
        "search": "https://www.netflix.com/search?q={q}",
    },
    {
        "key": "prime",
        "name": "Prime Video",
        "color": "#00a8e1",
        "initial": "P",
        "scheme": "primevideo",
        "search": "https://www.primevideo.com/search?phrase={q}",
    },
    {
        "key": "disney",
        "name": "Disney+",
        "color": "#113ccf",
        "initial": "D",
        "scheme": "disneyplus",
        "search": "https://www.disneyplus.com/search?q={q}",
    },
    {
        "key": "max",
        "name": "Max",
        "color": "#6a2bd9",
        "initial": "M",
        "scheme": "max",
        "search": "https://play.max.com/search?q={q}",
    },
    {
        "key": "youtube",
        "name": "YouTube",
        "color": "#ff0000",
        "initial": "Y",
        "scheme": "youtube",
        "search": "https://www.youtube.com/results?search_query={q}",
    },
    {
        "key": "globoplay",
        "name": "Globoplay",
        "color": "#e51a26",
        "initial": "G",
        "scheme": None,
        "search": "https://globoplay.globo.com/busca/?q={q}",
    },
    {
        "key": "star",
        "name": "Star+",
        "color": "#0f79af",
        "initial": "S",
        "scheme": None,
        "search": "https://www.starplus.com/search?q={q}",
        "deprecated": True,
        "redirect": "disney",
    },
    {
        "key": "nuvio",
        "name": "Nuvio",
        "color": "#7c3aed",
        "initial": "Nu",
        "scheme": None,
        "search": None,
        "direct": True,
    },
    {
        "key": "navegador",
        "name": "Navegador",
        "color": "#8b95a7",
        "initial": "B",
        "scheme": None,
        "search": "https://www.google.com/search?q={q}",
    },
)
NUVIO_PACKAGE_URL = "https://play.google.com/store/apps/details?id=com.nuvio.app"
_MOVIE_SCHEME_RE = re.compile(r"^[a-z][a-z0-9+.-]*$")


def _scheme_registered(scheme: str | None) -> bool:
    """True quando o Windows tem um app registrado para o protocolo."""
    if not scheme or not IS_WINDOWS:
        return False
    try:
        winreg = _winreg()
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, str(scheme), 0, winreg.KEY_READ):
            return True
    except OSError:
        return False


def movie_services() -> list[dict]:
    """Serviços de filme suportados, com cor e se o app parece instalado."""
    items = []
    for service in MOVIE_SERVICES:
        items.append(
            {
                "key": service["key"],
                "name": service["name"],
                "color": service["color"],
                "initial": service["initial"],
                "installed": _scheme_registered(service.get("scheme")),
                "deprecated": bool(service.get("deprecated")),
            }
        )
    return items


def movie_search_plan(service_key: str, title: str) -> dict:
    """Monta a busca (URL de busca + app instalado) sem abrir nada."""
    clean_title = " ".join(str(title or "").split())[:120]
    if not clean_title:
        return {"ok": False, "message": "Escreva o nome do filme ou série."}
    service = next(
        (item for item in MOVIE_SERVICES if item["key"] == str(service_key or "")), None
    )
    if service is None:
        return {"ok": False, "message": "Serviço de filme desconhecido."}
    note = None
    target = service
    if service.get("redirect"):
        target = next(
            (item for item in MOVIE_SERVICES if item["key"] == service["redirect"]), service
        )
        note = f"O {service['name']} foi descontinuado no Brasil; usei o {target['name']}."
    url = target["search"].format(q=urllib.parse.quote_plus(clean_title)) if target.get("search") else None
    scheme = target.get("scheme")
    installed = _scheme_registered(scheme)
    if url is None:
        # Nuvio: não tem busca pública - copia o nome e abre o app.
        return {
            "ok": True,
            "title": clean_title,
            "requested": service["name"],
            "service": target["name"],
            "service_key": target["key"],
            "url": None,
            "scheme": None,
            "app_installed": False,
            "note": note,
            "direct": True,
            "message": f'Copiando "{clean_title}" e abrindo o {target["name"]} para procurar…',
        }
    return {
        "ok": True,
        "title": clean_title,
        "requested": service["name"],
        "service": target["name"],
        "service_key": target["key"],
        "url": url,
        "scheme": scheme if installed else None,
        "app_installed": installed,
        "note": note,
        "message": f'Procurando "{clean_title}" no {target["name"]}…',
    }


def open_movie_app(scheme: str) -> bool:
    """Abre o deep link do app instalado. Retorna False se o Windows recusar."""
    scheme = str(scheme or "").strip().lower()
    if not IS_WINDOWS or not _MOVIE_SCHEME_RE.match(scheme):
        return False
    try:
        os.startfile(f"{scheme}://")  # type: ignore[attr-defined]  # só Windows
        return True
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Steam: biblioteca instalada (somente leitura)
# ---------------------------------------------------------------------------
STEAM_ROOT_CANDIDATES = (
    r"C:\Program Files (x86)\Steam",
    r"C:\Program Files\Steam",
)


def steam_root() -> str | None:
    """Pasta da Steam (caminhos padrão ou registro HKCU)."""
    for candidate in STEAM_ROOT_CANDIDATES:
        if os.path.isdir(candidate):
            return candidate
    try:
        winreg = _winreg()
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", 0, winreg.KEY_READ
        ) as key:
            path = str(winreg.QueryValueEx(key, "SteamPath")[0] or "")
        if path and os.path.isdir(path):
            return path
    except OSError:
        pass
    return None


def _vdf_tokens(text: str):
    for match in re.finditer(r'"((?:[^"\\]|\\.)*)"|([{}])', str(text or "")):
        if match.group(2):
            yield match.group(2)
        else:
            yield match.group(1).replace("\\\\", "\\")


def _parse_vdf(text: str) -> dict:
    """Parser mínimo de VDF (``"chave" "valor"`` e blocos ``{ }``)."""
    root: dict = {}
    stack = [root]
    key = None
    for token in _vdf_tokens(text):
        if token == "{":
            node: dict = {}
            if key is not None:
                stack[-1][key] = node
            stack.append(node)
            key = None
        elif token == "}":
            if len(stack) > 1:
                stack.pop()
            key = None
        elif key is None:
            key = token
        else:
            stack[-1][key] = token
            key = None
    return root


def steam_libraries() -> list[str]:
    """Todas as pastas de biblioteca declaradas em libraryfolders.vdf."""
    root = steam_root()
    if not root:
        return []
    folders = [root]
    seen = {os.path.normcase(root)}
    try:
        text = Path(root, "steamapps", "libraryfolders.vdf").read_text(
            encoding="utf-8", errors="replace"
        )
        data = _parse_vdf(text)
    except OSError:
        data = {}
    for entry in (data.get("libraryfolders") or {}).values():
        if not isinstance(entry, dict):
            continue
        path = str(entry.get("path") or "")
        if path and os.path.isdir(path) and os.path.normcase(path) not in seen:
            seen.add(os.path.normcase(path))
            folders.append(path)
    return folders


def steam_games(limit: int = 300) -> dict:
    """Jogos instalados da Steam: nome, appid, tamanho, ícone e pasta."""
    root = steam_root()
    if not root:
        return {"found": False, "games": [], "root": None, "error": None}
    games: list[dict] = []
    seen: set[str] = set()
    errors: list[str] = []
    for library in steam_libraries():
        try:
            manifests = sorted(Path(library, "steamapps").glob("appmanifest_*.acf"))
        except OSError:
            continue
        for manifest in manifests:
            try:
                data = _parse_vdf(manifest.read_text(encoding="utf-8", errors="replace"))
            except OSError as exc:
                errors.append(str(exc))
                continue
            app = data.get("AppState") or {}
            appid = str(app.get("appid") or "").strip()
            name = str(app.get("name") or "").strip()
            if not appid or not name or appid in seen:
                continue
            seen.add(appid)
            try:
                size = int(app.get("SizeOnDisk") or 0)
            except (TypeError, ValueError):
                size = 0
            install_dir = str(app.get("installdir") or "").strip()
            icon = os.path.join(root, "appcache", "librarycache", f"{appid}_icon.jpg")
            games.append(
                {
                    "appid": appid,
                    "name": name,
                    "size": size,
                    "icon": os.path.isfile(icon),
                    "install_dir": os.path.join(library, "steamapps", "common", install_dir)
                    if install_dir
                    else "",
                    "library": library,
                }
            )
    games.sort(key=lambda item: item["name"].lower())
    return {
        "found": True,
        "games": games[:limit],
        "root": root,
        "error": "; ".join(errors[:3]) or None,
    }


def steam_icon(appid: str) -> dict:
    """Ícone do jogo como data URI (somente leitura, nada é baixado)."""
    appid = str(appid or "").strip()
    if not re.fullmatch(r"\d{1,10}", appid):
        raise ValueError("AppID da Steam inválido.")
    root = steam_root()
    if not root:
        return {"found": False, "data_uri": None}
    path = os.path.join(root, "appcache", "librarycache", f"{appid}_icon.jpg")
    try:
        if not os.path.isfile(path) or os.path.getsize(path) > MB:
            return {"found": False, "data_uri": None}
        data = Path(path).read_bytes()
    except OSError:
        return {"found": False, "data_uri": None}
    return {
        "found": True,
        "data_uri": "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii"),
    }


def steam_launch(appid: str) -> str:
    """Abre o jogo na Steam (steam://rungameid/<appid>)."""
    appid = str(appid or "").strip()
    if not re.fullmatch(r"\d{1,10}", appid):
        raise ValueError("AppID da Steam inválido.")
    if not IS_WINDOWS:
        raise OSError("Disponível apenas no Windows.")
    os.startfile(f"steam://rungameid/{appid}")  # type: ignore[attr-defined]
    return "Jogo enviado para a Steam."


def steam_open_client() -> str:
    if not IS_WINDOWS:
        raise OSError("Disponível apenas no Windows.")
    os.startfile("steam://open/main")  # type: ignore[attr-defined]
    return "Steam aberta."


# ---------------------------------------------------------------------------
# Estimativa de FPS (ESTIMATIVA documentada - não é garantia)
# ---------------------------------------------------------------------------
# Modelo: fps = base[peso] x cpu x gpu x ram x preset
# - base por peso (1 leve .. 5 muito pesada) representa um PC de referência;
# - cpu = clamp(benchmark multi do app / 8.000.000, 0.4 .. 1.4);
# - gpu = 1.0 dedicada, 0.5 integrada (Intel UHD etc.);
# - ram = 1.0 com 16 GB+, 0.9 com 8 GB+, 0.8 abaixo de 8 GB;
# - preset: Baixo 1.6, Médio 1.0, Alto 0.65 (qualidade gráfica).
FPS_BASE_BY_WEIGHT = {1: 300, 2: 200, 3: 140, 4: 95, 5: 60}
FPS_WEIGHT_LABELS = {1: "leve", 2: "média", 3: "média-pesada", 4: "pesada", 5: "muito pesada"}
FPS_PRESETS = (("baixo", "Baixo", 1.6), ("medio", "Médio", 1.0), ("alto", "Alto", 0.65))
FPS_GAME_WEIGHTS = {
    730: (2, "CS2"),
    570: (2, "Dota 2"),
    271590: (4, "GTA V"),
    1245620: (4, "Elden Ring"),
    1091500: (5, "Cyberpunk 2077"),
    1174180: (5, "Red Dead Redemption 2"),
    1551360: (4, "Forza Horizon 5"),
    105600: (1, "Terraria"),
    413150: (1, "Stardew Valley"),
    945360: (1, "Among Us"),
    252950: (2, "Rocket League"),
    1172470: (3, "Apex Legends"),
    578080: (4, "PUBG"),
    359550: (3, "Rainbow Six Siege"),
    292030: (4, "The Witcher 3"),
    990080: (5, "Hogwarts Legacy"),
    1086940: (4, "Baldur's Gate 3"),
    230410: (2, "Warframe"),
    1966720: (1, "Lethal Company"),
    2358720: (5, "Black Myth: Wukong"),
}
FPS_GAME_NAMES = {
    "counter-strike 2": 2,
    "cs2": 2,
    "dota 2": 2,
    "league of legends": 2,
    "valorant": 2,
    "grand theft auto v": 4,
    "gta v": 4,
    "fortnite": 3,
    "minecraft": 2,
    "roblox": 1,
    "elden ring": 4,
    "cyberpunk 2077": 5,
    "red dead redemption 2": 5,
    "forza horizon 5": 4,
    "terraria": 1,
    "stardew valley": 1,
    "among us": 1,
    "rocket league": 2,
    "apex legends": 3,
    "pubg": 4,
    "rainbow six siege": 3,
    "the witcher 3": 4,
    "hogwarts legacy": 5,
    "baldur's gate 3": 4,
    "genshin impact": 3,
    "warframe": 2,
    "lethal company": 1,
    "black myth": 5,
}
FPS_DISCLAIMER = (
    "Estimativa baseada nas suas peças e no peso do jogo. O FPS real varia com o "
    "jogo/configurações e pode ser medido com Win+G (Xbox Game Bar)."
)


def _fps_game_weight(game_name: str, appid: str | None = None) -> int | None:
    try:
        appid_number = int(str(appid or "0"))
    except (TypeError, ValueError):
        appid_number = 0
    if appid_number and appid_number in FPS_GAME_WEIGHTS:
        return FPS_GAME_WEIGHTS[appid_number][0]
    normalized = _assistant_norm(game_name)
    best = None
    best_length = 0
    for name, weight in FPS_GAME_NAMES.items():
        if name in normalized and len(name) > best_length:
            best = weight
            best_length = len(name)
    return best


def pc_power_profile(hardware: dict | None = None, cpu_multi: float | None = None) -> dict:
    """Poder do PC para a estimativa: hardware real + benchmark interno."""
    hardware = hardware if isinstance(hardware, dict) else hardware_inventory()
    if cpu_multi is None:
        try:
            cpu_multi = float(cpu_benchmark(0.5).get("multi") or 0)
        except Exception:
            cpu_multi = 0.0
    memory = hardware.get("memory") or {}
    ram_total = int(memory.get("total") or 0)
    if not ram_total:
        try:
            ram_total = int(psutil.virtual_memory().total)
        except Exception:
            ram_total = 0
    gpus = [gpu for gpu in hardware.get("gpus") or [] if gpu.get("name")]
    dedicated = [gpu for gpu in gpus if not gpu.get("integrated")]
    integrated = [gpu for gpu in gpus if gpu.get("integrated")]
    gpu_name = (dedicated or integrated or [{}])[0].get("name") or "GPU desconhecida"
    gpu_factor = 1.0 if dedicated else 0.5
    ram_factor = 1.0 if ram_total >= 16 * 1024**3 else 0.9 if ram_total >= 8 * 1024**3 else 0.8
    cpu_factor = max(0.4, min(1.4, (cpu_multi or 0) / 8_000_000))
    penalties: list[str] = []
    if not dedicated:
        penalties.append("GPU integrada limita jogos pesados (estimativa reduzida).")
    if ram_total < 16 * 1024**3:
        penalties.append(
            f"RAM de {format_bytes(ram_total)} abaixo do recomendado (16 GB) para jogos pesados."
        )
    if (cpu_multi or 0) < 6_000_000:
        penalties.append("CPU modesta no benchmark interno do app.")
    score = round(max(0.0, min(100.0, (cpu_factor * gpu_factor * ram_factor) / 1.4 * 100)))
    return {
        "cpu": (hardware.get("cpu") or {}).get("name"),
        "gpu": gpu_name,
        "integrated_gpu": not dedicated,
        "ram_total": ram_total,
        "cpu_multi": round(cpu_multi or 0),
        "cpu_factor": round(cpu_factor, 3),
        "gpu_factor": gpu_factor,
        "ram_factor": ram_factor,
        "score": score,
        "penalties": penalties,
        "error": hardware.get("error"),
    }


def estimate_game_fps(
    game_name: str,
    appid: str | None = None,
    power: dict | None = None,
    weight: int | None = None,
) -> dict:
    """Estimativa de FPS em 3 presets (não é garantia de nada)."""
    power = power if isinstance(power, dict) else pc_power_profile()
    if weight in (1, 2, 3, 4, 5):
        chosen = int(weight)
    else:
        chosen = _fps_game_weight(game_name, appid)
    cpu_factor = float(power.get("cpu_factor") or 0.7)
    gpu_factor = float(power.get("gpu_factor") or 0.7)
    ram_factor = float(power.get("ram_factor") or 0.9)
    if chosen is None:
        return {
            "ok": False,
            "known": False,
            "game": game_name,
            "appid": appid,
            "message": "Sem dados para este jogo - rode o benchmark do seu PC e informe o peso.",
            "presets": [],
            "power": power,
            "disclaimer": FPS_DISCLAIMER,
        }
    base = FPS_BASE_BY_WEIGHT[chosen]
    presets = []
    for key, label, scale in FPS_PRESETS:
        point = base * cpu_factor * gpu_factor * ram_factor * scale
        low = max(1, round(point * 0.85))
        high = max(low + 1, round(point * 1.15))
        presets.append(
            {
                "key": key,
                "label": label,
                "fps": round(point),
                "low": low,
                "high": high,
                "tone": "red" if point < 30 else "amber" if point < 60 else "green",
            }
        )
    return {
        "ok": True,
        "known": True,
        "game": game_name,
        "appid": appid,
        "weight": chosen,
        "weight_label": FPS_WEIGHT_LABELS.get(chosen),
        "presets": presets,
        "power": power,
        "notes": list(power.get("penalties") or []),
        "disclaimer": FPS_DISCLAIMER,
    }


# ---------------------------------------------------------------------------
# FPS real do jogo (PresentMon CLI + overlay)
# ---------------------------------------------------------------------------
GAME_FPS_MAX_MINUTES = 60
GAME_PROCESS_TIMEOUT = 60.0


def presentmon_path() -> str | None:
    """Localiza o CLI do PresentMon (Intel) instalado."""
    for name in ("presentmon.exe", "PresentMon.exe"):
        found = shutil.which(name)
        if found:
            return found
    roots: list[str] = []
    local = os.environ.get("LOCALAPPDATA")
    if local:
        roots.append(os.path.join(local, "Microsoft", "WinGet", "Packages"))
        roots.append(os.path.join(local, "Microsoft", "WinGet", "Links"))
    for key in ("ProgramFiles", "ProgramFiles(x86)"):
        value = os.environ.get(key)
        if value:
            roots.append(value)
    candidates: list[str] = []
    for base in (
        os.path.join(os.environ.get("ProgramFiles", ""), "Intel", "PresentMon"),
        os.path.join(os.environ.get("ProgramFiles", ""), "PresentMon"),
        os.path.join(os.environ.get("ProgramFiles(x86)", ""), "Intel", "PresentMon"),
    ):
        if base and os.path.isdir(base):
            for path in Path(base).rglob("*.exe"):
                if "presentmon" in path.name.lower():
                    candidates.append(str(path))
    for root in roots:
        try:
            if not os.path.isdir(root):
                continue
            for entry in os.scandir(root):
                if "presentmon" not in entry.name.lower():
                    continue
                if entry.is_file() and entry.name.lower().endswith(".exe"):
                    candidates.append(entry.path)
                elif entry.is_dir(follow_symlinks=False):
                    for path in Path(entry.path).rglob("*.exe"):
                        if "presentmon" in path.name.lower():
                            candidates.append(str(path))
        except OSError:
            continue
    def rank(path: str) -> tuple:
        name = os.path.basename(path).lower()
        ambiguous = any(token in name for token in ("ui", "service", "bootstrap", "installer", "updater"))
        versioned = bool(re.search(r"presentmon-\d", name))
        return (ambiguous, not versioned, len(path))

    for candidate in sorted(candidates, key=rank):
        name = os.path.basename(candidate).lower()
        if any(token in name for token in ("ui", "service", "bootstrap", "installer", "updater")):
            continue
        return candidate
    return None


def presentmon_status() -> dict:
    path = presentmon_path()
    return {
        "installed": bool(path),
        "path": path,
        "admin": is_admin(),
        "install_hint": (
            "winget install --id Intel.PresentMon -e "
            "--accept-source-agreements --accept-package-agreements"
        ),
        "fallback": "Se o PresentMon exigir administrador, use o contador do Xbox Game Bar (Win+G).",
    }


def parse_presentmon_csv(text: str) -> dict:
    """FPS médio, 1% low, máx e amostras por segundo do CSV do PresentMon."""
    lines = [line for line in str(text or "").splitlines() if line.strip()]
    empty = {
        "ok": False,
        "error": "CSV vazio",
        "frames": 0,
        "seconds": 0.0,
        "avg_fps": None,
        "low1_fps": None,
        "max_fps": None,
        "samples": [],
    }
    if not lines:
        return empty
    header = [column.strip() for column in lines[0].split(",")]
    time_column = None
    for candidate in ("MsBetweenPresents", "FrameTime", "MsBetweenDisplayChange"):
        if candidate in header:
            time_column = header.index(candidate)
            break
    if time_column is None:
        return {**empty, "error": "Coluna de tempo não encontrada"}
    frame_times: list[float] = []
    for line in lines[1:]:
        parts = line.split(",")
        if len(parts) <= time_column:
            continue
        try:
            value = float(parts[time_column])
        except ValueError:
            continue
        if value > 0:
            frame_times.append(value)
    if not frame_times:
        return {**empty, "error": "Nenhuma amostra válida"}
    total = sum(frame_times)
    avg_fps = 1000.0 * len(frame_times) / total
    worst_count = max(1, round(len(frame_times) * 0.01))
    worst = sorted(frame_times, reverse=True)[:worst_count]
    low1_fps = 1000.0 * len(worst) / sum(worst)
    samples = []
    elapsed = 0.0
    bucket_start = 0.0
    bucket_frames = 0
    for value in frame_times:
        elapsed += value
        bucket_frames += 1
        if elapsed - bucket_start >= 1000.0:
            samples.append(
                {
                    "second": len(samples),
                    "fps": round(bucket_frames * 1000.0 / (elapsed - bucket_start), 1),
                }
            )
            bucket_frames = 0
            bucket_start = elapsed
    if bucket_frames and elapsed > bucket_start:
        samples.append(
            {"second": len(samples), "fps": round(bucket_frames * 1000.0 / (elapsed - bucket_start), 1)}
        )
    max_fps = max(sample["fps"] for sample in samples) if samples else round(avg_fps, 1)
    return {
        "ok": True,
        "error": None,
        "frames": len(frame_times),
        "seconds": round(total / 1000.0, 1),
        "avg_fps": round(avg_fps, 1),
        "low1_fps": round(low1_fps, 1),
        "max_fps": max_fps,
        "samples": samples,
    }


_GAME_FPS_LOCK = threading.Lock()
_GAME_FPS: dict = {
    "running": False,
    "game": None,
    "process": None,
    "pid": None,
    "csv": None,
    "started": 0.0,
    "fps": None,
    "low1": None,
    "max": None,
    "frames": 0,
    "error": None,
    "summary": None,
    "stop": None,
}


def _game_fps_snapshot() -> dict:
    with _GAME_FPS_LOCK:
        data = {
            key: _GAME_FPS[key]
            for key in (
                "running",
                "game",
                "process",
                "pid",
                "fps",
                "low1",
                "max",
                "frames",
                "error",
                "summary",
                "started",
            )
        }
    data["elapsed"] = int(time.time() - data["started"]) if data["running"] else 0
    data["started"] = None
    return data


def game_fps_status() -> dict:
    return _game_fps_snapshot()


def _find_new_game_process(
    before_pids: set[int],
    install_dir: str,
    exe_name: str,
    timeout: float,
    stop_event: threading.Event,
):
    """Procura o processo do jogo recém-iniciado (até `timeout` segundos)."""
    install_real = os.path.normcase(os.path.realpath(install_dir)) if install_dir else ""
    deadline = time.time() + timeout
    while time.time() < deadline and not stop_event.is_set():
        newest = None
        for proc in psutil.process_iter(["pid", "name", "exe", "create_time"]):
            try:
                info = proc.info
                pid = int(info["pid"])
                if pid in before_pids:
                    continue
                exe = info.get("exe") or ""
                name = (info.get("name") or "").lower()
                if exe_name and name != exe_name.lower():
                    continue
                if install_real and exe and not _path_inside(
                    install_real, os.path.normcase(os.path.realpath(exe))
                ):
                    continue
                created = float(info.get("create_time") or 0)
                if newest is None or created > newest[0]:
                    newest = (created, proc)
            except (psutil.Error, KeyError, TypeError, ValueError):
                continue
        if newest is not None:
            return newest[1]
        time.sleep(1.0)
    return None


def _game_overlay_thread(stop_event: threading.Event) -> None:
    """Overlay pequeno sempre-no-topo com FPS, 1% low, CPU e RAM."""
    try:
        import tkinter as tk
    except Exception:
        return
    root = None
    try:
        root = tk.Tk()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.attributes("-alpha", 0.9)
        width, height = 250, 50
        x = root.winfo_screenwidth() - width - 24
        root.geometry(f"{width}x{height}+{x}+18")
        frame = tk.Frame(root, bg="#0b0e14", highlightthickness=1, highlightbackground="#2a3348")
        frame.pack(fill="both", expand=True)
        label = tk.Label(
            frame,
            text="FPS: –",
            fg="#e8edf6",
            bg="#0b0e14",
            font=("Consolas", 9),
            justify="left",
            anchor="w",
        )
        label.place(x=10, y=13)
        close = tk.Label(
            frame, text="×", fg="#8b95a7", bg="#0b0e14", font=("Segoe UI", 10, "bold"), cursor="hand2"
        )
        close.place(x=width - 22, y=3)
        close.bind("<Button-1>", lambda _event: stop_event.set())

        def tick() -> None:
            if stop_event.is_set():
                root.destroy()
                return
            with _GAME_FPS_LOCK:
                fps = _GAME_FPS.get("fps")
                low1 = _GAME_FPS.get("low1")
            cpu = psutil.cpu_percent(interval=None)
            ram = psutil.virtual_memory().percent
            label.config(
                text=(
                    f"FPS: {fps if fps is not None else '–'} | 1% low: {low1 if low1 is not None else '–'}\n"
                    f"CPU {cpu:.0f}% | RAM {ram:.0f}%"
                )
            )
            root.after(1000, tick)

        tick()
        root.mainloop()
    except Exception:
        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass


def _game_fps_monitor(
    name: str,
    executable: str,
    install_dir: str,
    before_pids: set[int],
    stop_event: threading.Event,
) -> None:
    presentmon = None
    csv_path = os.path.join(
        tempfile.gettempdir(), f"open-fps-{os.getpid()}-{int(time.time())}.csv"
    )
    try:
        exe_name = os.path.basename(executable) if executable else ""
        process = _find_new_game_process(
            before_pids, install_dir, exe_name, GAME_PROCESS_TIMEOUT, stop_event
        )
        if process is None:
            with _GAME_FPS_LOCK:
                _GAME_FPS["error"] = (
                    "Processo do jogo não encontrado (timeout de 60 s). "
                    "Abra o jogo manualmente e tente de novo."
                )
            return
        with _GAME_FPS_LOCK:
            _GAME_FPS.update(
                {"process": process.name(), "pid": process.pid, "csv": csv_path}
            )
        presentmon_exe = presentmon_path()
        if not presentmon_exe:
            with _GAME_FPS_LOCK:
                _GAME_FPS["error"] = "PresentMon não instalado."
            return
        arguments = [
            presentmon_exe,
            "--process_id",
            str(process.pid),
            "--output_file",
            csv_path,
            "--no_console_stats",
            "--terminate_on_proc_exit",
            "--stop_existing_session",
        ]
        presentmon = subprocess.Popen(
            arguments,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=_CREATE_NO_WINDOW,
        )
        threading.Thread(
            target=_game_overlay_thread, args=(stop_event,), daemon=True, name="game-fps-overlay"
        ).start()
        max_seconds = GAME_FPS_MAX_MINUTES * 60
        while not stop_event.is_set():
            if time.time() - _GAME_FPS["started"] > max_seconds:
                break
            if not process.is_running():
                break
            try:
                with open(csv_path, "r", encoding="utf-8", errors="replace") as handle:
                    parsed = parse_presentmon_csv(handle.read())
            except OSError:
                parsed = {"ok": False}
            if parsed.get("ok"):
                with _GAME_FPS_LOCK:
                    _GAME_FPS.update(
                        {
                            "fps": parsed["avg_fps"],
                            "low1": parsed["low1_fps"],
                            "max": parsed["max_fps"],
                            "frames": parsed["frames"],
                        }
                    )
            if presentmon.poll() is not None:
                break
            time.sleep(1.0)
        stop_event.set()
        if presentmon.poll() is None:
            presentmon.terminate()
            try:
                presentmon.wait(timeout=5)
            except subprocess.TimeoutExpired:
                presentmon.kill()
        try:
            with open(csv_path, "r", encoding="utf-8", errors="replace") as handle:
                parsed = parse_presentmon_csv(handle.read())
        except OSError:
            parsed = {"ok": False}
        stderr = _decode_output(presentmon.stderr.read()).strip() if presentmon.stderr else ""
        error = "" if parsed.get("ok") else (parsed.get("error") or "Sem amostras de FPS.")
        if stderr and not parsed.get("ok"):
            lowered = stderr.lower()
            error = stderr[:180]
            if any(token in lowered for token in ("admin", "elevat", "access", "denied")):
                error += " - o PresentMon pode exigir administrador; use o Game Bar (Win+G)."
        summary = {
            "ok": bool(parsed.get("ok")),
            "game": name,
            "avg_fps": parsed.get("avg_fps"),
            "low1_fps": parsed.get("low1_fps"),
            "max_fps": parsed.get("max_fps"),
            "frames": parsed.get("frames"),
            "seconds": parsed.get("seconds"),
            "error": error or None,
        }
        with _GAME_FPS_LOCK:
            _GAME_FPS["summary"] = summary
            if not summary["ok"] and not _GAME_FPS["error"]:
                _GAME_FPS["error"] = summary["error"]
    except Exception as exc:
        with _GAME_FPS_LOCK:
            _GAME_FPS["error"] = str(exc)[:200]
    finally:
        if presentmon is not None and presentmon.poll() is None:
            try:
                presentmon.kill()
            except OSError:
                pass
        try:
            if os.path.isfile(csv_path):
                os.remove(csv_path)
        except OSError:
            pass
        with _GAME_FPS_LOCK:
            _GAME_FPS["running"] = False
            _GAME_FPS["stop"] = None


def start_game_fps(game: dict) -> dict:
    """Inicia o jogo e captura o FPS real com o PresentMon (ETW).

    ``game`` = {platform: "steam"|"hydra", name, appid, executable, install_dir}.
    """
    if not IS_WINDOWS:
        return {"ok": False, "message": "Disponível apenas no Windows."}
    status = presentmon_status()
    if not status["installed"]:
        return {
            "ok": False,
            "needs_presentmon": True,
            "message": "PresentMon não instalado. Instale com: " + status["install_hint"],
        }
    with _GAME_FPS_LOCK:
        if _GAME_FPS["running"]:
            return {"ok": False, "message": "Já existe uma captura de FPS em andamento."}
    platform = str(game.get("platform") or "steam").lower()
    name = str(game.get("name") or "").strip() or "jogo"
    appid = str(game.get("appid") or "").strip()
    executable = str(game.get("executable") or "").strip()
    install_dir = str(game.get("install_dir") or "").strip()
    if platform == "hydra" and not executable:
        return {"ok": False, "message": "O executável deste jogo do Hydra não é conhecido."}
    if platform == "steam" and not re.fullmatch(r"\d{1,10}", appid):
        return {"ok": False, "message": "AppID da Steam inválido."}
    before = {proc.pid for proc in psutil.process_iter(["pid"])}
    stop_event = threading.Event()
    with _GAME_FPS_LOCK:
        _GAME_FPS.update(
            {
                "running": True,
                "game": name,
                "process": None,
                "pid": None,
                "csv": None,
                "started": time.time(),
                "fps": None,
                "low1": None,
                "max": None,
                "frames": 0,
                "error": None,
                "summary": None,
                "stop": stop_event,
            }
        )
    try:
        if platform == "steam":
            os.startfile(f"steam://rungameid/{appid}")  # type: ignore[attr-defined]
        else:
            subprocess.Popen(
                [executable],
                cwd=os.path.dirname(executable) or None,
                stdin=subprocess.DEVNULL,
            )
    except OSError as exc:
        with _GAME_FPS_LOCK:
            _GAME_FPS.update({"running": False, "stop": None, "error": f"Não foi possível abrir o jogo: {exc}"})
        return {"ok": False, "message": f"Não foi possível abrir o jogo: {exc}"}
    threading.Thread(
        target=_game_fps_monitor,
        args=(name, executable, install_dir, before, stop_event),
        daemon=True,
        name="game-fps",
    ).start()
    return {
        "ok": True,
        "message": f"'{name}' iniciado; procurando o processo (até 60 s)…",
        "status": _game_fps_snapshot(),
    }


def stop_game_fps() -> dict:
    with _GAME_FPS_LOCK:
        stop_event = _GAME_FPS.get("stop")
        running = _GAME_FPS["running"]
    if stop_event is not None:
        stop_event.set()
    return {
        "ok": True,
        "message": "Captura encerrada." if running else "Nenhuma captura em andamento.",
        "status": _game_fps_snapshot(),
    }


# ---------------------------------------------------------------------------
# Atualizações do app (GitHub Releases, sem chave)
# ---------------------------------------------------------------------------
UPDATES_API_URL = "https://api.github.com/repos/davsteam14re-code/openoptimizer/releases/latest"
UPDATES_USER_AGENT = "Open-Optimizer-Updater"
UPDATES_CHECK_TTL = 30 * 60  # segundos
_UPDATE_DOWNLOAD: dict = {"read": 0, "total": 0, "running": False, "path": None}


def _version_tuple(version: str) -> tuple[int, ...]:
    numbers = re.findall(r"\d+", str(version or ""))
    return tuple(int(number) for number in numbers[:4]) or (0,)


def compare_versions(current: str, latest: str) -> int:
    """-1 se a atual é menor, 0 se igual, 1 se a atual é maior."""
    left = _version_tuple(current)
    right = _version_tuple(latest)
    length = max(len(left), len(right))
    left += (0,) * (length - len(left))
    right += (0,) * (length - len(right))
    return (left > right) - (left < right)


def parse_release_response(data: dict) -> dict:
    """Normaliza a resposta pública da API de releases do GitHub."""
    data = data if isinstance(data, dict) else {}
    tag = str(data.get("tag_name") or "").strip()
    assets = []
    for asset in data.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        if name and url:
            try:
                size = int(asset.get("size") or 0)
            except (TypeError, ValueError):
                size = 0
            assets.append({"name": name, "url": url, "size": size})
    exe_asset = next(
        (asset for asset in assets if asset["name"].lower().endswith(".exe")), None
    )
    return {
        "tag": tag,
        "version": tag.lstrip("vV"),
        "name": str(data.get("name") or tag),
        "published_at": str(data.get("published_at") or ""),
        "body": str(data.get("body") or "")[:4000],
        "html_url": str(data.get("html_url") or ""),
        "assets": assets,
        "exe_asset": exe_asset,
    }


def check_updates(current_version: str, force: bool = False) -> dict:
    """Consulta a última release no GitHub (cache de 30 min em settings.json)."""
    stored = load_settings()
    last_check = str(stored.get("update_last_check") or "")
    if not force and last_check:
        try:
            checked = datetime.fromisoformat(last_check)
            if (datetime.now() - checked).total_seconds() < UPDATES_CHECK_TTL:
                latest = str(stored.get("update_last_tag") or "")
                return {
                    "ok": True,
                    "cached": True,
                    "checked_at": last_check,
                    "current": current_version,
                    "tag": latest,
                    "version": latest.lstrip("vV"),
                    "name": stored.get("update_last_name") or latest,
                    "body": stored.get("update_last_body") or "",
                    "published_at": stored.get("update_last_date") or "",
                    "html_url": stored.get("update_last_url") or "",
                    "exe_url": stored.get("update_last_exe") or "",
                    "exe_name": stored.get("update_last_exe_name") or "",
                    "update_available": compare_versions(current_version, latest) < 0,
                }
        except ValueError:
            pass
    request = urllib.request.Request(
        UPDATES_API_URL,
        headers={"User-Agent": UPDATES_USER_AGENT, "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            message = "Limite de consultas do GitHub atingido (403). Tente novamente mais tarde."
        elif exc.code == 404:
            message = "Nenhuma release pública encontrada no GitHub (404)."
        else:
            message = f"O GitHub respondeu HTTP {exc.code}."
        return {"ok": False, "message": message, "current": current_version}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {
            "ok": False,
            "message": f"Não foi possível consultar o GitHub ({exc}).",
            "current": current_version,
        }
    release = parse_release_response(payload)
    now = datetime.now().isoformat(timespec="seconds")
    exe_asset = release["exe_asset"] or {}
    save_settings(
        {
            "update_last_check": now,
            "update_last_tag": release["tag"],
            "update_last_name": release["name"],
            "update_last_body": release["body"],
            "update_last_date": release["published_at"],
            "update_last_url": release["html_url"],
            "update_last_exe": exe_asset.get("url") or "",
            "update_last_exe_name": exe_asset.get("name") or "",
        }
    )
    return {
        "ok": True,
        "cached": False,
        "checked_at": now,
        "current": current_version,
        "tag": release["tag"],
        "version": release["version"],
        "name": release["name"],
        "body": release["body"],
        "published_at": release["published_at"],
        "html_url": release["html_url"],
        "exe_url": exe_asset.get("url") or "",
        "exe_name": exe_asset.get("name") or "",
        "update_available": compare_versions(current_version, release["tag"]) < 0,
    }


def update_download_progress() -> dict:
    return dict(_UPDATE_DOWNLOAD)


def download_update(target_dir: str | None = None) -> dict:
    """Baixa o .exe da última release; NUNCA substitui o EXE em execução."""
    stored = load_settings()
    url = str(stored.get("update_last_exe") or "")
    name = str(stored.get("update_last_exe_name") or "Open-novo.exe")
    if not url.startswith("https://"):
        return {
            "ok": False,
            "message": "Verifique as atualizações antes (nenhum download disponível).",
        }
    folder = (
        Path(target_dir)
        if target_dir
        else Path(os.environ.get("USERPROFILE") or str(Path.home())) / "Downloads"
    )
    folder.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^0-9A-Za-z._-]+", "-", os.path.basename(name)) or "Open-novo.exe"
    target = folder / safe_name
    _UPDATE_DOWNLOAD.update({"read": 0, "total": 0, "running": True, "path": str(target)})
    try:
        request = urllib.request.Request(url, headers={"User-Agent": UPDATES_USER_AGENT})
        with urllib.request.urlopen(request, timeout=30) as response, open(target, "wb") as handle:
            total = int(response.headers.get("Content-Length") or 0)
            _UPDATE_DOWNLOAD["total"] = total
            read = 0
            for chunk in iter(lambda: response.read(256 * 1024), b""):
                handle.write(chunk)
                read += len(chunk)
                _UPDATE_DOWNLOAD["read"] = read
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        try:
            target.unlink()
        except OSError:
            pass
        return {"ok": False, "message": f"Download falhou: {exc}"}
    finally:
        _UPDATE_DOWNLOAD["running"] = False
        _UPDATE_DOWNLOAD["path"] = str(target) if target.exists() else None
    save_settings({"update_last_download": str(target)})
    return {
        "ok": True,
        "path": str(target),
        "bytes": read,
        "message": (
            f"Atualização baixada em {target}. Use 'Instalar atualização' "
            "para o app fechar, se atualizar e reabrir sozinho."
        ),
    }


def install_update() -> dict:
    """Substitui o EXE em execução pelo baixado (aplicado ao fechar).

    Só funciona no EXE empacotado: um processo auxiliar espera este app
    terminar, troca o arquivo e reabre a nova versão.
    """
    if not getattr(sys, "frozen", False):
        return {"ok": False,
                "message": "A instalação automática só funciona no EXE empacotado."}
    path = Path(str(load_settings().get("update_last_download") or ""))
    if not path.exists() or path.suffix.lower() != ".exe":
        return {"ok": False, "message": "Baixe a atualização primeiro."}
    try:
        with open(path, "rb") as handle:
            if handle.read(2) != b"MZ":
                return {"ok": False,
                        "message": "O arquivo baixado não parece um EXE válido."}
    except OSError as exc:
        return {"ok": False, "message": f"Não consegui ler o arquivo baixado: {exc}"}
    target = Path(sys.executable)
    try:
        if path.resolve() == target.resolve():
            return {"ok": False,
                    "message": "O arquivo baixado é o próprio EXE em execução."}
    except OSError:
        pass

    def quote(value) -> str:
        return str(value).replace("'", "''")

    script = (
        f"$pid = {os.getpid()}; "
        "Wait-Process -Id $pid -Timeout 90 -ErrorAction SilentlyContinue; "
        "Start-Sleep -Milliseconds 900; "
        f"Copy-Item -LiteralPath '{quote(path)}' -Destination '{quote(target)}' -Force; "
        f"Start-Process -FilePath '{quote(target)}'"
    )
    subprocess.Popen(
        ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    threading.Timer(1.5, lambda: os._exit(0)).start()
    return {"ok": True,
            "message": "Fechando para atualizar: o app reabre sozinho já na nova versão."}


def find_nuvio_executable() -> str | None:
    """Procura o app do Nuvio instalado no PC (somente leitura)."""
    if not IS_WINDOWS:
        return None
    roots: list[str] = []
    local = os.environ.get("LOCALAPPDATA")
    appdata = os.environ.get("APPDATA")
    if local:
        roots.append(os.path.join(local, "Programs"))
    if appdata:
        roots.append(appdata)
    for key in ("ProgramFiles", "ProgramFiles(x86)"):
        value = os.environ.get(key)
        if value:
            roots.append(value)
    for root in roots:
        try:
            if not os.path.isdir(root):
                continue
            for entry in os.scandir(root):
                if "nuvio" not in entry.name.lower():
                    continue
                if entry.is_file() and entry.name.lower().endswith(".exe"):
                    return entry.path
                if entry.is_dir(follow_symlinks=False):
                    for candidate in Path(entry.path).rglob("Nuvio*.exe"):
                        if "uninstall" not in candidate.name.lower():
                            return str(candidate)
        except OSError:
            continue
    return None
