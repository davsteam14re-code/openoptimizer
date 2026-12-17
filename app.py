#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Otimizador do Notebook - aplicativo desktop moderno.

A interface (HTML/CSS/JS em ``web/``) é renderizada pelo pywebview e as
operações de sistema ficam em ``backend.py``.

Uso:
    python app.py             # abre a interface gráfica
    python app.py --selftest  # testa o backend sem abrir janela
    python app.py --debug     # abre a janela com o inspetor do WebView
"""

from __future__ import annotations

import importlib.metadata
import platform
import sys
import threading
import time
import traceback
from collections import deque
from datetime import datetime
from pathlib import Path

import psutil

import backend

APP_NAME = "Otimizador do Notebook"
APP_VERSION = "2.0.0"

# Validade do cache das medições demoradas (segundos). O dashboard é
# consultado a cada ~2 s, então medir tudo a cada chamada seria desperdício.
TRASH_TTL = 5.0
TEMP_TTL = 30.0
PING_TTL = 10.0

# Recursos embarcados no executável ficam em sys._MEIPASS (PyInstaller).
if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    BASE_DIR = Path(sys._MEIPASS)
else:
    BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"


# ---------------------------------------------------------------------------
# Cache com atualização em segundo plano
# ---------------------------------------------------------------------------
class _TTLCache:
    """Guarda medições demoradas e as renova em thread, sem travar quem lê."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[str, tuple[float, object]] = {}
        self._refreshing: set[str] = set()

    def get(self, key: str, ttl: float, compute):
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None and now - entry[0] < ttl:
                return entry[1]
            stale = entry[1] if entry is not None else None
            if key not in self._refreshing:
                self._refreshing.add(key)
                threading.Thread(
                    target=self._refresh,
                    args=(key, compute),
                    name=f"cache-{key}",
                    daemon=True,
                ).start()
            return stale

    def _refresh(self, key: str, compute) -> None:
        try:
            value = compute()
        except Exception as exc:  # nunca deixa a chave presa em caso de falha
            value = {"error": str(exc)}
        with self._lock:
            self._entries[key] = (time.monotonic(), value)
            self._refreshing.discard(key)

    def invalidate(self, key: str) -> None:
        with self._lock:
            self._entries.pop(key, None)


# ---------------------------------------------------------------------------
# API exposta ao JavaScript
# ---------------------------------------------------------------------------
class API:
    """Métodos disponíveis em ``window.pywebview.api`` na interface."""

    def __init__(self) -> None:
        self._log_lock = threading.Lock()
        self._log: deque[dict] = deque(maxlen=300)
        self._busy_lock = threading.Lock()
        self._busy: set[str] = set()
        self._cache = _TTLCache()
        self._started = time.time()
        self._add_log("INFO", f"{APP_NAME} v{APP_VERSION} iniciado.")
        if not backend.is_admin():
            self._add_log(
                "AVISO",
                "Sem privilégios de administrador: algumas otimizações serão limitadas.",
            )

    # -- leitura ---------------------------------------------------------
    def dashboard(self, process_limit: int = 5) -> dict:
        """Resumo completo da máquina para a interface.

        ``process_limit`` permite que a página de processos peça uma lista
        maior; o padrão (5) segue o contrato do dashboard.
        """
        try:
            limit = int(process_limit)
        except (TypeError, ValueError):
            limit = 5
        limit = max(1, min(limit, 200))
        return {
            "app": {
                "name": APP_NAME,
                "version": APP_VERSION,
                "admin": backend.is_admin(),
                "uptime": int(time.time() - self._started),
            },
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "cpu": self._cpu(),
            "ram": self._ram(),
            "disks": self._disks(),
            "trash": self._trash(),
            "temp": self._temp(),
            "ping": self._ping(),
            "processes": self._processes(limit),
            "busy": self._busy_snapshot(),
        }

    @staticmethod
    def _cpu() -> dict:
        try:
            percent = psutil.cpu_percent(interval=None)
            count = psutil.cpu_count(logical=True) or 1
            physical = psutil.cpu_count(logical=False) or count
            try:
                freq = psutil.cpu_freq()
                freq_mhz = int(freq.current) if freq else None
            except Exception:
                freq_mhz = None
            return {
                "percent": percent,
                "count": count,
                "physical": physical,
                "freq_mhz": freq_mhz,
                "error": None,
            }
        except Exception as exc:
            return {
                "percent": 0.0,
                "count": 0,
                "physical": 0,
                "freq_mhz": None,
                "error": str(exc),
            }

    @staticmethod
    def _ram() -> dict:
        try:
            vm = psutil.virtual_memory()
            return {
                "total": vm.total,
                "used": vm.used,
                "available": vm.available,
                "percent": vm.percent,
                "error": None,
            }
        except Exception as exc:
            return {"total": 0, "used": 0, "available": 0, "percent": 0.0, "error": str(exc)}

    @staticmethod
    def _disks() -> dict:
        try:
            items = [
                {
                    "device": disk.device,
                    "mountpoint": disk.mountpoint,
                    "fstype": disk.fstype,
                    "total": disk.total,
                    "used": disk.used,
                    "free": disk.free,
                    "percent": disk.percent,
                    "removable": disk.removable,
                }
                for disk in backend.list_disks()
            ]
            return {"items": items, "error": None}
        except Exception as exc:
            return {"items": [], "error": str(exc)}

    @staticmethod
    def _processes(limit: int) -> dict:
        try:
            return {"items": backend.top_ram_processes(limit), "error": None}
        except Exception as exc:
            return {"items": [], "error": str(exc)}

    def _trash(self) -> dict:
        value = self._cache.get("trash", TRASH_TTL, self._measure_trash)
        if value is None:
            return {"pending": True, "bytes": None, "items": None, "error": None}
        return value

    @staticmethod
    def _measure_trash() -> dict:
        try:
            size, items = backend.recycle_bin_info()
            return {"pending": False, "bytes": size, "items": items, "error": None}
        except Exception as exc:
            return {"pending": False, "bytes": 0, "items": 0, "error": str(exc)}

    def _temp(self) -> dict:
        value = self._cache.get("temp", TEMP_TTL, self._measure_temp)
        if value is None:
            return {"pending": True, "bytes": None, "files": None, "folders": [], "error": None}
        return value

    @staticmethod
    def _measure_temp() -> dict:
        try:
            folders = backend.temp_overview()
            return {
                "pending": False,
                "bytes": sum(folder["size"] for folder in folders),
                "files": sum(folder["files"] for folder in folders),
                "folders": folders,
                "error": None,
            }
        except Exception as exc:
            return {"pending": False, "bytes": 0, "files": 0, "folders": [], "error": str(exc)}

    def _ping(self) -> dict:
        value = self._cache.get("ping", PING_TTL, self._measure_ping)
        if value is None:
            return {"pending": True, "ok": None, "ms": None, "error": None}
        return value

    @staticmethod
    def _measure_ping() -> dict:
        try:
            return {"pending": False, "ok": True, "ms": round(backend.ping_latency(), 1), "error": None}
        except Exception as exc:
            return {"pending": False, "ok": False, "ms": None, "error": str(exc)[:160]}

    # -- ações -----------------------------------------------------------
    def empty_trash(self) -> dict:
        """Esvazia a lixeira do Windows (a confirmação acontece na interface)."""
        if not self._begin_action("empty_trash"):
            return {"ok": False, "message": "Aguarde: a operação anterior ainda está em andamento."}
        try:
            size, items = backend.recycle_bin_info()
            if size == 0 and items == 0:
                self._add_log("INFO", "A lixeira já está vazia.")
                return {"ok": True, "message": "A lixeira já está vazia.", "bytes": 0, "items": 0}
            backend.empty_recycle_bin()
            self._cache.invalidate("trash")
            message = f"Lixeira esvaziada ({items} item(ns), {backend.format_bytes(size)})."
            self._add_log("OK", message)
            return {"ok": True, "message": message, "bytes": size, "items": items}
        except Exception as exc:
            message = f"Não foi possível esvaziar a lixeira: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("empty_trash")

    def free_ram(self) -> dict:
        """Reduz o working set dos processos acessíveis (EmptyWorkingSet)."""
        if not self._begin_action("free_ram"):
            return {"ok": False, "message": "Aguarde: a operação anterior ainda está em andamento."}
        try:
            result = backend.free_working_sets()
            message = (
                f"{result['optimized']} processo(s) otimizado(s), "
                f"~{backend.format_bytes(result['working_set_bytes'])} de working set reduzido "
                f"({result['denied']} sem acesso)."
            )
            self._add_log("OK", message)
            if not result["admin"]:
                self._add_log(
                    "AVISO",
                    "Sem privilégios de administrador, o ganho é limitado aos processos do seu usuário.",
                )
            return {"ok": True, "message": message, **result}
        except Exception as exc:
            message = f"Não foi possível liberar RAM: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("free_ram")

    def clean_temp(self) -> dict:
        """Remove apenas o conteúdo de %TEMP% e C:\\Windows\\Temp."""
        if not self._begin_action("clean_temp"):
            return {"ok": False, "message": "Aguarde: a operação anterior ainda está em andamento."}
        try:
            result = backend.clean_temp(progress=lambda text: self._add_log("INFO", text))
            self._cache.invalidate("temp")
            message = (
                f"Limpeza concluída: {result['removed_files']} arquivo(s) removido(s), "
                f"{backend.format_bytes(result['removed_bytes'])}; {result['ignored']} ignorado(s)."
            )
            self._add_log("OK", message)
            for example in result["ignored_examples"]:
                self._add_log("AVISO", f"Ignorado: {example}")
            return {"ok": True, "message": message, **result}
        except Exception as exc:
            message = f"Não foi possível limpar os temporários: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("clean_temp")

    # -- log -------------------------------------------------------------
    def log(self) -> list[dict]:
        """Últimas ações registradas (mais antigas primeiro)."""
        with self._log_lock:
            return list(self._log)

    def _add_log(self, level: str, message: str) -> None:
        level = level if level in {"INFO", "OK", "AVISO", "ERRO"} else "INFO"
        entry = {
            "time": datetime.now().strftime("%H:%M:%S"),
            "level": level,
            "message": str(message),
        }
        with self._log_lock:
            self._log.append(entry)

    # -- estado de ocupado -----------------------------------------------
    def _begin_action(self, key: str) -> bool:
        with self._busy_lock:
            if key in self._busy:
                return False
            self._busy.add(key)
            return True

    def _end_action(self, key: str) -> None:
        with self._busy_lock:
            self._busy.discard(key)

    def _busy_snapshot(self) -> list[str]:
        with self._busy_lock:
            return sorted(self._busy)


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
    try:
        print(f"WebView : pywebview {importlib.metadata.version('pywebview')}")
    except Exception:
        print("WebView : pywebview não encontrado")
    print(f"Admin   : {'sim' if backend.is_admin() else 'não'}")
    print(f"Web dir : {WEB_DIR}")
    failures = 0

    print("\nInterface web:")
    try:
        index = WEB_DIR / "index.html"
        assets = sorted(path.name for path in WEB_DIR.glob("*") if path.is_file()) if WEB_DIR.is_dir() else []
        if not index.is_file():
            raise FileNotFoundError(f"index.html não encontrado em {WEB_DIR}")
        print(f"  index.html presente | arquivos: {', '.join(assets)}")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nDiscos:")
    try:
        disks = backend.list_disks()
        if not disks:
            print("  (nenhum disco detectado)")
        for disk in disks:
            kind = "removível" if disk.removable else "fixo"
            print(
                f"  {disk.mountpoint:<4} {disk.fstype:<6} "
                f"total {backend.format_bytes(disk.total):>9} | "
                f"usado {backend.format_bytes(disk.used):>9} | "
                f"livre {backend.format_bytes(disk.free):>9} | "
                f"{backend.format_percent(disk.percent):>6} ({kind})"
            )
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nLixeira:")
    try:
        size, items = backend.recycle_bin_info()
        print(f"  {backend.format_bytes(size)} em {items} item(ns)")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nMemória RAM:")
    try:
        vm = psutil.virtual_memory()
        print(
            f"  total {backend.format_bytes(vm.total)} | "
            f"usado {backend.format_bytes(vm.used)} | "
            f"disponível {backend.format_bytes(vm.available)} | "
            f"{backend.format_percent(vm.percent)}"
        )
        print("  Top 5 processos por RAM:")
        for proc in backend.top_ram_processes(5):
            print(
                f"    {proc['name'][:30]:<30} PID {proc['pid']:>6}  "
                f"{backend.format_bytes(proc['rss']):>9}"
            )
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nTemporários:")
    try:
        for folder in backend.temp_overview():
            print(f"  {folder['path']}: {backend.format_bytes(folder['size'])} em {folder['files']} arquivo(s)")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nAPI do dashboard:")
    try:
        api = API()
        data = api.dashboard()
        required = {"app", "cpu", "ram", "disks", "trash", "temp", "ping", "processes", "busy"}
        missing = required - set(data)
        if missing:
            raise RuntimeError(f"chaves ausentes: {sorted(missing)}")
        # As medições demoradas são atualizadas em segundo plano; aguarda um pouco.
        deadline = time.time() + 15
        while time.time() < deadline:
            trash = data["trash"] or {}
            temp = data["temp"] or {}
            ping = data["ping"] or {}
            if not any(item.get("pending") for item in (trash, temp, ping)):
                break
            time.sleep(0.25)
            data = api.dashboard()
        trash = data["trash"] or {}
        temp = data["temp"] or {}
        ping = data["ping"] or {}
        print(
            f"  cpu {data['cpu']['percent']:.1f}% | ram {data['ram']['percent']:.1f}% | "
            f"discos {len(data['disks']['items'])} | processos {len(data['processes']['items'])}"
        )
        print(
            f"  lixeira {trash.get('bytes')} B | temporários {temp.get('bytes')} B | "
            f"ping {data['ping'].get('ms')} ms | entradas de log {len(api.log())}"
        )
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
    if not backend.IS_WINDOWS:
        print("O Otimizador do Notebook foi feito para Windows 10/11.")
        return 1

    index = WEB_DIR / "index.html"
    if not index.is_file():
        print(f"ERRO: interface web não encontrada em {index}.")
        return 1

    try:
        import webview
    except ImportError as exc:
        print(f"ERRO: pywebview não está disponível ({exc}). Instale com: pip install pywebview")
        return 1

    api = API()
    webview.create_window(
        APP_NAME,
        str(index),
        js_api=api,
        width=1180,
        height=780,
        min_size=(960, 620),
        background_color="#0b0e14",
    )
    try:
        webview.start(debug="--debug" in args)
    except Exception as exc:
        print(f"ERRO ao abrir a janela do aplicativo: {exc}")
        traceback.print_exc()
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
