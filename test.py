"""
MT4 Dashboard — Seguimiento operativo EURUSD + cuenta + generador ficticio

Incluye:
- señal de ticks
- tendencia M5 / M15 / H1
- analizador de operación
- seguimiento de operación abierta
- cuenta simulada
- generador automático de trades ficticios sobre registro real del panel

Uso:
    1. python suscribir.py
    2. python test.py
    3. Abre http://localhost:5050
"""

import os
import json
import time
import threading
import random
import numpy as np
from datetime import datetime
from flask import Flask, render_template_string, request, jsonify

# ──────────────────────────────────────────────
# CONFIGURACIÓN
# ──────────────────────────────────────────────

DWX_PATH = r"C:\\Users\\danip\\AppData\\Roaming\\MetaQuotes\\Terminal\\17B5FF217FE004B792EFA9D824B75EEC\\MQL4\\Files\\DWX"
SYMBOL = "EURUSD"
DEBUG_HISTORIC = True

LEVERAGE = 100
CONTRACT_SIZE = 100000
ACCOUNT_CURRENCY = "EUR"

INITIAL_BALANCE = 10000.0
MAX_CLOSED_TRADES = 200

# ──────────────────────────────────────────────
# ESTADO GLOBAL
# ──────────────────────────────────────────────

tick_history = []
MAX_TICKS = 500
historic_cache = {"M5": [], "M15": [], "H1": []}
historic_source = {"M5": None, "M15": None, "H1": None}
cmd_counter = [10]

cache = {
    "data": None,
    "trade_analysis": None,
    "open_trade_status": None,
    "account_status": None,
}

init_done = [False]
last_historic_request = {"M5": 0, "M15": 0, "H1": 0}
last_historic_mtime = [0]
last_historic_debug_print = [0]

historic_inflight = {
    "tf": None,
    "requested_at": 0,
    "last_file_mtime": 0,
}

open_trade = {
    "active": False,
    "id": None,
    "source": "manual",  # manual | auto
    "entry": None,
    "tp": None,
    "sl": None,
    "direction": None,
    "lot_size": None,
    "opened_at": None,
    "mfe_pips": 0.0,
    "mae_pips": 0.0,
    "best_profit": 0.0,
    "worst_profit": 0.0,
    "peak_progress": 0.0,
    "last_status": None,
    "events": [],
    "close_reason": None,
}

account = {
    "balance": INITIAL_BALANCE,
    "closed_pnl": 0.0,
    "closed_trades": [],
    "wins": 0,
    "losses": 0,
    "gross_profit": 0.0,
    "gross_loss": 0.0,
    "trade_counter": 1,
}

auto_trader = {
    "enabled": False,
    "last_generated_at": 0.0,
    "cooldown_sec": 20,
    "min_score": 55,
}

# ──────────────────────────────────────────────
# UTILIDADES
# ──────────────────────────────────────────────

def log(msg):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}")


def ensure_dwx_path():
    if not os.path.isdir(DWX_PATH):
        raise FileNotFoundError(f"DWX_PATH no existe o no es carpeta: {DWX_PATH}")


def list_pending_command_files():
    pending = []
    try:
        for name in os.listdir(DWX_PATH):
            if name.startswith("DWX_Commands_") and name.endswith(".txt"):
                full = os.path.join(DWX_PATH, name)
                try:
                    if os.path.exists(full) and os.path.getsize(full) > 0:
                        pending.append(name)
                except Exception:
                    pass
    except Exception:
        pass
    return sorted(pending)


def get_free_command_slot(max_slots=50):
    for i in range(max_slots):
        cmd_file = os.path.join(DWX_PATH, f"DWX_Commands_{i}.txt")
        if not os.path.exists(cmd_file):
            return i
        try:
            if os.path.getsize(cmd_file) == 0:
                return i
        except Exception:
            pass
    return None


def send_command(command):
    try:
        ensure_dwx_path()
    except Exception as e:
        log(str(e))
        return False

    pending = list_pending_command_files()
    if len(pending) >= 45:
        log(f"Cola casi llena ({len(pending)} pendientes). No se envía: {command}")
        return False

    slot = get_free_command_slot()
    if slot is None:
        log(f"No hay slots libres en DWX_Commands_*. No se envía: {command}")
        return False

    cmd_file = os.path.join(DWX_PATH, f"DWX_Commands_{slot}.txt")
    try:
        with open(cmd_file, "w", encoding="utf-8") as f:
            f.write(command)
        log(f"Comando enviado en slot {slot}: {command}")
        return True
    except Exception as e:
        log(f"Error escribiendo comando en {cmd_file}: {e}")
        return False


def read_json_file(filepath):
    if not os.path.exists(filepath):
        return None
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            raw = f.read().strip()
        if not raw or raw == "{}":
            return None
        return json.loads(raw)
    except Exception as e:
        log(f"Error leyendo JSON {filepath}: {e}")
        return None


def read_market_data():
    filepath = os.path.join(DWX_PATH, "DWX_Market_Data.txt")
    data = read_json_file(filepath)
    if not data:
        return None
    return data.get(SYMBOL)


def get_historic_file_mtime():
    filepath = os.path.join(DWX_PATH, "DWX_Historic_Data.txt")
    if not os.path.exists(filepath):
        return 0
    try:
        return os.path.getmtime(filepath)
    except Exception:
        return 0


def request_historic(timeframe):
    now = int(datetime.utcnow().timestamp())

    if timeframe == "M5":
        lookback = 60 * 60 * 10
    elif timeframe == "M15":
        lookback = 60 * 60 * 24 * 3
    elif timeframe == "H1":
        lookback = 60 * 60 * 24 * 20
    else:
        lookback = 60 * 60 * 24 * 7

    date_from = now - lookback
    command_id = cmd_counter[0]
    cmd_counter[0] += 1
    command = f"<:{command_id}|GET_HISTORIC_DATA|{SYMBOL},{timeframe},{date_from},{now}:>"
    ok = send_command(command)

    if ok:
        historic_inflight["tf"] = timeframe
        historic_inflight["requested_at"] = time.time()
        historic_inflight["last_file_mtime"] = get_historic_file_mtime()
        log(f"Petición histórica lanzada: tf={timeframe} from={date_from} to={now}")

    return ok


def pip_value_per_lot_eur(price):
    if not price or price <= 0:
        return None
    return 10.0 / price


def margin_required_eur(lot_size):
    return (CONTRACT_SIZE * lot_size) / LEVERAGE


def format_seconds(seconds):
    seconds = int(max(0, seconds))
    h = seconds // 3600
    m = (seconds % 3600) // 60
    s = seconds % 60
    if h > 0:
        return f"{h}h {m}m {s}s"
    if m > 0:
        return f"{m}m {s}s"
    return f"{s}s"


def add_trade_event(msg):
    if not open_trade["active"]:
        return
    ts = datetime.now().strftime("%H:%M:%S")
    item = {"time": ts, "text": msg}
    events = open_trade["events"]

    if events and events[-1]["text"] == msg:
        return

    events.append(item)
    if len(events) > 30:
        del events[:-30]


def current_trade_profit_pips(price, direction, entry):
    if direction == "COMPRA":
        return round((price - entry) * 10000, 1)
    return round((entry - price) * 10000, 1)


def current_trade_profit_money(price, direction, entry, lot_size):
    pip_value = (pip_value_per_lot_eur(price) or 0.0) * lot_size
    return round(current_trade_profit_pips(price, direction, entry) * pip_value, 2)

# ──────────────────────────────────────────────
# HISTÓRICOS
# ──────────────────────────────────────────────

def looks_like_candle_dict(d):
    if not isinstance(d, dict) or not d:
        return False
    sample_items = list(d.items())[:3]
    for _, v in sample_items:
        if not isinstance(v, dict):
            return False
        if "close" not in v:
            return False
    return True


def extract_closes_from_candle_dict(candles):
    try:
        sorted_items = sorted(candles.items(), key=lambda x: int(x[0]))
    except Exception:
        try:
            sorted_items = sorted(candles.items(), key=lambda x: x[0])
        except Exception:
            sorted_items = list(candles.items())

    closes = []
    for _, v in sorted_items:
        try:
            closes.append(float(v["close"]))
        except Exception:
            continue
    return closes


def find_candles_for_timeframe(obj, timeframe, path="root"):
    results = []
    tf_upper = timeframe.upper()

    if isinstance(obj, dict):
        for k, v in obj.items():
            current_path = f"{path}.{k}"

            if looks_like_candle_dict(v):
                if tf_upper in str(k).upper() or tf_upper in current_path.upper():
                    closes = extract_closes_from_candle_dict(v)
                    if closes:
                        results.append((current_path, closes))

            results.extend(find_candles_for_timeframe(v, timeframe, current_path))

    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            results.extend(find_candles_for_timeframe(item, timeframe, f"{path}[{i}]"))

    return results


def choose_best_candidate(candidates, timeframe):
    if not candidates:
        return None

    tf_upper = timeframe.upper()
    symbol_upper = SYMBOL.upper()
    filtered = []

    for path, closes in candidates:
        path_upper = path.upper()
        if tf_upper not in path_upper:
            continue

        score = 0
        if tf_upper in path_upper:
            score += 1000
        if symbol_upper in path_upper:
            score += 100
        score += len(closes)
        filtered.append((score, path, closes))

    if not filtered:
        return None

    filtered.sort(key=lambda x: x[0], reverse=True)
    _, best_path, best_closes = filtered[0]
    return best_path, best_closes


def read_historic_data():
    filepath = os.path.join(DWX_PATH, "DWX_Historic_Data.txt")
    if not os.path.exists(filepath):
        return False

    try:
        mtime = os.path.getmtime(filepath)
    except Exception:
        return False

    if mtime == last_historic_mtime[0]:
        return False

    last_historic_mtime[0] = mtime
    log(f"DWX_Historic_Data.txt actualizado: {datetime.fromtimestamp(mtime).strftime('%H:%M:%S')}")

    try:
        with open(filepath, "r", encoding="utf-8") as f:
            raw = f.read().strip()
    except Exception as e:
        log(f"Error abriendo DWX_Historic_Data.txt: {e}")
        return False

    if not raw:
        return False

    if raw == "{}":
        if DEBUG_HISTORIC:
            now = time.time()
            if now - last_historic_debug_print[0] > 10:
                last_historic_debug_print[0] = now
                log("DWX_Historic_Data.txt contiene {}")
        return False

    try:
        data = json.loads(raw)
    except Exception as e:
        log(f"Error parseando DWX_Historic_Data.txt: {e}")
        if DEBUG_HISTORIC:
            log(f"Contenido bruto histórico (inicio): {raw[:500]}")
        return False

    parsed_any = False

    for tf in ("M5", "M15", "H1"):
        candidates = find_candles_for_timeframe(data, tf)
        best = choose_best_candidate(candidates, tf)

        if best:
            best_path, closes = best
            historic_cache[tf] = closes
            historic_source[tf] = best_path
            parsed_any = True
            log(f"Histórico {tf} -> {len(closes)} velas | source: {best_path}")

    inflight_tf = historic_inflight["tf"]
    if inflight_tf:
        candidates = find_candles_for_timeframe(data, inflight_tf)
        best = choose_best_candidate(candidates, inflight_tf)

        if best:
            log(f"Respuesta confirmada para {inflight_tf}")
            historic_inflight["tf"] = None
            historic_inflight["requested_at"] = 0
            historic_inflight["last_file_mtime"] = 0

    return parsed_any

# ──────────────────────────────────────────────
# INDICADORES
# ──────────────────────────────────────────────

def ema(values, period):
    if len(values) < period:
        return None
    k = 2 / (period + 1)
    val = values[0]
    for v in values[1:]:
        val = v * k + val * (1 - k)
    return val


def calc_rsi(values, period=14):
    if len(values) < period + 1:
        return None

    deltas = [values[i] - values[i - 1] for i in range(1, len(values))]
    gains = [d if d > 0 else 0 for d in deltas]
    losses = [-d if d < 0 else 0 for d in deltas]

    avg_gain = sum(gains[-period:]) / period
    avg_loss = sum(losses[-period:]) / period

    if avg_loss == 0:
        return 100

    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def trend_label(closes, fast=20, slow=50):
    if not closes or len(closes) < slow + 3:
        return "Sin datos", None

    last_close = closes[-1]
    e20_now = ema(closes[-fast:], fast)
    e50_now = ema(closes[-slow:], slow)
    e20_prev = ema(closes[-fast-3:-3], fast)
    e50_prev = ema(closes[-slow-3:-3], slow)

    if None in (e20_now, e50_now, e20_prev, e50_prev):
        return "Sin datos", None

    score = 0

    if e20_now > e50_now:
        score += 2
    elif e20_now < e50_now:
        score -= 2

    if last_close > e20_now:
        score += 1
    elif last_close < e20_now:
        score -= 1

    if e20_now > e20_prev:
        score += 1
    elif e20_now < e20_prev:
        score -= 1

    diff = round((e20_now - e50_now) * 10000, 1)

    if score >= 3:
        return "Alcista", diff
    elif score <= -3:
        return "Bajista", diff
    return "Neutral", diff


def analyze_ticks():
    if len(tick_history) < 30:
        return None

    bids = [t["bid"] for t in tick_history]
    last = tick_history[-1]
    bid = last["bid"]
    ask = last["ask"]
    spread = round((ask - bid) * 10000, 1)

    ema20_val = ema(bids[-20:], 20)
    ema50_val = ema(bids[-50:], 50) if len(bids) >= 50 else None
    rsi_val = calc_rsi(bids[-30:], 14)
    momentum = round((bids[-1] - bids[-10]) * 10000, 2) if len(bids) >= 10 else 0
    atr_val = round(float(np.std(bids[-20:])) * 10000, 1) if len(bids) >= 20 else 0

    recent = bids[-50:]
    ups = sum(1 for i in range(1, len(recent)) if recent[i] > recent[i - 1])
    total = len(recent) - 1
    buy_pct = round((ups / total) * 100, 1) if total > 0 else 50.0

    score = 50.0
    if ema20_val and ema50_val:
        score += 15 if ema20_val > ema50_val else -15

    if rsi_val is not None:
        if rsi_val > 55:
            score += 8
        elif rsi_val < 45:
            score -= 8

    score += min(10, abs(momentum) * 5) * (1 if momentum > 0 else -1)
    score += (buy_pct - 50) * 0.3
    score = max(0, min(100, score))

    if score >= 65:
        direction = "ALCISTA"
        strength = "fuerte" if score >= 80 else "moderado"
    elif score <= 35:
        direction = "BAJISTA"
        strength = "fuerte" if score <= 20 else "moderado"
    else:
        direction = "LATERAL"
        strength = "sin tendencia clara"

    m5_label, m5_diff = trend_label(historic_cache["M5"])
    m15_label, m15_diff = trend_label(historic_cache["M15"])
    h1_label, h1_diff = trend_label(historic_cache["H1"])

    return {
        "timestamp": datetime.now().strftime("%H:%M:%S"),
        "bid": round(bid, 5),
        "ask": round(ask, 5),
        "spread": spread,
        "momentum": momentum,
        "buy_pct": buy_pct,
        "sell_pct": round(100 - buy_pct, 1),
        "atr": atr_val,
        "rsi": round(rsi_val, 1) if rsi_val is not None else None,
        "ema_trend": "Alcista" if (ema20_val and ema50_val and ema20_val > ema50_val) else "Bajista",
        "score": round(score, 1),
        "direction": direction,
        "strength": strength,
        "ticks": len(tick_history),

        "m5_trend": m5_label,
        "m5_diff": m5_diff,
        "m15_trend": m15_label,
        "m15_diff": m15_diff,
        "h1_trend": h1_label,
        "h1_diff": h1_diff,

        "m5_bars": len(historic_cache["M5"]),
        "m15_bars": len(historic_cache["M15"]),
        "h1_bars": len(historic_cache["H1"]),

        "m5_source": historic_source["M5"],
        "m15_source": historic_source["M15"],
        "h1_source": historic_source["H1"],
    }

# ──────────────────────────────────────────────
# TRADES
# ──────────────────────────────────────────────

def validate_trade_inputs(entry, tp, sl, direction, lot_size):
    direction = str(direction).upper().strip()

    if direction not in ("COMPRA", "VENTA"):
        return "Dirección inválida. Debe ser COMPRA o VENTA."

    if any(v <= 0 for v in (entry, tp, sl, lot_size)):
        return "Entry, TP, SL y lote deben ser mayores que 0."

    if tp == entry:
        return "El TP no puede ser igual a la entrada."
    if sl == entry:
        return "El SL no puede ser igual a la entrada."

    if direction == "COMPRA":
        if tp <= entry:
            return "En una COMPRA el TP debe estar por encima de la entrada."
        if sl >= entry:
            return "En una COMPRA el SL debe estar por debajo de la entrada."

    if direction == "VENTA":
        if tp >= entry:
            return "En una VENTA el TP debe estar por debajo de la entrada."
        if sl <= entry:
            return "En una VENTA el SL debe estar por encima de la entrada."

    return None


def analyze_trade(entry, tp, sl, direction, lot_size, dashboard):
    if not dashboard:
        return None

    tp_pips = round(abs(tp - entry) * 10000, 1)
    sl_pips = round(abs(sl - entry) * 10000, 1)
    rr = round(tp_pips / sl_pips, 2) if sl_pips > 0 else 0
    atr = dashboard["atr"] or 1

    tp_vs_atr = round(tp_pips / atr, 2) if atr > 0 else 0
    sl_vs_atr = round(sl_pips / atr, 2) if atr > 0 else 0

    price_ref = dashboard.get("bid") or entry
    pip_value = pip_value_per_lot_eur(price_ref) or 0.0
    pip_value = round(pip_value * lot_size, 2)

    profit_tp = round(tp_pips * pip_value, 2)
    loss_sl = round(sl_pips * pip_value, 2)
    margin_required = round(margin_required_eur(lot_size), 2)

    signals = []
    score = 0
    total = 0

    tick_dir = dashboard["direction"]
    total += 1
    if tick_dir == "LATERAL":
        signals.append({"name": "Señal ticks", "result": "Neutral", "ok": None})
    elif (tick_dir == "ALCISTA" and direction.upper() == "COMPRA") or (tick_dir == "BAJISTA" and direction.upper() == "VENTA"):
        signals.append({"name": "Señal ticks", "result": "A favor", "ok": True})
        score += 1
    else:
        signals.append({"name": "Señal ticks", "result": "En contra", "ok": False})

    total += 1
    ema_ok = (dashboard["ema_trend"] == "Alcista" and direction.upper() == "COMPRA") or \
             (dashboard["ema_trend"] == "Bajista" and direction.upper() == "VENTA")
    signals.append({"name": "EMA ticks", "result": "A favor" if ema_ok else "En contra", "ok": ema_ok})
    if ema_ok:
        score += 1

    rsi = dashboard.get("rsi")
    if rsi is not None:
        total += 1
        if direction.upper() == "COMPRA":
            rsi_ok = rsi < 70
            rsi_msg = "No sobrecomprado" if rsi_ok else "Sobrecomprado ⚠️"
        else:
            rsi_ok = rsi > 30
            rsi_msg = "No sobrevendido" if rsi_ok else "Sobrevendido ⚠️"
        signals.append({"name": "RSI", "result": rsi_msg, "ok": rsi_ok})
        if rsi_ok:
            score += 1

    for tf_key, tf_name in (("m5_trend", "Tendencia M5"), ("m15_trend", "Tendencia M15"), ("h1_trend", "Tendencia H1")):
        tf_value = dashboard.get(tf_key)
        if tf_value and tf_value != "Sin datos":
            total += 1
            if tf_value == "Neutral":
                signals.append({"name": tf_name, "result": "Neutral", "ok": None})
            else:
                tf_ok = (tf_value == "Alcista" and direction.upper() == "COMPRA") or \
                        (tf_value == "Bajista" and direction.upper() == "VENTA")
                signals.append({"name": tf_name, "result": "A favor" if tf_ok else "En contra ⚠️", "ok": tf_ok})
                if tf_ok:
                    score += 1

    total += 1
    tp_ok = tp_vs_atr <= 3.0
    signals.append({"name": "TP vs volatilidad", "result": f"{tp_pips} pips = {tp_vs_atr}x ATR {'✅' if tp_ok else '⚠️ muy lejos'}", "ok": tp_ok})
    if tp_ok:
        score += 1

    total += 1
    rr_ok = rr >= 1.5
    signals.append({"name": "Relación R:R", "result": f"{rr} {'✅' if rr_ok else '⚠️ bajo'}", "ok": rr_ok})
    if rr_ok:
        score += 1

    pct = round((score / total) * 100) if total > 0 else 0

    if pct >= 75:
        verdict = "FAVORABLE"
        verdict_color = "up"
    elif pct >= 50:
        verdict = "NEUTRAL"
        verdict_color = "neutral"
    else:
        verdict = "DESFAVORABLE"
        verdict_color = "down"

    return {
        "direction": direction.upper(),
        "entry": round(entry, 5),
        "tp": round(tp, 5),
        "sl": round(sl, 5),
        "lot_size": round(lot_size, 2),
        "tp_pips": tp_pips,
        "sl_pips": sl_pips,
        "rr": rr,
        "tp_vs_atr": tp_vs_atr,
        "sl_vs_atr": sl_vs_atr,
        "pip_value": pip_value,
        "profit_tp": profit_tp,
        "loss_sl": loss_sl,
        "margin_required": margin_required,
        "leverage": LEVERAGE,
        "currency": ACCOUNT_CURRENCY,
        "signals": signals,
        "score": score,
        "total": total,
        "pct": pct,
        "verdict": verdict,
        "verdict_color": verdict_color,
    }


def register_open_trade(entry, tp, sl, direction, lot_size, source="manual"):
    trade_id = account["trade_counter"]
    account["trade_counter"] += 1

    open_trade.update({
        "active": True,
        "id": trade_id,
        "source": source,
        "entry": round(entry, 5),
        "tp": round(tp, 5),
        "sl": round(sl, 5),
        "direction": direction.upper().strip(),
        "lot_size": round(lot_size, 2),
        "opened_at": time.time(),
        "mfe_pips": 0.0,
        "mae_pips": 0.0,
        "best_profit": 0.0,
        "worst_profit": 0.0,
        "peak_progress": 0.0,
        "last_status": None,
        "events": [],
        "close_reason": None,
    })

    add_trade_event(f"Trade #{trade_id} registrado ({source})")
    add_trade_event(f"{direction.upper()} @ {round(entry, 5)}")
    add_trade_event(f"TP {round(tp, 5)} | SL {round(sl, 5)} | lote {round(lot_size, 2)}")
    return trade_id


def finalize_open_trade(close_price, reason="manual"):
    if not open_trade["active"]:
        return None

    direction = open_trade["direction"]
    entry = open_trade["entry"]
    lot_size = open_trade["lot_size"]

    pnl_pips = current_trade_profit_pips(close_price, direction, entry)
    pnl_money = current_trade_profit_money(close_price, direction, entry, lot_size)
    duration_sec = int(time.time() - open_trade["opened_at"]) if open_trade["opened_at"] else 0

    closed = {
        "id": open_trade["id"],
        "source": open_trade["source"],
        "direction": direction,
        "entry": entry,
        "tp": open_trade["tp"],
        "sl": open_trade["sl"],
        "lot_size": lot_size,
        "opened_at": datetime.fromtimestamp(open_trade["opened_at"]).strftime("%Y-%m-%d %H:%M:%S") if open_trade["opened_at"] else None,
        "closed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "duration_sec": duration_sec,
        "duration_human": format_seconds(duration_sec),
        "close_price": round(close_price, 5),
        "pnl_pips": pnl_pips,
        "pnl_money": pnl_money,
        "mfe_pips": round(open_trade["mfe_pips"], 1),
        "mae_pips": round(open_trade["mae_pips"], 1),
        "reason": reason,
    }

    account["balance"] = round(account["balance"] + pnl_money, 2)
    account["closed_pnl"] = round(account["closed_pnl"] + pnl_money, 2)

    if pnl_money >= 0:
        account["wins"] += 1
        account["gross_profit"] = round(account["gross_profit"] + pnl_money, 2)
    else:
        account["losses"] += 1
        account["gross_loss"] = round(account["gross_loss"] + abs(pnl_money), 2)

    account["closed_trades"].append(closed)
    if len(account["closed_trades"]) > MAX_CLOSED_TRADES:
        del account["closed_trades"][:-MAX_CLOSED_TRADES]

    close_open_trade_internal()
    return closed


def close_open_trade_internal():
    open_trade.update({
        "active": False,
        "id": None,
        "source": "manual",
        "entry": None,
        "tp": None,
        "sl": None,
        "direction": None,
        "lot_size": None,
        "opened_at": None,
        "mfe_pips": 0.0,
        "mae_pips": 0.0,
        "best_profit": 0.0,
        "worst_profit": 0.0,
        "peak_progress": 0.0,
        "last_status": None,
        "events": [],
        "close_reason": None,
    })
    cache["open_trade_status"] = None


def summarize_trade_status(direction, pnl_pips, aligned_count, total_count, atr, distance_tp_pips, distance_sl_pips):
    if pnl_pips > 0 and aligned_count >= 2:
        return "La operación sigue razonablemente alineada con el mercado."
    if pnl_pips > 0 and aligned_count < 2:
        return "La operación va a favor, pero con menos respaldo técnico."
    if pnl_pips < 0 and aligned_count >= 2:
        return "La operación retrocede, aunque parte del contexto sigue acompañando."
    if pnl_pips < 0 and aligned_count <= 1:
        return "La operación se deteriora y el contexto apoya poco."
    if atr > 0 and distance_tp_pips > atr * 2.5:
        return "El TP está relativamente lejos para la volatilidad actual."
    if distance_sl_pips < max(atr * 0.8, 3):
        return "El precio está relativamente cerca del SL."
    return "Operación sin ventaja clara en este momento."


def compute_open_trade_status(dashboard):
    if not open_trade["active"] or not dashboard:
        return None

    bid = dashboard.get("bid")
    if bid is None:
        return None

    direction = open_trade["direction"]
    entry = open_trade["entry"]
    tp = open_trade["tp"]
    sl = open_trade["sl"]
    lot_size = open_trade["lot_size"]

    current_price = bid
    pip_value_unit = pip_value_per_lot_eur(current_price) or 0.0
    pip_value_total = round(pip_value_unit * lot_size, 2)

    if direction == "COMPRA":
        pnl_pips = (current_price - entry) * 10000
        distance_tp_pips = (tp - current_price) * 10000
        distance_sl_pips = (current_price - sl) * 10000
    else:
        pnl_pips = (entry - current_price) * 10000
        distance_tp_pips = (current_price - tp) * 10000
        distance_sl_pips = (sl - current_price) * 10000

    pnl_pips = round(pnl_pips, 1)
    distance_tp_pips = round(distance_tp_pips, 1)
    distance_sl_pips = round(distance_sl_pips, 1)
    pnl_money = round(pnl_pips * pip_value_total, 2)

    total_to_tp_pips = round(abs(tp - entry) * 10000, 1)
    total_to_sl_pips = round(abs(entry - sl) * 10000, 1)

    progress_tp = 0.0
    if total_to_tp_pips > 0:
        progress_tp = round(max(0, min(100, (pnl_pips / total_to_tp_pips) * 100)), 1)

    open_trade["mfe_pips"] = max(open_trade["mfe_pips"], pnl_pips)
    open_trade["mae_pips"] = min(open_trade["mae_pips"], pnl_pips)
    open_trade["best_profit"] = max(open_trade["best_profit"], pnl_money)
    open_trade["worst_profit"] = min(open_trade["worst_profit"], pnl_money)
    open_trade["peak_progress"] = max(open_trade["peak_progress"], progress_tp)

    mfe_pips = round(open_trade["mfe_pips"], 1)
    mae_pips = round(open_trade["mae_pips"], 1)
    best_profit = round(open_trade["best_profit"], 2)
    worst_profit = round(open_trade["worst_profit"], 2)
    peak_progress = round(open_trade["peak_progress"], 1)
    pullback_from_best = round(mfe_pips - pnl_pips, 1)

    if pnl_pips > 0:
        status = "A FAVOR"
        status_color = "up"
    elif pnl_pips < 0:
        status = "EN CONTRA"
        status_color = "down"
    else:
        status = "NEUTRAL"
        status_color = "neutral"

    alignments = []
    aligned_count = 0
    considered_count = 0

    for key, label in (("m5_trend", "M5"), ("m15_trend", "M15"), ("h1_trend", "H1")):
        tf_value = dashboard.get(key)
        if not tf_value or tf_value == "Sin datos":
            alignments.append({"tf": label, "result": "Sin datos", "ok": None})
            continue

        considered_count += 1
        if tf_value == "Neutral":
            alignments.append({"tf": label, "result": "Neutral", "ok": None})
            continue

        ok = (tf_value == "Alcista" and direction == "COMPRA") or (tf_value == "Bajista" and direction == "VENTA")
        if ok:
            aligned_count += 1
        alignments.append({"tf": label, "result": tf_value, "ok": ok})

    support_signals = []

    tick_dir = dashboard.get("direction")
    tick_ok = None
    if tick_dir != "LATERAL":
        tick_ok = (tick_dir == "ALCISTA" and direction == "COMPRA") or (tick_dir == "BAJISTA" and direction == "VENTA")
    support_signals.append({"name": "Ticks", "value": tick_dir, "ok": tick_ok})

    ema_trend = dashboard.get("ema_trend")
    ema_ok = (ema_trend == "Alcista" and direction == "COMPRA") or (ema_trend == "Bajista" and direction == "VENTA")
    support_signals.append({"name": "EMA", "value": ema_trend, "ok": ema_ok})

    rsi = dashboard.get("rsi")
    if rsi is not None:
        if direction == "COMPRA":
            rsi_ok = rsi < 70
            rsi_msg = f"{rsi} {'ok' if rsi_ok else 'sobrecomprado'}"
        else:
            rsi_ok = rsi > 30
            rsi_msg = f"{rsi} {'ok' if rsi_ok else 'sobrevendido'}"
        support_signals.append({"name": "RSI", "value": rsi_msg, "ok": rsi_ok})

    atr = dashboard.get("atr") or 0
    risk_level = "MEDIO"
    if distance_sl_pips <= max(atr * 0.8, 3):
        risk_level = "ALTO"
    elif distance_sl_pips >= max(atr * 1.8, 8):
        risk_level = "BAJO"

    alerts = []
    if considered_count > 0 and aligned_count <= 1:
        alerts.append("Poca alineación en temporalidades.")
    if tick_ok is False:
        alerts.append("La presión inmediata de ticks está en contra.")
    if ema_ok is False:
        alerts.append("La tendencia EMA de ticks va en contra.")
    if atr > 0 and distance_tp_pips > atr * 2.5:
        alerts.append("TP lejano respecto a la volatilidad actual.")
    if atr > 0 and distance_sl_pips < atr * 0.8:
        alerts.append("SL relativamente cercano para la volatilidad actual.")
    if pnl_pips > 0 and pullback_from_best >= max(atr, 4):
        alerts.append("Retroceso relevante desde el mejor punto alcanzado.")
    if pnl_pips < 0 and abs(pnl_pips) >= max(atr * 1.2, 5):
        alerts.append("La operación entra en deterioro relevante.")
    if dashboard.get("spread", 0) >= 2.0:
        alerts.append("Spread elevado.")
    if not alerts:
        alerts.append("Sin alertas relevantes ahora mismo.")

    if open_trade["last_status"] != status:
        add_trade_event(f"Estado cambiado a {status}")
        open_trade["last_status"] = status

    summary = summarize_trade_status(direction, pnl_pips, aligned_count, considered_count, atr, distance_tp_pips, distance_sl_pips)

    return {
        "active": True,
        "id": open_trade["id"],
        "source": open_trade["source"],
        "direction": direction,
        "entry": round(entry, 5),
        "tp": round(tp, 5),
        "sl": round(sl, 5),
        "lot_size": round(lot_size, 2),
        "current_price": round(current_price, 5),
        "status": status,
        "status_color": status_color,
        "pnl_pips": pnl_pips,
        "pnl_money": pnl_money,
        "distance_tp_pips": distance_tp_pips,
        "distance_sl_pips": distance_sl_pips,
        "total_to_tp_pips": total_to_tp_pips,
        "total_to_sl_pips": total_to_sl_pips,
        "progress_tp": progress_tp,
        "peak_progress": peak_progress,
        "mfe_pips": mfe_pips,
        "mae_pips": mae_pips,
        "best_profit": best_profit,
        "worst_profit": worst_profit,
        "pullback_from_best": pullback_from_best,
        "pip_value": pip_value_total,
        "risk_level": risk_level,
        "atr": atr,
        "spread": dashboard.get("spread"),
        "time_open_sec": int(time.time() - open_trade["opened_at"]) if open_trade["opened_at"] else 0,
        "time_open_human": format_seconds(int(time.time() - open_trade["opened_at"])) if open_trade["opened_at"] else "0s",
        "aligned_count": aligned_count,
        "considered_count": considered_count,
        "alignments": alignments,
        "support_signals": support_signals,
        "alerts": alerts,
        "summary": summary,
        "events": list(open_trade["events"][-10:])[::-1],
    }

# ──────────────────────────────────────────────
# CUENTA
# ──────────────────────────────────────────────

def compute_account_status(dashboard):
    balance = round(account["balance"], 2)

    open_pnl = 0.0
    margin_used = 0.0
    active_trade = None

    if open_trade["active"] and dashboard and dashboard.get("bid"):
        price = dashboard["bid"]
        open_pnl = current_trade_profit_money(price, open_trade["direction"], open_trade["entry"], open_trade["lot_size"])
        margin_used = round(margin_required_eur(open_trade["lot_size"]), 2)
        active_trade = {
            "id": open_trade["id"],
            "source": open_trade["source"],
            "direction": open_trade["direction"],
            "lot_size": open_trade["lot_size"],
        }

    equity = round(balance + open_pnl, 2)
    free_margin = round(equity - margin_used, 2)
    margin_level = None
    if margin_used > 0:
        margin_level = round((equity / margin_used) * 100, 1)

    total_closed = len(account["closed_trades"])
    wins = account["wins"]
    losses = account["losses"]
    win_rate = round((wins / total_closed) * 100, 1) if total_closed > 0 else 0.0

    gross_profit = round(account["gross_profit"], 2)
    gross_loss = round(account["gross_loss"], 2)
    profit_factor = round(gross_profit / gross_loss, 2) if gross_loss > 0 else None

    recent = list(account["closed_trades"][-8:])[::-1]

    return {
        "balance": balance,
        "equity": equity,
        "open_pnl": round(open_pnl, 2),
        "closed_pnl": round(account["closed_pnl"], 2),
        "margin_used": margin_used,
        "free_margin": free_margin,
        "margin_level": margin_level,
        "wins": wins,
        "losses": losses,
        "total_closed": total_closed,
        "win_rate": win_rate,
        "gross_profit": gross_profit,
        "gross_loss": gross_loss,
        "profit_factor": profit_factor,
        "active_trade": active_trade,
        "recent_closed": recent,
    }

# ──────────────────────────────────────────────
# AUTO GENERADOR DE TRADES
# ──────────────────────────────────────────────

def generate_fake_trade_from_market(dashboard):
    if not dashboard or not dashboard.get("bid"):
        return None

    price = dashboard["bid"]
    atr = dashboard.get("atr") or 4.0
    spread = dashboard.get("spread") or 1.0
    score = dashboard.get("score", 50)

    if score >= 55 and dashboard.get("direction") == "ALCISTA":
        direction = "COMPRA"
    elif score <= 45 and dashboard.get("direction") == "BAJISTA":
        direction = "VENTA"
    else:
        direction = random.choice(["COMPRA", "VENTA"])

    sl_pips = round(max(atr * random.uniform(1.1, 1.8), spread * 2.2, 4.0), 1)
    rr_target = random.uniform(1.4, 2.4)
    tp_pips = round(sl_pips * rr_target, 1)

    lot_size = round(random.choice([0.05, 0.10, 0.15, 0.20, 0.25]), 2)

    if direction == "COMPRA":
        entry = price
        tp = round(entry + tp_pips / 10000, 5)
        sl = round(entry - sl_pips / 10000, 5)
    else:
        entry = price
        tp = round(entry - tp_pips / 10000, 5)
        sl = round(entry + sl_pips / 10000, 5)

    analysis = analyze_trade(entry, tp, sl, direction, lot_size, dashboard)
    if not analysis:
        return None

    return {
        "direction": direction,
        "entry": entry,
        "tp": tp,
        "sl": sl,
        "lot_size": lot_size,
        "analysis": analysis,
    }


def maybe_generate_auto_trade(dashboard):
    if not auto_trader["enabled"]:
        return

    if open_trade["active"]:
        return

    if not dashboard or not dashboard.get("bid"):
        return

    now = time.time()
    if now - auto_trader["last_generated_at"] < auto_trader["cooldown_sec"]:
        return

    setup = generate_fake_trade_from_market(dashboard)
    if not setup:
        return

    analysis = setup["analysis"]
    if analysis["pct"] < auto_trader["min_score"]:
        auto_trader["last_generated_at"] = now
        return

    register_open_trade(
        entry=setup["entry"],
        tp=setup["tp"],
        sl=setup["sl"],
        direction=setup["direction"],
        lot_size=setup["lot_size"],
        source="auto"
    )
    add_trade_event(f"Trade auto generado · score inicial {analysis['pct']}%")
    auto_trader["last_generated_at"] = now


def maybe_autoclose_trade(dashboard):
    if not open_trade["active"] or not dashboard or not dashboard.get("bid"):
        return

    price = dashboard["bid"]
    direction = open_trade["direction"]
    tp = open_trade["tp"]
    sl = open_trade["sl"]

    hit_tp = False
    hit_sl = False

    if direction == "COMPRA":
        if price >= tp:
            hit_tp = True
        elif price <= sl:
            hit_sl = True
    else:
        if price <= tp:
            hit_tp = True
        elif price >= sl:
            hit_sl = True

    if hit_tp:
        finalize_open_trade(price, reason="tp")
        log("Trade cerrado por TP")
    elif hit_sl:
        finalize_open_trade(price, reason="sl")
        log("Trade cerrado por SL")

# ──────────────────────────────────────────────
# BUCLE
# ──────────────────────────────────────────────

def update_loop():
    refresh_every = {"M5": 180, "M15": 420, "H1": 1200}
    last_refresh = {"M5": 0, "M15": 0, "H1": 0}
    queue_index = 0

    while True:
        try:
            now_ts = time.time()

            if not init_done[0]:
                send_command(f"<:1|SUBSCRIBE_SYMBOLS|{SYMBOL}:>")
                time.sleep(1.2)
                init_done[0] = True

            tick = read_market_data()
            if tick:
                tick_history.append({
                    "bid": tick["bid"],
                    "ask": tick["ask"],
                    "time": datetime.now(),
                })
                if len(tick_history) > MAX_TICKS:
                    tick_history.pop(0)

            read_historic_data()

            for tf in ("M5", "M15", "H1"):
                if historic_source[tf] is not None and last_refresh[tf] == 0:
                    last_refresh[tf] = now_ts

            if historic_inflight["tf"] is not None:
                waited = now_ts - historic_inflight["requested_at"]
                if waited > 8:
                    log(f"Timeout esperando histórico de {historic_inflight['tf']}. Se libera la cola.")
                    historic_inflight["tf"] = None
                    historic_inflight["requested_at"] = 0
                    historic_inflight["last_file_mtime"] = 0

            if historic_inflight["tf"] is None:
                missing = [tf for tf in ("M5", "M15", "H1") if len(historic_cache[tf]) < 50]

                if missing:
                    tf = missing[0]
                    if request_historic(tf):
                        last_historic_request[tf] = now_ts
                else:
                    ordered = ["M5", "M15", "H1"]
                    for _ in range(len(ordered)):
                        tf = ordered[queue_index % len(ordered)]
                        queue_index += 1
                        if last_refresh[tf] != 0 and (now_ts - last_refresh[tf] >= refresh_every[tf]):
                            if request_historic(tf):
                                last_refresh[tf] = now_ts
                            break

            result = analyze_ticks()
            if result:
                cache["data"] = result
                maybe_autoclose_trade(result)
                maybe_generate_auto_trade(result)

                if open_trade["active"]:
                    cache["open_trade_status"] = compute_open_trade_status(result)
                else:
                    cache["open_trade_status"] = None

                cache["account_status"] = compute_account_status(result)

        except Exception as e:
            log(f"Error en update_loop: {e}")

        time.sleep(0.5)

# ──────────────────────────────────────────────
# FRONT
# ──────────────────────────────────────────────

app = Flask(__name__)

HTML = """
<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<title>MT4 Dashboard — Seguimiento operativo + cuenta</title>
<style>
* { box-sizing:border-box; margin:0; padding:0; }
body { font-family:'Courier New', monospace; background:#0d1117; color:#e6edf3; padding:24px; font-size:14px; }
h1 { font-size:18px; margin-bottom:18px; color:#58a6ff; letter-spacing:.04em; }
h2 { font-size:12px; color:#8b949e; text-transform:uppercase; letter-spacing:.10em; margin:22px 0 10px; }
.live { display:inline-flex; align-items:center; gap:6px; font-size:11px; margin-left:12px; color:#3fb950; vertical-align:middle; }
.dot { width:7px; height:7px; border-radius:50%; background:#3fb950; display:inline-block; animation:blink 1.2s infinite; }
@keyframes blink { 0%,100%{opacity:1} 50%{opacity:.3} }

.grid6 { display:grid; grid-template-columns:repeat(6,minmax(0,1fr)); gap:10px; margin-bottom:14px; }
.grid5 { display:grid; grid-template-columns:repeat(5,minmax(0,1fr)); gap:10px; margin-bottom:14px; }
.grid4 { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:10px; margin-bottom:14px; }
.grid3 { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:10px; margin-bottom:14px; }
.grid2 { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:10px; margin-bottom:14px; }

.card { background:#161b22; border:1px solid #30363d; border-radius:10px; padding:14px; }
.lbl { font-size:10px; color:#8b949e; text-transform:uppercase; letter-spacing:.07em; margin-bottom:6px; }
.val { font-size:22px; font-weight:600; }
.sub { font-size:11px; color:#8b949e; margin-top:4px; line-height:1.55; }
.muted { color:#8b949e; }
.up { color:#3fb950; }
.down { color:#f85149; }
.neutral { color:#8b949e; }
.warn { color:#d29922; }

.row { display:flex; justify-content:space-between; align-items:center; padding:7px 0; border-bottom:1px solid #21262d; font-size:13px; gap:10px; }
.row:last-child { border:none; padding-bottom:0; }
.rl { color:#8b949e; }

.badge { font-size:11px; padding:3px 10px; border-radius:6px; font-weight:500; display:inline-block; }
.b-up { background:#1a2d1a; color:#3fb950; }
.b-down { background:#2d1a1a; color:#f85149; }
.b-neutral { background:#21262d; color:#8b949e; }
.b-warn { background:#332701; color:#d29922; }

.signal { background:#161b22; border:1px solid #30363d; border-radius:10px; padding:18px; display:flex; justify-content:space-between; align-items:center; margin-bottom:14px; }
.s-dir { font-size:24px; font-weight:700; }
.s-sub { font-size:12px; color:#8b949e; margin-top:4px; line-height:1.6; }
.s-icon { font-size:42px; line-height:1; }

.bar-wrap, .pct-bar { background:#21262d; border-radius:4px; height:8px; margin-top:8px; overflow:hidden; }
.bar-fill, .pct-fill { height:8px; border-radius:4px; }

.waiting { color:#8b949e; font-size:13px; padding:40px 0; text-align:center; line-height:2.3; }

.trade-form { background:#161b22; border:1px solid #30363d; border-radius:10px; padding:18px; margin-bottom:14px; }
.form-grid { display:grid; grid-template-columns:repeat(5,minmax(0,1fr)); gap:10px; margin-bottom:14px; }
.field label { font-size:10px; color:#8b949e; text-transform:uppercase; letter-spacing:.07em; display:block; margin-bottom:5px; }
.field input, .field select {
  width:100%; background:#0d1117; border:1px solid #30363d; border-radius:6px;
  color:#e6edf3; padding:9px 10px; font-family:'Courier New', monospace; font-size:13px;
}
.field input:focus, .field select:focus { outline:none; border-color:#58a6ff; }

.btn-row { display:flex; gap:10px; flex-wrap:wrap; }
.btn {
  background:#21262d; border:1px solid #30363d; color:#e6edf3; padding:10px 16px;
  border-radius:6px; font-family:'Courier New', monospace; font-size:13px; cursor:pointer;
}
.btn:hover { background:#30363d; }
.btn-danger { border-color:#5f2120; background:#2d1a1a; color:#f85149; }
.btn-danger:hover { background:#41201f; }
.btn-green { border-color:#234227; background:#17311c; color:#3fb950; }
.btn-green:hover { background:#214028; }

.result-card { background:#161b22; border:1px solid #30363d; border-radius:10px; padding:18px; margin-bottom:14px; }
.verdict { font-size:20px; font-weight:700; margin-bottom:4px; }
.sig-row { display:flex; justify-content:space-between; align-items:center; padding:7px 0; border-bottom:1px solid #21262d; font-size:12px; gap:10px; }
.sig-row:last-child { border:none; }
.ok-yes { color:#3fb950; }
.ok-no { color:#f85149; }
.ok-neutral { color:#8b949e; }

.alert-box { padding:10px 12px; border-radius:8px; border:1px solid #30363d; background:#0d1117; margin-bottom:8px; font-size:12px; line-height:1.55; }
.timeline-item { padding:8px 0; border-bottom:1px solid #21262d; font-size:12px; }
.timeline-item:last-child { border:none; }
.timeline-time { color:#8b949e; margin-right:8px; }
.disclaimer { font-size:10px; color:#484f58; margin-top:10px; line-height:1.6; }
.debug-src { font-size:10px; color:#484f58; margin-top:8px; line-height:1.5; word-break:break-all; }
.ts { font-size:11px; color:#484f58; text-align:right; margin-top:10px; }

.trade-track { display:grid; grid-template-columns:1.2fr 1fr; gap:12px; margin-bottom:14px; }

.price-lane { background:#161b22; border:1px solid #30363d; border-radius:10px; padding:14px; }
.lane { position:relative; height:18px; background:#0d1117; border:1px solid #30363d; border-radius:999px; margin-top:12px; overflow:hidden; }
.lane-seg-tp { position:absolute; left:50%; top:0; bottom:0; background:rgba(63,185,80,.16); }
.lane-seg-sl { position:absolute; top:0; bottom:0; background:rgba(248,81,73,.16); }
.marker { position:absolute; top:-4px; width:2px; height:26px; background:#58a6ff; }
.marker.green { background:#3fb950; }
.marker.red { background:#f85149; }
.marker.yellow { background:#d29922; }
.marker-label {
  position:absolute; top:-22px; transform:translateX(-50%); font-size:10px; color:#8b949e; white-space:nowrap;
}

.table-mini { width:100%; border-collapse:collapse; font-size:12px; }
.table-mini th, .table-mini td { padding:8px 6px; border-bottom:1px solid #21262d; text-align:left; }
.table-mini th { color:#8b949e; font-size:10px; text-transform:uppercase; letter-spacing:.06em; }
.table-mini tr:last-child td { border-bottom:none; }

@media (max-width:1200px) {
  .grid6, .grid5, .grid4, .grid3, .grid2, .form-grid, .trade-track {
    grid-template-columns:1fr;
  }
  .signal { flex-direction:column; align-items:flex-start; gap:12px; }
  .btn-row { flex-direction:column; }
}
</style>
</head>
<body>

<h1>
  MT4 Dashboard — EUR/USD · Seguimiento operativo + cuenta
  <span id="live-status" class="live" style="display:none;">
    <span class="dot"></span> EN VIVO · <span id="ticks-count">0</span> ticks
  </span>
</h1>

<div id="dashboard-content">
  <div class="waiting">
    Esperando datos de MT4...<br>
    1. EA DWX_Server_MT4 activo en el gráfico<br>
    2. AutoTrading activado<br>
    3. suscribir.py ejecutado
  </div>
</div>

<h2>Cuenta</h2>
<div id="account-panel">
  <div class="result-card"><span class="muted">Esperando datos de cuenta...</span></div>
</div>

<h2>Operación activa</h2>
<div id="open-trade-panel">
  <div class="result-card"><span class="muted">No hay operación registrada.</span></div>
</div>

<h2>Registrar / analizar operación</h2>
<div class="trade-form">
  <div class="form-grid">
    <div class="field">
      <label>Dirección</label>
      <select id="dir">
        <option value="COMPRA">Compra</option>
        <option value="VENTA">Venta</option>
      </select>
    </div>
    <div class="field">
      <label>Precio de entrada</label>
      <input type="number" id="entry" step="0.00001" placeholder="1.14650">
    </div>
    <div class="field">
      <label>Take Profit</label>
      <input type="number" id="tp" step="0.00001" placeholder="1.14850">
    </div>
    <div class="field">
      <label>Stop Loss</label>
      <input type="number" id="sl" step="0.00001" placeholder="1.14450">
    </div>
    <div class="field">
      <label>Lote</label>
      <input type="number" id="lot_size" step="0.01" min="0.01" value="0.10">
    </div>
  </div>

  <div class="btn-row">
    <button class="btn" onclick="analyzeTradeForm()">Analizar operación</button>
    <button class="btn" onclick="registerTradeForm()">Registrar como activa</button>
    <button class="btn btn-green" onclick="generateFakeTrade()">Generar trade ficticio</button>
    <button class="btn" onclick="toggleAutoTrader()"><span id="auto-btn-text">Activar auto trader</span></button>
    <button class="btn btn-danger" onclick="closeTrade()">Cerrar / limpiar operación activa</button>
  </div>

  <div class="sub" style="margin-top:10px">
    El generador automático crea trades ficticios pero plausibles usando el precio real actual, ATR, spread y score del dashboard.
  </div>
</div>

<div id="trade-result"></div>

<div class="ts">Última carga: <span id="last-update">{{ now }}</span></div>

<script>
function escapeHtml(text) {
  if (text === null || text === undefined) return '';
  return String(text)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#039;');
}

function getTradePayload() {
  return {
    direction: document.getElementById('dir').value,
    entry: parseFloat(document.getElementById('entry').value),
    tp: parseFloat(document.getElementById('tp').value),
    sl: parseFloat(document.getElementById('sl').value),
    lot_size: parseFloat(document.getElementById('lot_size').value)
  };
}

function validateTradePayload(payload) {
  if (
    isNaN(payload.entry) ||
    isNaN(payload.tp) ||
    isNaN(payload.sl) ||
    isNaN(payload.lot_size) ||
    payload.lot_size <= 0
  ) {
    return 'Por favor rellena todos los campos correctamente.';
  }
  return null;
}

function showTradeError(msg) {
  document.getElementById('trade-result').innerHTML =
    '<div class="result-card"><span class="down">' + escapeHtml(msg) + '</span></div>';
}

function showTradeInfo(msg, cls='up') {
  document.getElementById('trade-result').innerHTML =
    '<div class="result-card"><span class="' + cls + '">' + escapeHtml(msg) + '</span></div>';
}

function analyzeTradeForm() {
  const payload = getTradePayload();
  const localError = validateTradePayload(payload);
  if (localError) {
    showTradeError(localError);
    return;
  }

  fetch('/analyze_trade', {
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify(payload)
  })
  .then(r => r.json())
  .then(t => {
    if (t.error) {
      showTradeError(t.error);
      return;
    }

    const vc = t.verdict_color === 'up' ? '#3fb950' : t.verdict_color === 'down' ? '#f85149' : '#8b949e';
    const bc = t.pct >= 75 ? '#3fb950' : t.pct >= 50 ? '#8b949e' : '#f85149';
    const cur = t.currency || 'EUR';

    let sigRows = t.signals.map(s => {
      const cls = s.ok === true ? 'ok-yes' : s.ok === false ? 'ok-no' : 'ok-neutral';
      const ico = s.ok === true ? '✅' : s.ok === false ? '❌' : '➖';
      return `<div class="sig-row"><span class="rl">${escapeHtml(s.name)}</span><span class="${cls}">${ico} ${escapeHtml(s.result)}</span></div>`;
    }).join('');

    document.getElementById('trade-result').innerHTML = `
      <div class="result-card">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px;gap:10px;flex-wrap:wrap;">
          <div>
            <div class="verdict" style="color:${vc}">${escapeHtml(t.verdict)}</div>
            <div class="sub">${escapeHtml(t.direction)} · Entrada ${t.entry} · TP ${t.tp} · SL ${t.sl}</div>
          </div>
          <div style="text-align:right">
            <div style="font-size:28px;font-weight:700;color:${vc}">${t.pct}%</div>
            <div class="sub">${t.score}/${t.total} señales a favor</div>
          </div>
        </div>

        <div class="pct-bar"><div class="pct-fill" style="width:${t.pct}%;background:${bc}"></div></div>

        <div class="grid4" style="margin-top:14px">
          <div class="card" style="padding:12px;background:#0d1117">
            <div class="lbl">Lote</div>
            <div style="font-size:16px;font-weight:600;color:#58a6ff">${t.lot_size}</div>
            <div class="sub">volumen</div>
          </div>
          <div class="card" style="padding:12px;background:#0d1117">
            <div class="lbl">TP</div>
            <div style="font-size:16px;font-weight:600;color:#3fb950">${t.tp_pips} pips</div>
            <div class="sub">${t.tp_vs_atr}x ATR</div>
          </div>
          <div class="card" style="padding:12px;background:#0d1117">
            <div class="lbl">SL</div>
            <div style="font-size:16px;font-weight:600;color:#f85149">${t.sl_pips} pips</div>
            <div class="sub">${t.sl_vs_atr}x ATR</div>
          </div>
          <div class="card" style="padding:12px;background:#0d1117">
            <div class="lbl">R:R</div>
            <div style="font-size:16px;font-weight:600;color:#58a6ff">1:${t.rr}</div>
            <div class="sub">${t.rr >= 1.5 ? 'Aceptable ✅' : 'Bajo ⚠️'}</div>
          </div>
        </div>

        <div class="grid2">
          <div class="card" style="padding:12px;background:#0d1117">
            <div class="lbl">Margen requerido</div>
            <div style="font-size:18px;font-weight:700;color:#58a6ff">${t.margin_required} ${cur}</div>
            <div class="sub">estimado para abrir con 1:${t.leverage}</div>
          </div>
          <div class="card" style="padding:12px;background:#0d1117">
            <div class="lbl">Resumen monetario</div>
            <div style="font-size:13px;line-height:1.8;color:#e6edf3">
              Si toca TP: <span style="color:#3fb950">+${t.profit_tp} ${cur}</span><br>
              Si toca SL: <span style="color:#f85149">-${t.loss_sl} ${cur}</span><br>
              Valor aprox: <span style="color:#58a6ff">${t.pip_value} ${cur}/pip</span>
            </div>
          </div>
        </div>

        ${sigRows}

        <div class="disclaimer">
          ⚠️ Este análisis evalúa contexto actual, no predice el futuro.
        </div>
      </div>`;
  })
  .catch(() => showTradeError('Error al analizar la operación.'));
}

function registerTradeForm() {
  const payload = getTradePayload();
  const localError = validateTradePayload(payload);
  if (localError) {
    showTradeError(localError);
    return;
  }

  fetch('/open_trade', {
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify(payload)
  })
  .then(r => r.json())
  .then(t => {
    if (t.error) {
      showTradeError(t.error);
      return;
    }
    showTradeInfo('Operación registrada como activa.');
    refreshOpenTrade();
    refreshAccount();
  })
  .catch(() => showTradeError('No se pudo registrar la operación.'));
}

function generateFakeTrade() {
  fetch('/generate_trade', { method:'POST' })
    .then(r => r.json())
    .then(t => {
      if (t.error) {
        showTradeError(t.error);
        return;
      }
      showTradeInfo('Trade ficticio generado y registrado correctamente.');
      refreshOpenTrade();
      refreshAccount();
    })
    .catch(() => showTradeError('No se pudo generar el trade.'));
}

function toggleAutoTrader() {
  fetch('/toggle_auto_trader', { method:'POST' })
    .then(r => r.json())
    .then(t => {
      if (t.error) {
        showTradeError(t.error);
        return;
      }
      document.getElementById('auto-btn-text').textContent = t.enabled ? 'Desactivar auto trader' : 'Activar auto trader';
      showTradeInfo(t.enabled ? 'Auto trader activado.' : 'Auto trader desactivado.', t.enabled ? 'up' : 'warn');
      refreshAccount();
    })
    .catch(() => showTradeError('No se pudo cambiar el auto trader.'));
}

function closeTrade() {
  fetch('/close_trade', { method:'POST' })
    .then(r => r.json())
    .then(t => {
      if (t.error) {
        showTradeError(t.error);
        return;
      }
      showTradeInfo('Operación activa cerrada/limpiada.', 'warn');
      refreshOpenTrade();
      refreshAccount();
    })
    .catch(() => showTradeError('No se pudo cerrar la operación activa.'));
}

function renderDashboard(d) {
  const liveStatus = document.getElementById('live-status');
  const ticksCount = document.getElementById('ticks-count');
  const dashboard = document.getElementById('dashboard-content');
  const lastUpdate = document.getElementById('last-update');
  const entryInput = document.getElementById('entry');

  if (!d || !d.bid) {
    liveStatus.style.display = 'none';
    dashboard.innerHTML = `
      <div class="waiting">
        Esperando datos de MT4...<br>
        1. EA DWX_Server_MT4 activo en el gráfico<br>
        2. AutoTrading activado<br>
        3. suscribir.py ejecutado
      </div>
    `;
    lastUpdate.textContent = new Date().toLocaleTimeString();
    return;
  }

  liveStatus.style.display = 'inline-flex';
  ticksCount.textContent = d.ticks || 0;

  if (!entryInput.value) {
    entryInput.placeholder = d.bid;
  }

  dashboard.innerHTML = `
    <div class="grid4">
      <div class="card"><div class="lbl">Bid</div><div class="val">${d.bid}</div></div>
      <div class="card"><div class="lbl">Ask</div><div class="val">${d.ask}</div></div>
      <div class="card"><div class="lbl">Spread</div><div class="val">${d.spread}</div><div class="sub">pips</div></div>
      <div class="card">
        <div class="lbl">Momentum</div>
        <div class="val ${d.momentum > 0 ? 'up' : d.momentum < 0 ? 'down' : 'neutral'}">
          ${d.momentum > 0 ? '+' : ''}${d.momentum}
        </div>
        <div class="sub">pips · últimos 10 ticks</div>
      </div>
    </div>

    <h2>Tendencia por temporalidad</h2>
    <div class="grid3">
      <div class="card">
        <div class="lbl">Entrada (M5)</div>
        <div class="val ${d.m5_trend === 'Alcista' ? 'up' : d.m5_trend === 'Bajista' ? 'down' : 'neutral'}">${d.m5_trend}</div>
        <div class="sub">${d.m5_diff !== null && d.m5_diff !== undefined ? d.m5_diff + ' pips diferencia EMA' : 'Cargando...'}</div>
      </div>
      <div class="card">
        <div class="lbl">Operativa (M15)</div>
        <div class="val ${d.m15_trend === 'Alcista' ? 'up' : d.m15_trend === 'Bajista' ? 'down' : 'neutral'}">${d.m15_trend}</div>
        <div class="sub">${d.m15_diff !== null && d.m15_diff !== undefined ? d.m15_diff + ' pips diferencia EMA' : 'Cargando...'}</div>
      </div>
      <div class="card">
        <div class="lbl">Sesgo principal (H1)</div>
        <div class="val ${d.h1_trend === 'Alcista' ? 'up' : d.h1_trend === 'Bajista' ? 'down' : 'neutral'}">${d.h1_trend}</div>
        <div class="sub">${d.h1_diff !== null && d.h1_diff !== undefined ? d.h1_diff + ' pips diferencia EMA' : 'Cargando...'}</div>
      </div>
    </div>

    <div class="debug-src">
      M5 source → ${escapeHtml(d.m5_source || '---')}<br>
      M15 source → ${escapeHtml(d.m15_source || '---')}<br>
      H1 source → ${escapeHtml(d.h1_source || '---')}
    </div>

    <div class="grid2">
      <div class="card">
        <div class="lbl" style="margin-bottom:10px">Indicadores</div>
        <div class="row"><span class="rl">EMA ticks</span><span class="badge ${d.ema_trend === 'Alcista' ? 'b-up' : 'b-down'}">${d.ema_trend}</span></div>
        <div class="row"><span class="rl">RSI</span><span class="badge ${d.rsi && d.rsi > 55 ? 'b-up' : d.rsi && d.rsi < 45 ? 'b-down' : 'b-neutral'}">${d.rsi ?? '--'}</span></div>
        <div class="row"><span class="rl">ATR</span><span class="badge b-neutral">${d.atr} pips</span></div>
        <div class="row"><span class="rl">Score</span><span class="badge ${d.score > 60 ? 'b-up' : d.score < 40 ? 'b-down' : 'b-neutral'}">${d.score}/100</span></div>
      </div>

      <div class="card">
        <div class="lbl" style="margin-bottom:10px">Presión de ticks</div>
        <div class="row"><span class="rl">Compradora</span><span class="up">${d.buy_pct}%</span></div>
        <div class="row"><span class="rl">Vendedora</span><span class="down">${d.sell_pct}%</span></div>

        <div style="margin-top:12px">
          <div style="font-size:10px;color:#8b949e;margin-bottom:4px">Compra vs Venta</div>
          <div class="bar-wrap">
            <div class="bar-fill" style="width:${d.buy_pct}%;background:${d.buy_pct > 52 ? '#3fb950' : d.buy_pct < 48 ? '#f85149' : '#8b949e'}"></div>
          </div>
        </div>

        <div style="margin-top:12px">
          <div style="font-size:10px;color:#8b949e;margin-bottom:4px">Score direccional</div>
          <div class="bar-wrap">
            <div class="bar-fill" style="width:${d.score}%;background:${d.score > 60 ? '#3fb950' : d.score < 40 ? '#f85149' : '#8b949e'}"></div>
          </div>
        </div>
      </div>
    </div>

    <div class="signal">
      <div>
        <div class="s-dir ${d.direction === 'ALCISTA' ? 'up' : d.direction === 'BAJISTA' ? 'down' : 'neutral'}">
          Sesgo ${d.direction} ${d.strength}
        </div>
        <div class="s-sub">Score ${d.score}/100 · RSI ${d.rsi ?? '--'} · M5 ${d.m5_trend} · M15 ${d.m15_trend} · H1 ${d.h1_trend} · ${d.timestamp}</div>
      </div>
      <div class="s-icon ${d.direction === 'ALCISTA' ? 'up' : d.direction === 'BAJISTA' ? 'down' : 'neutral'}">
        ${d.direction === 'ALCISTA' ? '↑' : d.direction === 'BAJISTA' ? '↓' : '→'}
      </div>
    </div>
  `;

  lastUpdate.textContent = new Date().toLocaleTimeString();
}

function renderOpenTradePanel(payload) {
  const root = document.getElementById('open-trade-panel');

  if (!payload || !payload.active) {
    root.innerHTML = '<div class="result-card"><span class="muted">No hay operación registrada.</span></div>';
    return;
  }

  const d = payload;
  const pnlColor = d.pnl_pips > 0 ? '#3fb950' : d.pnl_pips < 0 ? '#f85149' : '#8b949e';
  const statusClass = d.status_color === 'up' ? 'up' : d.status_color === 'down' ? 'down' : 'neutral';
  const riskBadge = d.risk_level === 'BAJO' ? 'b-up' : d.risk_level === 'ALTO' ? 'b-down' : 'b-warn';

  const laneTotal = d.total_to_tp_pips + d.total_to_sl_pips;
  const entryPos = laneTotal > 0 ? (d.total_to_sl_pips / laneTotal) * 100 : 50;
  const tpPos = 100;
  const slPos = 0;

  let currentPos = entryPos;
  if (laneTotal > 0) {
    if (d.direction === 'COMPRA') {
      currentPos = entryPos + ((d.current_price - d.entry) * 10000 / laneTotal) * 100;
    } else {
      currentPos = entryPos - ((d.current_price - d.entry) * 10000 / laneTotal) * 100;
    }
  }
  currentPos = Math.max(0, Math.min(100, currentPos));

  const tpWidth = Math.max(0, 100 - entryPos);
  const slWidth = Math.max(0, entryPos);

  const alignmentRows = d.alignments.map(a => {
    const cls = a.ok === true ? 'ok-yes' : a.ok === false ? 'ok-no' : 'ok-neutral';
    const ico = a.ok === true ? '✅' : a.ok === false ? '❌' : '➖';
    return `<div class="sig-row"><span class="rl">${escapeHtml(a.tf)}</span><span class="${cls}">${ico} ${escapeHtml(a.result)}</span></div>`;
  }).join('');

  const supportRows = d.support_signals.map(s => {
    const cls = s.ok === true ? 'ok-yes' : s.ok === false ? 'ok-no' : 'ok-neutral';
    const ico = s.ok === true ? '✅' : s.ok === false ? '❌' : '➖';
    return `<div class="sig-row"><span class="rl">${escapeHtml(s.name)}</span><span class="${cls}">${ico} ${escapeHtml(s.value)}</span></div>`;
  }).join('');

  const alertsHtml = d.alerts.map(a => `<div class="alert-box">${escapeHtml(a)}</div>`).join('');
  const eventsHtml = d.events.map(e => `
    <div class="timeline-item">
      <span class="timeline-time">${escapeHtml(e.time)}</span>${escapeHtml(e.text)}
    </div>`).join('');

  root.innerHTML = `
    <div class="result-card">
      <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:14px;flex-wrap:wrap;margin-bottom:12px;">
        <div>
          <div class="verdict ${statusClass}">${escapeHtml(d.status)}</div>
          <div class="sub">
            Trade #${d.id} · ${escapeHtml(d.direction)} · ${escapeHtml(d.source)}<br>
            Entrada ${d.entry} · TP ${d.tp} · SL ${d.sl} · lote ${d.lot_size}<br>
            ${escapeHtml(d.summary)}
          </div>
        </div>
        <div style="text-align:right;">
          <div style="font-size:28px;font-weight:700;color:${pnlColor}">
            ${d.pnl_pips > 0 ? '+' : ''}${d.pnl_pips} pips
          </div>
          <div class="sub" style="color:${pnlColor}">
            ${d.pnl_money > 0 ? '+' : ''}${d.pnl_money} EUR
          </div>
        </div>
      </div>

      <div class="trade-track">
        <div class="price-lane">
          <div class="lbl">Mapa de la operación</div>
          <div class="sub">Precio actual ${d.current_price} · Distancia TP ${d.distance_tp_pips} pips · Distancia SL ${d.distance_sl_pips} pips</div>

          <div class="lane">
            <div class="lane-seg-sl" style="left:0;width:${slWidth}%"></div>
            <div class="lane-seg-tp" style="left:${entryPos}%;width:${tpWidth}%"></div>

            <div class="marker red" style="left:${slPos}%"><div class="marker-label">SL</div></div>
            <div class="marker" style="left:${entryPos}%"><div class="marker-label">ENTRY</div></div>
            <div class="marker green" style="left:${tpPos}%"><div class="marker-label">TP</div></div>
            <div class="marker yellow" style="left:${currentPos}%"><div class="marker-label">PRECIO</div></div>
          </div>

          <div style="margin-top:14px">
            <div class="lbl">Progreso hacia TP</div>
            <div class="sub">Actual ${d.progress_tp}% · Máximo ${d.peak_progress}%</div>
            <div class="pct-bar"><div class="pct-fill" style="width:${Math.max(0, Math.min(100, d.progress_tp))}%;background:${pnlColor}"></div></div>
          </div>
        </div>

        <div class="card">
          <div class="lbl">Resumen rápido</div>
          <div class="row"><span class="rl">Tiempo abierta</span><span>${escapeHtml(d.time_open_human)}</span></div>
          <div class="row"><span class="rl">Riesgo inmediato</span><span class="badge ${riskBadge}">${escapeHtml(d.risk_level)}</span></div>
          <div class="row"><span class="rl">Alineación temporal</span><span>${d.aligned_count}/${d.considered_count}</span></div>
          <div class="row"><span class="rl">ATR</span><span>${d.atr} pips</span></div>
          <div class="row"><span class="rl">Spread</span><span>${d.spread} pips</span></div>
          <div class="row"><span class="rl">Valor por pip</span><span>${d.pip_value} EUR</span></div>
          <div class="row"><span class="rl">MFE</span><span class="up">${d.mfe_pips} pips</span></div>
          <div class="row"><span class="rl">MAE</span><span class="down">${d.mae_pips} pips</span></div>
          <div class="row"><span class="rl">Mejor beneficio</span><span class="up">${d.best_profit} EUR</span></div>
          <div class="row"><span class="rl">Peor beneficio</span><span class="down">${d.worst_profit} EUR</span></div>
          <div class="row"><span class="rl">Retroceso desde el mejor punto</span><span>${d.pullback_from_best} pips</span></div>
        </div>
      </div>

      <div class="grid3">
        <div class="card"><div class="lbl" style="margin-bottom:8px">Temporalidades</div>${alignmentRows}</div>
        <div class="card"><div class="lbl" style="margin-bottom:8px">Apoyo técnico</div>${supportRows}</div>
        <div class="card"><div class="lbl" style="margin-bottom:8px">Alertas</div>${alertsHtml}</div>
      </div>

      <div class="grid2">
        <div class="card">
          <div class="lbl" style="margin-bottom:8px">Cronología reciente</div>
          ${eventsHtml || '<div class="muted">Sin eventos.</div>'}
        </div>

        <div class="card">
          <div class="lbl" style="margin-bottom:8px">Lectura humana</div>
          <div style="font-size:13px;line-height:1.8;">
            ${escapeHtml(d.summary)}<br><br>
            ${d.pnl_pips > 0 ? 'La operación está en beneficio flotante.' : d.pnl_pips < 0 ? 'La operación está en pérdida flotante.' : 'La operación está plana.'}
          </div>
        </div>
      </div>
    </div>
  `;
}

function renderAccountPanel(a) {
  const root = document.getElementById('account-panel');
  if (!a) {
    root.innerHTML = '<div class="result-card"><span class="muted">Esperando datos de cuenta...</span></div>';
    return;
  }

  const pnlCls = a.open_pnl > 0 ? 'up' : a.open_pnl < 0 ? 'down' : 'neutral';
  const eqCls = a.equity >= a.balance ? 'up' : 'down';
  const pfText = a.profit_factor === null ? '--' : a.profit_factor;
  const mlText = a.margin_level === null ? '--' : a.margin_level + '%';
  const autoEnabled = a.auto_trader_enabled === true;

  let recentRows = '';
  if (a.recent_closed && a.recent_closed.length) {
    recentRows = `
      <table class="table-mini">
        <thead>
          <tr>
            <th>ID</th><th>Tipo</th><th>Dir</th><th>Pips</th><th>PnL</th><th>Motivo</th>
          </tr>
        </thead>
        <tbody>
          ${a.recent_closed.map(t => `
            <tr>
              <td>#${t.id}</td>
              <td>${escapeHtml(t.source)}</td>
              <td>${escapeHtml(t.direction)}</td>
              <td class="${t.pnl_pips >= 0 ? 'up' : 'down'}">${t.pnl_pips >= 0 ? '+' : ''}${t.pnl_pips}</td>
              <td class="${t.pnl_money >= 0 ? 'up' : 'down'}">${t.pnl_money >= 0 ? '+' : ''}${t.pnl_money}</td>
              <td>${escapeHtml(t.reason)}</td>
            </tr>
          `).join('')}
        </tbody>
      </table>
    `;
  } else {
    recentRows = '<div class="muted">Sin operaciones cerradas todavía.</div>';
  }

  root.innerHTML = `
    <div class="grid6">
      <div class="card"><div class="lbl">Balance</div><div class="val">${a.balance}</div><div class="sub">EUR</div></div>
      <div class="card"><div class="lbl">Equity</div><div class="val ${eqCls}">${a.equity}</div><div class="sub">balance + flotante</div></div>
      <div class="card"><div class="lbl">P&L flotante</div><div class="val ${pnlCls}">${a.open_pnl > 0 ? '+' : ''}${a.open_pnl}</div><div class="sub">EUR</div></div>
      <div class="card"><div class="lbl">Margen usado</div><div class="val">${a.margin_used}</div><div class="sub">EUR</div></div>
      <div class="card"><div class="lbl">Margen libre</div><div class="val">${a.free_margin}</div><div class="sub">EUR</div></div>
      <div class="card"><div class="lbl">Nivel de margen</div><div class="val">${mlText}</div><div class="sub">${a.margin_used > 0 ? 'equity / margen' : 'sin trade activo'}</div></div>
    </div>

    <div class="grid4">
      <div class="card">
        <div class="lbl">Resultado realizado</div>
        <div class="val ${a.closed_pnl >= 0 ? 'up' : 'down'}">${a.closed_pnl >= 0 ? '+' : ''}${a.closed_pnl}</div>
        <div class="sub">beneficio acumulado cerrado</div>
      </div>
      <div class="card">
        <div class="lbl">Operaciones</div>
        <div class="val">${a.total_closed}</div>
        <div class="sub">${a.wins} ganadas · ${a.losses} perdidas</div>
      </div>
      <div class="card">
        <div class="lbl">Win rate</div>
        <div class="val">${a.win_rate}%</div>
        <div class="sub">sobre trades cerrados</div>
      </div>
      <div class="card">
        <div class="lbl">Profit factor</div>
        <div class="val">${pfText}</div>
        <div class="sub">gross profit / gross loss</div>
      </div>
    </div>

    <div class="grid3">
      <div class="card">
        <div class="lbl">Ganancias / pérdidas brutas</div>
        <div class="row"><span class="rl">Gross profit</span><span class="up">+${a.gross_profit}</span></div>
        <div class="row"><span class="rl">Gross loss</span><span class="down">-${a.gross_loss}</span></div>
        <div class="row"><span class="rl">Trade activo</span><span>${a.active_trade ? '#' + a.active_trade.id + ' · ' + a.active_trade.direction : 'No'}</span></div>
      </div>

      <div class="card">
        <div class="lbl">Auto trader</div>
        <div class="row"><span class="rl">Estado</span><span class="badge ${autoEnabled ? 'b-up' : 'b-neutral'}">${autoEnabled ? 'ACTIVO' : 'INACTIVO'}</span></div>
        <div class="row"><span class="rl">Cooldown</span><span>${a.auto_trader_cooldown}s</span></div>
        <div class="row"><span class="rl">Score mínimo</span><span>${a.auto_trader_min_score}%</span></div>
      </div>

      <div class="card">
        <div class="lbl">Lectura rápida</div>
        <div style="font-size:13px; line-height:1.8;">
          Balance ${a.balance} EUR, equity ${a.equity} EUR.
          ${a.open_pnl !== 0 ? 'Hay exposición flotante de ' + (a.open_pnl > 0 ? '+' : '') + a.open_pnl + ' EUR.' : 'No hay P&L flotante relevante.'}
          ${a.total_closed > 0 ? 'Win rate ' + a.win_rate + '%.' : 'Aún no hay trades cerrados.'}
        </div>
      </div>
    </div>

    <div class="card">
      <div class="lbl" style="margin-bottom:10px">Historial reciente de trades cerrados</div>
      ${recentRows}
    </div>
  `;
}

function refreshOpenTrade() {
  fetch('/trade_status')
    .then(r => r.json())
    .then(d => renderOpenTradePanel(d))
    .catch(err => console.error('Error actualizando operación:', err));
}

function refreshAccount() {
  fetch('/account_status')
    .then(r => r.json())
    .then(d => {
      renderAccountPanel(d);
      document.getElementById('auto-btn-text').textContent = d.auto_trader_enabled ? 'Desactivar auto trader' : 'Activar auto trader';
    })
    .catch(err => console.error('Error actualizando cuenta:', err));
}

function refreshDashboard() {
  fetch('/api')
    .then(r => r.json())
    .then(d => renderDashboard(d))
    .catch(err => console.error('Error actualizando dashboard:', err));
}

refreshDashboard();
refreshOpenTrade();
refreshAccount();
setInterval(refreshDashboard, 2000);
setInterval(refreshOpenTrade, 1000);
setInterval(refreshAccount, 1500);
</script>
</body>
</html>
"""

# ──────────────────────────────────────────────
# RUTAS
# ──────────────────────────────────────────────

@app.route("/")
def index():
    return render_template_string(HTML, now=datetime.now().strftime("%H:%M:%S"))


@app.route("/api")
def api():
    return jsonify(cache.get("data") or {})


@app.route("/analyze_trade", methods=["POST"])
def analyze_trade_route():
    body = request.get_json()
    try:
        entry = float(body["entry"])
        tp = float(body["tp"])
        sl = float(body["sl"])
        lot_size = float(body["lot_size"])
        direction = body["direction"]
    except Exception:
        return jsonify({"error": "Datos inválidos"}), 400

    validation_error = validate_trade_inputs(entry, tp, sl, direction, lot_size)
    if validation_error:
        return jsonify({"error": validation_error}), 400

    result = analyze_trade(entry, tp, sl, direction, lot_size, cache.get("data"))
    if not result:
        return jsonify({"error": "Sin datos de mercado aún. Espera unos segundos."}), 400

    cache["trade_analysis"] = result
    return jsonify(result)


@app.route("/open_trade", methods=["POST"])
def open_trade_route():
    if open_trade["active"]:
        return jsonify({"error": "Ya hay una operación activa. Ciérrala antes de registrar otra."}), 400

    body = request.get_json()
    try:
        entry = float(body["entry"])
        tp = float(body["tp"])
        sl = float(body["sl"])
        lot_size = float(body["lot_size"])
        direction = body["direction"]
    except Exception:
        return jsonify({"error": "Datos inválidos"}), 400

    validation_error = validate_trade_inputs(entry, tp, sl, direction, lot_size)
    if validation_error:
        return jsonify({"error": validation_error}), 400

    register_open_trade(entry, tp, sl, direction, lot_size, source="manual")

    if cache.get("data"):
        cache["open_trade_status"] = compute_open_trade_status(cache["data"])
        cache["account_status"] = compute_account_status(cache["data"])

    return jsonify({"ok": True})


@app.route("/generate_trade", methods=["POST"])
def generate_trade_route():
    if open_trade["active"]:
        return jsonify({"error": "Ya hay una operación activa. Ciérrala antes de generar otra."}), 400

    dashboard = cache.get("data")
    if not dashboard:
        return jsonify({"error": "Sin datos de mercado todavía."}), 400

    setup = generate_fake_trade_from_market(dashboard)
    if not setup:
        return jsonify({"error": "No se pudo generar el trade."}), 400

    register_open_trade(
        entry=setup["entry"],
        tp=setup["tp"],
        sl=setup["sl"],
        direction=setup["direction"],
        lot_size=setup["lot_size"],
        source="auto"
    )
    add_trade_event(f"Trade ficticio generado · score inicial {setup['analysis']['pct']}%")

    cache["open_trade_status"] = compute_open_trade_status(dashboard)
    cache["account_status"] = compute_account_status(dashboard)

    return jsonify({"ok": True, "trade": setup})


@app.route("/toggle_auto_trader", methods=["POST"])
def toggle_auto_trader_route():
    auto_trader["enabled"] = not auto_trader["enabled"]
    return jsonify({"ok": True, "enabled": auto_trader["enabled"]})


@app.route("/close_trade", methods=["POST"])
def close_trade_route():
    if not open_trade["active"]:
        return jsonify({"ok": True})

    dashboard = cache.get("data")
    price = dashboard["bid"] if dashboard and dashboard.get("bid") else open_trade["entry"]
    finalize_open_trade(price, reason="manual")

    if dashboard:
        cache["account_status"] = compute_account_status(dashboard)

    return jsonify({"ok": True})


@app.route("/trade_status")
def trade_status():
    if not open_trade["active"]:
        return jsonify({"active": False})

    current = cache.get("open_trade_status")
    if current:
        return jsonify(current)

    if cache.get("data"):
        current = compute_open_trade_status(cache["data"])
        if current:
            cache["open_trade_status"] = current
            return jsonify(current)

    return jsonify({"active": True, "waiting": True})


@app.route("/account_status")
def account_status_route():
    dashboard = cache.get("data")
    status = compute_account_status(dashboard)

    status["auto_trader_enabled"] = auto_trader["enabled"]
    status["auto_trader_cooldown"] = auto_trader["cooldown_sec"]
    status["auto_trader_min_score"] = auto_trader["min_score"]

    cache["account_status"] = status
    return jsonify(status)

# ──────────────────────────────────────────────
# MAIN
# ──────────────────────────────────────────────

if __name__ == "__main__":
    print("=" * 70)
    print("  MT4 Dashboard — EURUSD · Seguimiento operativo + cuenta + auto")
    print("  http://localhost:5050")
    print("=" * 70)

    t = threading.Thread(target=update_loop, daemon=True)
    t.start()

    app.run(host="0.0.0.0", port=5050, debug=False)