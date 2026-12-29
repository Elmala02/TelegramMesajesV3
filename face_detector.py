import cv2
import os
import re
import logging
import httpx
import gemini_models
import base64

logger = logging.getLogger(__name__)

# Cargar clasificadores en cascada de OpenCV para detección frontal y de perfil
try:
    frontal_cascade_path = cv2.data.haarcascades + 'haarcascade_frontalface_default.xml'
    profile_cascade_path = cv2.data.haarcascades + 'haarcascade_profileface.xml'
    
    face_cascade = cv2.CascadeClassifier(frontal_cascade_path)
    profile_cascade = cv2.CascadeClassifier(profile_cascade_path)
except Exception as e:
    logger.error(f"Error cargando clasificadores de rostro de OpenCV: {e}")
    face_cascade = None
    profile_cascade = None

def detect_face_opencv(ruta_imagen: str):
    """
    Detecta rostros humanos en la imagen usando OpenCV (frontal y perfil).
    Devuelve True/False, o None si no se pudo revisar.
    """
    if not os.path.exists(ruta_imagen) or face_cascade is None or face_cascade.empty():
        return None

    try:
        img = cv2.imread(ruta_imagen)
        if img is None:
            return None

        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        gray = cv2.equalizeHist(gray)

        # Detección frontal
        if face_cascade and not face_cascade.empty():
            faces = face_cascade.detectMultiScale(
                gray, 
                scaleFactor=1.1, 
                minNeighbors=5, 
                minSize=(40, 40)
            )
            if len(faces) > 0:
                logger.info(f"Rostro humano detectado por OpenCV (Frontal): {len(faces)} rostro(s).")
                return True

        # Detección perfil
        if profile_cascade and not profile_cascade.empty():
            profiles = profile_cascade.detectMultiScale(
                gray, 
                scaleFactor=1.1, 
                minNeighbors=5, 
                minSize=(40, 40)
            )
            if len(profiles) > 0:
                logger.info(f"Rostro humano detectado por OpenCV (Perfil): {len(profiles)} rostro(s).")
                return True

    except Exception as e:
        logger.error(f"Excepción en detección OpenCV de rostros en {ruta_imagen}: {e}")
        return None

    return False

PROMPT_ROSTRO = (
    "¿Esta imagen contiene el rostro, cara o cabeza de una persona humana? "
    "Responde ÚNICAMENTE con 'SI' o 'NO'."
)

PROMPT_TRADING = (
    "¿El contenido principal de esta imagen es de trading o mercados financieros? "
    "Cuenta como SI: gráficos de precios o velas, capturas de MetaTrader, TradingView o un broker, operaciones "
    "abiertas o cerradas, ganancias, pips o resultados, señales con entrada, SL o TP, análisis de mercado, "
    "calendario económico o noticias financieras. "
    "Cuenta como NO: fotos de personas, paisajes, comida, carros, viajes o lujos, memes, frases motivacionales o "
    "religiosas, saludos, felicitaciones, sorteos y publicidad o promociones. "
    "Responde ÚNICAMENTE con 'SI' o 'NO'."
)

async def detect_face_gemini(ruta_imagen: str, gemini_key: str):
    """
    Usa la API de Google Gemini Vision para detectar si hay caras/rostros humanos en la imagen.
    Devuelve True/False, o None si ningún modelo dio una respuesta clara.
    """
    return await preguntar_gemini(ruta_imagen, gemini_key, PROMPT_ROSTRO, "Rostro humano detectado en la imagen")

async def es_imagen_trading_async(ruta_imagen: str, gemini_key: str = None):
    """Verifica con Gemini Vision si la imagen es de trading. Devuelve True/False, o None si no se pudo revisar."""
    return await preguntar_gemini(ruta_imagen, gemini_key, PROMPT_TRADING, "La imagen es de trading")

async def preguntar_gemini(ruta_imagen: str, gemini_key: str, prompt: str, log_si: str):
    """Hace una pregunta de SI/NO sobre la imagen. Devuelve True/False, o None si ningún modelo respondió claro."""
    if not gemini_key or not os.path.exists(ruta_imagen):
        return None

    try:
        with open(ruta_imagen, "rb") as f:
            image_bytes = f.read()
            image_b64 = base64.b64encode(image_bytes).decode("utf-8")

        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": prompt},
                        {
                            "inline_data": {
                                "mime_type": "image/jpeg",
                                "data": image_b64
                            }
                        }
                    ]
                }
            ],
            "generationConfig": {
                "temperature": 0.0,
                "maxOutputTokens": 1024  # Los modelos que "piensan" gastan tokens antes de responder SI/NO
            }
        }

        async with httpx.AsyncClient(timeout=10.0) as client:
            models_to_try = await gemini_models.get_models(client, gemini_key)
            for model in models_to_try[:4]:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
                try:
                    resp = await client.post(url, headers={"x-goog-api-key": gemini_key}, json=payload)
                    if resp.status_code == 200:
                        data = resp.json()
                        candidates = data.get('candidates', [])
                        if candidates and 'content' in candidates[0] and 'parts' in candidates[0]['content']:
                            text_res = candidates[0]['content']['parts'][0].get('text', '').strip().upper()
                            if re.match(r'\W*(SI|SÍ|YES)\b', text_res):
                                logger.info(f"Gemini IA Visión ({model}): {log_si}.")
                                return True
                            if re.match(r'\W*NO\b', text_res):
                                return False
                    logger.warning(f"Gemini Visión '{model}' sin respuesta clara (status {resp.status_code}). Probando otro modelo...")
                except Exception as e_mod:
                    logger.warning(f"Excepción revisando la imagen con Gemini modelo '{model}': {e_mod}")
    except Exception as e:
        logger.warning(f"Excepción en la revisión de imagen con Gemini IA Visión: {e}")

    return None

async def tiene_rostro_async(ruta_imagen: str, gemini_key: str = None):
    """
    Verifica si la imagen contiene un rostro humano. Devuelve True/False, o None si no se pudo revisar.
    Decide Gemini Vision; OpenCV solo actúa si Gemini no responde, porque a veces confunde gráficos con rostros.
    """
    resultado = await detect_face_gemini(ruta_imagen, gemini_key)
    if resultado is None:
        logger.warning("Rostros: Gemini no respondió, se revisa la imagen con OpenCV.")
        resultado = detect_face_opencv(ruta_imagen)
    return resultado

def tiene_rostro(ruta_imagen: str) -> bool:
    """Versión síncrona usando OpenCV local."""
    return bool(detect_face_opencv(ruta_imagen))
