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

# --- URL T212 (cambiar a live.trading212.com el día de pasar a real) ---
T212_BASE_URL = "https://demo.trading212.com/api/v0"

# --- KILL SWITCH (opcional) ---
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
        if ahora_ny.weekday() >= 5:
            return False
        nyse = mcal.get_calendar('XNYS')
        hoy_ny = ahora_ny.strftime('%Y-%m-%d')
        if len(nyse.valid_days(start_date=hoy_ny, end_date=hoy_ny)) == 0:
            return False
        hora_decimal = ahora_ny.hour + ahora_ny.minute / 60.0
        return 9.5 <= hora_decimal < 16.0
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
    espera = 3
    for intento in range(3):
        try:
            if metodo == "GET":
                resp = requests.get(url, auth=auth, timeout=12)
            elif metodo == "POST":
                resp = requests.post(url, json=json_data, auth=auth, timeout=12)
            elif metodo == "DELETE":
                resp = requests.delete(url, auth=auth, timeout=12)
            else:
                return None

            if resp.status_code in [200, 201, 204]:
                return resp

            wait = espera
            if resp.status_code == 429:
                try:
                    data = resp.json()
                    wait = int(data.get("retryAfterSeconds", espera))
                except Exception:
                    wait = espera
                wait = min(max(wait, 3), 30)

            print(f"HTTP {resp.status_code} en {metodo} {url}: {resp.text[:200]}")
        except Exception as e:
            print(f"Error de red en {metodo} {url}: {e}")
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

def registrar_trade(evento):
    trades = cargar_json('trades_log.json', [])
    trades.append(evento)
    guardar_json('trades_log.json', trades[-2000:])

def actualizar_metricas():
    trades = cargar_json('trades_log.json', [])
    cierres = [
        t for t in trades
        if t.get('tipo') in ('cierre_stop', 'cierre_tiempo', 'cierre_bajista')
        and isinstance(t.get('pnl_pct'), (int, float))
    ]
    total = len(cierres)
    ganadores = sum(1 for t in cierres if float(t.get('pnl_pct', 0)) > 0)
    perdedores = sum(1 for t in cierres if float(t.get('pnl_pct', 0)) <= 0)
    pnl_total_usd = sum(float(t.get('pnl_usd', 0) or 0) for t in cierres)
    ganancias = sum(float(t.get('pnl_usd', 0) or 0) for t in cierres if float(t.get('pnl_usd', 0) or 0) > 0)
    perdidas = sum(abs(float(t.get('pnl_usd', 0) or 0)) for t in cierres if float(t.get('pnl_usd', 0) or 0) < 0)
    profit_factor = (ganancias / perdidas) if perdidas > 0 else None
    parciales = [t for t in trades if t.get('tipo') == 'beneficio_parcial']
    metricas = {
        "fecha_actualizacion": ahora_madrid().isoformat(timespec='seconds'),
        "cierres_totales": total,
        "ganadores": ganadores,
        "perdedores": perdedores,
        "win_rate": round(ganadores / total, 4) if total else None,
        "pnl_total_usd": round(pnl_total_usd, 2),
        "profit_factor": round(profit_factor, 3) if profit_factor is not None else None,
        "beneficios_parciales": len(parciales)
    }
    guardar_json('metricas.json', metricas)

def obtener_posiciones():
    resp = peticion_t212(f"{T212_BASE_URL}/equity/portfolio")
    if resp:
        try:
            return resp.json()
        except Exception:
            return []
    return None

def obtener_ordenes_stop(ticker_t212):
    resp = peticion_t212(f"{T212_BASE_URL}/equity/orders")
    if resp:
        try:
            return [o for o in resp.json() if o.get('ticker') == ticker_t212 and o.get('type') == 'STOP']
        except Exception:
            return []
    return []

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
    meta = cargar_meta()

    for item in items:
        orden = item.get('order', {})
        if orden.get('type') == 'STOP' and orden.get('status') == 'FILLED':
            fecha_orden = orden.get('dateModified', '')[:10]
            if fecha_orden == hoy:
                ticker_t212 = (orden.get('ticker') or '').strip()
                ticker = ticker_t212.replace('_US_EQ', '').strip().upper()
                if not ticker:
                    continue
                if cooldowns.get(ticker) == hoy:
                    continue

                info = meta.get(ticker_t212, {})
                precio_entrada = float(info.get('precio_entrada', 0) or 0)
                cantidad_meta = float(info.get('cantidad', 0) or 0)
                cantidad_fill = abs(float(orden.get('filledQuantity', 0) or orden.get('quantity', 0) or 0))
                cantidad = cantidad_fill or cantidad_meta
                precio_salida = 0.0
                for campo in ('fillPrice', 'price', 'stopPrice'):
                    if orden.get(campo):
                        try:
                            precio_salida = float(orden.get(campo))
                            break
                        except Exception:
                            pass
                if precio_salida == 0:
                    try:
                        fv = float(orden.get('filledValue', 0) or 0)
                        if fv and cantidad:
                            precio_salida = fv / cantidad
                    except Exception:
                        pass

                pnl_pct = None
                pnl_usd = None
                if precio_entrada > 0 and precio_salida > 0 and cantidad > 0:
                    pnl_pct = (precio_salida - precio_entrada) / precio_entrada
                    pnl_usd = (precio_salida - precio_entrada) * cantidad

                registrar_trade({
                    "fecha": ahora_madrid().isoformat(timespec='seconds'),
                    "tipo": "cierre_stop",
                    "ticker": ticker,
                    "cantidad": cantidad,
                    "precio_usd": round(precio_salida, 2) if precio_salida else None,
                    "precio_entrada_usd": round(precio_entrada, 2) if precio_entrada else None,
                    "pnl_pct": round(pnl_pct, 4) if pnl_pct is not None else None,
                    "pnl_usd": round(pnl_usd, 2) if pnl_usd is not None else None,
                    "motivo": "Stop ejecutado"
                })
                actualizar_metricas()

                guardar_en_cooldown(ticker)
                enviar_telegram(
                    f"⚠️ <b>STOP LOSS EJECUTADO</b>\nActivo: {ticker}\n"
                    f"Se ha vendido la posición. Cooldown de 3 días activado."
                )

def ejecutar_guardian():
    print(f"[{ahora_madrid().strftime('%H:%M:%S')}] Iniciando revisión...")
    comprobar_stops_disparados()

    posiciones = obtener_posiciones()
    if posiciones is None:
        print("❌ No se pudo consultar /equity/portfolio. Abortando.")
        return

    meta = cargar_meta()

    tickers_actuales = [p.get('ticker') for p in posiciones if p.get('ticker')]
    for t in list(meta.keys()):
        if t not in tickers_actuales:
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
                "beneficio_parcial_tomado": False,
                "cantidad": cantidad
            }
            guardar_meta(meta)

        info_meta = meta[ticker_t212]
        if abs(float(info_meta.get('cantidad', 0) or 0) - cantidad) > 1e-6:
            info_meta['cantidad'] = cantidad
            guardar_meta(meta)

        try:
            dias_abiertos = (ahora_madrid().replace(tzinfo=None) - datetime.strptime(info_meta['fecha_entrada'], '%Y-%m-%d')).days
        except Exception:
            dias_abiertos = 0
        beneficio_pct = (precio_actual - precio_medio) / precio_medio if precio_medio > 0 else 0

        if not abierto:
            print(f"⏸️ Mercado cerrado. No se modifica la posición {ticker_alpaca}.")
            continue

        if dias_abiertos >= DIAS_SALIDA_POR_TIEMPO and beneficio_pct < 0.01:
            if vender_acciones(ticker_t212, cantidad):
                pnl_pct = (precio_actual - precio_medio) / precio_medio if precio_medio > 0 else 0
                pnl_usd = (precio_actual - precio_medio) * cantidad
                registrar_trade({
                    "fecha": ahora_madrid().isoformat(timespec='seconds'),
                    "tipo": "cierre_tiempo",
                    "ticker": ticker_alpaca,
                    "cantidad": cantidad,
                    "precio_usd": round(precio_actual, 2),
                    "precio_entrada_usd": round(precio_medio, 2),
                    "pnl_pct": round(pnl_pct, 4),
                    "pnl_usd": round(pnl_usd, 2),
                    "motivo": f"Salida por tiempo ({dias_abiertos} días)"
                })
                actualizar_metricas()
                enviar_telegram(
                    f"⏰ <b>SALIDA POR TIEMPO</b>\nActivo: {ticker_alpaca}\n"
                    f"{dias_abiertos} días plano. Cerrando posición.\nPnL: {pnl_pct*100:.2f}%"
                )
                for o in obtener_ordenes_stop(ticker_t212):
                    cancelar_orden(o['id'])
                guardar_en_cooldown(ticker_alpaca)
                del meta[ticker_t212]
                guardar_meta(meta)
            continue

        if beneficio_pct >= BENEFICIO_PARCIAL and not info_meta.get('beneficio_parcial_tomado', False):
            cantidad_a_vender = cantidad / 2
            if vender_acciones(ticker_t212, cantidad_a_vender):
                pnl_pct = (precio_actual - precio_medio) / precio_medio if precio_medio > 0 else 0
                pnl_usd = (precio_actual - precio_medio) * cantidad_a_vender
                registrar_trade({
                    "fecha": ahora_madrid().isoformat(timespec='seconds'),
                    "tipo": "beneficio_parcial",
                    "ticker": ticker_alpaca,
                    "cantidad": cantidad_a_vender,
                    "precio_usd": round(precio_actual, 2),
                    "precio_entrada_usd": round(precio_medio, 2),
                    "pnl_pct": round(pnl_pct, 4),
                    "pnl_usd": round(pnl_usd, 2),
                    "motivo": f"Beneficio parcial +{beneficio_pct*100:.1f}%"
                })
                actualizar_metricas()
                enviar_telegram(
                    f"💰 <b>BENEFICIO PARCIAL</b>\nActivo: {ticker_alpaca}\n"
                    f"Subida del {beneficio_pct*100:.1f}%. Vendida la mitad."
                )
                info_meta['beneficio_parcial_tomado'] = True
                info_meta['cantidad'] = cantidad - cantidad_a_vender
                guardar_meta(meta)
                cantidad = cantidad - cantidad_a_vender
                for o in obtener_ordenes_stop(ticker_t212):
                    cancelar_orden(o['id'])

        try:
            req = StockBarsRequest(
                symbol_or_symbols=ticker_alpaca,
                timeframe=TimeFrame.Day,
                start=ahora_madrid() - timedelta(days=60),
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

            if info_meta.get('beneficio_parcial_tomado', False) and precio_medio > 0:
                break_even = round(precio_medio * 1.001, 2)
                nuevo_stop = max(nuevo_stop, break_even)

            tope_actual = round(precio_actual * 0.98, 2)
            if nuevo_stop > tope_actual:
                nuevo_stop = tope_actual

            if nuevo_stop <= 0:
                continue

            ordenes_actuales = obtener_ordenes_stop(ticker_t212)

            if not ordenes_actuales:
                if colocar_stop(ticker_t212, nuevo_stop, cantidad):
                    print(f"Stop inicial colocado para {ticker_alpaca}: {nuevo_stop} ({cantidad} acc.)")
                    enviar_telegram(
                        f"🛡️ <b>STOP INICIAL COLOCADO</b>\nActivo: {ticker_alpaca}\n"
                        f"Stop: {nuevo_stop} USD\nCantidad: {cantidad} acc."
                    )
            else:
                max_stop_existente = 0.0
                orden_qty = 0.0
                for orden in ordenes_actuales:
                    try:
                        sp = float(orden.get('stopPrice', 0) or 0)
                        q = abs(float(orden.get('quantity', 0) or 0))
                        if sp > max_stop_existente:
                            max_stop_existente = sp
                        orden_qty = q
                    except Exception:
                        pass

                if abs(orden_qty - cantidad) > 1e-4 and max_stop_existente > 0:
                    nuevo_stop = max(nuevo_stop, max_stop_existente)

                necesita_actualizar = False
                for orden in ordenes_actuales:
                    try:
                        orden_stop = float(orden.get('stopPrice', 0) or 0)
                        orden_qty = abs(float(orden.get('quantity', 0) or 0))
                    except Exception:
                        orden_stop = 0
                        orden_qty = 0

                    if (nuevo_stop > orden_stop + 0.01) or (abs(orden_qty - cantidad) > 1e-4) or len(ordenes_actuales) > 1:
                        necesita_actualizar = True
                        break

                                   if necesita_actualizar:
                        for orden in ordenes_actuales:
                            cancelar_orden(orden['id'])
                        if colocar_stop(ticker_t212, nuevo_stop, cantidad):
                            print(f"Stop actualizado para {ticker_alpaca}: {nuevo_stop} ({cantidad} acc.)")
                            enviar_telegram(
                                f"🛡️ <b>STOP ACTUALIZADO</b>\nActivo: {ticker_alpaca}\n"
                                f"Nuevo Stop: {nuevo_stop} USD\nCantidad protegida: {cantidad} acc."
                            )
                    else:
                        print(f"✅ Stop vigente para {ticker_alpaca}: {max_stop_existente} USD ({cantidad} acc.) | Nuevo calculado: {nuevo_stop} USD")
        except Exception as e:
            print(f"Error en Chandelier para {ticker_t212}: {e}")

if __name__ == "__main__":
    print("🤖 GUARDIÁN EJECUTÁNDOSE (Entorno GitHub).")
    ejecutar_guardian()
