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

# --- LEER CLAVES DESDE GITHUB SECRETS ---
ALPACA_KEY = os.environ.get("ALPACA_KEY")
ALPACA_SECRET = os.environ.get("ALPACA_SECRET")
T212_KEY = os.environ.get("T212_KEY")
T212_SECRET = os.environ.get("T212_SECRET")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

T212_BASE_URL = "https://demo.trading212.com/api/v0"
auth = HTTPBasicAuth(T212_KEY, T212_SECRET)
alpaca_client = StockHistoricalDataClient(ALPACA_KEY, ALPACA_SECRET)

PERIODOS_CHANDELIER = 22  
MULTIPLICADOR_ATR = 3.0   
DIAS_SALIDA_POR_TIEMPO = 15
BENEFICIO_PARCIAL = 0.10    

def enviar_telegram(mensaje):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {"chat_id": TELEGRAM_CHAT_ID, "text": mensaje, "parse_mode": "HTML"}
    try: requests.post(url, json=payload)
    except: pass

def cargar_meta():
    if os.path.exists('posiciones_meta.json'):
        with open('posiciones_meta.json', 'r') as f: return json.load(f)
    return {}

def guardar_meta(meta):
    with open('posiciones_meta.json', 'w') as f: json.dump(meta, f, indent=4)

def obtener_posiciones():
    resp = requests.get(f"{T212_BASE_URL}/equity/portfolio", auth=auth)
    return resp.json() if resp.status_code == 200 else []

def obtener_ordenes_stop(ticker_t212):
    resp = requests.get(f"{T212_BASE_URL}/equity/orders", auth=auth)
    if resp.status_code == 200:
        return [o for o in resp.json() if o['ticker'] == ticker_t212 and o['type'] == 'STOP']
    return []

def cancelar_orden(orden_id):
    resp = requests.delete(f"{T212_BASE_URL}/equity/orders/{orden_id}", auth=auth)
    return resp.status_code == 200

def colocar_stop(ticker_t212, precio_stop, cantidad):
    orden = {"ticker": ticker_t212, "quantity": -abs(cantidad), "stopPrice": precio_stop, "timeValidity": "GOOD_TILL_CANCEL"}
    resp = requests.post(f"{T212_BASE_URL}/equity/orders/stop", json=orden, auth=auth)
    return resp.status_code, resp.text

def vender_acciones(ticker_t212, cantidad):
    orden = {"ticker": ticker_t212, "quantity": -abs(cantidad)}
    resp = requests.post(f"{T212_BASE_URL}/equity/orders/market", json=orden, auth=auth)
    return resp.status_code, resp.text

def guardar_en_cooldown(ticker):
    cooldowns = {}
    if os.path.exists('cooldowns.json'):
        with open('cooldowns.json', 'r') as f: cooldowns = json.load(f)
    cooldowns[ticker] = datetime.now().strftime('%Y-%m-%d')
    with open('cooldowns.json', 'w') as f: json.dump(cooldowns, f)

def comprobar_stops_disparados():
    resp = requests.get(f"{T212_BASE_URL}/equity/history/orders", auth=auth)
    if resp.status_code == 200:
        for item in resp.json().get('items', []):
            orden = item.get('order', {})
            if orden.get('type') == 'STOP' and orden.get('status') == 'FILLED':
                fecha_orden = orden.get('dateModified', '')[:10]
                if fecha_orden == datetime.now().strftime('%Y-%m-%d'):
                    ticker = orden.get('ticker', '').replace('_US_EQ', '')
                    if ticker:
                        guardar_en_cooldown(ticker)
                        enviar_telegram(f"⚠️ <b>STOP LOSS EJECUTADO</b>\nActivo: {ticker}\nSe ha vendido la posición. Cooldown de 3 días activado.")

def ejecutar_guardian():
    print(f"[{datetime.now().strftime('%H:%M:%S')}] Iniciando revisión...")
    comprobar_stops_disparados()
    posiciones = obtener_posiciones()
    meta = cargar_meta()

    tickers_actuales = [p['ticker'] for p in posiciones]
    for t in list(meta.keys()):
        if t not in tickers_actuales: del meta[t]
    guardar_meta(meta)

    for posicion in posiciones:
        ticker_t212 = posicion['ticker']
        cantidad = posicion['quantity']
        precio_actual = posicion['currentPrice']
        precio_medio = posicion.get('averagePrice', precio_actual)
        ticker_alpaca = ticker_t212.replace('_US_EQ', '')
        
        if ticker_t212 not in meta:
            meta[ticker_t212] = {"fecha_entrada": datetime.now().strftime('%Y-%m-%d'), "precio_entrada": precio_medio, "beneficio_parcial_tomado": False}
            guardar_meta(meta)

        info_meta = meta[ticker_t212]
        dias_abiertos = (datetime.now() - datetime.strptime(info_meta['fecha_entrada'], '%Y-%m-%d')).days
        beneficio_pct = (precio_actual - precio_medio) / precio_medio

        if dias_abiertos >= DIAS_SALIDA_POR_TIEMPO and beneficio_pct < 0.01:
            if vender_acciones(ticker_t212, cantidad)[0] == 200:
                enviar_telegram(f"⏰ <b>SALIDA POR TIEMPO</b>\nActivo: {ticker_alpaca}\n{dias_abiertos} días plano. Cerrando posición.")
                for o in obtener_ordenes_stop(ticker_t212): cancelar_orden(o['id'])
                del meta[ticker_t212]
                guardar_meta(meta)
            continue

        if beneficio_pct >= BENEFICIO_PARCIAL and not info_meta['beneficio_parcial_tomado']:
            cantidad_a_vender = cantidad / 2
            if vender_acciones(ticker_t212, cantidad_a_vender)[0] == 200:
                enviar_telegram(f"💰 <b>BENEFICIO PARCIAL</b>\nActivo: {ticker_alpaca}\nSubida del {beneficio_pct*100:.1f}%. Vendida la mitad.")
                info_meta['beneficio_parcial_tomado'] = True
                guardar_meta(meta)
                cantidad = cantidad - cantidad_a_vender
                for o in obtener_ordenes_stop(ticker_t212): cancelar_orden(o['id'])

        try:
            req = StockBarsRequest(symbol_or_symbols=ticker_alpaca, timeframe=TimeFrame.Day, start=datetime.now() - timedelta(days=60), feed='iex')
            bars = alpaca_client.get_stock_bars(req)
            df = bars.df.reset_index(level=0, drop=True)
            if df.empty: continue

            df.ta.atr(length=PERIODOS_CHANDELIER, append=True)
            atr_actual = df.iloc[-1][f'ATRr_{PERIODOS_CHANDELIER}']
            maximo_reciente = df['high'].rolling(window=PERIODOS_CHANDELIER).max().iloc[-1]
            
            nuevo_stop = round(maximo_reciente - (atr_actual * MULTIPLICADOR_ATR), 2)
            ordenes_actuales = obtener_ordenes_stop(ticker_t212)
            
            if not ordenes_actuales:
                colocar_stop(ticker_t212, nuevo_stop, cantidad)
            else:
                for orden in ordenes_actuales:
                    if nuevo_stop > orden['stopPrice']:
                        if cancelar_orden(orden['id']):
                            colocar_stop(ticker_t212, nuevo_stop, cantidad)
                            enviar_telegram(f"🛡️ <b>STOP ACTUALIZADO</b>\nActivo: {ticker_alpaca}\nNuevo Stop: {nuevo_stop} USD.")
        except Exception as e:
            print(f"Error en Chandelier para {ticker_t212}: {e}")

if __name__ == "__main__":
    print("🤖 GUARDIÁN EJECUTÁNDOSE (Entorno GitHub).")
    ejecutar_guardian()