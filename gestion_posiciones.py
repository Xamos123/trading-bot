import requests
from requests.auth import HTTPBasicAuth
import pandas as pd
import pandas_ta_classic as ta
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import json
import os
import time
import pandas_market_calendars as mcal

# --- LEER CLAVES DESDE GITHUB SECRETS ---
ALPACA_KEY = os.environ.get("ALPACA_KEY")
ALPACA_SECRET = os.environ.get("ALPACA_SECRET")
T212_KEY = os.environ.get("T212_KEY")
T212_SECRET = os.environ.get("T212_SECRET")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

variables = {
    "ALPACA_KEY": ALPACA_KEY,
    "ALPACA_SECRET": ALPACA_SECRET,
    "T212_KEY": T212_KEY,
    "T212_SECRET": T212_SECRET,
    "TELEGRAM_TOKEN": TELEGRAM_TOKEN,
    "TELEGRAM_CHAT_ID": TELEGRAM_CHAT_ID,
}
faltan = [k for k, v in variables.items() if not v]
if faltan:
    print(f"❌ Faltan variables de entorno (secrets): {faltan}")
    exit(1)

# Demo: https://demo.trading212.com/api/v0
# Real: https://live.trading212.com/api/v0
T212_BASE_URL = "https://demo.trading212.com/api/v0"

if os.environ.get("STOP_TRADING") == "1" or os.path.exists("STOP_TRADING"):
    print("🛑 STOP_TRADING activo. El guardián no modificará nada.")
    exit(0)

auth = HTTPBasicAuth(T212_KEY, T212_SECRET)
alpaca_client = StockHistoricalDataClient(ALPACA_KEY, ALPACA_SECRET)

PERIODOS_CHANDELIER = 22
MULTIPLICADOR_ATR = 3.0
DIAS_SALIDA_POR_TIEMPO = 15
BENEFICIO_PARCIAL = 0.10

TZ_MADRID = ZoneInfo("Europe/Madrid")
TZ_NY = ZoneInfo("America/New_York")

def ahora_madrid():
    return datetime.now(TZ_MADRID)

def hoy_madrid_str():
    return ahora_madrid().strftime('%Y-%m-%d')

def mercado_abierto_nyse():
    try:
        ahora_ny = datetime.now(TZ_NY)
        nyse = mcal.get_calendar('XNYS')
        hoy_ny = ahora_ny.strftime('%Y-%m-%d')
        sched = nyse.schedule(start_date=hoy_ny, end_date=hoy_ny)
        if sched.empty:
            return False
        market_open = sched.iloc[0]['market_open'].tz_convert(TZ_NY).to_pydatetime()
        market_close = sched.iloc[0]['market_close'].tz_convert(TZ_NY).to_pydatetime()
        return market_open <= ahora_ny < market_close
    except Exception as e:
        print(f"⚠️ Error comprobando horario NYSE: {e}. Se asume cerrado.")
        return False

def enviar_telegram(mensaje):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {"chat_id": TELEGRAM_CHAT_ID, "text": mensaje, "parse_mode": "HTML"}
    try:
        requests.post(url, json=payload, timeout=10)
    except Exception as e:
        print(f"Error enviando Telegram: {e}")

def peticion_t212(url, metodo="GET", json_data=None):
    intentos = 3 if metodo == "GET" else 1
    espera = 3
    for intento in range(intentos):
        try:
            if metodo == "GET":
                resp = requests.get(url, auth=auth, timeout=12)
            elif metodo == "POST":
                resp = requests.post(url, json=json_data, auth=auth, timeout=15)
            elif metodo == "DELETE":
                resp = requests.delete(url, auth=auth, timeout=15)
            else:
                return None

            if resp.status_code in [200, 201, 204]:
                return resp

            if resp.status_code == 429 and metodo == "GET":
                try:
                    data = resp.json()
                    wait = int(data.get("retryAfterSeconds", espera))
                except Exception:
                    wait = espera
                time.sleep(min(max(wait, 3), 30))
                espera += 5
                continue

            print(f"HTTP {resp.status_code} en {metodo} {url}: {resp.text[:200]}")
            if metodo != "GET":
                return None
        except Exception as e:
            print(f"Error de red en {metodo} {url}: {e}")
            if metodo != "GET":
                return None
        if metodo == "GET":
            time.sleep(espera)
            espera += 5
    return None

def cargar_json(nombre, defecto):
    if os.path.exists(nombre):
        try:
            with open(nombre, 'r') as f:
                return json.load(f)
        except Exception:
            return defecto
    return defecto

def guardar_json(nombre, datos):
    try:
        with open(nombre, 'w') as f:
            json.dump(datos, f, indent=4)
    except Exception as e:
        print(f"Error guardando {nombre}: {e}")

def cargar_meta():
    return cargar_json('posiciones_meta.json', {})

def guardar_meta(meta):
    guardar_json('posiciones_meta.json', meta)

def cargar_cooldowns():
    return cargar_json('cooldowns.json', {})

def guardar_en_cooldown(ticker):
    cooldowns = cargar_cooldowns()
    cooldowns[ticker] = hoy_madrid_str()
    guardar_json('cooldowns.json', cooldowns)

def actualizar_circuit_breaker_guardian():
    resp = peticion_t212(f"{T212_BASE_URL}/equity/account/cash")
    if not resp:
        return
    try:
        data = resp.json()
        equity = float(data.get('total', 0) or 0)
    except Exception:
        return
    if equity <= 0:
        return
    cb = cargar_json('circuit_breaker.json', {"equity_max": 0.0, "pausado_hasta": ""})
    max_prev = float(cb.get('equity_max', 0) or 0)
    if equity > max_prev:
        cb['equity_max'] = equity
        guardar_json('circuit_breaker.json', cb)
        print(f"📈 Circuit breaker equity_max actualizado a {equity:.2f} EUR")

def obtener_posiciones():
    resp = peticion_t212(f"{T212_BASE_URL}/equity/portfolio")
    if resp:
        try:
            return resp.json()
        except Exception:
            return []
    return None

def obtener_todas_ordenes():
    resp = peticion_t212(f"{T212_BASE_URL}/equity/orders")
    if resp:
        try:
            return resp.json()
        except Exception:
            return None
    return None

def stops_de_ticker(ordenes_list, ticker_t212):
    if not ordenes_list:
        return []
    return [o for o in ordenes_list if o.get('ticker') == ticker_t212 and o.get('type') == 'STOP']

def cancelar_orden(orden_id):
    resp = peticion_t212(f"{T212_BASE_URL}/equity/orders/{orden_id}", metodo="DELETE")
    return resp is not None

def colocar_stop(ticker_t212, precio_stop, cantidad):
    orden = {
        "ticker": ticker_t212,
        "quantity": -abs(cantidad),
        "stopPrice": round(float(precio_stop), 2),
        "timeValidity": "GOOD_TILL_CANCEL"
    }
    resp = peticion_t212(f"{T212_BASE_URL}/equity/orders/stop", metodo="POST", json_data=orden)
    return resp is not None

def vender_acciones(ticker_t212, cantidad):
    orden = {"ticker": ticker_t212, "quantity": -abs(cantidad)}
    resp = peticion_t212(f"{T212_BASE_URL}/equity/orders/market", metodo="POST", json_data=orden)
    return resp is not None

def comprobar_stops_disparados():
    resp = peticion_t212(f"{T212_BASE_URL}/equity/history/orders")
    if not resp:
        return
    try:
        items = resp.json().get('items', [])
    except Exception:
        return

    hoy = hoy_madrid_str()
    cooldowns = cargar_cooldowns()

    for item in items:
        orden = item.get('order', {})
        if orden.get('type') == 'STOP' and orden.get('status') == 'FILLED':
            fecha_orden = orden.get('dateModified', '')[:10]
            if fecha_orden == hoy:
                ticker = orden.get('ticker', '').replace('_US_EQ', '').strip().upper()
                if not ticker:
                    continue
                if cooldowns.get(ticker) == hoy:
                    continue
                guardar_en_cooldown(ticker)
                enviar_telegram(
                    f"⚠️ <b>STOP LOSS EJECUTADO</b>\nActivo: {ticker}\n"
                    f"Se ha vendido la posición. Cooldown de 3 días activado."
                )

def ejecutar_guardian():
    print(f"[{ahora_madrid().strftime('%H:%M:%S')}] Iniciando revisión...")
    actualizar_circuit_breaker_guardian()
    comprobar_stops_disparados()

    posiciones = obtener_posiciones()
    if posiciones is None:
        print("❌ No se pudo consultar /equity/portfolio. Abortando.")
        enviar_telegram("❌ <b>Error</b>: No se pudo consultar /equity/portfolio en T212. Guardián abortado.")
        exit(1)

    ordenes_todas = obtener_todas_ordenes()
    if ordenes_todas is None:
        print("❌ No se pudo consultar /equity/orders. Abortando.")
        enviar_telegram("❌ <b>Error</b>: No se pudo consultar órdenes en T212. Guardián abortado.")
        exit(1)

    meta = cargar_meta()

    tickers_actuales = [p.get('ticker') for p in posiciones if p.get('ticker')]
    tickers_compra_pendiente = set()
    for o in ordenes_todas:
        try:
            if (o.get('quantity', 0) or 0) > 0:
                t = (o.get('ticker') or '').strip()
                if t:
                    tickers_compra_pendiente.add(t)
        except Exception:
            pass

    for t in list(meta.keys()):
        if t in tickers_actuales:
            continue
        if t in tickers_compra_pendiente:
            # Orden de compra aún pendiente: conservar meta hasta que se ejecute o cancele
            continue
        info = meta.get(t, {})
        if not info.get('visto_en_cartera', False):
            try:
                fecha_ent = datetime.strptime(info.get('fecha_entrada', ''), '%Y-%m-%d').date()
                if (ahora_madrid().date() - fecha_ent).days <= 2:
                    enviar_telegram(
                        f"⚠️ <b>ORDEN NO EJECUTADA</b>\nActivo: {t.replace('_US_EQ','').strip().upper()}\n"
                        f"No está en cartera ni hay compra pendiente. Posible rechazo o cancelación."
                    )
            except Exception:
                pass
        del meta[t]
    guardar_meta(meta)

    abierto = mercado_abierto_nyse()

    for posicion in posiciones:
        ticker_t212 = posicion.get('ticker')
        if not ticker_t212:
            continue
        cantidad = float(posicion.get('quantity', 0) or 0)
        if cantidad <= 0:
            continue

        precio_actual = float(posicion.get('currentPrice', 0) or 0)
        precio_medio = float(posicion.get('averagePrice', precio_actual) or precio_actual)
        ticker_alpaca = ticker_t212.replace('_US_EQ', '').strip().upper()

        if ticker_t212 not in meta:
            meta[ticker_t212] = {
                "fecha_entrada": hoy_madrid_str(),
                "precio_entrada": precio_medio,
                "precio_entrada_senal_usd": None,
                "stop_inicial_usd": None,
                "R_usd": None,
                "beneficio_parcial_tomado": False,
                "cantidad": cantidad,
                "slippage_auditado": False,
                "visto_en_cartera": True
            }
            guardar_meta(meta)

        info_meta = meta[ticker_t212]
        changed_meta = False

        if not info_meta.get('visto_en_cartera', False):
            info_meta['visto_en_cartera'] = True
            changed_meta = True

        if precio_medio > 0 and abs(float(info_meta.get('precio_entrada', 0) or 0) - precio_medio) > 1e-6:
            info_meta['precio_entrada'] = precio_medio
            changed_meta = True
        if abs(float(info_meta.get('cantidad', 0) or 0) - cantidad) > 1e-6:
            info_meta['cantidad'] = cantidad
            changed_meta = True

        # Auditoría de slippage (una vez por posición)
        if not info_meta.get('slippage_auditado', False):
            precio_senal = info_meta.get('precio_entrada_senal_usd')
            if precio_senal is not None and float(precio_senal) > 0 and precio_medio > 0:
                precio_senal = float(precio_senal)
                slippage_pct = (precio_medio / precio_senal) - 1
                info_meta['slippage_pct'] = round(slippage_pct, 4)
                info_meta['precio_entrada_real
