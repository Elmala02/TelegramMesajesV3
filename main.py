import os
import asyncio
import logging
import sys
from telethon import TelegramClient
from telethon.sessions import StringSession
from dotenv import load_dotenv
from replicator import TelegramReplicator
from config import REPLICATION_MAP
import message_cache

# --- CONFIGURACIÓN DE LOGGING ---
# Forzar encoding UTF-8 para evitar UnicodeEncodeError en Windows
if sys.platform == "win32":
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8')

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(sys.stdout)
    ]
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logger = logging.getLogger("MainBot")

load_dotenv()

API_ID = os.getenv('API_ID')
API_HASH = os.getenv('API_HASH')
SESSION_STRING = os.getenv('SESSION_STRING')

async def main():
    if not API_ID or not API_HASH or not SESSION_STRING:
        logger.error("Error: Credenciales incompletas (API_ID, API_HASH o SESSION_STRING) en el archivo .env")
        return

    logger.info("--- Iniciando Sistema Multi-Source CLUB 10M ---")
    logger.info(f"Configuraciones Cargadas: {len(REPLICATION_MAP)}")
    for sid, configs in REPLICATION_MAP.items():
        if not isinstance(configs, list): configs = [configs]
        for cfg in configs:
            logger.info(f" - Origen: {cfg['name']} ({sid}) -> Destino: {cfg['dest']} (Topic: {cfg.get('topic', 'N/A')})")
    
    try:
        logger.info("Conectando con Telegram...")
        client = TelegramClient(StringSession(SESSION_STRING), int(API_ID), API_HASH)
        await client.start()
        logger.info("Sesión iniciada con éxito.")
        
        # Resolver explícitamente entidades de origen y destino del REPLICATION_MAP
        logger.info("Resolviendo entidades de origen y destino del REPLICATION_MAP...")
        from telethon.utils import get_peer_id
        from telethon.tl.functions.messages import GetForumTopicsRequest

        dialogs_loaded = False

        async def resolve_entity_with_candidates(raw_val):
            nonlocal dialogs_loaded
            candidates = [raw_val]
            if isinstance(raw_val, int) and raw_val < 0:
                s_abs = str(abs(raw_val))
                if s_abs.startswith("100") and len(s_abs) > 10:
                    candidates.append(-int(s_abs[3:]))
                else:
                    candidates.append(int(f"-100{s_abs}"))

            for attempt_load in range(2):
                for cand in candidates:
                    try:
                        ent = await client.get_entity(cand)
                        return ent, get_peer_id(ent), candidates
                    except Exception:
                        continue
                if attempt_load == 0 and not dialogs_loaded:
                    try:
                        await client.get_dialogs(limit=None)
                        dialogs_loaded = True
                    except Exception:
                        break
            return None, raw_val, candidates

        resolved_replication_map = {}
        for source_key, configs in REPLICATION_MAP.items():
            cfg_list = configs if isinstance(configs, list) else [configs]
            source_entity, resolved_source_id, src_cands = await resolve_entity_with_candidates(source_key)
            if source_entity:
                title = getattr(source_entity, 'title', None) or getattr(source_entity, 'username', str(source_key))
                logger.info(f"  ✓ Origen resuelto: {source_key} -> {resolved_source_id} ('{title}')")
            else:
                logger.warning(f"  ✗ No se pudo resolver entidad origen {source_key} (probados: {src_cands})")

            resolved_cfgs = []
            for cfg in cfg_list:
                cfg_copy = dict(cfg)
                dest_val = cfg_copy.get('dest')
                dest_entity, resolved_dest_id, dest_cands = await resolve_entity_with_candidates(dest_val)
                if dest_entity:
                    cfg_copy['dest'] = resolved_dest_id
                    title = getattr(dest_entity, 'title', None) or getattr(dest_entity, 'username', str(dest_val))
                    logger.info(f"  ✓ Destino resuelto: {dest_val} -> {resolved_dest_id} ('{title}')")
                else:
                    logger.warning(f"  ✗ No se pudo resolver entidad destino {dest_val} (probados: {dest_cands})")

                # Resolver ID de tema de origen (source_topic_name -> source_topic) si es un foro
                topic_name = cfg_copy.get('source_topic_name')
                if topic_name and cfg_copy.get('source_topic') is None and source_entity:
                    try:
                        topics_res = await client(GetForumTopicsRequest(
                            peer=source_entity,
                            offset_date=None,
                            offset_id=0,
                            offset_topic=0,
                            limit=100,
                            q=topic_name
                        ))
                        topics = getattr(topics_res, 'topics', []) or []
                        target_lower = topic_name.strip().lower()
                        matched = next((t for t in topics if (getattr(t, 'title', '') or '').strip().lower() == target_lower), None)
                        if not matched:
                            matched = next((t for t in topics if target_lower in (getattr(t, 'title', '') or '').strip().lower()), None)
                        if matched:
                            cfg_copy['source_topic'] = matched.id
                            logger.info(f"  ✓ Tema de foro resuelto en {resolved_source_id}: '{matched.title}' -> topic_id={matched.id}")
                        else:
                            avail = [getattr(t, 'title', str(getattr(t, 'id', ''))) for t in topics]
                            logger.warning(f"  ✗ No se encontró el tema '{topic_name}' en {resolved_source_id}. Temas vistos: {avail}")
                    except Exception as e_topic:
                        logger.warning(f"  ✗ Error resolviendo tema '{topic_name}' en {resolved_source_id}: {e_topic}")

                resolved_cfgs.append(cfg_copy)

            resolved_replication_map[resolved_source_id] = resolved_cfgs
            if resolved_source_id != source_key:
                resolved_replication_map[source_key] = resolved_cfgs
        
        logger.info("Resolución de entidades completada.")
        
        # Inicializar Cache de Ediciones
        message_cache.load_cache()
        asyncio.create_task(message_cache.cache_cleaner_loop())
        logger.info("Caché de mensajes y loop de limpieza (600s) iniciados.")
        
        replicator = TelegramReplicator(client, resolved_replication_map)
        logger.info("Replicador inicializado. Escuchando nuevos mensajes...")
        await replicator.start()
        
    except Exception as e:
        logger.error(f"Error fatal durante la ejecución: {e}")

if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Servicio detenido por el usuario.")
    except Exception as e:
        logger.critical(f"Error inesperado en el punto de entrada: {e}")
