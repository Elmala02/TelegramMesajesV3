import json
import time
import os
import asyncio
import logging

# Configurar logging para este módulo
logger = logging.getLogger(__name__)

CACHE_FILE = "messages_cache.json"
EXPIRATION_TIME = 600  # 10 minutos (600 segundos)
CLEANUP_INTERVAL = 60  # 60 segundos

# El cache almacena: { "source_chat_id:original_msg_id": [ {"replicated_id": id, "chat_id": id, "timestamp": ts, ...}, ... ] }
# La clave incluye el chat de origen porque Telegram repite los IDs de mensaje entre canales distintos.
_cache = {}


def _make_key(source_chat_id, original_id):
    return f"{int(source_chat_id)}:{int(original_id)}"


def load_cache():
    """Carga el cache desde el archivo JSON si existe."""
    global _cache
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r", encoding='utf-8') as f:
                data = json.load(f)
                # Descartar entradas del formato antiguo (clave solo con el ID, sin chat de origen)
                _cache = {k: v for k, v in data.items() if ":" in str(k)}
                logger.info(f"💾 Cache cargado desde JSON: {len(_cache)} mensajes registrados.")
        except Exception as e:
            logger.error(f"❌ Error al cargar messages_cache.json: {e}")
            _cache = {}
    else:
        logger.info("ℹ️ No se encontró messages_cache.json, iniciando cache vacío.")
        _cache = {}


def save_cache():
    """Guarda el estado actual del cache en el archivo JSON."""
    try:
        with open(CACHE_FILE, "w", encoding='utf-8') as f:
            json.dump(_cache, f)
    except Exception as e:
        logger.error(f"❌ Error al guardar cache en JSON: {e}")


def add_message(source_chat_id, original_id, replicated_msg_obj, prefix="", sent_text="", header="", skip_promo_filters=False, source_text=""):
    """
    Agrega un mapeo de mensaje replicado al cache.
    source_chat_id es el chat de origen del mensaje original.
    replicated_msg_obj es el objeto mensaje devuelto por client.send_message.
    prefix es el texto de cabecera del canal origen (ej: '🏆 77 Club'), que se
    preserva intacto al editar el mensaje replicado.
    sent_text es el texto COMPLETO que fue enviado (incluyendo prefijo). Se usa
    para comparar en ediciones y evitar editar si el texto no cambió realmente.
    header y skip_promo_filters se guardan para que la edición respete la
    configuración del destino.
    source_text es el texto ORIGINAL (sin traducir). Permite detectar las falsas
    ediciones que Telegram emite por reacciones o vistas previas de enlaces.
    """
    key = _make_key(source_chat_id, original_id)
    _cache.setdefault(key, []).append({
        "replicated_id": int(replicated_msg_obj.id),
        "chat_id": int(replicated_msg_obj.chat_id),
        "timestamp": time.time(),
        "prefix": prefix,
        "sent_text": sent_text,
        "header": header or "",
        "skip_promo_filters": bool(skip_promo_filters),
        "source_text": source_text or "",
    })
    # Nota: No guardamos el JSON aquí para mantener eficiencia.


def get_message(source_chat_id, original_id):
    """Retorna la lista de mapeos para un mensaje original de un chat de origen, si existe en cache."""
    return _cache.get(_make_key(source_chat_id, original_id))


def recent_ids_for(source_chat_id):
    """IDs de los mensajes de este chat de origen que siguen en el cache (enviados hace menos de 10 min)."""
    prefix = f"{int(source_chat_id)}:"
    return [int(k.split(":", 1)[1]) for k in list(_cache.keys()) if k.startswith(prefix)]


def clean_cache():
    """Limpia los mensajes que han superado el tiempo de expiración."""
    global _cache
    now = time.time()
    initial_count = len(_cache)

    new_cache = {}
    for key, mappings in _cache.items():
        valid_mappings = [m for m in mappings if now - m["timestamp"] < EXPIRATION_TIME]
        if valid_mappings:
            new_cache[key] = valid_mappings

    _cache = new_cache

    if initial_count != len(_cache):
        logger.info(f"🧹 Limpieza de cache completada. {initial_count - len(_cache)} entradas eliminadas.")
        save_cache()


async def cache_cleaner_loop():
    """Bucle asíncrono que ejecuta la limpieza periódica cada minuto."""
    logger.info("🕒 Proceso de limpieza automática de cache iniciado.")
    while True:
        try:
            await asyncio.sleep(CLEANUP_INTERVAL)
            clean_cache()
        except asyncio.CancelledError:
            save_cache()
            break
        except Exception as e:
            logger.error(f"❌ Error en cache_cleaner_loop: {e}")
