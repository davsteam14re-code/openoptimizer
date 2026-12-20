#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OpenOptimizer (Otimizador do Notebook) - aplicativo desktop moderno.

A interface (HTML/CSS/JS em ``web/``) é renderizada pelo pywebview e as
operações de sistema ficam em ``backend.py``.

Uso:
    python app.py             # abre a interface gráfica
    python app.py --selftest  # testa o backend sem abrir janela
    python app.py --debug     # abre a janela com o inspetor do WebView
"""

from __future__ import annotations

import importlib.metadata
import multiprocessing
import os
import platform
import sys
import tempfile
import threading
import time
import traceback
from collections import deque
from datetime import datetime
from pathlib import Path

import psutil

import backend

APP_NAME = "Open"
APP_SUBTITLE = "Otimizador do Notebook"
APP_VERSION = "2.23.0"

# Validade do cache das medições demoradas (segundos). O dashboard é
# consultado a cada ~2 s, então medir tudo a cada chamada seria desperdício.
TRASH_TTL = 5.0
TEMP_TTL = 30.0
PING_TTL = 10.0
POWER_TTL = 30.0
THUMBS_TTL = 30.0
SCORE_TTL = 20.0
DEFENDER_TTL = 60.0
THREATS_TTL = 120.0
SUSPICIOUS_TTL = 30.0
DNS_TTL = 30.0
DISPLAY_TTL = 60.0
SYSTEM_TTL = 120.0
APPX_TTL = 300.0
UPDATES_TTL = 120.0
SIGNATURE_TTL = 300.0
PROCESS_TTL = 2.5

# Recursos embarcados no executável ficam em sys._MEIPASS (PyInstaller).
if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    BASE_DIR = Path(sys._MEIPASS)
else:
    BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"

# Referência da janela para o seletor de arquivos (fora do objeto API, para o
# pywebview não tentar serializar a janela ao expor a API ao JavaScript).
_WINDOW_REF: dict = {"window": None}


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

    def get_sync(self, key: str, ttl: float, compute):
        """Versão síncrona para consultas sob demanda (páginas internas)."""
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None and now - entry[0] < ttl:
                return entry[1]
        try:
            value = compute()
        except Exception as exc:
            value = {"error": str(exc)}
        with self._lock:
            self._entries[key] = (time.monotonic(), value)
        return value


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
        self._proc_lock = threading.Lock()
        self._proc_prev: dict[int, dict[tuple[int, float], tuple[float, float]]] = {}
        self._proc_cache: dict[int, tuple[float, dict]] = {}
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
                "subtitle": APP_SUBTITLE,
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
            "power": self._power(),
            "thumbs": self._thumbs(),
            "score": self._score(),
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
            return backend.memory_info()
        except Exception as exc:
            return {
                "total": 0,
                "used": 0,
                "available": 0,
                "percent": 0.0,
                "swap_total": 0,
                "swap_used": 0,
                "swap_percent": 0.0,
                "commit_total": None,
                "commit_used": None,
                "pressure": "normal",
                "error": str(exc),
            }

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

    def _processes(self, limit: int) -> dict:
        now = time.monotonic()
        with self._proc_lock:
            cached = self._proc_cache.get(limit)
        if cached is not None and now - cached[0] < PROCESS_TTL:
            return cached[1]
        try:
            items = backend.top_ram_processes(limit)
        except Exception as exc:
            return {"items": [], "error": str(exc)}
        cpu_total = (psutil.cpu_count(logical=True) or 1) * 100.0
        with self._proc_lock:
            previous = self._proc_prev.setdefault(limit, {})
            current: dict[tuple[int, float], tuple[float, float]] = {}
            for item in items:
                cpu_time = item.pop("cpu_time", None)
                create_time = item.pop("create_time", None)
                key = (int(item["pid"]), float(create_time or 0))
                old = previous.get(key)
                percent = 0.0
                if old is not None and cpu_time is not None and now > old[1]:
                    percent = max(0.0, (cpu_time - old[0]) / (now - old[1]) * 100.0)
                item["cpu"] = round(min(percent, cpu_total), 1)
                if cpu_time is not None:
                    current[key] = (cpu_time, now)
            self._proc_prev[limit] = current
            result = {"items": items, "error": None}
            self._proc_cache[limit] = (now, result)
        return result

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

    def _power(self) -> dict:
        value = self._cache.get("power", POWER_TTL, self._measure_power)
        if value is None:
            return {
                "pending": True,
                "name": None,
                "guid": None,
                "high_performance": False,
                "admin": backend.is_admin(),
                "error": None,
            }
        return value

    @staticmethod
    def _measure_power() -> dict:
        try:
            return {"pending": False, **backend.power_plan(), "error": None}
        except Exception as exc:
            return {
                "pending": False,
                "name": None,
                "guid": None,
                "high_performance": False,
                "admin": backend.is_admin(),
                "error": str(exc),
            }

    def _thumbs(self) -> dict:
        value = self._cache.get("thumbs", THUMBS_TTL, self._measure_thumbs)
        if value is None:
            return {
                "pending": True,
                "bytes": None,
                "files": None,
                "path": backend.thumbnail_cache_root(),
                "error": None,
            }
        return value

    @staticmethod
    def _measure_thumbs() -> dict:
        try:
            info = backend.thumbnail_cache_overview()
            return {
                "pending": False,
                "bytes": info["bytes"],
                "files": info["files"],
                "path": info["path"],
                "error": None,
            }
        except Exception as exc:
            return {"pending": False, "bytes": 0, "files": 0, "path": "", "error": str(exc)}

    def _score(self) -> dict:
        value = self._cache.get("score", SCORE_TTL, backend.performance_score)
        if value is None:
            return {"pending": True, "score": None, "grade": None, "axes": [], "error": None}
        if not isinstance(value, dict) or "score" not in value:
            return {
                "pending": False,
                "score": None,
                "grade": None,
                "axes": [],
                "error": str(value)[:150],
            }
        return {"pending": False, **value}

    # -- ações -----------------------------------------------------------
    def reanalyze(self) -> dict:
        """Descarta a pontuação em cache; a nova é medida em segundo plano."""
        self._cache.invalidate("score")
        return {"ok": True, "message": "Reanálise iniciada; a nova nota aparece em instantes."}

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

    def purge_standby(self) -> dict:
        """Esvazia a lista standby (Mem Reduct style). Precisa de admin."""
        if not self._begin_action("purge_standby"):
            return {"ok": False, "message": "Aguarde: a operação anterior ainda está em andamento."}
        try:
            result = backend.purge_standby_list()
            message = result.get("message") or "Lista standby limpa."
            if result.get("available_delta_bytes"):
                message += f" +{backend.format_bytes(max(0, result['available_delta_bytes']))} disponíveis."
            self._add_log("OK" if result.get("ok") else "AVISO", message)
            return result
        except Exception as exc:
            message = f"Não foi possível limpar a lista standby: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("purge_standby")

    def clear_file_cache(self) -> dict:
        """Limpa o cache de arquivos do sistema. Precisa de admin."""
        if not self._begin_action("clear_file_cache"):
            return {"ok": False, "message": "Aguarde: a operação anterior ainda está em andamento."}
        try:
            result = backend.clear_system_file_cache()
            message = result.get("message") or "Cache de arquivos limpo."
            if result.get("available_delta_bytes"):
                message += f" +{backend.format_bytes(max(0, result['available_delta_bytes']))} disponíveis."
            self._add_log("OK" if result.get("ok") else "AVISO", message)
            return result
        except Exception as exc:
            message = f"Não foi possível limpar o cache de arquivos: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("clear_file_cache")

    def apply_ram_profile(self, name) -> dict:
        """Aplica um perfil de RAM (equilibrado/economia/jogos/multitarefa)."""
        if not self._begin_action("ram_profile"):
            return {"ok": False, "message": "Aguarde: a operação anterior ainda está em andamento."}
        try:
            result = backend.apply_ram_profile(str(name or ""))
            self._add_log("OK", result.get("message", "Perfil de RAM aplicado."))
            for step in result.get("steps", []):
                self._add_log("INFO", step)
            return result
        except Exception as exc:
            message = f"Não foi possível aplicar o perfil de RAM: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("ram_profile")

    def restore_center_status(self) -> dict:
        """Lista o que pode ser restaurado (somente leitura)."""
        try:
            return backend.restore_center_status()
        except Exception as exc:
            return {"items": [], "count": 0, "error": str(exc)}

    def restore_item(self, item_id) -> dict:
        """Restaura um item da central (boost do sistema ou inicialização)."""
        if not self._begin_action("restore_item"):
            return {"ok": False, "message": "Aguarde: a operação anterior ainda está em andamento."}
        try:
            result = backend.restore_center_item(str(item_id or ""))
            self._add_log("OK" if result.get("ok") else "AVISO", result.get("message", ""))
            return result
        except Exception as exc:
            message = f"Não foi possível restaurar: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("restore_item")

    def gpu_info(self) -> dict:
        """GPU(s) da máquina (somente leitura)."""
        try:
            return backend.gpu_info()
        except Exception as exc:
            return {"gpus": [], "count": 0, "error": str(exc)}

    def gpu_utilization(self) -> dict:
        """Uso atual da GPU quando o Windows expõe os contadores."""
        try:
            return backend.gpu_utilization()
        except Exception as exc:
            return {"percent": None, "error": str(exc)}

    def gpu_processes(self) -> dict:
        """Processos que mais usam a GPU (somente leitura)."""
        try:
            return backend.gpu_processes()
        except Exception as exc:
            return {"items": [], "error": str(exc)}

    def cpu_info(self) -> dict:
        """CPU da máquina (somente leitura; temperatura quando suportada)."""
        try:
            return backend.cpu_info()
        except Exception as exc:
            return {"model": None, "percent": None, "error": str(exc)}

    def browser_cache_overview(self) -> dict:
        """Tamanho dos caches de navegador conhecidos (somente leitura)."""
        try:
            items = backend.browser_cache_overview()
            return {"items": items, "total": sum(item["size"] for item in items)}
        except Exception as exc:
            return {"items": [], "total": 0, "error": str(exc)}

    def clean_browser_cache(self, browsers) -> dict:
        """Limpa só caches de navegador selecionados, com as travas do clean_temp."""
        if not self._begin_action("clean_browser_cache"):
            return {"ok": False, "message": "Aguarde: a operação anterior ainda está em andamento."}
        try:
            selected = browsers if isinstance(browsers, list) else []
            result = backend.clean_browser_cache(
                selected, progress=lambda text: self._add_log("INFO", text))
            message = (
                f"Cache de navegador: {backend.format_bytes(result['removed_bytes'])} "
                f"liberados ({result['removed_files']} arquivo(s))."
            )
            self._add_log("OK", message)
            return {"ok": True, "message": message, **result}
        except Exception as exc:
            message = f"Não foi possível limpar o cache dos navegadores: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("clean_browser_cache")

    def gaming_status(self) -> dict:
        """Jogo em primeiro plano (heurística) e métricas ao vivo."""
        try:
            return backend.gaming_status()
        except Exception as exc:
            return {"detected": False, "error": str(exc)}

    def gaming_session(self, action) -> dict:
        """Inicia/encerra a sessão de monitoramento do modo jogo."""
        try:
            result = backend.gaming_session(str(action or "status"))
            if result.get("message"):
                self._add_log("OK" if result.get("ok") else "INFO",
                              result["message"])
            return result
        except Exception as exc:
            return {"ok": False, "message": f"Falha na sessão de jogo: {exc}"}

    def game_profiles(self) -> dict:
        """Perfis de jogo salvos e o jogo aberto agora (somente leitura)."""
        try:
            return backend.game_profiles()
        except Exception as exc:
            return {"profiles": [], "presets": [], "current": None,
                    "error": str(exc)}

    def save_game_profile(self, exe, preset) -> dict:
        """Salva um preset (turbo/monitor/priority) para um executável."""
        try:
            result = backend.save_game_profile(str(exe or ""),
                                               str(preset or ""))
            self._add_log("OK", result.get("message", ""))
            return result
        except Exception as exc:
            return {"ok": False,
                    "message": f"Não foi possível salvar o perfil: {exc}"}

    def apply_game_profile(self, exe=None) -> dict:
        """Aplica o perfil salvo do jogo aberto (com as travas de cada ação)."""
        if not self._begin_action("game_profile"):
            return {"ok": False, "message": "Aguarde: a operação anterior ainda está em andamento."}
        try:
            result = backend.apply_game_profile(str(exe) if exe else None)
            self._add_log("OK", result.get("message", ""))
            for step in result.get("steps", []):
                self._add_log("INFO", step)
            return result
        except Exception as exc:
            return {"ok": False,
                    "message": f"Não foi possível aplicar o perfil: {exc}"}
        finally:
            self._end_action("game_profile")

    def network_test(self, target="8.8.8.8", count=10) -> dict:
        """Teste de perda de pacotes/jitter (ICMP) com tolerância a bloqueio."""
        if not self._begin_action("network_test"):
            return {"ok": False, "message": "Aguarde: a operação anterior ainda está em andamento."}
        try:
            result = backend.packet_loss_test(str(target or "8.8.8.8"),
                                              int(count or 10))
            result["tips"] = backend.network_recommendations(result)
            self._add_log(
                "OK" if result.get("ok") else "AVISO",
                f"Rede {result['target']}: " + (
                    "sem resposta (ICMP bloqueado?)" if not result.get("ok")
                    else f"perda {result['packet_loss']}%, jitter "
                         f"{result['jitter']} ms, média {result['avg_ms']} ms"),
            )
            return result
        except Exception as exc:
            return {"ok": False, "error": str(exc),
                    "message": f"Falha no teste de rede: {exc}"}
        finally:
            self._end_action("network_test")

    def network_history(self) -> list:
        """Histórico curto dos testes de rede (média/mín/máx)."""
        try:
            return backend.ping_history()
        except Exception:
            return []

    def storage_health(self) -> dict:
        """Saúde/tipo dos discos físicos (SMART quando disponível)."""
        try:
            return backend.storage_health()
        except Exception as exc:
            return {"disks": [], "error": str(exc)}

    def largest_folders(self, root=None) -> dict:
        """Maiores pastas de um diretório (padrão %LOCALAPPDATA%), somente leitura."""
        try:
            return backend.largest_folders(root)
        except Exception as exc:
            return {"root": str(root or ""), "items": [], "partial": False,
                    "error": str(exc)}

    def privacy_status(self) -> list:
        """Estado dos ajustes de privacidade reversíveis (somente leitura)."""
        try:
            return backend.privacy_status()
        except Exception as exc:
            return [{"id": "erro", "name": "Falha ao ler privacidade",
                     "description": str(exc), "disabled": None,
                     "backed_up": False}]

    def privacy_apply(self, tweak_id) -> dict:
        """Aplica um ajuste de privacidade com backup dos valores anteriores."""
        try:
            result = backend.privacy_apply(str(tweak_id or ""))
            self._add_log("OK", result.get("message", ""))
            return result
        except Exception as exc:
            return {"ok": False, "message": f"Não foi possível aplicar: {exc}"}

    def privacy_restore(self, tweak_id) -> dict:
        """Restaura os valores anteriores de um ajuste de privacidade."""
        try:
            result = backend.privacy_restore(str(tweak_id or ""))
            self._add_log("OK", result.get("message", ""))
            return result
        except Exception as exc:
            return {"ok": False, "message": f"Não foi possível restaurar: {exc}"}

    def auto_optimize_plan(self) -> dict:
        """Plano de otimização automática (somente leitura, nada é aplicado)."""
        try:
            return backend.auto_optimize_plan()
        except Exception as exc:
            return {"recommendations": [], "count": 0, "error": str(exc)}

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

    def flush_dns(self) -> dict:
        """Limpa o cache DNS do Windows (ipconfig /flushdns)."""
        if not self._begin_action("flush_dns"):
            return {"ok": False, "message": "Aguarde: a operação anterior ainda está em andamento."}
        try:
            message = backend.flush_dns()
            self._add_log("OK", message)
            return {"ok": True, "message": message}
        except Exception as exc:
            message = str(exc)
            self._add_log("ERRO", f"Falha ao limpar o cache DNS: {message}")
            return {"ok": False, "message": message}
        finally:
            self._end_action("flush_dns")

    def clean_thumbnails(self) -> dict:
        """Remove apenas thumbcache_*.db e iconcache_*.db da pasta permitida."""
        if not self._begin_action("clean_thumbnails"):
            return {"ok": False, "message": "Aguarde: a operação anterior ainda está em andamento."}
        try:
            result = backend.clean_thumbnail_cache(progress=lambda text: self._add_log("INFO", text))
            self._cache.invalidate("thumbs")
            message = (
                f"Cache de miniaturas limpo: {result['removed_files']} arquivo(s), "
                f"{backend.format_bytes(result['removed_bytes'])}; {result['ignored']} ignorado(s)."
            )
            self._add_log("OK", message)
            for example in result["ignored_examples"]:
                self._add_log("AVISO", f"Ignorado: {example}")
            return {"ok": True, "message": message, **result}
        except Exception as exc:
            message = f"Não foi possível limpar o cache de miniaturas: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("clean_thumbnails")

    def terminate_process(self, pid) -> dict:
        """Encerra um processo do usuário (lista negra aplicada no backend)."""
        with self._proc_lock:
            self._proc_cache.clear()
        result = backend.terminate_process(pid)
        self._add_log("OK" if result.get("ok") else "AVISO", result.get("message", ""))
        return result

    def process_details(self, pid) -> dict:
        """Detalhes de um processo para o painel lateral (somente leitura)."""
        try:
            return backend.process_details(pid)
        except Exception as exc:
            return {"pid": pid, "error": str(exc)}

    def file_signature(self, path) -> dict:
        """Empresa e assinatura do executável (com cache por caminho)."""
        key = f"signature:{str(path).lower()}"
        return self._cache.get_sync(key, SIGNATURE_TTL, lambda: backend.file_signature(path))

    def open_file_location(self, path) -> dict:
        try:
            return {"ok": True, "message": backend.open_file_location(path)}
        except Exception as exc:
            return {"ok": False, "message": f"Não foi possível abrir o local: {exc}"}

    def free_process_working_set(self, pid) -> dict:
        """EmptyWorkingSet só para este PID (lista negra aplicada)."""
        result = backend.free_process_working_set(pid)
        self._add_log("OK" if result.get("ok") else "AVISO", result.get("message", ""))
        return result

    def startup_entries(self) -> dict:
        try:
            return {"items": backend.startup_entries(), "error": None}
        except Exception as exc:
            return {"items": [], "error": str(exc)}

    def open_task_manager(self) -> dict:
        try:
            return {"ok": True, "message": backend.open_task_manager()}
        except Exception as exc:
            return {"ok": False, "message": f"Não foi possível abrir o Gerenciador de Tarefas: {exc}"}

    def export_report(self) -> dict:
        """Salva o relatório de diagnóstico .txt na Área de Trabalho."""
        if not self._begin_action("export_report"):
            return {"ok": False, "message": "Aguarde: a operação anterior ainda está em andamento."}
        try:
            result = backend.export_report(self.log())
            message = f"Relatório salvo em {result['path']}."
            self._add_log("OK", message)
            return {"ok": True, "message": message, "path": result["path"]}
        except Exception as exc:
            message = f"Não foi possível exportar o relatório: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("export_report")

    # -- configurações ----------------------------------------------------
    def get_settings(self) -> dict:
        saved = backend.load_settings()
        # A chave do VirusTotal nunca é devolvida à interface.
        return {
            **saved,
            "virustotal_api_key": "",
            "virustotal_configured": bool(saved.get("virustotal_api_key")),
        }

    def update_settings(self, values) -> dict:
        try:
            saved = backend.save_settings(values if isinstance(values, dict) else {})
            public = {
                **saved,
                "virustotal_api_key": "",
                "virustotal_configured": bool(saved.get("virustotal_api_key")),
            }
            return {"ok": True, "settings": public, "message": "Configurações salvas."}
        except Exception as exc:
            message = f"Não foi possível salvar as configurações: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}

    # -- energia ----------------------------------------------------------
    def set_high_performance(self) -> dict:
        if not self._begin_action("power"):
            return {"ok": False, "message": "Aguarde: a operação anterior ainda está em andamento."}
        try:
            result = backend.set_power_plan("SCHEME_MIN")
            self._cache.invalidate("power")
            self._add_log("OK" if result.get("ok") else "AVISO", result.get("message", ""))
            return result
        except Exception as exc:
            message = f"Não foi possível mudar o plano de energia: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("power")

    # -- desempenho -------------------------------------------------------
    def performance_info(self) -> dict:
        display = self._cache.get_sync("display", DISPLAY_TTL, backend.display_info)
        try:
            game_mode = backend.game_mode_status()
        except Exception as exc:
            game_mode = {
                "enabled": None,
                "explicit": False,
                "raw": None,
                "has_backup": False,
                "error": str(exc),
            }
        power = self._power()
        if power.get("pending"):
            try:
                power = {"pending": False, **backend.power_plan(), "error": None}
            except Exception as exc:
                power = {
                    "pending": False,
                    "name": None,
                    "guid": None,
                    "high_performance": False,
                    "admin": backend.is_admin(),
                    "error": str(exc),
                }
        try:
            processes = backend.processes_with_windows()
            processes_error = None
        except Exception as exc:
            processes, processes_error = [], str(exc)
        return {
            "display": display,
            "game_mode": game_mode,
            "power": power,
            "processes": processes,
            "processes_error": processes_error,
            "admin": backend.is_admin(),
            "error": None,
        }

    def set_game_mode(self, enabled) -> dict:
        try:
            result = backend.set_game_mode(bool(enabled))
            self._add_log("OK", result.get("message", ""))
            return result
        except Exception as exc:
            message = f"Não foi possível alterar o Game Mode: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}

    def restore_game_mode(self) -> dict:
        try:
            result = backend.restore_game_mode()
            self._add_log("OK" if result.get("ok") else "AVISO", result.get("message", ""))
            return result
        except Exception as exc:
            message = f"Não foi possível restaurar o Game Mode: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}

    def set_process_priority(self, pid, level: str = "high") -> dict:
        result = backend.set_process_priority(pid, level)
        self._add_log("OK" if result.get("ok") else "AVISO", result.get("message", ""))
        return result

    # -- rede -------------------------------------------------------------
    def network_info(self) -> dict:
        try:
            adapters = backend.network_adapters()
            adapters_error = None
        except Exception as exc:
            adapters, adapters_error = [], str(exc)
        dns = self._cache.get_sync("dns", DNS_TTL, backend.dns_servers)
        if isinstance(dns, dict):
            dns_items, dns_error = [], dns.get("error")
        else:
            dns_items, dns_error = dns, None
        try:
            ping = {"ok": True, "ms": round(backend.ping_latency(), 1), "error": None}
        except Exception as exc:
            ping = {"ok": False, "ms": None, "error": str(exc)[:160]}
        return {
            "adapters": adapters,
            "adapters_error": adapters_error,
            "dns": dns_items,
            "dns_error": dns_error,
            "ping": ping,
            "admin": backend.is_admin(),
        }

    # -- apps / sistema / atualizações --------------------------------------
    def installed_apps(self) -> dict:
        try:
            return {"items": backend.installed_apps(), "error": None}
        except Exception as exc:
            return {"items": [], "error": str(exc)}

    def system_overview(self) -> dict:
        system = self._cache.get_sync("system", SYSTEM_TTL, backend.system_info)
        display = self._cache.get_sync("display", DISPLAY_TTL, backend.display_info)
        return {"system": system, "display": display}

    def optional_apps(self) -> dict:
        value = self._cache.get_sync("appx", APPX_TTL, backend.optional_appx_packages)
        if isinstance(value, dict):
            return {"items": [], "error": str(value.get("error", "falha ao consultar"))[:200]}
        return {"items": value, "error": None}

    def updates_info(self) -> dict:
        value = self._cache.get_sync("updates", UPDATES_TTL, backend.recent_updates)
        if isinstance(value, dict):
            updates, updates_error = [], str(value.get("error", "falha ao consultar"))[:200]
        else:
            updates, updates_error = value, None
        try:
            pending = backend.pending_reboot_reasons()
            pending_error = None
        except Exception as exc:
            pending, pending_error = [], str(exc)
        return {
            "updates": updates,
            "updates_error": updates_error,
            "pending_reboot": pending,
            "pending_error": pending_error,
        }

    # -- segurança ---------------------------------------------------------
    def security_info(self) -> dict:
        defender = self._cache.get_sync("defender", DEFENDER_TTL, backend.defender_status)
        threats = self._cache.get_sync("threats", THREATS_TTL, backend.recent_threats)
        suspicious = self._cache.get_sync("suspicious", SUSPICIOUS_TTL, backend.suspicious_items)
        try:
            malwarebytes = backend.malwarebytes_status()
            malwarebytes_error = None
        except Exception as exc:
            malwarebytes, malwarebytes_error = None, str(exc)
        if isinstance(threats, dict):
            threat_items, threats_error = [], threats.get("error")
        else:
            threat_items, threats_error = threats, None
        if not isinstance(suspicious, dict):
            suspicious = {"processes": [], "startup": [], "error": str(suspicious)[:200]}
        return {
            "defender": defender,
            "threats": threat_items,
            "threats_error": threats_error,
            "suspicious": suspicious,
            "malwarebytes": malwarebytes,
            "malwarebytes_error": malwarebytes_error,
            "admin": backend.is_admin(),
            "checked_at": datetime.now().isoformat(timespec="seconds"),
        }

    def defender_quick_scan(self) -> dict:
        if not self._begin_action("defender_scan"):
            return {"ok": False, "message": "Aguarde: já existe uma verificação em andamento."}
        try:
            result = backend.defender_quick_scan()
            self._add_log("OK" if result.get("ok") else "AVISO", result.get("message", ""))
            self._cache.invalidate("defender")
            self._cache.invalidate("threats")
            self._cache.invalidate("score")
            return result
        except Exception as exc:
            message = f"Não foi possível iniciar a verificação: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("defender_scan")

    def update_defender_signatures(self) -> dict:
        if not self._begin_action("defender_update"):
            return {"ok": False, "message": "Aguarde: já existe uma atualização em andamento."}
        try:
            result = backend.update_defender_signatures()
            self._add_log("OK" if result.get("ok") else "AVISO", result.get("message", ""))
            self._cache.invalidate("defender")
            self._cache.invalidate("score")
            return result
        except Exception as exc:
            message = f"Não foi possível atualizar as definições: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("defender_update")

    def defender_full_scan(self) -> dict:
        if not self._begin_action("defender_scan"):
            return {"ok": False, "message": "Aguarde: já existe uma verificação em andamento."}
        try:
            result = backend.defender_full_scan()
            self._add_log("OK" if result.get("ok") else "AVISO", result.get("message", ""))
            self._cache.invalidate("defender")
            self._cache.invalidate("threats")
            self._cache.invalidate("score")
            return result
        except Exception as exc:
            message = f"Não foi possível concluir a verificação completa: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("defender_scan")

    def malwarebytes_scan(self) -> dict:
        try:
            return {"ok": True, "message": backend.open_malwarebytes_scan()}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def heuristic_scan(self) -> dict:
        """Verificação heurística honesta (não substitui um antivírus)."""
        if not self._begin_action("heuristic_scan"):
            return {"ok": False, "message": "Aguarde: já existe uma verificação heurística em andamento.", "findings": []}
        try:
            value = self._cache.get_sync("heuristic", 120.0, backend.heuristic_scan)
            if isinstance(value, dict) and "findings" in value:
                return {"ok": True, **value}
            return {"ok": False, "message": str(value)[:200], "findings": []}
        except Exception as exc:
            message = f"Falha na verificação heurística: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message, "findings": []}
        finally:
            self._end_action("heuristic_scan")

    def startup_quarantine(self) -> dict:
        try:
            return {"items": backend.quarantined_entries(), "error": None}
        except Exception as exc:
            return {"items": [], "error": str(exc)}

    def quarantine_startup(self, origin, name) -> dict:
        result = backend.quarantine_startup_entry(origin, name)
        self._add_log("OK" if result.get("ok") else "AVISO", result.get("message", ""))
        return result

    def restore_startup(self, origin, name) -> dict:
        result = backend.restore_startup_entry(origin, name)
        self._add_log("OK" if result.get("ok") else "AVISO", result.get("message", ""))
        return result

    def shield_diagnostics(self) -> dict:
        """Firewall, UAC, BitLocker, atualizações e políticas (somente leitura)."""
        updates = self._cache.get_sync("updates", UPDATES_TTL, backend.recent_updates)
        update_items = updates if isinstance(updates, list) else []
        value = self._cache.get_sync(
            "shield", 120.0, lambda: backend.shield_diagnostics(update_items)
        )
        return value if isinstance(value, dict) else {"items": [], "error": str(value)[:200]}

    def open_malwarebytes(self) -> dict:
        try:
            return {"ok": True, "message": backend.open_malwarebytes()}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    _WINDOWS_PAGES = {
        "apps": "ms-settings:appsfeatures",
        "updates": "ms-settings:windowsupdate",
        "network": "ms-settings:network",
        "display": "ms-settings:display",
        "vpn": "ms-settings:network-vpn",
        "security": "windowsdefender:",
    }

    _WINDOWS_PROGRAMS = {
        "uac": ["UserAccountControlSettings.exe"],
        "firewall": ["control.exe", "/name", "Microsoft.WindowsFirewall"],
        "bitlocker": ["control.exe", "/name", "Microsoft.BitLockerDriveEncryption"],
    }

    def open_windows_page(self, section: str) -> dict:
        key = str(section)
        program = self._WINDOWS_PROGRAMS.get(key)
        if program:
            try:
                return {"ok": True, "message": backend.launch_program(program)}
            except Exception as exc:
                return {"ok": False, "message": f"Não foi possível abrir a página do Windows: {exc}"}
        uri = self._WINDOWS_PAGES.get(key)
        if not uri:
            return {"ok": False, "message": "Página do Windows desconhecida."}
        try:
            return {"ok": True, "message": backend.open_uri(uri)}
        except Exception as exc:
            return {"ok": False, "message": f"Não foi possível abrir a página do Windows: {exc}"}

    # -- VirusTotal ----------------------------------------------------------
    def _virustotal_key(self) -> str:
        return str(backend.load_settings().get("virustotal_api_key") or "")

    def virustotal_hash(self, path) -> dict:
        """SHA-256 do arquivo, calculado em streaming."""
        try:
            target = os.path.abspath(str(path))
            if not os.path.isfile(target):
                return {"ok": False, "error": "Arquivo não encontrado."}
            digest = backend.sha256_file(target)
            return {"ok": True, "sha256": digest, "short": digest[:12] + "…", "path": target}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def virustotal_open(self, sha256) -> dict:
        """Abre o relatório do hash no site do VirusTotal (consulta, sem upload)."""
        try:
            return {"ok": True, "message": backend.open_virustotal(sha256)}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def virustotal_check(self, path) -> dict:
        """Hash + (se houver chave) o relatório do VirusTotal para o hash."""
        hashed = self.virustotal_hash(path)
        if not hashed.get("ok"):
            return hashed
        key = self._virustotal_key()
        result = {
            "ok": True,
            "sha256": hashed["sha256"],
            "short": hashed["short"],
            "needs_key": not bool(key),
            "query": backend.virustotal_query(key, hashed["sha256"]) if key else None,
        }
        return result

    def virustotal_upload_page(self, path) -> dict:
        """Copia o caminho e abre a página de envio manual do VirusTotal."""
        try:
            target = os.path.abspath(str(path))
            message = backend.copy_to_clipboard(target)
            backend.open_virustotal_upload()
            return {"ok": True, "message": f"{message} Cole o caminho na página do VirusTotal."}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def virustotal_upload(self, path) -> dict:
        """Envia o arquivo pela API v3 (exige chave e confirmação na interface)."""
        key = self._virustotal_key()
        if not key:
            return {"ok": False, "message": "Configure a chave de API nas Configurações (ou use o envio manual)."}
        if not self._begin_action("virustotal_upload"):
            return {"ok": False, "message": "Aguarde: já existe um envio em andamento."}
        try:
            result = backend.virustotal_upload(key, path)
            if result.get("ok"):
                try:
                    digest = backend.sha256_file(os.path.abspath(str(path)))
                    backend.open_virustotal(digest)
                    result["sha256"] = digest
                    result["message"] = (result.get("message") or "Enviado.") + " Relatório aberto no navegador."
                except Exception as exc:
                    result["message"] = (result.get("message") or "Enviado.") + f" (não abriu o relatório: {exc})"
            self._add_log("OK" if result.get("ok") else "AVISO", result.get("message") or result.get("error") or "Envio ao VirusTotal")
            return result
        except Exception as exc:
            message = f"Falha ao enviar ao VirusTotal: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("virustotal_upload")

    def copy_text(self, text) -> dict:
        try:
            return {"ok": True, "message": backend.copy_to_clipboard(str(text)[:4000])}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    # -- Jogos (Hydra Launcher) ---------------------------------------------
    def hydra_games(self, force: bool = False) -> dict:
        if force:
            self._cache.invalidate("hydra-games")
        custom = backend.load_settings().get("hydra_db_path") or None
        value = self._cache.get_sync("hydra-games", 120.0, lambda: backend.hydra_games(custom))
        if isinstance(value, dict):
            return value
        return {"found": False, "games": [], "db_path": None, "error": str(value)[:200]}

    def hydra_cover(self, shop, object_id) -> dict:
        key = f"hydra-cover:{shop}:{object_id}"
        return self._cache.get_sync(key, 300.0, lambda: backend.hydra_cover(shop, object_id))

    def hydra_choose_db(self) -> dict:
        """Deixa o usuário escolher a pasta do banco do Hydra (seletor nativo)."""
        window = _WINDOW_REF.get("window")
        if window is None:
            return {"ok": False, "message": "Janela indisponível para o seletor de arquivos."}
        try:
            import webview

            selection = window.create_file_dialog(webview.FOLDER_DIALOG)
        except Exception as exc:
            return {"ok": False, "message": f"Não foi possível abrir o seletor: {exc}"}
        if not selection:
            return {"ok": False, "message": "Seleção cancelada."}
        folder = selection[0] if isinstance(selection, (list, tuple)) else selection
        if backend.hydra_db_dir(str(folder)) is None:
            return {"ok": False, "message": "A pasta escolhida não contém um banco do Hydra (hydra-db)."}
        backend.save_settings({"hydra_db_path": str(folder)})
        self._cache.invalidate("hydra-games")
        return {"ok": True, "message": f"Banco do Hydra definido: {folder}", "path": str(folder)}

    def hydra_open(self) -> dict:
        try:
            return {"ok": True, "message": backend.open_hydra()}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def hydra_play(self, executable) -> dict:
        result = backend.hydra_play(executable)
        self._add_log("OK" if result.get("ok") else "AVISO", result.get("message", ""))
        return result

    def hydra_turbo(self) -> dict:
        if not self._begin_action("hydra_turbo"):
            return {"ok": False, "message": "Aguarde: já existe uma otimização em andamento."}
        try:
            result = backend.turbo_apply()
            self._cache.invalidate("power")
            overlay = None
            if backend.load_settings().get("game_fps"):
                overlay = backend.overlay_start()
                result["message"] = (result.get("message") or "") + " " + (overlay.get("message") or "")
            result["overlay"] = bool(overlay and overlay.get("ok"))
            self._add_log("OK", result.get("message", ""))
            return result
        except Exception as exc:
            message = f"Falha no Turbo: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("hydra_turbo")

    def hydra_turbo_restore(self) -> dict:
        if not self._begin_action("hydra_turbo"):
            return {"ok": False, "message": "Aguarde: já existe uma otimização em andamento."}
        try:
            result = backend.turbo_restore()
            self._cache.invalidate("power")
            overlay = backend.overlay_stop()
            result["overlay"] = False
            result["message"] = (result.get("message") or "") + " " + (overlay.get("message") or "")
            self._add_log("OK", result.get("message", ""))
            return result
        except Exception as exc:
            message = f"Falha ao restaurar o Turbo: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("hydra_turbo")

    # -- VPN ---------------------------------------------------------------
    def vpn_info(self) -> dict:
        try:
            profiles = backend.vpn_profiles()
            profiles_error = None
        except Exception as exc:
            profiles, profiles_error = [], str(exc)
        try:
            clients = backend.vpn_clients()
            clients_error = None
        except Exception as exc:
            clients, clients_error = [], str(exc)
        return {
            "profiles": profiles,
            "profiles_error": profiles_error,
            "clients": clients,
            "clients_error": clients_error,
            "admin": backend.is_admin(),
        }

    def vpn_connect(self, name: str) -> dict:
        if not self._begin_action("vpn"):
            return {"ok": False, "message": "Aguarde: já existe uma operação de VPN em andamento."}
        try:
            result = backend.vpn_connect(name)
            self._add_log("OK" if result.get("ok") else "AVISO", result.get("message", ""))
            return result
        except Exception as exc:
            message = f"Falha na VPN: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("vpn")

    def vpn_disconnect(self, name: str) -> dict:
        if not self._begin_action("vpn"):
            return {"ok": False, "message": "Aguarde: já existe uma operação de VPN em andamento."}
        try:
            result = backend.vpn_disconnect(name)
            self._add_log("OK" if result.get("ok") else "AVISO", result.get("message", ""))
            return result
        except Exception as exc:
            message = f"Falha na VPN: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("vpn")

    def open_vpn_client(self, key: str) -> dict:
        try:
            return {"ok": True, "message": backend.open_vpn_client(key)}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def open_vpn_settings(self) -> dict:
        try:
            return {"ok": True, "message": backend.open_vpn_settings()}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def open_new_vpn_connection(self) -> dict:
        try:
            return {"ok": True, "message": backend.open_new_vpn_connection()}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    # -- Mullvad (ações só por clique; o autoteste nunca chama estas ações) --
    def vpn_mullvad_status(self) -> dict:
        """Estado do Mullvad (somente leitura; nunca conecta)."""
        try:
            return backend.mullvad_status()
        except Exception as exc:
            return {
                "installed": False,
                "available": False,
                "connected": False,
                "connecting": False,
                "state": "unknown",
                "state_label": "Erro",
                "relay": None,
                "location": None,
                "ip": None,
                "lockdown": None,
                "relay_constraint": None,
                "error": str(exc)[:200],
            }

    def vpn_mullvad_connect(self) -> dict:
        if not self._begin_action("mullvad"):
            return {"ok": False, "message": "Aguarde: já existe uma operação do Mullvad em andamento."}
        try:
            result = backend.mullvad_connect()
            self._add_log("OK" if result.get("ok") else "AVISO", result.get("message", ""))
            return result
        except Exception as exc:
            message = f"Falha no Mullvad: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("mullvad")

    def vpn_mullvad_disconnect(self) -> dict:
        if not self._begin_action("mullvad"):
            return {"ok": False, "message": "Aguarde: já existe uma operação do Mullvad em andamento."}
        try:
            result = backend.mullvad_disconnect()
            self._add_log("OK" if result.get("ok") else "AVISO", result.get("message", ""))
            return result
        except Exception as exc:
            message = f"Falha no Mullvad: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("mullvad")

    def vpn_mullvad_location(self, pais) -> dict:
        if not self._begin_action("mullvad"):
            return {"ok": False, "message": "Aguarde: já existe uma operação do Mullvad em andamento."}
        try:
            result = backend.mullvad_set_location(pais)
            self._add_log("OK" if result.get("ok") else "AVISO", result.get("message", ""))
            return result
        except Exception as exc:
            message = f"Falha no Mullvad: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("mullvad")

    # -- Cloudflare WARP ("Open VPN" grátis) --------------------------------
    def vpn_warp_status(self) -> dict:
        """Estado do WARP (somente leitura; nunca conecta)."""
        try:
            return backend.warp_status()
        except Exception as exc:
            return {
                "installed": False,
                "available": False,
                "connected": False,
                "connecting": False,
                "state": "unknown",
                "state_label": "Erro",
                "reason": None,
                "error": str(exc)[:200],
            }

    def vpn_warp_connect(self) -> dict:
        if not self._begin_action("warp"):
            return {"ok": False, "message": "Aguarde: já existe uma operação do WARP em andamento."}
        try:
            result = backend.warp_connect()
            self._add_log("OK" if result.get("ok") else "AVISO", result.get("message", ""))
            return result
        except Exception as exc:
            message = f"Falha no WARP: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("warp")

    def vpn_warp_disconnect(self) -> dict:
        if not self._begin_action("warp"):
            return {"ok": False, "message": "Aguarde: já existe uma operação do WARP em andamento."}
        try:
            result = backend.warp_disconnect()
            self._add_log("OK" if result.get("ok") else "AVISO", result.get("message", ""))
            return result
        except Exception as exc:
            message = f"Falha no WARP: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("warp")

    # -- Boost -------------------------------------------------------------
    def boost_system_status(self) -> dict:
        try:
            return backend.boost_system_status()
        except Exception as exc:
            return {"error": str(exc)[:200], "has_backup": False}

    def boost_system_apply(self) -> dict:
        if not self._begin_action("boost"):
            return {"ok": False, "message": "Aguarde: já existe um Boost em andamento."}
        try:
            result = backend.boost_system_apply()
            self._cache.invalidate("power")
            self._add_log("OK", result.get("message", ""))
            return result
        except Exception as exc:
            message = f"Falha ao aplicar o Boost: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("boost")

    def boost_system_restore(self) -> dict:
        if not self._begin_action("boost"):
            return {"ok": False, "message": "Aguarde: já existe um Boost em andamento."}
        try:
            result = backend.boost_system_restore()
            self._cache.invalidate("power")
            self._add_log("OK", result.get("message", ""))
            return result
        except Exception as exc:
            message = f"Falha ao restaurar o Boost: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("boost")

    def boost_latency(self) -> dict:
        """Ping multi-alvo + comparação de DNS (medição real, sem alterar nada)."""
        if not self._begin_action("boost_latency"):
            return {"ok": False, "message": "Aguarde: a medição anterior ainda está em andamento."}
        try:
            ping = backend.ping_stats(samples=3)
            dns = backend.dns_benchmark(samples=2)
            try:
                current_dns = backend.dns_servers()
            except Exception:
                current_dns = []
            return {"ok": True, "ping": ping, "dns": dns, "current_dns": current_dns}
        except Exception as exc:
            return {"ok": False, "message": str(exc)[:200]}
        finally:
            self._end_action("boost_latency")

    # -- Assistente (Laren) -------------------------------------------------
    def _assistant_context(self) -> dict:
        """Estado atual do app para o assistente (reaproveita os caches)."""
        ping = self._ping()
        return backend.assistant_context(
            {
                "score": self._score(),
                "ram": self._ram(),
                "disks": self._disks().get("items", []),
                "processes": self._processes(5).get("items", []),
                "trash": self._trash(),
                "temp": self._temp(),
                "ping": {"ok": bool(ping.get("ok")), "ms": ping.get("ms")},
                "defender": self._cache.get_sync("defender", DEFENDER_TTL, backend.defender_status),
                "power": self._power(),
            }
        )

    def assistant_ask(self, question, history=None) -> dict:
        """Resposta do Laren: FAQ/base -> dados reais -> Ollama -> fallback."""
        text = str(question or "").strip()[:1000]
        if not text:
            return {"ok": False, "text": "Escreva uma pergunta primeiro.", "source": "rules"}
        if not self._begin_action("assistant"):
            return {"ok": False, "text": "Aguarde: a resposta anterior ainda está em andamento.", "source": "rules"}
        try:
            context = self._assistant_context()
            rules = backend.assistant_answer(
                text, context, history if isinstance(history, list) else None
            )
            if rules.get("known"):
                return {"ok": True, **rules}
            saved = backend.load_settings()
            url = saved.get("ollama_url") or ""
            model = saved.get("ollama_model") or ""
            if url and model:
                llm = backend.ollama_chat(url, model, text, context)
                if llm.get("ok"):
                    self._add_log("INFO", f"Laren respondeu com o modelo local {model}.")
                    return {
                        "ok": True,
                        "text": llm["text"],
                        "source": "ollama",
                        "model": model,
                        "intent": rules.get("intent"),
                        "known": False,
                        "suggestions": rules.get("suggestions") or [],
                    }
                self._add_log(
                    "AVISO", f"Ollama indisponível; mantive o fallback local ({llm.get('error')})."
                )
            return {"ok": True, **rules}
        except Exception as exc:
            message = f"Falha no assistente: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "text": message, "source": "rules"}
        finally:
            self._end_action("assistant")

    def assistant_guide(self) -> dict:
        """Base de conhecimento das páginas (para bolhas e tour)."""
        try:
            return {"pages": backend.assistant_guide(), "error": None}
        except Exception as exc:
            return {"pages": [], "error": str(exc)[:200]}

    def ollama_models(self, base_url=None) -> dict:
        """Modelos do Ollama (timeout curto; nada é instalado)."""
        return backend.ollama_models(base_url)

    # -- Overlay do Turbo e Xbox Game Bar ----------------------------------
    def overlay_start(self) -> dict:
        return backend.overlay_start()

    def overlay_stop(self) -> dict:
        return backend.overlay_stop()

    def overlay_fps(self, fps) -> dict:
        """A interface informa o FPS medido por rAF ao overlay aberto."""
        return backend.overlay_fps_update(fps)

    def game_bar_ensure(self) -> dict:
        result = backend.game_bar_ensure()
        self._add_log("OK" if result.get("ok") else "AVISO", result.get("message", ""))
        return result

    # -- Certificado de integridade ----------------------------------------
    def integrity_info(self) -> dict:
        """Nome, versão, data de build e SHA-256 do EXE em execução."""
        info = self._cache.get_sync("integrity", 300.0, backend.integrity_info)
        if not isinstance(info, dict):
            return {"error": str(info)[:200], "sha256": ""}
        return {**info, "version": APP_VERSION}

    def integrity_check(self) -> dict:
        """Hash atual + consulta pública do VirusTotal (se houver chave salva)."""
        info = backend.integrity_info()
        key = self._virustotal_key()
        report = backend.virustotal_query(key, info["sha256"]) if key else None
        return {
            "ok": True,
            "info": {**info, "version": APP_VERSION},
            "report": report,
            "seal": backend.integrity_seal(report),
            "has_key": bool(key),
        }

    def integrity_open(self) -> dict:
        try:
            info = backend.integrity_info()
            return {"ok": True, "message": backend.open_virustotal(info["sha256"])}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    # -- CT Debloat --------------------------------------------------------
    def ct_open_site(self) -> dict:
        try:
            return {"ok": True, "message": backend.open_uri(backend.CT_DEBLOAT_SITE)}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def ct_copy_command(self) -> dict:
        try:
            return {"ok": True, "message": backend.copy_to_clipboard(backend.CT_DEBLOAT_COMMAND)}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def ct_restore_point(self) -> dict:
        if not self._begin_action("restore_point"):
            return {"ok": False, "message": "Aguarde: já existe uma criação de ponto em andamento."}
        try:
            result = backend.create_restore_point()
            self._add_log("OK" if result.get("ok") else "AVISO", result.get("message", ""))
            return result
        except Exception as exc:
            message = f"Falha ao criar o ponto de restauração: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("restore_point")

    def ct_steps(self) -> dict:
        """Passos do checklist e dados do CTT (nada é executado)."""
        return {
            "steps": [{"key": key, "text": text} for key, text in backend.CT_DEBLOAT_STEPS],
            "command": backend.CT_DEBLOAT_COMMAND,
            "site": backend.CT_DEBLOAT_SITE,
            "checklist": backend.load_settings().get("ct_debloat_checklist") or [],
        }

    # -- Filmes --------------------------------------------------------------
    _EMBEDDED_WINDOWS: dict = {"count": 0}

    def _open_embedded_page(self, url: str) -> dict:
        """Abre outra janela pywebview com a página (chamado de uma thread)."""
        try:
            import webview

            self._EMBEDDED_WINDOWS["count"] += 1
            window = webview.create_window(
                f"Open - navegador {self._EMBEDDED_WINDOWS['count']}",
                url,
                width=1000,
                height=720,
                min_size=(640, 480),
            )
            if window is None:
                return {"ok": False, "message": "A janela embutida não pôde ser criada."}
            return {"ok": True, "message": "Página aberta dentro do Open."}
        except Exception as exc:
            return {
                "ok": False,
                "message": f"Janela embutida indisponível ({exc}); usando o navegador.",
            }

    def movie_services(self) -> dict:
        try:
            return {"items": backend.movie_services(), "error": None}
        except Exception as exc:
            return {"items": [], "error": str(exc)[:200]}

    def movie_search(self, service, title, embedded=False) -> dict:
        """Abre a busca do serviço: app instalado, janela embutida ou navegador."""
        plan = backend.movie_search_plan(service, title)
        if not plan.get("ok"):
            return plan
        if plan.get("direct"):
            return self._open_nuvio(plan)
        opened = None
        if embedded:
            opened = self._open_embedded_page(plan["url"])
            if opened.get("ok"):
                plan["opened"] = "embedded"
        if not opened or not opened.get("ok"):
            if plan.get("scheme") and backend.open_movie_app(plan["scheme"]):
                opened = {"ok": True, "message": f"Abri o app {plan['service']} instalado."}
                plan["opened"] = "app"
            else:
                try:
                    backend.open_uri(plan["url"])
                    opened = {
                        "ok": True,
                        "message": f"Busca aberta no navegador ({plan['service']}).",
                    }
                    plan["opened"] = "browser"
                except Exception as exc:
                    return {"ok": False, "message": f"Não foi possível abrir a busca: {exc}"}
        if opened and opened.get("message"):
            plan["message"] = f"{plan.get('message', '')} {opened['message']}".strip()
        if plan.get("note"):
            plan["message"] += f" ({plan['note']})"
        return plan

    def _open_nuvio(self, plan: dict) -> dict:
        """Nuvio: copia o nome e abre o app do PC (ou a página da Play Store)."""
        messages: list[str] = []
        try:
            backend.copy_to_clipboard(plan["title"])
            messages.append("Nome copiado para a área de transferência.")
        except Exception as exc:
            messages.append(f"Não consegui copiar o nome ({exc}).")
        exe = backend.find_nuvio_executable()
        plan["exe"] = exe
        if exe:
            try:
                backend.launch_program([exe])
                messages.append(f"Nuvio aberto ({exe}).")
                plan["opened"] = "app"
            except Exception as exc:
                messages.append(f"Não foi possível abrir o Nuvio ({exc}); abrindo a Play Store.")
                exe = None
        if not exe:
            try:
                backend.open_uri(backend.NUVIO_PACKAGE_URL)
                messages.append("Abri a página do Nuvio na Play Store.")
                plan["opened"] = "browser"
            except Exception as exc:
                return {"ok": False, "message": f"Não foi possível abrir o Nuvio: {exc}"}
        plan["message"] = " ".join(messages)
        self._add_log("INFO", f"Nuvio: {plan['message']}")
        return plan

    # -- Steam, estimativa de FPS e captura real ---------------------------
    def steam_games(self) -> dict:
        return self._cache.get_sync("steam-games", 60.0, backend.steam_games)

    def steam_icon(self, appid) -> dict:
        return self._cache.get_sync(
            f"steam-icon:{appid}", 600.0, lambda: backend.steam_icon(appid)
        )

    def steam_play(self, appid) -> dict:
        try:
            return {"ok": True, "message": backend.steam_launch(appid)}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def steam_open_client(self) -> dict:
        try:
            return {"ok": True, "message": backend.steam_open_client()}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def steam_fps_estimate(self, appid, name, weight=None) -> dict:
        """Estimativa de FPS (não é garantia) para um jogo."""
        try:
            chosen = int(weight) if weight not in (None, "", "auto") else None
        except (TypeError, ValueError):
            chosen = None
        if chosen not in (None, 1, 2, 3, 4, 5):
            chosen = None
        power = self._cache.get_sync("pc-power", 300.0, backend.pc_power_profile)
        if isinstance(power, dict) and power.get("error") and not power.get("cpu_factor"):
            power = None
        return backend.estimate_game_fps(
            str(name or ""),
            str(appid or "") or None,
            power if isinstance(power, dict) else None,
            weight=chosen,
        )

    def presentmon_status(self) -> dict:
        return backend.presentmon_status()

    def game_fps_start(self, game) -> dict:
        if not isinstance(game, dict):
            return {"ok": False, "message": "Dados do jogo inválidos."}
        result = backend.start_game_fps(game)
        self._add_log("INFO" if result.get("ok") else "AVISO", result.get("message", ""))
        return result

    def game_fps_stop(self) -> dict:
        return backend.stop_game_fps()

    def game_fps_status(self) -> dict:
        return backend.game_fps_status()

    # -- Atualizações do app -----------------------------------------------
    def check_updates(self, force=False) -> dict:
        """Compara a versão atual com a última release pública do GitHub."""
        return backend.check_updates(APP_VERSION, force=bool(force))

    def download_update(self) -> dict:
        if not self._begin_action("update_download"):
            return {"ok": False, "message": "Já existe um download em andamento."}
        try:
            result = backend.download_update()
            self._add_log("OK" if result.get("ok") else "AVISO", result.get("message", ""))
            return result
        except Exception as exc:
            return {"ok": False, "message": f"Falha no download: {exc}"}
        finally:
            self._end_action("update_download")

    def update_download_progress(self) -> dict:
        return backend.update_download_progress()

    def install_update(self) -> dict:
        """Troca o EXE em execução pelo baixado e reabre já atualizado."""
        try:
            result = backend.install_update()
            self._add_log("OK" if result.get("ok") else "AVISO",
                          result.get("message", ""))
            return result
        except Exception as exc:
            return {"ok": False,
                    "message": f"Falha ao instalar a atualização: {exc}"}

    def open_release_page(self) -> dict:
        url = backend.load_settings().get("update_last_url") or ""
        if not url:
            return {"ok": False, "message": "Verifique as atualizações antes."}
        try:
            backend.open_uri(url)
            return {"ok": True, "message": "Página da release aberta no navegador."}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    # -- Melhoria ------------------------------------------------------------
    def improvement_info(self, force: bool = False) -> dict:
        if force:
            self._cache.invalidate("improvement")
        value = self._cache.get_sync("improvement", 300.0, backend.improvement_report)
        if isinstance(value, dict):
            return value
        return {
            "hardware": {},
            "issues": [],
            "recommendations": [],
            "new_pc": {"needed": False, "options": []},
            "warnings": [str(value)[:200]],
            "error": str(value)[:200],
        }

    def open_store_search(self, store, term) -> dict:
        try:
            url = backend.store_search_url(store, term)
            backend.open_uri(url)
            return {"ok": True, "message": f"Busca aberta: {url}"}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def open_all_store_searches(self, term) -> dict:
        opened: list[str] = []
        errors: list[str] = []
        for store in backend.UPGRADE_STORES:
            try:
                backend.open_uri(backend.store_search_url(store["key"], term))
                opened.append(store["name"])
            except Exception as exc:
                errors.append(f"{store['name']}: {exc}")
        return {
            "ok": bool(opened),
            "message": f"Buscas abertas: {', '.join(opened)}."
            + (f" Falhas: {'; '.join(errors)}" if errors else ""),
        }

    # -- Benchmark & Stress --------------------------------------------------
    def cpuz_info(self) -> dict:
        value = self._cache.get_sync("cpuz", 120.0, backend.cpu_z_info)
        if isinstance(value, dict):
            return value
        return {"error": str(value)[:200], "cpu": {}, "gpus": [], "memory_modules": []}

    def run_cpu_benchmark(self) -> dict:
        if not self._begin_action("cpu_benchmark"):
            return {"ok": False, "message": "Aguarde: já existe um benchmark em andamento."}
        try:
            self._add_log("INFO", "Benchmark de CPU iniciado.")
            result = backend.cpu_benchmark(1.0)
            self._add_log("OK", result.get("message", ""))
            return result
        except Exception as exc:
            message = f"Falha no benchmark: {exc}"
            self._add_log("ERRO", message)
            return {"ok": False, "message": message}
        finally:
            self._end_action("cpu_benchmark")

    def stress_start(self, seconds=30) -> dict:
        try:
            result = backend.cpu_stress_start(seconds)
            if result.get("ok"):
                self._add_log("INFO", result.get("message", ""))
            return result
        except Exception as exc:
            return {"ok": False, "message": f"Falha ao iniciar o stress: {exc}"}

    def stress_stop(self) -> dict:
        try:
            result = backend.cpu_stress_stop()
            self._add_log("INFO", result.get("message", ""))
            return result
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def stress_status(self) -> dict:
        return backend.cpu_stress_status()

    def cpu_temperature(self) -> dict:
        return self._cache.get_sync("temperature", 10.0, backend.cpu_temperature)

    def save_gpu_benchmark(self, avg, low, renderer) -> dict:
        try:
            backend.save_gpu_benchmark(avg, low, renderer)
            return {"ok": True, "message": "Resultado da GPU salvo no histórico local."}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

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

    print("\nArmazenamento (somente leitura):")
    try:
        health = backend.storage_health()
        print(f"  discos físicos: {len(health['disks'])}")
        for disk in health["disks"][:4]:
            print(
                f"    {str(disk['name'])[:34]:<34} {disk['media'] or '?'} "
                f"{disk['bus'] or ''} | saúde {disk['health'] or '?'} | "
                f"{disk['temperature'] or '?'} °C"
            )
        folders = backend.largest_folders(limit=4, budget_seconds=2)
        print(f"  maiores pastas em {folders['root']}:")
        for item in folders["items"]:
            print(f"    {backend.format_bytes(item['size']):>10}  {item['name']}")
        print(f"  varredura parcial (orçamento de tempo): {folders['partial']}")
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
        memory = backend.memory_info()
        print(
            f"  total {backend.format_bytes(memory['total'])} | "
            f"usado {backend.format_bytes(memory['used'])} | "
            f"disponível {backend.format_bytes(memory['available'])} | "
            f"{backend.format_percent(memory['percent'])} | pressão {memory['pressure']}"
        )
        print(
            f"  swap {backend.format_bytes(memory['swap_used'])}/{backend.format_bytes(memory['swap_total'])} "
            f"({backend.format_percent(memory['swap_percent'])}) | "
            f"commit {backend.format_bytes(memory['commit_used'] or 0)}/"
            f"{backend.format_bytes(memory['commit_total'] or 0)}"
        )
        print("  Top 5 processos por RAM:")
        for proc in backend.top_ram_processes(5):
            flags = []
            if proc.get("elevated"):
                flags.append("elevado")
            if proc.get("suspicious"):
                flags.append("suspeito")
            print(
                f"    {proc['name'][:30]:<30} PID {proc['pid']:>6}  "
                f"{backend.format_bytes(proc['rss']):>9}  {' '.join(flags)}"
            )
        leaks = backend.memory_leak_suspects()
        print(f"  possível vazamento (heurística): {len(leaks)} suspeito(s)")
        profile = backend.apply_ram_profile("equilibrado")
        print(
            f"  perfil equilibrado: {profile['optimized']} processo(s), "
            f"{backend.format_bytes(profile['working_set_bytes'])} de working set reduzidos "
            f"({backend.format_bytes(profile['available_before'])} → "
            f"{backend.format_bytes(profile['available_after'])} disponíveis)"
        )
        try:
            backend.apply_ram_profile("nao-existe")
        except ValueError:
            print("  perfil inválido recusado: ok")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nDetalhes de processo (somente leitura):")
    try:
        own = backend.process_details(os.getpid())
        print(
            f"  {own['name']} ({own['pid']}): threads {own['threads']} | "
            f"usuário {own['username']} | elevado {own['elevated']} | protegido {own['protected']}"
        )
        if own["exe"]:
            signature = backend.file_signature(own["exe"])
            print(
                f"  assinatura: {signature['company'] or '–'} | "
                f"{signature['signature']} | v{signature['version'] or '–'}"
            )
        refusal = backend.free_process_working_set(4)
        if refusal.get("ok"):
            failures += 1
            print("  ERRO: liberar RAM do PID 4 foi aceito!")
        else:
            print(f"  liberar RAM do PID 4 recusado: {refusal['message']}")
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

    print("\nCache de navegadores (somente leitura):")
    try:
        overview = backend.browser_cache_overview()
        total = sum(item["size"] for item in overview)
        print(f"  {len(overview)} navegador(es) detectado(s), {backend.format_bytes(total)} no total")
        for item in overview[:4]:
            print(f"    {item['browser']:<10} {backend.format_bytes(item['size']):>10} ({item['files']} arquivo(s))")
        nothing = backend.clean_browser_cache([])
        print(f"  limpar sem seleção não remove nada: {nothing['removed_files'] == 0}")
        try:
            backend._clean_temp_folder(os.environ.get("USERPROFILE", "C:\\"), allowed_roots=[])
        except ValueError:
            print("  raiz fora da lista permitida recusada: ok")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nRede:")
    try:
        adapters = backend.network_adapters()
        if not adapters:
            print("  (nenhum adaptador ativo)")
        for adapter in adapters:
            print(
                f"  {adapter['name']}: {adapter['ipv4']} | MAC {adapter['mac'] or '–'} | "
                f"{adapter.get('speed_mbps') or '?'} Mbps"
            )
        try:
            servers = backend.dns_servers()
            print("  DNS: " + ("; ".join(f"{item['adapter']} -> {item['servers']}" for item in servers) or "(não informado)"))
        except Exception as exc:
            print(f"  AVISO ao ler o DNS: {exc}")
        try:
            print(f"  {backend.flush_dns()}")
        except OSError as exc:
            print(f"  AVISO ao limpar o cache DNS: {exc}")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nDiagnóstico de rede v2 (alvo local):")
    try:
        local = backend.packet_loss_test("127.0.0.1", 4)
        print(
            f"  127.0.0.1: perda {local['packet_loss']}% | jitter {local['jitter']} ms | "
            f"média {local['avg_ms']} ms | mín {local['min_ms']} | máx {local['max_ms']}"
        )
        tips = backend.network_recommendations(local)
        print(f"  recomendações: {len(tips)} ({tips[0][:60]})")
        history = backend.ping_history()
        print(f"  histórico: {len(history)} teste(s)")
        try:
            backend.packet_loss_test("alvo invalido!!", 4)
        except ValueError:
            print("  alvo inválido recusado: ok")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nCache de miniaturas e ícones:")
    try:
        overview = backend.thumbnail_cache_overview()
        print(
            f"  {overview['path']}: {backend.format_bytes(overview['bytes'])} "
            f"em {overview['files']} arquivo(s)"
        )
        try:
            backend._clean_thumbnail_folder(r"C:\Windows")
            failures += 1
            print("  ERRO: raiz não permitida foi aceita!")
        except ValueError:
            print("  trava de segurança: raiz não permitida recusada")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nProcessos protegidos (nada é encerrado no teste):")
    try:
        cases = [
            ("System", 4),
            ("svchost.exe", 1234),
            ("python.exe", 999),
            ("explorer.exe", 555),
            ("MsMpEng.exe", 777),
            ("opencode.exe", 888),
            ("OpenOptimizer.exe", 666),
        ]
        for name, pid in cases:
            reason = backend.terminate_block_reason(name, pid)
            if reason:
                print(f"  {name:<20} recusado ({reason})")
            else:
                failures += 1
                print(f"  ERRO: {name} seria encerrado!")
        if backend.terminate_block_reason("notepad.exe", 4242) is None:
            print("  notepad.exe: permitido (não é encerrado no teste)")
        else:
            failures += 1
            print("  ERRO: notepad.exe foi recusado indevidamente")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nInicialização (Run, somente leitura):")
    try:
        entries = backend.startup_entries()
        print(f"  {len(entries)} entrada(s)")
        for entry in entries[:8]:
            print(f"  [{entry['origin']}] {entry['name']}: {entry['command'][:70]}")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nEnergia:")
    try:
        plan = backend.power_plan()
        print(f"  plano atual: {plan['name']} ({plan['guid'] or 'desconhecido'})")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nConfigurações:")
    try:
        current = backend.load_settings()
        if current.get("virustotal_api_key"):
            current = {**current, "virustotal_api_key": "••• (oculta)"}
        print(f"  atuais: {current}")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            saved = backend.save_settings(
                {
                    "accent": "azul",
                    "refresh_interval": 5,
                    "confirm_destructive": False,
                    "show_ping": False,
                    "mascot_show": False,
                    "mascot_explain": False,
                    "game_fps": True,
                    "ollama_url": "http://localhost:11434",
                    "ct_debloat_checklist": ["admin", "run"],
                    "mascot_x": 120,
                    "mascot_y": 44,
                },
                path,
            )
            loaded = backend.load_settings(path)
            if (
                saved == loaded
                and loaded["accent"] == "azul"
                and loaded["refresh_interval"] == 5
                and loaded["mascot_show"] is False
                and loaded["mascot_explain"] is False
                and loaded["game_fps"] is True
                and loaded["ollama_url"] == "http://localhost:11434"
                and loaded["ct_debloat_checklist"] == ["admin", "run"]
                and loaded["mascot_x"] == 120
                and loaded["mascot_y"] == 44
            ):
                print(f"  persistência ok: {loaded}")
            else:
                failures += 1
                print(f"  ERRO: ida e volta falhou ({saved} != {loaded})")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nRelatório de diagnóstico:")
    try:
        with tempfile.TemporaryDirectory() as folder:
            result = backend.export_report(
                [{"time": "00:00:00", "level": "INFO", "message": "teste"}],
                directory=folder,
            )
            path = Path(result["path"])
            if path.is_file() and path.stat().st_size > 0:
                print(f"  gerado: {path.name} ({result['bytes']} bytes)")
            else:
                failures += 1
                print("  ERRO: relatório vazio")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nSegurança:")
    try:
        defender = backend.defender_status()
        if defender.get("available"):
            print(
                f"  Defender: tempo real {'ativo' if defender.get('realtime') else 'inativo'} | "
                f"pasta controlada {defender.get('controlled_folder_access')} | "
                f"assinaturas {defender.get('signature_version')} "
                f"({defender.get('signature_age_days')} dia(s))"
            )
        else:
            print(f"  AVISO: Defender indisponível ({defender.get('error')})")
        threats = backend.recent_threats()
        print(f"  ameaças recentes: {len(threats)}")
        if threats:
            first = threats[0]
            print(
                f"    {first['name'][:40]} | {first['severity']} | {first['time']} | "
                f"{(first.get('files') or 'sem caminho')[:50]}"
            )
        malwarebytes = backend.malwarebytes_status()
        service = malwarebytes.get("service")
        print(
            f"  Malwarebytes: {'instalado' if malwarebytes['installed'] else 'não instalado'}"
            f"{' (rodando)' if malwarebytes['running'] else ''}"
            f"{f' | serviço: {service}' if service else ''}"
        )
        suspicious = backend.suspicious_items()
        print(
            f"  suspeitos: {len(suspicious['processes'])} processo(s), "
            f"{len(suspicious['startup'])} entrada(s) de inicialização"
        )
        print(f"  reinício pendente: {backend.pending_reboot_reasons() or 'não'}")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nVerificador heurístico (não substitui antivírus):")
    try:
        result = backend.heuristic_scan()
        counts = result.get("counts") or {}
        print(
            f"  {len(result.get('findings') or [])} sinal(is): "
            f"{counts.get('alto', 0)} alto, {counts.get('medio', 0)} médio, {counts.get('info', 0)} info"
        )
        categories: dict[str, int] = {}
        for finding in result.get("findings") or []:
            categories[finding["category"]] = categories.get(finding["category"], 0) + 1
        for category, count in sorted(categories.items()):
            print(f"    {category}: {count}")
        for error in result.get("errors") or []:
            print(f"  AVISO: {error}")
        statuses = backend._signature_statuses([sys.executable])
        own = next(iter(statuses.values()), None)
        if own is None:
            failures += 1
            print("  ERRO: nenhuma assinatura lida para o próprio Python")
        else:
            print(f"  assinatura do Python atual: {own['status']}")
        hosts = backend._hosts_findings()
        print(f"  hosts: {len(hosts)} achado(s) além do padrão")
        services = backend._service_findings()
        print(f"  serviços fora dos diretórios usuais: {len(services)}")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nBlindagem do sistema (somente leitura):")
    try:
        shield = backend.shield_diagnostics()
        for item in shield.get("items") or []:
            print(f"  {item['label']:<12} {item['status']:<12} {item['value']}")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nQuarentena reversível (chave de teste):")
    try:
        winreg = backend._winreg()
        source = r"Software\OpenOptimizerTest\Run"
        backup = r"Software\OpenOptimizerTest\Run-Backup-OpenOptimizer"
        value_name = "TesteOpenOptimizer"
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, source, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, value_name, 0, winreg.REG_SZ, r"C:\teste\app.exe --arg")
        try:
            with tempfile.TemporaryDirectory() as folder:
                record = Path(folder) / "quarantine.json"
                moved = backend.quarantine_startup_entry(
                    "HKCU", value_name, source_subkey=source, backup_subkey=backup, record_path=record
                )
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, backup, 0, winreg.KEY_READ) as key:
                    saved, _ = winreg.QueryValueEx(key, value_name)
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, source, 0, winreg.KEY_READ) as key:
                    try:
                        winreg.QueryValueEx(key, value_name)
                        still_there = True
                    except FileNotFoundError:
                        still_there = False
                restored = backend.restore_startup_entry(
                    "HKCU", value_name, source_subkey=source, backup_subkey=backup, record_path=record
                )
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, source, 0, winreg.KEY_READ) as key:
                    back, _ = winreg.QueryValueEx(key, value_name)
                if moved.get("ok") and not still_there and saved == r"C:\teste\app.exe --arg" and restored.get("ok") and back == saved:
                    print("  mover para backup, ler e restaurar: ok")
                else:
                    failures += 1
                    print(f"  ERRO: quarentena não funcionou ({moved}, {restored})")
        finally:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, source, 0, winreg.KEY_SET_VALUE) as key:
                    winreg.DeleteValue(key, value_name)
            except OSError:
                pass
            for subkey in (source, backup):
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, subkey)
                except OSError:
                    pass
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, r"Software\OpenOptimizerTest")
            except OSError:
                pass
            print("  chaves de teste removidas")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nPontuação de desempenho:")
    try:
        scored = backend.performance_score()
        if len(scored["axes"]) != 6 or not (0 <= scored["score"] <= 100):
            raise RuntimeError("pontuação fora do contrato")
        print(f"  nota: {scored['score']}/100 ({scored['grade']})")
        for axis in scored["axes"]:
            print(
                f"    {axis['label']:<14} {axis['value']:>5}  "
                f"(peso {axis['weight']:.2f}) - {axis['detail']}"
            )
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nDesempenho e vídeo:")
    try:
        display = backend.display_info()
        print(f"  tela: {display.get('width')}x{display.get('height')} @ {display.get('refresh_hz')} Hz")
        mode = backend.game_mode_status()
        print(
            f"  Game Mode: {'ligado' if mode['enabled'] else 'desligado'} "
            f"({'explícito' if mode['explicit'] else 'padrão do Windows'})"
        )
        print(f"  processos com janela: {len(backend.processes_with_windows())}")
        gpu = backend.gpu_info()
        for card in gpu["gpus"]:
            memory = backend.format_bytes(card["memory"]) if card["memory"] else "memória ?"
            print(
                f"  GPU: {card['name'][:40]} | driver {card['driver'] or '?'} | "
                f"{memory} | {'integrada' if card['integrated'] else 'dedicada'}"
            )
        usage = backend.gpu_utilization()
        print(
            "  uso da GPU: "
            + (
                f"{usage['percent']}%"
                if usage["percent"] is not None
                else f"indisponível ({usage['error']})"
            )
        )
        gpu_procs = backend.gpu_processes()
        print(
            f"  processos usando GPU: {len(gpu_procs['items'])}"
            + (f" | motivo: {gpu_procs['error']}" if gpu_procs["error"] else "")
        )
        cpu = backend.cpu_info()
        print(
            f"  CPU: {cpu['model'][:44]} | {cpu['physical_cores']}C/"
            f"{cpu['logical_cores']}T | uso {cpu['percent']}% | "
            + (
                f"{cpu['temperature']['celsius']} °C"
                if cpu["temperature"]["celsius"] is not None
                else "temperatura indisponível"
            )
        )
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nBoost (somente leitura - nada é alterado no teste):")
    try:
        status = backend.boost_system_status()
        visuals = ", ".join(
            f"{item['name']}={'padrão' if not item['exists'] else item['value']}"
            for item in status["visuals"]
        )
        print(f"  efeitos visuais: {visuals}")
        print(
            f"  energia: {status['power']['name']} | "
            f"Game Mode: {'ligado' if status['game_mode']['enabled'] else 'desligado'}"
        )
        print(
            "  backups: "
            f"visuais {'sim' if status['has_backup'] else 'não'} | "
            f"energia {'sim' if status['has_power_backup'] else 'não'} | "
            f"Game Mode {'sim' if status['has_game_mode_backup'] else 'não'}"
        )
        try:
            ping = backend.ping_stats(samples=2)
            print(
                f"  ping multi-alvo: média {ping['avg_ms']} ms | mín {ping['min_ms']} | "
                f"máx {ping['max_ms']} | jitter {ping['jitter_ms']}"
            )
        except OSError as exc:
            print(f"  AVISO: ping multi-alvo indisponível ({exc})")
        dns = backend.dns_benchmark()
        fastest = dns.get("fastest")
        print(
            "  DNS mais rápido agora: "
            + (f"{fastest['name']} ({fastest['ms']} ms)" if fastest else "indisponível nesta rede")
        )
        for item in dns["items"]:
            print(f"    {item['name']:<12} {item['server']:<16} {item['ms'] if item['ms'] is not None else 'sem resposta'} ms")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nCentral de restauração (somente leitura):")
    try:
        center = backend.restore_center_status()
        print(f"  itens restauráveis: {center['count']}")
        for item in center["items"][:5]:
            print(f"    {item['name'][:40]:<40} {item['detail'][:50]}")
        try:
            backend.restore_center_item("nao-existe")
        except ValueError:
            print("  item inválido recusado: ok")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nPrivacidade (somente leitura):")
    try:
        items = backend.privacy_status()
        print(f"  {len(items)} ajuste(s) mapeado(s)")
        for item in items[:4]:
            state = (
                "aplicado" if item["disabled"]
                else ("padrão" if item["disabled"] is False else "?")
            )
            print(f"    {item['name']:<32} {state}")
        for call, label in (
            (backend.privacy_apply, "aplicar"),
            (backend.privacy_restore, "restaurar"),
        ):
            try:
                call("nao-existe")
            except ValueError:
                print(f"  {label} item inválido recusado: ok")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nOtimizador automático (somente leitura):")
    try:
        plan = backend.auto_optimize_plan()
        print(f"  resumo: {plan['summary']}")
        seen = set()
        for rec in plan["recommendations"]:
            seen.add(rec["id"])
            print(
                f"    [{rec['priority']}] {rec['title']:<24} "
                f"risco {rec['risk']:<6} ação {rec['action']}"
            )
        print(f"  ids únicos: {len(seen) == plan['count']}")
        print(
            "  ações válidas: "
            f"{all(rec['action'] in backend.AUTO_ACTIONS for rec in plan['recommendations'])}"
        )
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nModo jogo (monitoramento - nada é aberto):")
    try:
        status = backend.gaming_status()
        game = status.get("game") or {}
        print(f"  jogo em primeiro plano: {game.get('name') or 'nenhum detectado'}")
        print(f"  CPU {status['cpu_percent']}% | RAM {status['ram_percent']}%")
        started = backend.gaming_session("start")
        print(f"  sessão: {started['message']}")
        backend.gaming_status()
        stopped = backend.gaming_session("stop")
        print(f"  relatório: {stopped['message']}")
        again = backend.gaming_session("stop")
        print(f"  parar sem sessão recusado: {again['ok'] is False}")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nPerfis de jogo (com backup e restauração do arquivo):")
    try:
        previous = backend._load_game_profiles()
        backend._save_game_profiles({**previous, "teste-perfil.exe": "monitor"})
        data = backend.game_profiles()
        names = {item["exe"] for item in data["profiles"]}
        print(f"  perfil de teste lido: {'teste-perfil.exe' in names}")
        applied = backend.apply_game_profile("teste-perfil.exe")
        print(f"  aplicar 'monitor': {applied['message']} ({applied['steps'][0]})")
        try:
            backend.apply_game_profile("nao-existe.exe")
        except ValueError:
            print("  perfil inexistente recusado: ok")
        try:
            backend.save_game_profile("teste-perfil.exe", "preset-invalido")
        except ValueError:
            print("  preset inválido recusado: ok")
        backend._save_game_profiles(previous)
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nAssistente Laren (estado mockado - nada do PC é alterado):")
    try:
        mocked = {
            "score": {
                "score": 43,
                "grade": "Precisa de atenção",
                "axes": [
                    {"key": "memoria", "label": "Memória", "value": 17.0, "weight": 0.25, "detail": "82,4% da RAM em uso"},
                    {"key": "disco", "label": "Disco", "value": 14.0, "weight": 0.20, "detail": "85,6% dos discos em uso"},
                    {"key": "cpu", "label": "CPU", "value": 78.0, "weight": 0.20, "detail": "22,3% de carga de CPU"},
                    {"key": "limpeza", "label": "Limpeza", "value": 65.0, "weight": 0.15, "detail": "884,2 MB em temporários e lixeira"},
                    {"key": "seguranca", "label": "Segurança", "value": 100.0, "weight": 0.10, "detail": "Defender ativo"},
                    {"key": "inicializacao", "label": "Inicialização", "value": 0.0, "weight": 0.10, "detail": "18 programa(s) na inicialização"},
                ],
            },
            "ram": {"total": 8 * 1024**3, "used": 6 * 1024**3, "available": 2 * 1024**3, "percent": 78.9, "swap_total": 11 * 1024**3, "swap_used": 512 * 1024**2, "swap_percent": 4.6, "pressure": "moderada"},
            "disks": [{"mountpoint": "C:\\", "percent": 85.6, "total": 237 * 1024**3, "used": 202 * 1024**3, "free": 34 * 1024**3}],
            "processes": [
                {"name": "Discord.exe", "pid": 1, "rss": 438 * 1024**2, "cpu": 2.1},
                {"name": "chrome.exe", "pid": 2, "rss": 350 * 1024**2, "cpu": 1.2},
            ],
            "trash": {"bytes": 68 * 1024**2, "items": 4},
            "temp": {"bytes": 800 * 1024**2, "files": 5000, "folders": []},
            "startup": {"count": 18},
            "defender": {"available": True, "enabled": True, "realtime": True, "signature_age_days": 0},
            "power": {"name": "Equilibrado", "high_performance": False},
            "game_mode": {"enabled": False},
            "vpn": {
                "mullvad": {"installed": True, "connected": False, "location": "Brazil, Unaí"},
                "warp": {"installed": True, "connected": False, "reason": "Manual Disconnection"},
            },
            "ping": {"ok": True, "ms": 44.3},
            "dns": [{"adapter": "Ethernet", "servers": "127.0.2.2, 127.0.2.3"}],
        }
        expected = {
            "Por que minha nota está baixa?": "nota",
            "O que está pesando?": "ram",
            "Como melhorar FPS?": "fps",
            "Minha internet está lenta": "internet",
            "o que é Debloat?": "pagina:debloat",
        }
        for question, intent in expected.items():
            answer = backend.assistant_answer(question, mocked)
            if answer.get("intent") != intent or not answer.get("text"):
                failures += 1
                print(f"  ERRO: '{question}' -> {answer.get('intent')} (esperado {intent})")
            else:
                first = answer["text"].splitlines()[0]
                print(f"  '{question}' -> [{intent}] {first[:88]}")
        help_answer = backend.assistant_answer("ajuda", mocked)
        guide_names = [page["name"] for page in backend.assistant_guide()]
        missing_pages = [
            name for name in ("Dashboard", "Limpeza", "Memória", "Processos", "Desempenho", "Jogos",
                              "Filmes", "Rede", "Disco", "Apps", "Sistema", "Debloat", "CT Debloat",
                              "Atualizações", "Inicialização", "Segurança", "VPN", "Melhoria",
                              "Benchmark", "Boost", "Assistente", "Personalização", "Configurações", "Sobre")
            if name not in guide_names
        ]
        if help_answer.get("intent") != "ajuda" or missing_pages or "Debloat" not in help_answer["text"]:
            failures += 1
            print(f"  ERRO: guia incompleto ({missing_pages})")
        else:
            print(f"  'ajuda' -> guia com {len(guide_names)} páginas (todas cobertas)")
        unknown = backend.assistant_answer("qual a capital da frança?", mocked)
        if unknown.get("known") is not False:
            failures += 1
            print("  ERRO: pergunta fora da base não foi marcada como desconhecida")
        else:
            print(f"  fora da base -> {unknown['text'][:70]}")
        history = [
            {"role": "user", "text": "Por que minha nota está baixa?"},
            {"role": "bot", "text": "Sua nota agora é 43/100..."},
        ]
        improved = (
            ("minha memori ta alta", None, "ram"),
            ("meu pc ta travando", None, "lentidao"),
            ("ram e disco", None, "ram+disco"),
            ("por que?", history, "continuacao:nota"),
            ("quem criou o app?", None, "faq:criador"),
            ("como atualizo o app?", None, "faq:atualizar"),
            ("o que é o Laren?", None, "faq:laren"),
            ("o que é a página Filmes?", None, "pagina:filmes"),
            ("o que é o perfil jogos?", None, "faq:perfis-ram"),
            ("como desfaço o boost?", None, "faq:restauracao"),
            ("o que a otimização automática recomendou?", None, "faq:otimizacao-automatica"),
            ("minha GPU é boa?", None, "faq:gpu"),
            ("como deixo o app mais transparente?", None, "faq:estilo"),
        )
        for question, past, expected_intent in improved:
            answer = backend.assistant_answer(question, mocked, past)
            if answer.get("intent") != expected_intent:
                failures += 1
                print(f"  ERRO: '{question}' -> {answer.get('intent')} (esperado {expected_intent})")
            else:
                print(f"  '{question}' -> [{expected_intent}] {answer['text'].splitlines()[0][:70]}")
        context = backend.assistant_context(mocked)
        if context.get("ram") == mocked["ram"] and context.get("score") == mocked["score"]:
            print("  contexto reaproveita estado pronto (sem remedir o PC): ok")
        else:
            failures += 1
            print("  ERRO: contexto não reaproveitou o estado mockado")
        ollama = backend.ollama_models("http://127.0.0.1:11434")
        print(
            "  Ollama: "
            + ("disponível" if ollama["ok"] else f"ausente (tolerado: {str(ollama['error'])[:60]})")
        )
        bad = backend.ollama_models("ftp://invalido")
        if bad["ok"]:
            failures += 1
            print("  ERRO: URL inválida do Ollama foi aceita!")
        else:
            print(f"  URL inválida recusada: {bad['error'][:60]}")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nOverlay do Turbo e Game Bar (somente leitura):")
    try:
        print(f"  overlay aberto agora: {backend.overlay_active()}")
        print(f"  parada sem overlay: {backend.overlay_stop()['message']}")
        bar = backend.game_bar_status()
        print(
            f"  Game Bar: {'ativado' if bar['enabled'] else 'desativado'} | "
            f"processo rodando: {'sim' if bar['running'] else 'não'}"
        )
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nVPN do Windows:")
    try:
        profiles = backend.vpn_profiles()
        print(f"  perfis VPN: {len(profiles)}" + ("" if profiles else " (nenhum configurado)"))
        for profile in profiles[:5]:
            print(
                f"  {profile['name']}: {profile['server']} - "
                f"{'conectado' if profile['connected'] else 'desconectado'}"
            )
        clients = backend.vpn_clients()
        installed = [client["name"] for client in clients if client["installed"]]
        print(f"  clientes detectados: {', '.join(installed) if installed else 'nenhum'}")
        refused = backend.vpn_connect("__OpenOptimizer_selftest__")
        if refused.get("ok"):
            failures += 1
            print("  ERRO: conexão inexistente foi aceita!")
        else:
            print(f"  conexão inexistente recusada: {refused['message'][:80]}")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nMullvad VPN (somente leitura - nada é conectado no teste):")
    try:
        cli = backend.mullvad_cli_path()
        print(f"  CLI: {cli or 'não encontrado'}")
        status = backend.mullvad_status()
        if not status.get("installed"):
            print("  Mullvad não instalado (a página VPN mostra o link mullvad.net).")
        elif status.get("available"):
            print(
                f"  estado: {status.get('state_label')} ({status.get('state')}) | "
                f"local: {status.get('location') or '–'} | IP: {status.get('ip') or '–'}"
            )
            print(
                f"  relay: {status.get('relay') or '–'} | "
                f"país configurado: {status.get('relay_constraint') or '–'}"
            )
            lockdown = backend.mullvad_lockdown()
            print(f"  lockdown (leitura): {lockdown.get('message')}")
            refused = backend.mullvad_set_location("1!; rm")
            if refused.get("ok"):
                failures += 1
                print("  ERRO: código de país inválido foi aceito!")
            else:
                print(f"  código inválido recusado: {refused['message'][:70]}")
        else:
            print(f"  AVISO: status indisponível ({status.get('error')}) - o serviço está rodando?")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nCloudflare WARP / Open VPN (somente leitura - nada é conectado no teste):")
    try:
        cli = backend.warp_cli_path()
        print(f"  CLI: {cli or 'não encontrado'}")
        status = backend.warp_status()
        if not status.get("installed"):
            print("  WARP não instalado (a página VPN mostra o link one.one.one.one).")
        elif status.get("available"):
            print(
                f"  estado: {status.get('state_label')} | motivo: {status.get('reason') or '–'}"
            )
        else:
            print(f"  AVISO: status indisponível ({status.get('error')}) - o serviço está rodando?")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nVirusTotal:")
    try:
        with tempfile.TemporaryDirectory() as folder:
            sample = Path(folder) / "amostra.txt"
            sample.write_text("abc", encoding="utf-8")
            digest = backend.sha256_file(str(sample))
        expected = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        if digest == expected:
            print(f"  hash de arquivo conhecido: ok ({digest[:16]}…)")
        else:
            failures += 1
            print(f"  ERRO: hash inesperado {digest}")
        mocked = backend._parse_virustotal_file_response(
            {
                "data": {
                    "attributes": {
                        "last_analysis_stats": {"malicious": 2, "suspicious": 1, "undetected": 60, "harmless": 0},
                        "last_analysis_results": {
                            "EngineA": {"category": "malicious", "result": "Trojan.Test"},
                            "EngineB": {"category": "malicious", "result": "Malware.X"},
                            "EngineC": {"category": "undetected", "result": None},
                        },
                        "popular_threat_classification": {"suggested_threat_label": "trojan.test/xx"},
                    }
                }
            }
        )
        if mocked["detected"] == 3 and mocked["total"] == 63 and len(mocked["engines"]) == 2:
            print(f"  parser mockado: {mocked['detected']}/{mocked['total']} mecanismos, ameaça '{mocked['threat']}'")
        else:
            failures += 1
            print(f"  ERRO: parser mockado inesperado: {mocked}")
        url = backend.virustotal_url("a" * 64)
        print(f"  URL de consulta: {url[:58]}…")
        system_file = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", "notepad.exe")
        refused = backend.virustotal_upload("chave-falsa", system_file)
        if refused.get("ok") or "sistema" not in str(refused.get("error", "")):
            failures += 1
            print(f"  ERRO: arquivo do sistema não foi recusado localmente ({refused})")
        else:
            print(f"  arquivo de sistema recusado: {refused['error']}")
        normalized = backend._normalize_settings({"virustotal_api_key": " abc "})
        public = API().get_settings()
        if normalized["virustotal_api_key"] == "abc" and public.get("virustotal_api_key") == "":
            print("  chave salva localmente e nunca devolvida pela API: ok")
        else:
            failures += 1
            print("  ERRO: tratamento da chave do VirusTotal falhou")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nCertificado de integridade (hash do EXE em execução):")
    try:
        info = backend.integrity_info()
        print(f"  arquivo: {info['file_name']} ({info['size_bytes']} bytes) | build {info['build_date']}")
        digest = info["sha256"] or ""
        if len(digest) == 64 and all(char in "0123456789abcdef" for char in digest):
            print(f"  SHA-256: {digest}")
            print(f"  VirusTotal: {info['virustotal_url']}")
        else:
            failures += 1
            print(f"  ERRO: hash inválido ({digest!r})")
        clean_report = {"ok": True, "known": True, "detected": 0, "total": 70}
        warn_report = {"ok": True, "known": True, "detected": 2, "total": 70}
        unknown_report = {"ok": True, "known": False}
        clean_seal = backend.integrity_seal(clean_report)
        warn_seal = backend.integrity_seal(warn_report)
        unknown_seal = backend.integrity_seal(unknown_report)
        if clean_seal["status"] == "clean" and warn_seal["status"] == "warn" and unknown_seal["status"] == "unknown":
            print(f"  selos mockados: {clean_seal['label']} | {warn_seal['label'][:44]}… | {unknown_seal['label']}")
        else:
            failures += 1
            print(f"  ERRO: selos inesperados ({clean_seal}, {warn_seal}, {unknown_seal})")
        parsed = backend._parse_virustotal_file_response(
            {
                "data": {
                    "attributes": {
                        "last_analysis_stats": {"malicious": 2, "suspicious": 1, "undetected": 60, "harmless": 0},
                        "last_analysis_results": {
                            "EngineA": {"category": "malicious", "result": "Trojan.Test"},
                            "EngineB": {"category": "malicious", "result": "Malware.X"},
                            "EngineC": {"category": "undetected", "result": None},
                        },
                        "popular_threat_classification": {"suggested_threat_label": "trojan.test/xx"},
                    }
                }
            }
        )
        if parsed["detected"] == 3 and parsed["total"] == 63:
            print(f"  parser mockado: {parsed['detected']}/{parsed['total']} mecanismos")
        else:
            failures += 1
            print(f"  ERRO: parser mockado inesperado: {parsed}")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nCT Debloat (nada é executado):")
    try:
        print(f"  comando (só copiado pelo botão, nunca rodado): {backend.CT_DEBLOAT_COMMAND}")
        print(f"  site oficial: {backend.CT_DEBLOAT_SITE}")
        print(f"  checklist: {len(backend.CT_DEBLOAT_STEPS)} passo(s)")
        print("  ponto de restauração: somente pelo botão do usuário (não é criado no teste)")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nFilmes (montagem das buscas - nada é aberto):")
    try:
        services = backend.movie_services()
        names = {item["name"] for item in services}
        print(f"  serviços ({len(services)}): {', '.join(item['name'] for item in services)}")
        expected = {"Netflix", "Prime Video", "Disney+", "Max", "YouTube", "Globoplay", "Nuvio", "Navegador"}
        if not expected.issubset(names):
            failures += 1
            print(f"  ERRO: faltam serviços esperados ({sorted(expected - names)})")
        plan = backend.movie_search_plan("netflix", "Matrix & Cia")
        if plan.get("url") == "https://www.netflix.com/search?q=Matrix+%26+Cia":
            print(f"  netflix: {plan['url']}")
        else:
            failures += 1
            print(f"  ERRO: URL inesperada {plan.get('url')}")
        star = backend.movie_search_plan("star", "Duna")
        if star.get("service_key") == "disney" and star.get("note"):
            print(f"  star+ descontinuado -> {star['service']}: {star['url']}")
        else:
            failures += 1
            print("  ERRO: Star+ não redirecionou para o Disney+")
        bad_plans = (
            backend.movie_search_plan("netflix", "   "),
            backend.movie_search_plan("inexistente", "X"),
        )
        if any(item.get("ok") for item in bad_plans):
            failures += 1
            print("  ERRO: busca vazia/serviço desconhecido foi aceito")
        else:
            print("  busca vazia e serviço desconhecido recusados")
        youtube = backend.movie_search_plan("youtube", "lofi hip hop")
        print(f"  youtube: {youtube['url']}")
        nuvio = backend.movie_search_plan("nuvio", "Duna")
        if nuvio.get("ok") and nuvio.get("direct") and nuvio.get("title") == "Duna":
            print(
                f"  nuvio: {nuvio['message']} | app do PC: "
                f"{backend.find_nuvio_executable() or 'não encontrado'}"
            )
        else:
            failures += 1
            print("  ERRO: plano do Nuvio inesperado")
        try:
            previous = (backend._powershell("Get-Clipboard -Raw -ErrorAction SilentlyContinue", timeout=10) or "").strip()
        except Exception:
            previous = ""
        backend.copy_to_clipboard(nuvio["title"])
        try:
            copied = (backend._powershell("Get-Clipboard -Raw -ErrorAction SilentlyContinue", timeout=10) or "").strip()
        except Exception:
            copied = ""
        if copied == "Duna":
            print("  cópia do nome para a área de transferência: ok")
        else:
            failures += 1
            print(f"  ERRO: cópia falhou ({copied!r})")
        if previous:
            backend.copy_to_clipboard(previous)
            print("  conteúdo anterior da área de transferência restaurado")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nSteam e estimativa de FPS (somente leitura):")
    try:
        steam = backend.steam_games()
        if steam["found"]:
            print(f"  Steam: {len(steam['games'])} jogo(s) instalado(s) em {steam['root']}")
            for game in steam["games"][:5]:
                print(
                    f"    {game['name']} (appid {game['appid']}, "
                    f"{backend.format_bytes(game['size'])}, ícone: {'sim' if game['icon'] else 'não'})"
                )
        else:
            print("  Steam não encontrada (a página mostra estado vazio).")
        mocked_power = {
            "cpu": "CPU mockada",
            "gpu": "GPU integrada mockada",
            "integrated_gpu": True,
            "ram_total": 8 * 1024**3,
            "cpu_multi": 7_200_000,
            "cpu_factor": 0.9,
            "gpu_factor": 0.5,
            "ram_factor": 0.9,
            "score": 29,
            "penalties": ["GPU integrada limita jogos pesados."],
        }
        known = backend.estimate_game_fps("Counter-Strike 2", "730", mocked_power)
        unknown_game = backend.estimate_game_fps("Jogo Inventado XYZ", None, mocked_power)
        fps_values = [preset["fps"] for preset in known["presets"]]
        if known["known"] and fps_values == sorted(fps_values, reverse=True):
            print(
                "  CS2 estimado: "
                + " | ".join(f"{p['label']} {p['low']}-{p['high']} fps" for p in known["presets"])
            )
            print(f"    peso {known['weight_label']} · avisos: {'; '.join(known['notes'])}")
        else:
            failures += 1
            print(f"  ERRO: estimativa conhecida inesperada: {known}")
        if not unknown_game["known"]:
            print(f"  jogo desconhecido: {unknown_game['message']}")
        else:
            failures += 1
            print("  ERRO: jogo desconhecido foi estimado sem peso")
        weighted = backend.estimate_game_fps("Jogo Inventado XYZ", None, mocked_power, weight=4)
        print(
            f"  desconhecido com peso 4: {weighted['presets'][0]['label']} "
            f"{weighted['presets'][0]['low']}-{weighted['presets'][0]['high']} fps"
        )
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nFPS real (PresentMon - nada é capturado no teste):")
    try:
        origin = backend.presentmon_status()
        print(
            "  PresentMon: "
            + (origin["path"] if origin["installed"] else f"não instalado ({origin['install_hint']})")
        )
        csv_mock = (
            "Application,ProcessID,MsBetweenPresents\n"
            "Game.exe,123,16.0\nGame.exe,123,16.0\nGame.exe,123,32.0\n"
        )
        parsed = backend.parse_presentmon_csv(csv_mock)
        if (
            parsed["ok"]
            and parsed["frames"] == 3
            and abs(parsed["avg_fps"] - 46.9) < 0.2
            and abs(parsed["low1_fps"] - 31.2) < 0.3
        ):
            print(
                f"  CSV mockado: média {parsed['avg_fps']} fps | 1% low {parsed['low1_fps']} fps | "
                f"máx {parsed['max_fps']} | {len(parsed['samples'])} amostra(s) por segundo"
            )
        else:
            failures += 1
            print(f"  ERRO: parser do CSV inesperado: {parsed}")
        empty = backend.parse_presentmon_csv("")
        if empty["ok"]:
            failures += 1
            print("  ERRO: CSV vazio foi aceito")
        else:
            print(f"  CSV vazio recusado: {empty['error']}")
        print(f"  captura aberta agora: {backend.game_fps_status()['running']}")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nAtualizações do app (comparação e parser mockado, sem rede):")
    try:
        cases = (
            ("2.5.4", "2.6.0", -1),
            ("2.6.0", "2.6.0", 0),
            ("2.6.1", "2.5.9", 1),
            ("v2.5.0", "v2.5.0", 0),
            ("2.10.0", "2.9.9", 1),
        )
        for current, latest, expected in cases:
            got = backend.compare_versions(current, latest)
            if got != expected:
                failures += 1
                print(f"  ERRO: {current} vs {latest} -> {got} (esperado {expected})")
            else:
                print(f"  {current} vs {latest} -> {got}")
        mocked_release = {
            "tag_name": "v2.6.0",
            "name": "Open 2.6.0",
            "published_at": "2026-12-20T10:00:00Z",
            "body": "Correções e melhorias",
            "html_url": "https://github.com/davsteam14re-code/openoptimizer/releases/tag/v2.6.0",
            "assets": [
                {
                    "name": "Open.exe",
                    "browser_download_url": "https://example.com/Open.exe",
                    "size": 22300000,
                }
            ],
        }
        release = backend.parse_release_response(mocked_release)
        if release["version"] == "2.6.0" and release["exe_asset"]["name"] == "Open.exe":
            print(f"  parser mockado: {release['tag']} | exe: {release['exe_asset']['name']}")
        else:
            failures += 1
            print(f"  ERRO: parser de release inesperado: {release}")
        refused = backend.install_update()
        if refused.get("ok") is False:
            print(f"  instalar fora do EXE recusado: {refused['message']}")
        else:
            failures += 1
            print("  ERRO: instalação automática deveria ser recusada rodando como script")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nJogos (Hydra Launcher, somente leitura):")
    try:
        hydra = backend.hydra_games()
        if hydra["found"]:
            print(f"  banco: {hydra['db_path']}")
            print(f"  jogos: {len(hydra['games'])}" + (f" | erro: {hydra['error']}" if hydra["error"] else ""))
            with_exe = [game for game in hydra["games"] if game["executable"]]
            print(f"  com executável conhecido: {len(with_exe)}")
            for game in hydra["games"][:3]:
                print(f"    {game['title'][:40]} ({game['shop']}) capa local: {'sim' if game['cover'] else 'não'}")
            if hydra["games"] and hydra["games"][0]["cover"]:
                cover = backend.hydra_cover(hydra["games"][0]["shop"], hydra["games"][0]["object_id"])
                print(f"  capa embutida: {'sim' if cover['found'] else 'não'}")
        else:
            print("  Hydra não encontrado nesta máquina (a página mostra estado vazio).")
        refused = backend.hydra_play(os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "explorer.exe"))
        if refused.get("ok"):
            failures += 1
            print("  ERRO: processo protegido foi iniciado!")
        else:
            print(f"  iniciar processo protegido recusado: {refused['message'][:80]}")
        print(f"  executável do Hydra: {backend.find_hydra_executable() or 'não encontrado'}")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nMelhoria (hardware desta máquina):")
    try:
        hardware = backend.hardware_inventory()
        cpu = hardware["cpu"]
        print(f"  CPU: {cpu['name'] or '–'} ({cpu['cores']}C/{cpu['threads']}T, {cpu['ghz']} GHz)")
        for gpu in hardware["gpus"][:2]:
            print(f"  GPU: {gpu['name']} ({'integrada' if gpu['integrated'] else 'dedicada'})")
        memory = hardware["memory"]
        print(
            f"  RAM: {backend.format_bytes(memory['total'])} · tipo {memory['type'] or '–'} · "
            f"{len(memory['modules'])} módulo(s)"
        )
        print(f"  Placa-mãe: {hardware['board'] or '–'}")
        system_disk = hardware["system_disk"]
        print(f"  Disco do sistema: {system_disk['media'] or 'desconhecido'} ({system_disk['health'] or '–'})")
        analysis = backend.analyze_upgrade(hardware)
        for issue in analysis["issues"]:
            print(f"  [{issue['severity']}] {issue['title']}")
        for recommendation in analysis["recommendations"]:
            print(
                f"  REC {recommendation['title']}: R$ {recommendation['price_low']}-"
                f"{recommendation['price_high']} (estimativa)"
            )
        print(f"  Sugestão de PC novo: {'sim' if analysis['new_pc']['needed'] else 'não'}")
        url = backend.store_search_url("kabum", "SSD NVMe 1TB")
        if not url.startswith("https://www.kabum.com.br/busca/"):
            raise RuntimeError(f"URL de busca inesperada: {url}")
        print(f"  busca KaBuM: {url}")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nBenchmark de CPU (1 s):")
    try:
        result = backend.cpu_benchmark(1.0)
        if result["single"] <= 0 or result["multi"] <= 0:
            raise RuntimeError("score inválido")
        print(
            f"  single {result['single']} ops/s | multi {result['multi']} ops/s "
            f"({result['speedup']}x com {result['workers']} processos)"
        )
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nStress e temperatura (sem iniciar carga):")
    try:
        status = backend.cpu_stress_status()
        temperature = backend.cpu_temperature()
        print(
            f"  stress rodando: {status['running']} | cpu {status['cpu_percent']:.1f}% | "
            f"ram {status['ram_percent']:.1f}%"
        )
        if temperature["available"]:
            print(f"  temperatura: {temperature['celsius']} °C")
        else:
            print(f"  sensor de temperatura indisponível ({temperature['error'][:60]})")
        print(f"  parada sem teste em andamento: {backend.cpu_stress_stop()['ok']}")
    except Exception as exc:
        failures += 1
        print(f"  ERRO: {exc}")

    print("\nAPI do dashboard:")
    try:
        api = API()
        data = api.dashboard()
        required = {
            "app",
            "cpu",
            "ram",
            "disks",
            "trash",
            "temp",
            "ping",
            "power",
            "thumbs",
            "score",
            "processes",
            "busy",
        }
        missing = required - set(data)
        if missing:
            raise RuntimeError(f"chaves ausentes: {sorted(missing)}")
        # As medições demoradas são atualizadas em segundo plano; aguarda um pouco.
        deadline = time.time() + 30
        while time.time() < deadline:
            trash = data["trash"] or {}
            temp = data["temp"] or {}
            ping = data["ping"] or {}
            power = data["power"] or {}
            thumbs = data["thumbs"] or {}
            score = data["score"] or {}
            if not any(item.get("pending") for item in (trash, temp, ping, power, thumbs, score)):
                break
            time.sleep(0.25)
            data = api.dashboard()
        trash = data["trash"] or {}
        temp = data["temp"] or {}
        ping = data["ping"] or {}
        score = data["score"] or {}
        print(
            f"  cpu {data['cpu']['percent']:.1f}% | ram {data['ram']['percent']:.1f}% | "
            f"discos {len(data['disks']['items'])} | processos {len(data['processes']['items'])}"
        )
        print(
            f"  pontuação {score.get('score')} ({score.get('grade')}) | "
            f"energia {data['power'].get('name')} | miniaturas {data['thumbs'].get('files')} arquivo(s)"
        )
        print(
            f"  lixeira {trash.get('bytes')} B | temporários {temp.get('bytes')} B | "
            f"ping {ping.get('ms')} ms | entradas de log {len(api.log())}"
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
def _maybe_autoconnect_mullvad(api: "API") -> None:
    """Conecta o Mullvad ao abrir o app SÓ se o usuário ativou o switch.

    Roda apenas no modo gráfico (o --selftest nunca chega aqui) e nunca
    conecta se o Mullvad não estiver instalado ou já estiver conectado.
    """
    try:
        if not backend.load_settings().get("mullvad_connect_on_start"):
            return
        status = backend.mullvad_status()
        if not status.get("installed") or status.get("connected") or status.get("connecting"):
            return
        result = backend.mullvad_connect()
        api._add_log("OK" if result.get("ok") else "AVISO", result.get("message", ""))
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    multiprocessing.freeze_support()  # necessário para o benchmark/stress no EXE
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
    window = webview.create_window(
        APP_NAME,
        str(index),
        js_api=api,
        width=1180,
        height=780,
        min_size=(960, 620),
        background_color="#0b0e14",
    )
    _WINDOW_REF["window"] = window
    threading.Thread(target=_maybe_autoconnect_mullvad, args=(api,), daemon=True).start()
    try:
        webview.start(debug="--debug" in args)
    except Exception as exc:
        print(f"ERRO ao abrir a janela do aplicativo: {exc}")
        traceback.print_exc()
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
