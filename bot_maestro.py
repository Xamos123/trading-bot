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
import finnhub
import pandas_market_calendars as mcal
from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer


# --- 1. CLAVES DESDE GITHUB SECRETS ---
ALPACA_KEY = os.environ.get("ALPACA_KEY")
ALPACA_SECRET = os.environ.get("ALPACA_SECRET")
T212_KEY = os.environ.get("T212_KEY")
T212_SECRET = os.environ.get("T212_SECRET")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")
FINNHUB_KEY = os.environ.get("FINNHUB_KEY")
BARGO_API_KEY = os.environ.get("BARGO_API_KEY")

variables = {
    "ALPACA_KEY": ALPACA_KEY,
    "ALPACA_SECRET": ALPACA_SECRET,
    "T212_KEY": T212_KEY,
    "T212_SECRET": T212_SECRET,
    "TELEGRAM_TOKEN": TELEGRAM_TOKEN,
    "TELEGRAM_CHAT_ID": TELEGRAM_CHAT_ID,
    "FINNHUB_KEY": FINNHUB_KEY,
    "BARGO_API_KEY": BARGO_API_KEY,
}
faltan = [k for k, v in variables.items() if not v]
if faltan:
    print(f"❌ Faltan variables de entorno (secrets): {faltan}")
    exit(1)

# --- 2. CONFIGURACIÓN ---
RIESGO_POR_OPERACION = 0.03
MAX_INVERSION_POR_OPERACION = 0.10
MAX_OPERACIONES_DIA = 2
DIAS_COOLDOWN = 3

finnhub_client = finnhub.Client(api_key=FINNHUB_KEY) if FINNHUB_KEY else None
analyzer = SentimentIntensityAnalyzer()

SECTOR_MAP = {
    "AAPL": "TECNOLOGIA", "MSFT": "TECNOLOGIA", "GOOGL": "TECNOLOGIA", "NVDA": "TECNOLOGIA", "TSLA": "TECNOLOGIA",
    "BAC": "FINANZAS", "JPM": "FINANZAS", "WFC": "FINANZAS", "C": "FINANZAS", "GS": "FINANZAS",
    "JNJ": "SALUD", "PFE": "SALUD", "UNH": "SALUD", "MRNA": "SALUD",
    "XOM": "ENERGIA", "CVX": "ENERGIA",
    "LMT": "DEFENSA", "RTX": "DEFENSA", "GD": "DEFENSA",
    "AMZN": "CONSUMO", "WMT": "CONSUMO", "TGT": "CONSUMO"
}

# --- 3. CONEXIONES ---
alpaca_client = StockHistoricalDataClient(ALPACA_KEY, ALPACA_SECRET)
t212_auth = HTTPBasicAuth(T212_KEY, T212_SECRET)
T212_BASE_URL = "https://demo.trading212.com/api/v0"

# --- 4. FUNCIONES ---
def enviar_telegram(mensaje):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {"chat_id": TELEGRAM_CHAT_ID, "text": mensaje, "parse_mode": "HTML"}
    try:
        requests.post(url, json=payload, timeout=10)
    except Exception as e:
        print(f"Error enviando Telegram: {e}")

def sentimiento_noticias(ticker):
    if not finnhub_client:
        return 0.0
    try:
        fecha_hoy = datetime.now().strftime('%Y-%m-%d')
        fecha_ayer = (datetime.now() - timedelta(days=2)).strftime('%Y-%m-%d')
        noticias = finnhub_client.company_news(ticker, _from=fecha_ayer, to=fecha_hoy)
        if not noticias:
            return 0.0
        scores = [analyzer.polarity_scores(n['headline'])['compound'] for n in noticias[:3]]
        return sum(scores) / len(scores) if scores else 0.0
    except:
        return 0.0

def peticion_segura(url, auth_obj=None, metodo="GET", json_data=None):
    for intento in range(3):
        try:
            if metodo == "GET":
                resp = requests.get(url, auth=auth_obj, timeout=10)
            else:
                resp = requests.post(url, auth=auth_obj, json=json_data, timeout=10)
            if resp.status_code in [200, 201]:
                return resp
            print(f"HTTP {resp.status_code} en {url}: {resp.text[:200]}")
        except Exception as e:
            print(f"Error en petición a {url}: {e}")
        time.sleep(3)
    return None

def obtener_saldo_eur():
    resp = peticion_segura(f"{T212_BASE_URL}/equity/account/cash", auth_obj=t212_auth)
    if not resp:
        return None
    try:
        return resp.json().get('free', 0)
    except:
        return None

def obtener_cambio_eur_usd():
    resp = peticion_segura("https://api.frankfurter.app/latest?from=EUR&to=USD")
    return resp.json()['rates']['USD'] if resp else 1.08

def cargar_cooldowns():
    if os.path.exists('cooldowns.json'):
        with open('cooldowns.json', 'r') as f:
            return json.load(f)
    return {}

def guardar_cooldowns(cooldowns):
    with open('cooldowns.json', 'w') as f:
        json.dump(cooldowns, f, indent=4)

def cargar_estado_diario():
    hoy = datetime.now().strftime('%Y-%m-%d')
    if os.path.exists('estado_diario.json'):
        with open('estado_diario.json', 'r') as f:
            estado = json.load(f)
        if estado.get('fecha') == hoy:
            return estado
    return {"fecha": hoy, "operaciones": 0, "sectores": []}

def guardar_estado_diario(estado):
    with open('estado_diario.json', 'w') as f:
        json.dump(estado, f, indent=4)

def obtener_tickers_bloqueados():
    """
    Devuelve el conjunto de tickers que NO se deben comprar:
    - los que ya están en cartera (/equity/portfolio)
    - los que tienen una orden de compra pendiente (/equity/orders con quantity > 0)
    Si falla alguna consulta a T212, devuelve None para abortar (fail-closed).
    """
    bloqueados = set()

    # 1) Posiciones abiertas
    resp_pos = peticion_segura(f"{T212_BASE_URL}/equity/portfolio", auth_obj=t212_auth)
    if not resp_pos:
        print("❌ No se pudo consultar /equity/portfolio. Abortando por seguridad.")
        return None
    try:
        for p in resp_pos.json():
            t = p.get('ticker', '')
            if t:
                bloqueados.add(t.replace('_US_EQ', '').strip().upper())
    except Exception as e:
        print(f"❌ Error leyendo portfolio: {e}. Abortando por seguridad.")
        return None

    # 2) Órdenes pendientes (compras encoladas)
    resp_ord = peticion_segura(f"{T212_BASE_URL}/equity/orders", auth_obj=t212_auth)
    if not resp_ord:
        print("❌ No se pudo consultar /equity/orders. Abortando por seguridad.")
        return None
    try:
        for o in resp_ord.json():
            qty = o.get('quantity', 0) or 0
            if qty > 0:  # orden de compra pendiente
                t = o.get('ticker', '')
                if t:
                    bloqueados.add(t.replace('_US_EQ', '').strip().upper())
    except Exception as e:
        print(f"❌ Error leyendo órdenes pendientes: {e}. Abortando por seguridad.")
        return None

    return bloqueados

def es_dia_de_bolsa_manana():
    """
    Comprueba si mañana es un día de cotización en la NYSE.
    Usa el calendario oficial de la bolsa de Nueva York (sin lista de festivos manual).
    """
    try:
        nyse = mcal.get_calendar('XNYS')
        manana = (datetime.now() + timedelta(days=1)).strftime('%Y-%m-%d')
        dias_validos = nyse.valid_days(start_date=manana, end_date=manana)
        return len(dias_validos) > 0
    except Exception as e:
        print(f"⚠️ Error comprobando calendario NYSE: {e}. Se asume que mañana NO se opera por seguridad.")
        return False
   

def mercado_general_alcista():
    print("Comprobando el estado general del mercado (SPY)...")
    req = StockBarsRequest(symbol_or_symbols="SPY", timeframe=TimeFrame.Day, start=datetime.now() - timedelta(days=365), feed='iex')
    bars = alpaca_client.get_stock_bars(req)
    df = bars.df.reset_index(level=0, drop=True)
    df.ta.sma(length=200, append=True)
    u = df.iloc[-1]
    if u['close'] > u['SMA_200']:
        print("✅ Mercado general alcista. Podemos operar.")
        return True
    else:
        print("🚨 Mercado general en caída (SPY < SMA200). Abortando compras.")
        return False

# --- 5. EJECUCIÓN PRINCIPAL ---
if not es_dia_de_bolsa_manana():
    print("⏳ Mañana es fin de semana o festivo. El bot no operará hoy.")
    enviar_telegram("💤 <b>Bot inactivo</b>: Mañana es fin de semana o festivo en la bolsa.")
    exit()

if not mercado_general_alcista():
    enviar_telegram("🚨 <b>Alerta Macro</b>: El mercado (SPY) está en tendencia bajista. No se comprará hoy.")
    exit()

# --- 6. DESCARGAR SEÑALES DE BARGO ---
print("Descargando señales reales del Congreso desde Bargo...")
BARGO_BASE_URL = "https://www.bargo.ai/free-apis/congress/v1"
headers_bargo = {"Authorization": f"Bearer {BARGO_API_KEY}"}
params_bargo = {"limit": 50}

señales_bargo = []
try:
    respuesta = requests.get(
        f"{BARGO_BASE_URL}/trades",
        headers=headers_bargo,
        params=params_bargo,
        timeout=15
    )
    if respuesta.status_code == 200:
        datos = respuesta.json()
        lista_trades = datos.get('trades', [])
        for trade in lista_trades:
            ticker = (trade.get('ticker') or '').strip().upper()
            tipo_operacion = (trade.get('type') or '').lower()
            if not ticker or tipo_operacion not in ['purchase', 'sale']:
                continue
            direccion = 'BULLISH' if tipo_operacion == 'purchase' else 'BEARISH'
            señal_adaptada = {
                'ticker': ticker,
                'direction': direccion,
                'master_score': trade.get('perf_pct', 0.0)
            }
            señales_bargo.append(señal_adaptada)
        print(f"Se han procesado {len(señales_bargo)} señales reales.")
    else:
        print(f"Error al conectar con Bargo: {respuesta.status_code} - {respuesta.text[:200]}")
except Exception as e:
    print(f"Error de red con Bargo: {e}")
    señales_bargo = []

señales_ordenadas = sorted(señales_bargo, key=lambda x: x.get('master_score', 0), reverse=True)

# Eliminar tickers duplicados dentro del mismo lote
tickers_unicos = []
tickers_vistos = set()
for s in señales_ordenadas:
    if s['ticker'] not in tickers_vistos:
        tickers_unicos.append(s)
        tickers_vistos.add(s['ticker'])
señales_ordenadas = tickers_unicos

# --- 7. BUCLE PRINCIPAL ---
saldo_actual_eur = obtener_saldo_eur()
if saldo_actual_eur is None:
    print("❌ No se pudo obtener el saldo de T212. Abortando.")
    enviar_telegram("❌ <b>Error</b>: No se pudo consultar el saldo en T212. Bot abortado.")
    exit(1)

cambio_usd = obtener_cambio_eur_usd()
cooldowns = cargar_cooldowns()
estado_diario = cargar_estado_diario()
tickers_bloqueados = obtener_tickers_bloqueados()
if tickers_bloqueados is None:
    enviar_telegram("❌ <b>Error</b>: No se pudo consultar cartera/órdenes en T212. Bot abortado.")
    exit(1)

print(f"Saldo disponible: {saldo_actual_eur:.2f} EUR | Cambio: {cambio_usd:.4f} USD")
print(f"Tickers bloqueados (cartera + órdenes pendientes): {sorted(tickers_bloqueados)}")
print(f"Estado diario: {estado_diario}\n")

for señal in señales_ordenadas:
    if estado_diario['operaciones'] >= MAX_OPERACIONES_DIA:
        print(f"🛑 Límite de {MAX_OPERACIONES_DIA} operaciones diarias alcanzado.")
        break

    ticker_base = señal['ticker']
    direccion = señal['direction']
    ticker_t212 = f"{ticker_base}_US_EQ"

    if ticker_base in tickers_bloqueados:
        print(f"⏸️ {ticker_base} ya está en cartera o tiene orden pendiente. Saltando.")
        continue

    if ticker_base in cooldowns:
        fecha_stop = datetime.strptime(cooldowns[ticker_base], '%Y-%m-%d')
        if datetime.now() - fecha_stop < timedelta(days=DIAS_COOLDOWN):
            print(f"⏳ {ticker_base} en cooldown hasta {(fecha_stop + timedelta(days=DIAS_COOLDOWN)).strftime('%Y-%m-%d')}. Saltando.")
            continue

    sector_actual = SECTOR_MAP.get(ticker_base, "OTROS")
    if sector_actual in estado_diario['sectores']:
        print(f"🏭 Sector {sector_actual} ya comprado hoy. Saltando {ticker_base}.")
        continue

    print(f"--- Analizando {ticker_base} (Sector: {sector_actual} | Señal: {direccion}) ---")

    sentimiento = sentimiento_noticias(ticker_base)
    print(f"📰 Sentimiento de noticias: {sentimiento:.2f}")

    if sentimiento < -0.3:
        print(f"🚫 Noticias muy negativas. Saltando compra.")
        continue

    req = StockBarsRequest(
        symbol_or_symbols=ticker_base,
        timeframe=TimeFrame.Day,
        start=datetime.now() - timedelta(days=365),
        feed='iex'
    )

    try:
        bars = alpaca_client.get_stock_bars(req)
        df = bars.df.reset_index(level=0, drop=True)

        df.ta.sma(length=20, append=True)
        df.ta.sma(length=50, append=True)
        df.ta.sma(length=200, append=True)
        df.ta.rsi(length=14, append=True)
        df.ta.macd(append=True)
        df.ta.adx(length=14, append=True)
        df.ta.atr(length=14, append=True)

        u = df.iloc[-1]
        alcista = (
            (u['ADX_14'] > 20) and
            (u['close'] > u['SMA_200']) and
            (u['close'] > u['SMA_20']) and
            (u['SMA_20'] > u['SMA_50']) and
            (u['RSI_14'] > 45) and
            (u['MACD_12_26_9'] > u['MACDs_12_26_9'])
        )

        if direccion == 'BULLISH' and alcista:
            print(f"✅ COINCIDENCIA ALCISTA.")

            distancia_stop_usd = u['ATRr_14'] * 2.0
            riesgo_eur = saldo_actual_eur * RIESGO_POR_OPERACION
            cantidad_por_riesgo = (riesgo_eur * cambio_usd) / distancia_stop_usd
            cantidad_maxima = ((saldo_actual_eur * MAX_INVERSION_POR_OPERACION) * cambio_usd) / u['close']
            cantidad_a_comprar = round(min(cantidad_por_riesgo, cantidad_maxima), 4)

            if cantidad_a_comprar <= 0:
                continue

            orden = {"ticker": ticker_t212, "quantity": cantidad_a_comprar}
            resp_orden = peticion_segura(
                f"{T212_BASE_URL}/equity/orders/market",
                auth_obj=t212_auth,
                metodo="POST",
                json_data=orden
            )

            if resp_orden:
                print(f"Orden de compra enviada: {cantidad_a_comprar} acciones.")
                enviar_telegram(
                    f"🟢 <b>ORDEN DE COMPRA ENVIADA</b>\n"
                    f"Activo: {ticker_base}\n"
                    f"Sector: {sector_actual}\n"
                    f"Cantidad: {cantidad_a_comprar}\n"
                    f"Riesgo asumido: {riesgo_eur:.2f} EUR\n"
                    f"📰 Sentimiento: {sentimiento:.2f}\n"
                    f"<i>Si el mercado está cerrado, se ejecutará en la próxima apertura.</i>"
                )

                # Estado diario
                estado_diario['operaciones'] += 1
                estado_diario['sectores'].append(sector_actual)
                guardar_estado_diario(estado_diario)

                # Cooldown tras compra
                cooldowns[ticker_base] = datetime.now().strftime('%Y-%m-%d')
                guardar_cooldowns(cooldowns)

                # Bloquear en esta ejecución
                tickers_bloqueados.add(ticker_base)
                saldo_actual_eur -= (cantidad_a_comprar * u['close'] / cambio_usd)
            else:
                print(f"Error al comprar {ticker_base} tras varios intentos.")
        else:
            print(f"❌ Sin coincidencia técnica. No se opera.")
    except Exception as e:
        print(f"Error analizando {ticker_base}: {e}")
    print("-" * 50)
