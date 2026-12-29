# config.py
# Configuración centralizada para el Replicador de Telegram

# Mapeo de Replicación (ID Origen -> Lista de {ID Destino, Topic ID, Prioridad, Nombre})
REPLICATION_MAP = {
    -1002148227049: [
        {"dest": -1003797962974, "topic": 2, "name": "GTS VIP", "priority": 1},
        {"dest": -1003425756296, "name": "SR SNIPER VIP👑", "priority": 1, "prefix": "SR SNIPER VIP👑"},
        {"dest": -1002490959467, "name": "SR SNIPER VIP👑 Nuevo (44's Clup Nuevo)", "priority": 1, "prefix": "SR SNIPER VIP👑", "schedule": {"days": [0, 1, 2, 3, 4, 5, 6], "start": "00:00", "end": "14:00", "timezone": "America/Bogota"}}
    ],
    -1002310215234: [
        {"dest": -1003797962974, "topic": 3, "name": "44's Clup", "priority": 2, "allow_media": True, "allow_video": False},
        # {"dest": -1003744952102, "name": "44's Clup (Espejo)", "priority": 2, "allow_media": True, "allow_video": False}, # Pausado temporalmente
        {"dest": -1003425756296, "name": "77 Club → Nuevo Grupo", "priority": 2, "allow_media": True, "allow_video": False, "prefix": "🏆 77 Club"},
        # {"dest": -1002490959467, "name": "77 Club a 44's Clup Nuevo", "priority": 2, "allow_media": True, "allow_video": False, "prefix": "🏆 77 Club", "schedule": {"days": [1, 3], "start": "00:00", "end": "14:00", "timezone": "America/Bogota"}} # Pausado temporalmente
    ],
    -1002108856565: [
        {"dest": -1003797962974, "topic": 4, "name": "Gold Trader Sunny", "priority": 3},
        {"dest": -1003425756296, "name": "Sr Sniper → Nuevo Grupo", "priority": 3, "prefix": "🎯 Sr Sniper"},
        {"dest": -1002490959467, "name": "Sr Sniper a 44's Clup Nuevo", "priority": 3, "prefix": "🎯 Sr Sniper", "schedule": {"days": [0, 1, 2, 3, 4, 5, 6], "start": "00:00", "end": "14:00", "timezone": "America/Bogota"}}
    ],
    -1003737486306: [
        {"dest": -1003425756296, "name": "PRUEBA", "priority": 10, "allow_media": True, "prefix": "🧪 PRUEBA"}
    ],
    -1003020297428: [
        {"dest": -1003827068341, "name": "fXKINGS", "priority": 5, "allow_media": True}
    ],
    -1002193953987: [
        # {"dest": -1003702802171, "topic": 3, "name": "MRGOOD VIP", "priority": 1, "allow_media": True} # Pausado temporalmente
    ],
    -1002133761864: [
        # {"dest": -1003702802171, "topic": 2, "name": "MRGOOD", "priority": 2} # Pausado temporalmente
    ],
    -1002455597797: [
        # SEZIR CAPITAL: solo imágenes (sin videos, audios, stickers ni archivos), y solo si son de trading y sin rostros
        {
            "dest": -1004438757585,
            "name": "Sezir Capital",
            "priority": 1,
            "allow_media": True,
            "images_only": True,
            "trading_images_only": True,
            "enable_face_detection": True,
            "use_gemini": True
        }
    ],
    "@aura_capital1": [
        {"dest": -1004367708066, "name": "Aura Capital", "priority": 1, "allow_media": True, "use_gemini": True}
    ],
    -1003928036121: [
        {"dest": -1004308389038, "name": "Grupo 3928036121", "priority": 1, "allow_media": True, "use_gemini": True}
    ],
    -1003992671981: [
        # {"dest": -1003797962974, "topic": 9585, "name": "Mr Golden", "priority": 1, "allow_media": True}, # Pausado: BALANCE ÉLITE / MIZAN PRIME TRADERS (-1001484000474) es ahora el nuevo Mr Golden
        # {"dest": -1004351918395, "name": "NASR", "priority": 1, "allow_media": True} # Destino anterior pausado
    ],
    # NeuralTrade nuevo: bot Zenith33 (ID 8846171549). Se pide el panel con /signal y se actualiza con "ACTUALIZAR".
    # Solo se envía con "Estado de Entrada" en 🟢 y Confianza de 70% o más. Se quita el nombre Zenith33 y "Control en Vivo".
    8846171549: [
        {
            "dest": -1004454156723,
            "name": "NeuralTrade (Zenith33)",
            "priority": 1,
            "allow_media": False,
            "edit_as_new": True,
            "timeframe_cycle": True,
            "panel_command": "/signal",
            "refresh_button_text": "ACTUALIZAR",
            "require_green_indicator": True,
            "min_direction_confidence": 70,
            "target_asset_button": "XAUUSD",
            "header": "👑 **CLUB 10M | SEÑAL VIP** 👑",
            "zenith_format": True,
            "no_translate": True,
            "skip_promo_filters": True,
            "incoming_only": True
        }
    ],
    # NeuralTrade anterior (@NeuralTradeML_Bot): dejó de responder, reemplazado por Zenith33
    # "@NeuralTradeML_Bot": [
    #     {
    #         "dest": -1004454156723,
    #         "name": "NeuralTradeML",
    #         "priority": 1,
    #         "allow_media": False,
    #         "edit_as_new": True,
    #         "timeframe_cycle": True,
    #         "refresh_button_text": "REFRESH",
    #         "require_green_indicator": True,
    #         "min_direction_confidence": 70,
    #         "target_asset_button": "XAUUSD",
    #         "header": "👑 **CLUB 10M | SEÑAL VIP** 👑",
    #         "skip_promo_filters": True,
    #         "incoming_only": True
    #     }
    # ],
    -1001754381715: [
        {"dest": -1003706226109, "name": "Gold Trigger", "priority": 1, "allow_media": False}
    ],
    -1001610937993: [
        {"dest": -1004393262504, "name": "NEBULA LUX", "priority": 1, "allow_media": False}
    ],
    -1001948580252: [
        {"dest": -1004278563406, "name": "SILVER VIP", "priority": 1, "allow_media": True}
    ],
    # NOTA: BALANCE ÉLITE (MIZAN PRIME TRADERS) es ahora el nuevo Mr Golden
    -1001484000474: [
        {"dest": -1003797962974, "topic": 9585, "name": "Mr Golden (Balance es ahora el nuevo Mr Golden)", "priority": 1, "allow_media": False},
        # {"dest": -1004457486115, "name": "BALANCE ÉLITE ⚖️👑", "priority": 1, "allow_media": False} # Pausado: Balance es ahora el nuevo Mr Golden
    ],
    # DESCARTADO (dormido): MAK MASTERPIECE TRADERS es malo, tira por lo menos de 2 a 3 SL por semana.
    # -1002096377970: [
    #     {"dest": -1005635704425, "name": "MASTER TRADE⚡", "priority": 1, "allow_media": True}
    # ],
    # DESCARTADO (dormido): XAUUSD es malo, tira por lo menos de 2 a 3 SL por semana.
    # -1002851894907: [
    #     {"dest": -1005760224527, "name": "GOLD VAULT 🏦🟡", "priority": 1, "allow_media": True}
    # ],
    -1003311896622: [
        {"dest": -1005791596852, "name": "NITRO FX 🔥📈", "priority": 1, "allow_media": False}
    ],
    -1001848807486: [
        {"dest": -1006063220121, "name": "V8 GOLD 🏎️💨", "priority": 1, "allow_media": True, "allow_video": False}
    ],
    -1002034822451: [
        {"dest": -1005947270559, "name": "VIP SYNDICATE 🦅⚡", "priority": 1, "allow_media": False}
    ],
    -1002385852838: [
        {
            "dest": -1003797962974,  # Antes OMEGA GOLD (-1005741066435)
            "topic": 4423,  # Tema de MR GOOD LUCK (web.telegram.org/a/#-1003797962974_4423)
            "name": "MR GOOD LUCK 🍀",
            "priority": 1,
            "allow_media": True,
            "allow_video": False,
            "allow_audio": False,  # Sin notas de voz ni audios
            "enable_face_detection": True,  # No filtrar rostros: mantener esta línea si las señales se mudan a otro grupo
            "source_topic": 8,  # Tema "Mcgarry and Gunter VIP" (web.telegram.org/a/#-1002385852838_8)
            "source_topic_name": "Mcgarry and Gunter VIP"
        }
    ],
    # TRADING CENTRAL FX -> IRON TRADE CENTRAL (imágenes sí, videos no, con filtro de rostros)
    -1002439412709: [
        {
            "dest": -1005709954221,
            "name": "IRON TRADE CENTRAL 🛡️🔥",
            "priority": 1,
            "allow_media": True,
            "allow_video": False,
            "enable_face_detection": True  # No filtrar rostros: mantener esta línea si las señales se mudan a otro grupo
        }
    ]
}

# Reporte de resultados (qué grupos tocaron TP y cuáles SL), al grupo privado "📊 Reporte Bot"
# Hora de Colombia. weekly_day: 6 = domingo (ese día además sale el resumen de la semana)
REPORT_CONFIG = {
    "chat_id": -1005866975798,
    "daily_time": "23:00",
    "weekly_day": 6,
    "timezone": "America/Bogota"
}

# Configuración de Filtros
PROMO_TRIGGERS = [
    "promo", "promoción", "promocion", "canal", "únete", 
    "link", "publicidad", "siguenos", "síguenos", "contact", 
    "@", "vip", "t.me/", "http", "www.", "join", "bonus", 
    "discount", "oferta", "premium", "free trial", "subscribe",
    "member", "lifetime", "payment", "binance", "bybit", 
    "registration", "account", "broker", "invest", "profit share",
    "billetera", "pagos", "participantes", "wallet", "wallets",
    "vip open", "cupo", "cupos", "slot", "slots", "tragamonedas",
    "pool", "pools", "poll", "polls",
    "servicio", "servicios", "servisio", "servisios",
    "administración", "administracion", "administrar", "administrador",
    "cuenta", "cuentas",
    "miembro", "miembros", "membresía", "membresia", "members", "membership",
    "service", "services", "administration", "accounts"
]

