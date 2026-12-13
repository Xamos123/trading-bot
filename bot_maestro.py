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
from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer


# --- 1. TUS CLAVES ---
ALPACA_KEY = 'PKEL6BIDIFF3KB6D5HVAWPYGFC'
ALPACA_SECRET = 'ETfLWNbKVdbiQTLySWBYepv6YKXtQWUFEiY9L6y5xoDQ'
T212_KEY = '53060504ZIywKFdFZDauXOcVQJMsSuyIMQLri'
T212_SECRET = 'ScdLDzAjGiu-ww3eJyZ0wTGqOAkFAB2_Xf7l6k9YFBY'
TELEGRAM_TOKEN = '9092039972:AAFShMlKGegIrZS31aA6Nl2uvhH2B2o9jQM'
TELEGRAM_CHAT_ID = '980470793'
FINNHUB_KEY = 'dcbg091r01qu5jr5eod0dcbg091r01qu5jr5eodg' # <--- NUEVA CLAVE
BARGO_API_KEY = 'fak__zU_cI9VCKpRUf_xbwXvJCTy3wkx-PQRi3h_QjjITymv'

# --- 2. CONFIGURACIÓN AVANZADA ---
RIESGO_POR_OPERACION = 0.03  
MAX_INVERSION_POR_OPERACION = 0.10 
MAX_OPERACIONES_DIA = 2     
DIAS_COOLDOWN = 3 

finnhub_client = finnhub.Client(api_key=FINNHUB_KEY)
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
    try: requests.post(url, json=payload)
    except: pass

def sentimiento_noticias(ticker):
    try:
        fecha_hoy = datetime.now().strftime('%Y-%m-%d')
        fecha_ayer = (datetime.now() - timedelta(days=2)).strftime('%Y-%m-%d')
        noticias = finnhub_client.company_news(ticker, _from=fecha_ayer, to=fecha_hoy)
        if not noticias: return 0.0
        scores = [analyzer.polarity_scores(n['headline'])['compound'] for n in noticias[:3]]
        return sum(scores) / len(scores) if scores else 0.0
    except: return 0.0

def peticion_segura(url, auth_obj=None, metodo="GET", json_data=None):
    for intento in range(3):
        try:
            if metodo == "GET": resp = requests.get(url, auth=auth_obj, timeout=10)
            else: resp = requests.post(url, auth=auth_obj, json=json_data, timeout=10)
            if resp.status_code in [200, 201]: return resp
        except: time.sleep(3)
    return None

def obtener_saldo_eur():
    resp = peticion_segura(f"{T212_BASE_URL}/equity/account/cash", auth_obj=t212_auth)
    return resp.json().get('free', 0) if resp else 0

def obtener_cambio_eur_usd():
    resp = peticion_segura("https://api.frankfurter.app/latest?from=EUR&to=USD")
    return resp.json()['rates']['USD'] if resp else 1.08

def cargar_cooldowns():
    if os.path.exists('cooldowns.json'):
        with open('cooldowns.json', 'r') as f: return json.load(f)
    return {}

def es_dia_de_bolsa_manana():
    manana = datetime.now() + timedelta(days=1)
    if manana.weekday() >= 5: return False
    festivos = ["2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15"] 
    if manana.strftime('%Y-%m-%d') in festivos: return False
    return True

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

respuesta = requests.get(f"{BARGO_BASE_URL}/trades", headers=headers_bargo, params=params_bargo)

señales_bargo = []
if respuesta.status_code == 200:
    datos = respuesta.json()
    lista_trades = datos.get('trades', [])
    
    for trade in lista_trades:
        ticker = trade.get('ticker')
        tipo_operacion = trade.get('type', '').lower()
        
        if tipo_operacion not in ['purchase', 'sale']:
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
    print(f"Error al conectar con Bargo: {respuesta.status_code}")
    señales_bargo = []

señales_ordenadas = sorted(señales_bargo, key=lambda x: x.get('master_score', 0), reverse=True)

# --- NUEVO: ELIMINAR TICKERS DUPLICADOS ---
tickers_unicos = []
tickers_vistos = set()
for s in señales_ordenadas:
    if s['ticker'] not in tickers_vistos:
        tickers_unicos.append(s)
        tickers_vistos.add(s['ticker'])
señales_ordenadas = tickers_unicos
# -------------------------------------------

# --- 7. BUCLE PRINCIPAL ---
saldo_actual_eur = obtener_saldo_eur()
cambio_usd = obtener_cambio_eur_usd()
cooldowns = cargar_cooldowns()

print(f"Saldo disponible: {saldo_actual_eur:.2f} EUR | Cambio: {cambio_usd:.4f} USD\n")
operaciones_realizadas = 0
sectores_comprados_hoy = []

for señal in señales_ordenadas:
    if operaciones_realizadas >= MAX_OPERACIONES_DIA:
        print(f"🛑 Límite de {MAX_OPERACIONES_DIA} operaciones diarias alcanzado.")
        break

    ticker_base = señal['ticker']
    direccion = señal['direction']
    ticker_t212 = f"{ticker_base}_US_EQ"
    
    if ticker_base in cooldowns:
        fecha_stop = datetime.strptime(cooldowns[ticker_base], '%Y-%m-%d')
        if datetime.now() - fecha_stop < timedelta(days=DIAS_COOLDOWN):
            continue

    sector_actual = SECTOR_MAP.get(ticker_base, "OTROS")
    if sector_actual in sectores_comprados_hoy:
        continue

    print(f"--- Analizando {ticker_base} (Sector: {sector_actual} | Señal: {direccion}) ---")
    
    sentimiento = sentimiento_noticias(ticker_base)
    print(f"📰 Sentimiento de noticias: {sentimiento:.2f}")
    
    if sentimiento < -0.3:
        print(f"🚫 Noticias muy negativas. Saltando compra.")
        continue

    req = StockBarsRequest(symbol_or_symbols=ticker_base, timeframe=TimeFrame.Day, start=datetime.now() - timedelta(days=365), feed='iex')
    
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
        alcista = (u['ADX_14'] > 20) and (u['close'] > u['SMA_200']) and (u['close'] > u['SMA_20']) and (u['SMA_20'] > u['SMA_50']) and (u['RSI_14'] > 45) and (u['MACD_12_26_9'] > u['MACDs_12_26_9'])
        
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
            resp_orden = peticion_segura(f"{T212_BASE_URL}/equity/orders/market", auth_obj=t212_auth, metodo="POST", json_data=orden)
            
            if resp_orden:
                print(f"Comprando {cantidad_a_comprar} acciones.")
                enviar_telegram(f"🟢 <b>COMPRA EJECUTADA</b>\nActivo: {ticker_base}\nSector: {sector_actual}\nCantidad: {cantidad_a_comprar}\nRiesgo asumido: {riesgo_eur:.2f} EUR\n📰 Sentimiento: {sentimiento:.2f}")
                operaciones_realizadas += 1
                sectores_comprados_hoy.append(sector_actual) 
                saldo_actual_eur -= (cantidad_a_comprar * u['close'] / cambio_usd)
            else:
                print(f"Error al comprar {ticker_base} tras varios intentos.")
        else:
            print(f"❌ Sin coincidencia técnica. No se opera.")
            
    except Exception as e:
        print(f"Error analizando {ticker_base}: {e}")
    print("-" * 50)
