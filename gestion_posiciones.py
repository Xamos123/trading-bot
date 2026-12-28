import requests
from requests.auth import HTTPBasicAuth
import pandas as pd
import pandas_ta_classic as ta
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame
from datetime import datetime, timedelta
import json
import os
import time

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

T212_BASE_URL = "https://demo.trading212.com/api/v0"
auth = HTTPBasicAuth(T212_KEY, T212_SECRET)
alpaca_client = StockHistoricalDataClient(ALPACA_KEY, ALPACA_SECRET)

PERIODOS_CHANDELIER = 22
MULTIPLICADOR_ATR = 3.0
DIAS_SALIDA_POR_TIEMPO = 15
BENEFICIO_PARCIAL = 0.10

# --- FUNCIONES AUXILIARES ---
def enviar_telegram(mensaje):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {"chat_id": TELEGRAM_CHAT_ID, "text": mensaje, "parse_mode": "HTML"}
    try:
        requests.post(url, json=payload, timeout=10)
    except Exception as e:
        print(f"Error enviando Telegram: {e}")

def peticion_t212(url, metodo="GET", json_data=None):
    """Petición con reintentos y timeout para Trading 212."""
    for intento in range(3):
        try:
            if metodo == "GET":
                resp = requests.get(url, auth=auth, timeout=10)
            elif metodo == "POST":
                resp = requests.post(url, json=json_data, auth=auth, timeout=10)
            elif metodo == "DELETE":
                resp = requests.delete(url, auth=auth, timeout=10)
            else:
                return None
            if resp.status_code in [200, 201, 204]:
                return resp
            print(f"HTTP {resp.status_code} en {metodo} {url}: {resp.text[:200]}")
        except Exception as e:
            print(f"Error de red en {metodo} {url}: {e}")
        time.sleep(3)
    return None

def cargar_meta():
    if os.path.exists('posiciones_meta.json'):
        with open('posiciones_meta.json', 'r') as f:
            return json.load(f)
    return {}

def guardar_meta(meta):
    with open('posiciones_meta.json', 'w') as f:
        json.dump(meta, f, indent=4)

def cargar_cooldowns():
    if os.path.exists('cooldowns.json'):
        with open('cooldowns.json', 'r') as f:
            return json.load(f)
    return {}

def guardar_en_cooldown(ticker):
    cooldowns = cargar_cooldowns()
    cooldowns[ticker] = datetime.now().strftime('%Y-%m-%d')
    with open('cooldowns.json', 'w') as f:
        json.dump(cooldowns, f, indent=4)

def obtener_posiciones():
    resp = peticion_t212(f"{T212_BASE_URL}/equity/portfolio")
    if resp:
        try:
            return resp.json()
        except:
            return []
    return None  # None indica fallo de conexión

def obtener_ordenes_stop(ticker_t212):
    resp = peticion_t212(f"{T212_BASE_URL}/equity/orders")
    if resp:
        try:
            return [o for o in resp.json() if o.get('ticker') == ticker_t212 and o.get('type') == 'STOP']
        except:
            return []
    return []

def cancelar_orden(orden_id):
    resp = peticion_t212(f"{T212_BASE_URL}/equity/orders/{orden_id}", metodo="DELETE")
    return resp is not None

def colocar_stop(ticker_t212, precio_stop, cantidad):
    orden = {
        "ticker": ticker_t212,
        "quantity": -abs(cantidad),
        "stopPrice": precio_stop,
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
    except:
        return

    hoy = datetime.now().strftime('%Y-%m-%d')
    cooldowns = cargar_cooldowns()

    for item in items:
        orden = item.get('order', {})
        if orden.get('type') == 'STOP' and orden.get('status') == 'FILLED':
            fecha_orden = orden.get('dateModified', '')[:10]
            if fecha_orden == hoy:
                ticker = orden.get('ticker', '').replace('_US_EQ', '').strip().upper()
                if not ticker:
                    continue
                # Evitar notificar dos veces el mismo día
                if cooldowns.get(ticker) == hoy:
                    continue
                guardar_en_cooldown(ticker)
                enviar_telegram(
                    f"⚠️ <b>STOP LOSS EJECUTADO</b>\n"
                    f"Activo: {ticker}\n"
                    f"Se ha vendido la posición. Cooldown de 3 días activado."
                )

# --- LÓGICA PRINCIPAL DEL GUARDIÁN ---
def ejecutar_guardian():
    print(f"[{datetime.now().strftime('%H:%M:%S')}] Iniciando revisión...")
    comprobar_stops_disparados()

    posiciones = obtener_posiciones()
    if posiciones is None:
        print("❌ No se pudo consultar /equity/portfolio. Abortando.")
        return

    meta = cargar_meta()

    # Limpiar posiciones que ya no existen
    tickers_actuales = [p.get('ticker') for p in posiciones if p.get('ticker')]
    for t in list(meta.keys()):
        if t not in tickers_actuales:
            del meta[t]
    guardar_meta(meta)

    for posicion in posiciones:
        ticker_t212 = posicion.get('ticker')
        if not ticker_t212:
            continue
        cantidad = float(posicion.get('quantity', 0))
        if cantidad <= 0:
            continue

        precio_actual = float(posicion.get('currentPrice', 0))
        precio_medio = float(posicion.get('averagePrice', precio_actual))
        ticker_alpaca = ticker_t212.replace('_US_EQ', '').strip().upper()

        if ticker_t212 not in meta:
            meta[ticker_t212] = {
                "fecha_entrada": datetime.now().strftime('%Y-%m-%d'),
                "precio_entrada": precio_medio,
                "beneficio_parcial_tomado": False
            }
            guardar_meta(meta)

        info_meta = meta[ticker_t212]
        dias_abiertos = (datetime.now() - datetime.strptime(info_meta['fecha_entrada'], '%Y-%m-%d')).days
        beneficio_pct = (precio_actual - precio_medio) / precio_medio if precio_medio > 0 else 0

        # 1) Salida por tiempo
        if dias_abiertos >= DIAS_SALIDA_POR_TIEMPO and beneficio_pct < 0.01:
            if vender_acciones(ticker_t212, cantidad):
                enviar_telegram(
                    f"⏰ <b>SALIDA POR TIEMPO</b>\n"
                    f"Activo: {ticker_alpaca}\n"
                    f"{dias_abiertos} días plano. Cerrando posición."
                )
                for o in obtener_ordenes_stop(ticker_t212):
                    cancelar_orden(o['id'])
                guardar_en_cooldown(ticker_alpaca)
                del meta[ticker_t212]
                guardar_meta(meta)
            continue

        # 2) Beneficio parcial
        if beneficio_pct >= BENEFICIO_PARCIAL and not info_meta.get('beneficio_parcial_tomado', False):
            cantidad_a_vender = cantidad / 2
            if vender_acciones(ticker_t212, cantidad_a_vender):
                enviar_telegram(
                    f"💰 <b>BENEFICIO PARCIAL</b>\n"
                    f"Activo: {ticker_alpaca}\n"
                    f"Subida del {beneficio_pct*100:.1f}%. Vendida la mitad."
                )
                info_meta['beneficio_parcial_tomado'] = True
                guardar_meta(meta)
                cantidad = cantidad - cantidad_a_vender
                for o in obtener_ordenes_stop(ticker_t212):
                    cancelar_orden(o['id'])

        # 3) Stop Chandelier
        try:
            req = StockBarsRequest(
                symbol_or_symbols=ticker_alpaca,
                timeframe=TimeFrame.Day,
                start=datetime.now() - timedelta(days=60),
                feed='iex'
            )
            bars = alpaca_client.get_stock_bars(req)
            df = bars.df.reset_index(level=0, drop=True)
            if df.empty:
                continue

            df.ta.atr(length=PERIODOS_CHANDELIER, append=True)
            atr_actual = float(df.iloc[-1][f'ATRr_{PERIODOS_CHANDELIER}'])
            maximo_reciente = float(df['high'].rolling(window=PERIODOS_CHANDELIER).max().iloc[-1])

            nuevo_stop = round(maximo_reciente - (atr_actual * MULTIPLICADOR_ATR), 2)
            if nuevo_stop <= 0:
                continue

            ordenes_actuales = obtener_ordenes_stop(ticker_t212)

            if not ordenes_actuales:
                if colocar_stop(ticker_t212, nuevo_stop, cantidad):
                    print(f"Stop colocado para {ticker_alpaca}: {nuevo_stop} ({cantidad} acc.)")
            else:
                for orden in ordenes_actuales:
                    try:
                        orden_stop = float(orden.get('stopPrice', 0))
                        orden_qty = abs(float(orden.get('quantity', 0)))
                    except:
                        orden_stop = 0
                        orden_qty = 0

                    # Actualizar si sube el stop O si cambia la cantidad
                    if nuevo_stop > orden_stop or abs(orden_qty - cantidad) > 1e-4:
                        if cancelar_orden(orden['id']):
                            if colocar_stop(ticker_t212, nuevo_stop, cantidad):
                                enviar_telegram(
                                    f"🛡️ <b>STOP ACTUALIZADO</b>\n"
                                    f"Activo: {ticker_alpaca}\n"
                                    f"Nuevo Stop: {nuevo_stop} USD\n"
                                    f"Cantidad protegida: {cantidad} acc."
                                )
                        break
        except Exception as e:
            print(f"Error en Chandelier para {ticker_t212}: {e}")

if __name__ == "__main__":
    print("🤖 GUARDIÁN EJECUTÁNDOSE (Entorno GitHub).")
    ejecutar_guardian()
