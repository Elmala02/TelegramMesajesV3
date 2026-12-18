# signal_report.py
# Reporte de resultados: qué señales de cada grupo origen tocaron TP y cuáles SL.
# No guarda nada en disco (Render borra el disco en cada deploy): cada reporte vuelve a leer
# el historial de los grupos origen en Telegram y compara cada señal con el precio real del oro.
import asyncio
import html
import logging
import re
import time
from datetime import datetime, timedelta, timezone

import pytz

from price_feed import PriceFeed, PriceUnavailable

logger = logging.getLogger(__name__)

MONTHS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
WEEKDAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
HORIZON = 5 * 86400        # una señal sin TP ni SL después de 5 días queda como abierta
SYMBOL_BAND = 0.08         # SL/TP deben estar a menos del 8% del precio del activo
MAX_MSGS_PER_SOURCE = 4000
MAX_RANGE_DAYS = 62

NUM = r'(\d{1,6}(?:\.\d+)?)'
SL_RE = re.compile(r'(?:\bSL\b|\bS/L\b|STOP\s*-?\s*LOSS|STOPLOSS)\s*(?:\d(?!\d))?[^\d\n]{0,12}?' + NUM)
TP_RE = re.compile(r'(?:\bTP|\bT/P|TAKE\s*-?\s*PROFIT|\bTARGET)\s*(?:\d(?!\d))?[^\d\n]{0,12}?'
                   r'(\d{1,6}(?:\.\d+)?(?:\s*[/,|\-–]\s*\d{1,6}(?:\.\d+)?)*)')
DIR_RE = re.compile(r'\b(BUY|COMPRA|COMPRAR|LONG|SELL|VENTA|VENDER|SHORT)\b')
# Mensajes de seguimiento ("mover SL", "TP1 hit +40 pips", "cerrar") que no son señales nuevas
UPDATE_RE = re.compile(r'\bMOVE\b|\bMOV(?:ER|EMOS|E)\b|MUEVE|BREAK\s*-?\s*EVEN|\bBE\b|\bCLOSE|\bCERRA|\bHIT\b|ALCANZAD|'
                       r'\bSECURE|\bPARTIAL|\bRUNNING\b|\bPIPS\b|\bBOOK\b|ASEGURA')
PENDING_RE = re.compile(r'\b(?:BUY|SELL|COMPRA|VENTA)\s*(?:LIMIT|STOP)\b|\bPENDIENTE\b|\bPENDING\b')
LEVEL_LINE_RE = re.compile(r'\bTP|\bT/P|TAKE\s*-?\s*PROFIT|\bTARGET|\bSL\b|\bS/L\b|STOP\s*-?\s*LOSS|STOPLOSS')


def parse_signal_text(text):
    """Saca dirección, SL, TPs y posibles precios de entrada de una señal. None si no parece señal."""
    if not text:
        return None
    t = text.upper().replace("–", "-").replace("—", "-")
    t = re.sub(r'(\d),(\d{3})(?!\d)', r'\1\2', t)        # 3,650.5 -> 3650.5
    t = re.sub(r'(\d),(\d{1,2})(?!\d)', r'\1.\2', t)     # 3650,5 -> 3650.5
    m = DIR_RE.search(t)
    direction = None
    if m:
        direction = "BUY" if m.group(1) in ("BUY", "COMPRA", "COMPRAR", "LONG") else "SELL"

    sl = None
    m_sl = SL_RE.search(t)
    if m_sl:
        sl = float(m_sl.group(1))

    tps = []
    for m_tp in TP_RE.finditer(t):
        for part in re.split(r'[/,|\-]', m_tp.group(1)):
            part = part.strip()
            if part:
                try:
                    tps.append(float(part))
                except ValueError:
                    pass

    if sl is None and not tps:
        return None
    if direction is None:
        # Sin BUY/SELL escrito: se deduce de los niveles (TP por encima del SL = compra)
        if sl is None or not tps or tps[0] == sl:
            return None
        direction = "BUY" if tps[0] > sl else "SELL"

    entries = []
    for line in t.split("\n"):
        if LEVEL_LINE_RE.search(line):
            continue
        for n in re.findall(r'(?<![\d.])(\d{2,6}(?:\.\d+)?)(?![\d.])', line):
            entries.append(float(n))
    if UPDATE_RE.search(t) and (not m or not entries):
        return None
    return {
        "direction": direction,
        "sl": sl,
        "tps": tps,
        "entries": entries,
        "pending": bool(PENDING_RE.search(t)),
    }


class SignalReporter:
    def __init__(self, client, replicator, replication_map, report_cfg):
        self.client = client
        self.replicator = replicator
        self.replication_map = replication_map
        self.chat_id = report_cfg["chat_id"]
        self.tz = pytz.timezone(report_cfg.get("timezone", "America/Bogota"))
        hh, mm = report_cfg.get("daily_time", "23:00").split(":")
        self.daily_h, self.daily_m = int(hh), int(mm)
        self.weekly_day = report_cfg.get("weekly_day", 6)
        self.feed = PriceFeed()
        self._titles = {}
        self._parts = {}  # "origen → destino" -> (origen, destino)
        self._busy = asyncio.Lock()
        self._tasks = set()  # reportes pedidos por comando que están en curso

    async def cancel_all(self):
        """/cancelar: detiene todos los reportes en curso."""
        running = [t for t in self._tasks if not t.done()]
        for t in running:
            t.cancel()
        if running:
            await asyncio.gather(*running, return_exceptions=True)
            await self._send(f"🛑 Cancelé {len(running)} reporte{'s' if len(running) != 1 else ''}. Ya puedes pedir otro.")
        else:
            await self._send("No hay ningún reporte en curso.")

    # ---------- arranque ----------
    def register(self):
        from telethon import events

        @self.client.on(events.NewMessage())
        async def report_command_handler(event):
            if event.chat_id != self.chat_id:
                return
            text = (event.message.message or "").strip()
            if not text.startswith("/"):
                return
            # Tras un reinicio Telegram entrega de golpe los comandos escritos mientras el bot estaba apagado: se ignoran
            age = datetime.now(timezone.utc) - event.message.date
            if age > timedelta(minutes=3):
                logger.info(f"Reporte: comando viejo ignorado ({text}, hace {int(age.total_seconds())}s)")
                return
            cmd = text.lower().split()[0].lstrip("/").split("@")[0]
            if cmd in ("cancelar", "cancel", "parar", "stop"):
                await self.cancel_all()
                return
            task = asyncio.create_task(self.handle_command(text))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

        asyncio.create_task(self._daily_loop())
        asyncio.create_task(self._prefetch_loop())
        logger.info(f"Reporte: activo en {self.chat_id} (diario {self.daily_h:02d}:{self.daily_m:02d}).")

    async def _prefetch_loop(self):
        """Cada hora baja los precios nuevos para que el reporte no tenga que esperar a Dukascopy."""
        await asyncio.sleep(120)
        while True:
            try:
                await self.feed.prefetch("XAUUSD")
            except Exception as e:
                logger.warning(f"Reporte: no se pudieron adelantar precios: {e}")
            await asyncio.sleep(3600)

    async def _daily_loop(self):
        await asyncio.sleep(30)
        # Si el bot se reinició justo a la hora del reporte, enviarlo si aún no salió
        now = datetime.now(self.tz)
        target = now.replace(hour=self.daily_h, minute=self.daily_m, second=0, microsecond=0)
        if target <= now < target + timedelta(minutes=50):
            await self._send_scheduled(now.date(), check_sent=True)
        while True:
            now = datetime.now(self.tz)
            target = now.replace(hour=self.daily_h, minute=self.daily_m, second=0, microsecond=0)
            if target <= now:
                target += timedelta(days=1)
            await asyncio.sleep((target - now).total_seconds())
            await self._send_scheduled(target.date())

    AUTO_TAG = "Reporte automático"

    async def _send_scheduled(self, day, check_sent=False):
        try:
            if check_sent and await self._already_sent(f"REPORTE DIARIO · {self._fmt_day(day)}"):
                return
            start, end = self._day_bounds(day)
            await self.send_report(start, min(end, datetime.now(self.tz)), daily=True, auto=True)
            if day.weekday() == self.weekly_day:
                monday = day - timedelta(days=day.weekday())
                w_start, _ = self._day_bounds(monday)
                await self.send_report(w_start, datetime.now(self.tz), title="REPORTE SEMANAL")
        except Exception as e:
            logger.error(f"Reporte: falló el reporte programado: {e}", exc_info=True)

    async def _already_sent(self, marker):
        try:
            async for msg in self.client.iter_messages(self.chat_id, limit=30):
                if marker in (msg.message or "") and self.AUTO_TAG in (msg.message or ""):
                    return True
        except Exception:
            pass
        return False

    # ---------- comandos ----------
    HELP = (
        "📊 <b>Comandos del reporte</b>\n\n"
        "/hoy · lo de hoy hasta ahora\n"
        "/ayer · el día de ayer\n"
        "/semana · esta semana (desde el lunes)\n"
        "/semanapasada · la semana anterior\n"
        "/mes · este mes\n"
        "/dias 7 · los últimos 7 días\n"
        "/reporte 15/12 · un día\n"
        "/reporte 10/12 17/12 · entre dos fechas\n"
        "/cancelar · detiene los reportes que se estén calculando\n"
        "/ayuda · esta lista"
    )

    async def handle_command(self, text):
        cmd, *args = text.lower().split()
        cmd = cmd.lstrip("/").split("@")[0]
        now = datetime.now(self.tz)
        today = now.date()
        try:
            if cmd in ("ayuda", "help", "comandos"):
                await self._send(self.HELP)
                return
            if cmd in ("hoy", "reporte") and not args:
                start, _ = self._day_bounds(today)
                return await self.send_report(start, now, daily=True)
            if cmd == "ayer":
                start, end = self._day_bounds(today - timedelta(days=1))
                return await self.send_report(start, end, daily=True)
            if cmd == "semana" and args and args[0] == "pasada" or cmd == "semanapasada":
                monday = today - timedelta(days=today.weekday() + 7)
                start, _ = self._day_bounds(monday)
                end, _ = self._day_bounds(monday + timedelta(days=7))
                return await self.send_report(start, end, title="REPORTE SEMANAL")
            if cmd == "semana":
                start, _ = self._day_bounds(today - timedelta(days=today.weekday()))
                return await self.send_report(start, now, title="REPORTE SEMANAL")
            if cmd == "mes":
                start, _ = self._day_bounds(today.replace(day=1))
                return await self.send_report(start, now, title="REPORTE DEL MES")
            if cmd == "dias":
                n = int(args[0]) if args and args[0].isdigit() else 7
                n = max(1, min(n, MAX_RANGE_DAYS))
                start, _ = self._day_bounds(today - timedelta(days=n - 1))
                return await self.send_report(start, now, title=f"ÚLTIMOS {n} DÍAS")
            if cmd == "reporte" and args:
                dates = [self._parse_date(a, today) for a in re.split(r'\s+|(?<=\d)-(?=\d)', " ".join(args)) if a]
                if not dates or None in dates:
                    await self._send("No entendí la fecha. Usa por ejemplo <code>/reporte 15/12</code> o <code>/reporte 10/12 17/12</code>.")
                    return
                d1, d2 = min(dates), max(dates)
                if (d2 - d1).days >= MAX_RANGE_DAYS:
                    await self._send(f"Ese rango es muy largo. Máximo {MAX_RANGE_DAYS} días.")
                    return
                start, _ = self._day_bounds(d1)
                _, end = self._day_bounds(d2)
                if d1 == d2:
                    return await self.send_report(start, min(end, now), daily=True)
                return await self.send_report(start, min(end, now), title="REPORTE")
        except Exception as e:
            logger.error(f"Reporte: error con el comando '{text}': {e}", exc_info=True)
            await self._send("⚠️ No pude armar el reporte. Intenta de nuevo en unos minutos.")

    @staticmethod
    def _parse_date(s, today):
        m = re.fullmatch(r'(\d{1,2})[/.](\d{1,2})(?:[/.](\d{2,4}))?', s)
        if not m:
            return None
        d, mo = int(m.group(1)), int(m.group(2))
        y = int(m.group(3)) if m.group(3) else today.year
        if y < 100:
            y += 2000
        try:
            dt = today.replace(year=y, month=mo, day=d)
        except ValueError:
            return None
        if not m.group(3) and dt > today:
            dt = dt.replace(year=y - 1)
        return dt

    # ---------- reporte ----------
    async def send_report(self, start, end, daily=False, title=None, auto=False):
        """start/end en hora de Colombia."""
        if self._busy.locked():
            if auto:
                pass  # el automático espera su turno
            else:
                await self._send("⏳ Ya estoy armando un reporte. Espera a que termine y vuelve a pedir este.")
                return
        async with self._busy:
            note = await self._send("⏳ Calculando reporte...")
            try:
                results, silent = await self._collect(start, end, note)
                text = self._render(results, silent, start, end, daily, title)
                if auto:
                    text += f"\n<i>{self.AUTO_TAG}. Escribe /ayuda para ver los comandos.</i>"
            except PriceUnavailable:
                text = "⚠️ El proveedor de precios no respondió. Vuelve a intentar en unos minutos."
            except asyncio.CancelledError:
                if note:
                    try:
                        await note.edit("🛑 Reporte cancelado")
                    except Exception:
                        pass
                raise
            if note:
                try:
                    await note.delete()
                except Exception:
                    pass
            for chunk in self._split(text):
                await self._send(chunk)

    def _sources(self):
        seen, out = set(), []
        for key, cfgs in self.replication_map.items():
            if not isinstance(key, int):
                continue
            cfg_list = cfgs if isinstance(cfgs, list) else [cfgs]
            cfg_list = [c for c in cfg_list if not (c.get('edit_as_new') or c.get('timeframe_cycle') or c.get('auto_refresh_minutes'))]
            if not cfg_list or id(cfgs) in seen:
                continue
            seen.add(id(cfgs))
            out.append((key, cfg_list))
        return out

    async def _title(self, key, cfg_list):
        if key not in self._titles:
            name = None
            try:
                ent = await self.client.get_entity(key)
                name = getattr(ent, 'title', None) or getattr(ent, 'username', None)
            except Exception:
                pass
            dest = cfg_list[0].get('name', '')
            full = f"{name} → {dest}" if name else dest or str(key)
            self._titles[key] = full
            self._parts[full] = (name or dest or str(key), dest if name else "")
        return self._titles[key]

    async def _collect(self, start, end, note=None):
        """1) lee los grupos, 2) baja los precios que hagan falta, 3) mide cada señal. Muestra el % en el mensaje ⏳."""
        start_utc = start.astimezone(timezone.utc)
        end_utc = end.astimezone(timezone.utc)
        eval_end = datetime.now(timezone.utc).timestamp()
        results, silent = [], []
        sources = self._sources()
        progress = {"last_pct": -1, "last_ts": 0.0}

        async def show(pct, step, detail):
            """Edita el mensaje ⏳ (máx. una vez cada 3 s para no molestar a Telegram)."""
            if not note:
                return
            pct = int(max(0, min(99, pct)))
            now_ts = time.time()
            if pct == progress["last_pct"] or (now_ts - progress["last_ts"] < 3 and pct - progress["last_pct"] < 10):
                return
            progress["last_pct"], progress["last_ts"] = pct, now_ts
            bar = "▓" * (pct // 10) + "░" * (10 - pct // 10)
            try:
                await note.edit(f"⏳ {step}... <b>{pct}%</b>\n{bar}\n{html.escape(detail)}", parse_mode="html")
            except Exception:
                pass

        # 1) Leer los grupos (0% - 15%)
        groups = []
        for n_src, (key, cfg_list) in enumerate(sources, 1):
            name = await self._title(key, cfg_list)
            await show(15 * (n_src - 1) / len(sources), "Leyendo grupos", f"Grupo {n_src} de {len(sources)}: {name}")
            signals = []

            async def read_group():
                count = 0
                async for msg in self.client.iter_messages(key, offset_date=end_utc):
                    if msg.date < start_utc:
                        break
                    count += 1
                    if count > MAX_MSGS_PER_SOURCE:
                        break
                    if not any(self.replicator._matches_source_topic(msg, c) for c in cfg_list):
                        continue
                    parsed = parse_signal_text(msg.message or "")
                    if parsed:
                        parsed["ts"] = msg.date.timestamp()
                        parsed["msg_id"] = msg.id
                        signals.append(parsed)

            try:
                # Si un grupo no se encuentra o Telegram tarda demasiado, se salta y se sigue con los demás
                await asyncio.wait_for(read_group(), timeout=120)
            except asyncio.TimeoutError:
                logger.warning(f"Reporte: {key} tardó demasiado en leerse, se salta")
                results.append({"name": name, "signals": [], "error": "Telegram tardó demasiado"})
                continue
            except Exception as e:
                logger.warning(f"Reporte: no se pudo leer {key}: {e}")
                results.append({"name": name, "signals": [], "error": "no encontrado (¿el bot salió del grupo?)"})
                continue
            signals.reverse()
            groups.append((name, self._dedupe(signals)))
            await asyncio.sleep(0.3)

        # 2) Bajar los precios (15% - 80%)
        all_ts = [s["ts"] for _, sigs in groups for s in sigs]
        if all_ts:
            async def price_progress(done, total, label):
                await show(15 + 65 * done / max(total, 1), "Bajando precios del oro", f"{label} ({done + 1} de {total})")
            await self.feed.preload("XAUUSD", min(all_ts) - 86400, eval_end, price_progress)

        # 3) Medir cada señal (80% - 99%)
        total = max(len(all_ts), 1)
        done = 0
        for name, signals in groups:
            for s in signals:
                await self._evaluate(s, eval_end)
                done += 1
                await show(80 + 19 * done / total, "Midiendo señales", name)
            if not any(s.get("result") != "OTRO" for s in signals):
                silent.append(name)
                continue
            results.append({"name": name, "signals": signals, "error": None})
        return results, silent

    @staticmethod
    def _dedupe(signals):
        out, last = [], {}
        for s in signals:
            k = (s["direction"], s["sl"], tuple(s["tps"][:3]))
            if k in last and s["ts"] - last[k] < 1800:
                continue
            last[k] = s["ts"]
            out.append(s)
        return out

    async def _evaluate(self, s, eval_end):
        """Llena s['result']: TP / SL / ABIERTA / NO_ACTIVADA / NO_MEDIDA, y s['tp_level']."""
        s["result"], s["tp_level"] = "NO_MEDIDA", 0
        ref = await self.feed.price_at("XAUUSD", s["ts"])
        if not ref:
            return
        def near(x):
            return x is not None and abs(x - ref) / ref <= SYMBOL_BAND
        sl = s["sl"] if near(s["sl"]) else None
        buy = s["direction"] == "BUY"
        tps = sorted({x for x in s["tps"] if near(x)}, reverse=not buy)
        if sl is None and not tps:
            s["result"] = "OTRO"  # otro activo (plata, índices, forex...) o un aviso tipo "TP1 HIT +40 pips"
            return
        s["symbol"] = "XAUUSD"
        entries = [x for x in s["entries"] if abs(x - ref) / ref <= SYMBOL_BAND]
        s["entry"] = entries[0] if entries else ref
        # Niveles al revés (TP por debajo del SL en una compra) = mal leído
        if sl is not None and tps and ((buy and tps[0] <= sl) or (not buy and tps[0] >= sl)):
            return
        s["tps"] = tps

        start_ts = (int(s["ts"] // 60) + 1) * 60
        end_ts = min(eval_end, s["ts"] + HORIZON)
        candles = await self.feed.candles_between("XAUUSD", start_ts, end_ts)

        i = 0
        if s["pending"] and entries:
            lo, hi = min(entries), max(entries)
            while i < len(candles) and not (candles[i][3] <= hi and candles[i][2] >= lo):
                i += 1
            if i >= len(candles):
                s["result"] = "NO_ACTIVADA"
                return
            i += 1
        elif sl is not None and ((buy and ref <= sl) or (not buy and ref >= sl)):
            return  # el precio ya estaba más allá del SL cuando llegó la señal

        best = 0
        for ts, o, h, l, c in candles[i:]:
            sl_hit = sl is not None and (l <= sl if buy else h >= sl)
            reached = best
            for n, tp in enumerate(tps, 1):
                if (h >= tp if buy else l <= tp):
                    reached = max(reached, n)
            if sl_hit and reached > best:
                # SL y TP en el mismo minuto: se toma como primero el que estaba más cerca del precio de apertura
                tp_next = tps[best]
                if abs(o - sl) > abs(tp_next - o):
                    best = reached  # el TP llegó primero; luego tocó SL en el mismo minuto
                break
            best = reached
            if sl_hit:
                break
            if tps and best == len(tps):
                break
        else:
            sl_hit = False

        if best:
            s["result"], s["tp_level"] = "TP", best
        elif sl_hit:
            s["result"] = "SL"
        else:
            s["result"] = "ABIERTA"

    # ---------- texto ----------
    SEP = "━━━━━━━━━━━━━━"

    def _render(self, results, silent, start, end, daily, title):
        """Texto del reporte en HTML. Líneas cortas para que se vea bien también en el celular."""
        def src(name):
            return html.escape(self._parts.get(name, (name, ""))[0])

        def dest(name):
            return html.escape(self._parts.get(name, ("", ""))[1])

        if daily:
            lines = [f"📊 <b>REPORTE DIARIO · {self._fmt_day(start.date())}</b>"]
        else:
            last = (end - timedelta(seconds=1)).date()
            lines = [f"📊 <b>{title or 'REPORTE'}</b>",
                     f"🗓 {self._fmt_short(start.date())} – {self._fmt_short(last)} {last.year}"]

        rows, errors = [], []
        tot = {"n": 0, "tp": 0, "sl": 0, "open": 0}
        for r in results:
            if r.get("error"):
                errors.append(r)
                continue
            r["signals"] = [x for x in r["signals"] if x.get("result") != "OTRO"]
            sigs = [x for x in r["signals"] if x.get("result") != "NO_MEDIDA"]
            row = {
                "r": r,
                "n": len(sigs),
                "unread": len(r["signals"]) - len(sigs),
                "tp": sum(1 for x in sigs if x["result"] == "TP"),
                "sl": sum(1 for x in sigs if x["result"] == "SL"),
                "open": sum(1 for x in sigs if x["result"] == "ABIERTA"),
                "na": sum(1 for x in sigs if x["result"] == "NO_ACTIVADA"),
            }
            closed = row["tp"] + row["sl"]
            row["wr"] = row["tp"] / closed * 100 if closed else None
            rows.append(row)
            for k in ("n", "tp", "sl", "open"):
                tot[k] += row[k]
        rows.sort(key=lambda x: (x["wr"] is None, -(x["wr"] or 0), -x["tp"]))

        # Resumen general
        closed = tot["tp"] + tot["sl"]
        lines += ["", "<b>RESUMEN</b>", f"📨 {tot['n']} señales"]
        res = f"✅ {tot['tp']} TP · ❌ {tot['sl']} SL"
        if tot["open"]:
            res += f" · ⏳ {tot['open']}"
        lines.append(res)
        if closed:
            lines.append(f"📈 Efectividad: <b>{tot['tp'] / closed * 100:.0f}%</b>")
        ranked = [x for x in rows if x["wr"] is not None]
        if len(ranked) >= 2:
            lines.append(f"🏆 Mejor: {src(ranked[0]['r']['name'])}")
            lines.append(f"⚠️ Peor: {src(ranked[-1]['r']['name'])}")

        # Ranking por grupo
        if rows:
            lines += [self.SEP, "<b>RANKING POR GRUPO</b>"]
        medals = ["🥇", "🥈", "🥉"]
        for i, row in enumerate(rows):
            name = row["r"]["name"]
            pos = medals[i] if i < 3 and row["wr"] is not None else f"{i + 1}."
            block = ["", f"{pos} <b>{src(name)}</b>"]
            if dest(name):
                block.append(f"↳ {dest(name)}")
            if row["wr"] is not None:
                green = int(row["wr"] // 10)
                block.append("🟩" * green + "🟥" * (10 - green) + f" <b>{row['wr']:.0f}%</b>")
            block.append(f"✅ {row['tp']} TP · ❌ {row['sl']} SL · {row['n']} señal{'es' if row['n'] != 1 else ''}")
            extra = []
            if row["open"]:
                extra.append(f"⏳ {row['open']} abierta{'s' if row['open'] != 1 else ''}")
            if row["na"]:
                extra.append(f"⏸ {row['na']} sin activar")
            if row["unread"]:
                extra.append(f"❔ {row['unread']} sin leer")
            if extra:
                block.append(" · ".join(extra))
            if daily:
                for x in row["r"]["signals"]:
                    block.append("   " + self._fmt_signal(x))
            lines += block

        # Grupos sin señales y con problemas
        if silent or errors:
            lines.append(self.SEP)
        if silent:
            lines += ["", "💤 <b>Sin señales</b>"] + [f"• {src(n)}" for n in silent]
        if errors:
            lines += ["", "🚫 <b>No se pudieron leer</b>"]
            for r in errors:
                lines.append(f"• {src(r['name'])}: {html.escape(str(r['error']))}")

        lines += ["", f"<i>ℹ️ Precio XAUUSD de {self.feed.source_name}. Si tocó TP1 cuenta como TP aunque luego toque SL.</i>"]
        return "\n".join(lines)

    def _fmt_signal(self, s):
        t = datetime.fromtimestamp(s["ts"], self.tz).strftime("%I:%M %p").lstrip("0")
        entry = s.get("entry")
        price = f" {entry:g}" if entry else ""
        res = s.get("result")
        tag = {
            "TP": f"✅ TP{s.get('tp_level', 1)}",
            "SL": "❌ SL",
            "ABIERTA": "⏳ abierta",
            "NO_ACTIVADA": "⏸ no se activó",
            "NO_MEDIDA": "➖ no medida",
        }.get(res, res)
        arrow = "🔼" if s["direction"] == "BUY" else "🔽"
        return f"{t} {arrow} {s['direction']}{price} → {tag}"

    def _fmt_day(self, d):
        return f"{WEEKDAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]} {d.year}"

    @staticmethod
    def _fmt_short(d):
        return f"{d.day} {MONTHS[d.month - 1]}"

    def _day_bounds(self, d):
        start = self.tz.localize(datetime(d.year, d.month, d.day))
        end = self.tz.localize(datetime(d.year, d.month, d.day) + timedelta(days=1))
        return start, end

    @staticmethod
    def _split(text, limit=3900):
        chunks, cur = [], ""
        for block in text.split("\n\n"):
            piece = block + "\n\n"
            if len(cur) + len(piece) > limit and cur:
                chunks.append(cur.rstrip())
                cur = ""
            while len(piece) > limit:
                chunks.append(piece[:limit])
                piece = piece[limit:]
            cur += piece
        if cur.strip():
            chunks.append(cur.rstrip())
        return chunks

    async def _send(self, text):
        for attempt in range(2):
            try:
                return await self.client.send_message(self.chat_id, text, parse_mode="html", link_preview=False)
            except Exception as e:
                if attempt == 0:
                    # Telethon a veces no conoce el grupo todavía: cargar los chats y reintentar
                    try:
                        await self.client.get_dialogs(limit=None)
                    except Exception:
                        pass
                    continue
                logger.error(f"Reporte: no se pudo enviar al grupo {self.chat_id}: {e}")
        return None
