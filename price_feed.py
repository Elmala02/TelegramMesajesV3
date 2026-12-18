# price_feed.py
# Precios históricos gratis (sin clave) de Dukascopy para medir si una señal tocó TP o SL.
# Dukascopy bloquea por unos minutos si se le piden muchos archivos seguidos, así que:
#  - cada archivo se pide una sola vez y se guarda en memoria,
#  - las descargas van de una en una con pausa entre ellas,
#  - si responde 429 o se cae la conexión, se espera y se reintenta.
import asyncio
import logging
import lzma
import os
import struct
import time
from datetime import datetime, timedelta, timezone

import httpx

logger = logging.getLogger(__name__)

BASE_URL = "https://datafeed.dukascopy.com/datafeed"
# Twelve Data (fuente principal si existe la variable TWELVEDATA_API_KEY en Render). Dukascopy queda de respaldo.
TD_URL = "https://api.twelvedata.com/time_series"
TD_SYMBOLS = {"XAUUSD": "XAU/USD", "XAGUSD": "XAG/USD"}
POINT = {"XAUUSD": 1000.0, "XAGUSD": 1000.0}


class PriceUnavailable(Exception):
    """No se pudieron descargar los precios (Dukascopy bloqueó o no respondió)."""


class PriceFeed:
    MIN_GAP = 4.0          # segundos entre descargas
    RETRY_WAITS = (30, 90, 180, 300)  # esperas tras 429 / caída de conexión

    def __init__(self):
        self._day_cache = {}    # (symbol, 'YYYY-MM-DD') -> [(ts, o, h, l, c)]
        self._hour_cache = {}   # (symbol, 'YYYY-MM-DD HH') -> velas de 1 minuto de esa hora
        self._live_hour = {}    # hora en curso: (symbol, 'YYYY-MM-DD HH') -> (descargado_en, velas)
        self._tick_cache = {}   # últimas horas de ticks pedidas (para SL y TP en el mismo minuto)
        self._lock = asyncio.Lock()
        self._last_request = 0.0
        self._client = None
        self.td_key = os.getenv("TWELVEDATA_API_KEY", "").strip()
        self._td_last = 0.0
        self.source_name = "Twelve Data" if self.td_key else "Dukascopy"
        self._td_live = {}  # día en curso: (symbol, 'YYYY-MM-DD') -> (descargado_en, velas)

    # ---------- descarga ----------
    async def _get(self, path: str) -> bytes:
        """Descarga un archivo .bi5 respetando el ritmo. Devuelve b'' si no hay datos (fin de semana)."""
        async with self._lock:
            if self._client is None:
                self._client = httpx.AsyncClient(timeout=30, headers={"User-Agent": "Mozilla/5.0"})
            attempts = (0,) + self.RETRY_WAITS
            for i, wait in enumerate(attempts):
                if wait:
                    logger.warning(f"Precios: Dukascopy ocupado, reintento en {wait}s ({path})")
                    await asyncio.sleep(wait)
                gap = self.MIN_GAP - (time.time() - self._last_request)
                if gap > 0:
                    await asyncio.sleep(gap)
                self._last_request = time.time()
                try:
                    r = await self._client.get(f"{BASE_URL}/{path}")
                except Exception as e:
                    logger.warning(f"Precios: error de conexión ({type(e).__name__}) en {path}")
                    continue
                if r.status_code == 404:
                    return b""
                if r.status_code != 200:
                    continue
                if not r.content:
                    return b""
                try:
                    return lzma.decompress(r.content)
                except Exception:
                    # Respuesta que no es un archivo (p. ej. JSON de error): se trata como bloqueo
                    continue
            raise PriceUnavailable(path)

    @staticmethod
    def _day_path(symbol, day):
        return f"{symbol}/{day.year}/{day.month - 1:02d}/{day.day:02d}"

    async def _fetch_ticks(self, symbol, hour_dt):
        """Ticks (ts, bid, ask) de una hora UTC. Se guardan solo las últimas 8 horas pedidas (pesan mucho)."""
        key = (symbol, hour_dt.strftime("%Y-%m-%d %H"))
        hit = self._tick_cache.get(key)
        if hit and (hit[0] is None or time.time() - hit[0] < 120):
            return hit[1]
        raw = await self._get(f"{self._day_path(symbol, hour_dt)}/{hour_dt.hour:02d}h_ticks.bi5")
        base = hour_dt.replace(minute=0, second=0, microsecond=0).timestamp()
        p = POINT[symbol]
        ticks = []
        for i in range(len(raw) // 20):
            ms, ask, bid, _, _ = struct.unpack(">3i2f", raw[i * 20:(i + 1) * 20])
            ticks.append((base + ms / 1000.0, bid / p, ask / p))
        finished = hour_dt + timedelta(hours=1, minutes=5) < datetime.now(timezone.utc)
        self._tick_cache[key] = (None if finished else time.time(), ticks)
        while len(self._tick_cache) > 8:
            self._tick_cache.pop(next(iter(self._tick_cache)))
        return ticks

    async def _hour_candles(self, symbol, hour_dt):
        """Velas de 1 minuto de una hora UTC armadas con sus ticks (para el día en curso)."""
        key = (symbol, hour_dt.strftime("%Y-%m-%d %H"))
        if key in self._hour_cache:
            return self._hour_cache[key]
        # La hora en curso sigue creciendo: se reutiliza por 2 minutos para no pedirla una vez por cada señal
        live = self._live_hour.get(key)
        if live and time.time() - live[0] < 120:
            return live[1]
        candles = self._ticks_to_candles(await self._fetch_ticks(symbol, hour_dt))
        if hour_dt + timedelta(hours=1, minutes=5) < datetime.now(timezone.utc):
            self._hour_cache[key] = candles
            self._live_hour.pop(key, None)
        else:
            self._live_hour = {key: (time.time(), candles)}
        return candles

    async def _td_day(self, symbol, day):
        """Velas de 1 minuto de un día UTC desde Twelve Data (plan gratis: 8 consultas por minuto)."""
        key = (symbol, day.strftime("%Y-%m-%d"))
        live = self._td_live.get(key)
        if live and time.time() - live[0] < 120:
            return live[1]
        async with self._lock:
            if self._client is None:
                self._client = httpx.AsyncClient(timeout=30, headers={"User-Agent": "Mozilla/5.0"})
            params = {
                "symbol": TD_SYMBOLS[symbol], "interval": "1min", "timezone": "UTC", "order": "asc",
                "outputsize": 5000,
                "start_date": f"{key[1]} 00:00:00",
                "end_date": (day + timedelta(days=1)).strftime("%Y-%m-%d 00:00:00"),
            }
            for attempt in range(3):
                gap = 8.0 - (time.time() - self._td_last)
                if gap > 0:
                    await asyncio.sleep(gap)
                self._td_last = time.time()
                # La clave va en un encabezado, no en la URL, para que no quede escrita en los logs de Render
                r = await self._client.get(TD_URL, params=params, headers={"Authorization": f"apikey {self.td_key}"})
                data = r.json()
                if data.get("status") == "ok":
                    break
                code = data.get("code")
                msg = str(data.get("message", ""))
                if code == 400 and "no data" in msg.lower():
                    data = {"values": []}  # fin de semana o día sin mercado
                    break
                if code == 429 and attempt < 2:
                    logger.warning("Precios: Twelve Data pidió esperar (límite por minuto), reintento en 60s")
                    await asyncio.sleep(60)
                    continue
                raise RuntimeError(f"Twelve Data {code}: {msg[:120]}")
        candles = []
        for v in data.get("values", []):
            ts = datetime.strptime(v["datetime"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
            candles.append((ts, float(v["open"]), float(v["high"]), float(v["low"]), float(v["close"])))
        day_end = datetime(day.year, day.month, day.day, tzinfo=timezone.utc) + timedelta(days=1)
        if day_end + timedelta(minutes=10) < datetime.now(timezone.utc):
            self._day_cache[key] = candles
            self._td_live.pop(key, None)
        else:
            self._td_live = {key: (time.time(), candles)}
        return candles

    async def _day_candles(self, symbol, day):
        """Velas de 1 minuto de un día UTC. Primero Twelve Data; si no hay clave o falla, Dukascopy."""
        key = (symbol, day.strftime("%Y-%m-%d"))
        if key in self._day_cache:
            return self._day_cache[key]
        if self.td_key and symbol in TD_SYMBOLS and day <= datetime.now(timezone.utc).date():
            try:
                return await self._td_day(symbol, day)
            except Exception as e:
                logger.warning(f"Precios: Twelve Data falló ({e}); se usa Dukascopy")
                self.source_name = "Twelve Data y Dukascopy"
        now = datetime.now(timezone.utc)
        day_start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
        day_end = day_start + timedelta(days=1)
        if day_start > now:
            return []
        p = POINT[symbol]
        candles = []
        raw = b""
        if day_end + timedelta(hours=1) < now:
            raw = await self._get(f"{self._day_path(symbol, day)}/BID_candles_min_1.bi5")
        if raw:
            base = day_start.timestamp()
            for i in range(len(raw) // 24):
                sec, o, c, lo, hi, _ = struct.unpack(">5if", raw[i * 24:(i + 1) * 24])
                candles.append((base + sec, o / p, hi / p, lo / p, c / p))
        elif day_start.weekday() != 5:  # sábado no hay mercado
            hour = day_start
            while hour < min(day_end, now):
                candles.extend(await self._hour_candles(symbol, hour))
                hour += timedelta(hours=1)
        if day_end + timedelta(hours=1) < now and (raw or day_start.weekday() == 5):
            self._day_cache[key] = candles
            # Las horas de ese día ya no hacen falta
            for k in [k for k in self._hour_cache if k[0] == symbol and k[1].startswith(key[1])]:
                del self._hour_cache[k]
            # No guardar más de 60 días
            for k in sorted(k for k in self._day_cache if k[0] == symbol)[:-60]:
                del self._day_cache[k]
        return candles

    @staticmethod
    def _ticks_to_candles(ticks):
        out, cur = [], None
        for ts, bid, _ in ticks:
            m = int(ts // 60) * 60
            if cur is None or cur[0] != m:
                if cur:
                    out.append(tuple(cur))
                cur = [m, bid, bid, bid, bid]
            else:
                cur[2] = max(cur[2], bid)
                cur[3] = min(cur[3], bid)
                cur[4] = bid
        if cur:
            out.append(tuple(cur))
        return out

    # ---------- consultas ----------
    async def candles_between(self, symbol, start_ts, end_ts):
        """Velas de 1 minuto (ts, open, high, low, close) con inicio entre start_ts y end_ts."""
        start = datetime.fromtimestamp(start_ts, timezone.utc).date()
        end = datetime.fromtimestamp(end_ts, timezone.utc).date()
        out = []
        d = start
        while d <= end:
            for c in await self._day_candles(symbol, d):
                if start_ts <= c[0] < end_ts:
                    out.append(c)
            d += timedelta(days=1)
        return out

    async def preload(self, symbol, start_ts, end_ts, progress=None):
        """Baja de una vez todo lo que falte entre start_ts y end_ts, avisando el avance con progress(hechos, total, texto)."""
        now = datetime.now(timezone.utc)
        end = min(datetime.fromtimestamp(end_ts, timezone.utc), now)
        d = datetime.fromtimestamp(start_ts, timezone.utc).date()
        units = []
        if self.td_key and symbol in TD_SYMBOLS:
            # Con Twelve Data se baja un día entero por consulta
            while d <= end.date():
                if (symbol, d.strftime("%Y-%m-%d")) not in self._day_cache and d.weekday() != 5:
                    units.append(("day", d, "Hoy" if d == now.date() else f"Día {d.day}/{d.month}"))
                d += timedelta(days=1)
        while d <= end.date():
            day_start = datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
            day_end = day_start + timedelta(days=1)
            if (symbol, d.strftime("%Y-%m-%d")) in self._day_cache or day_start.weekday() == 5:
                pass
            elif day_end + timedelta(hours=1) < now:
                units.append(("day", d, f"Día {d.day}/{d.month}"))
            else:
                h = day_start
                while h < min(day_end, now):
                    if (symbol, h.strftime("%Y-%m-%d %H")) not in self._hour_cache:
                        units.append(("hour", h, f"Hoy {h.hour:02d}:00 UTC" if d == now.date() else f"{d.day}/{d.month} {h.hour:02d}:00 UTC"))
                    h += timedelta(hours=1)
            d += timedelta(days=1)
        for i, (kind, val, label) in enumerate(units):
            if progress:
                await progress(i, len(units), label)
            if kind == "day":
                await self._day_candles(symbol, val)
            else:
                await self._hour_candles(symbol, val)

    async def prefetch(self, symbol):
        """Descarga en segundo plano lo que falte de hoy y ayer para que el reporte salga rápido."""
        now = datetime.now(timezone.utc)
        for days_back in (1, 0):
            await self._day_candles(symbol, (now - timedelta(days=days_back)).date())

    async def price_at(self, symbol, ts):
        """Último precio de cierre antes de ts (busca hasta 3 días atrás por los fines de semana)."""
        for days in (1, 3):  # primero el último día; si está vacío (fin de semana), hasta 3 días
            candles = await self.candles_between(symbol, ts - days * 86400, ts)
            if candles:
                return candles[-1][4]
        return None

    async def ticks_in_minute(self, symbol, minute_ts):
        hour = datetime.fromtimestamp(minute_ts, timezone.utc).replace(minute=0, second=0, microsecond=0)
        ticks = await self._fetch_ticks(symbol, hour)
        return [t for t in ticks if minute_ts <= t[0] < minute_ts + 60]
