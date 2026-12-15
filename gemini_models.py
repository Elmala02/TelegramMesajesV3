"""Descubre qué modelos de Gemini están disponibles para la clave configurada.

Google retira modelos con frecuencia (ej. gemini-2.0-flash, gemini-2.5-flash para claves nuevas),
así que en lugar de depender de una lista fija se consulta ListModels y se guarda el resultado
en memoria durante unas horas.
"""
import os
import re
import time
import logging

import httpx

logger = logging.getLogger(__name__)

API_BASE = "https://generativelanguage.googleapis.com/v1beta"
CACHE_TTL = 6 * 3600  # 6 horas

# Lista de respaldo si ListModels falla (nombres sugeridos por la propia API en sus errores 404)
FALLBACK_MODELS = ["gemini-3.8-flash", "gemini-3.5-flash-lite"]

# Variantes que no sirven para traducir texto ni analizar imágenes
_EXCLUDED_TOKENS = ("tts", "image-generation", "audio", "live", "embedding", "native", "computer-use", "robotics")

_cache = {"models": None, "ts": 0.0}


def _version_key(name: str):
    """Ordena: versión más alta primero, 'flash' antes que 'flash-lite', estables antes que preview/exp."""
    m = re.search(r"gemini-(\d+(?:\.\d+)?)", name)
    version = float(m.group(1)) if m else 0.0
    is_lite = "lite" in name
    is_unstable = "preview" in name or "exp" in name
    return (-version, is_lite, is_unstable, name)


async def _list_flash_models(client: httpx.AsyncClient, api_key: str) -> list:
    models = []
    page_token = None
    for _ in range(5):
        params = {"pageSize": 100}
        if page_token:
            params["pageToken"] = page_token
        resp = await client.get(f"{API_BASE}/models", params=params, headers={"x-goog-api-key": api_key})
        if resp.status_code != 200:
            logger.warning(f"Gemini ListModels devolvió status {resp.status_code}.")
            break
        data = resp.json()
        for mdl in data.get("models", []):
            name = (mdl.get("name") or "").replace("models/", "")
            methods = mdl.get("supportedGenerationMethods") or []
            if "generateContent" not in methods:
                continue
            if "flash" not in name or any(tok in name for tok in _EXCLUDED_TOKENS):
                continue
            models.append(name)
        page_token = data.get("nextPageToken")
        if not page_token:
            break
    return sorted(set(models), key=_version_key)


async def get_models(client: httpx.AsyncClient, api_key: str) -> list:
    """Devuelve la lista ordenada de modelos a intentar (GEMINI_MODEL primero si está definido)."""
    now = time.time()
    if _cache["models"] is None or now - _cache["ts"] > CACHE_TTL:
        try:
            discovered = await _list_flash_models(client, api_key)
        except Exception as e:
            logger.warning(f"Gemini: no se pudo consultar ListModels: {e}")
            discovered = []
        if discovered:
            logger.info(f"Gemini: modelos disponibles detectados: {discovered[:5]}")
            _cache["models"] = discovered
            _cache["ts"] = now
        else:
            # No se cachea el respaldo, para volver a intentar ListModels en la próxima llamada
            discovered = list(FALLBACK_MODELS)
    else:
        discovered = _cache["models"]

    env_model = (os.getenv("GEMINI_MODEL") or "").strip()
    ordered = ([env_model] if env_model else []) + discovered
    seen = set()
    return [m for m in ordered if not (m in seen or seen.add(m))]


def invalidate():
    """Fuerza a volver a consultar ListModels (ej. tras un 404 de todos los modelos)."""
    _cache["models"] = None
    _cache["ts"] = 0.0
