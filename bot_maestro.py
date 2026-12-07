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

# --- LEER CLAVES DESDE GITHUB SECRETS ---
ALPACA_KEY = os.environ.get("ALPACA_KEY")
ALPACA_SECRET = os.environ.get("ALPACA_SECRET")
T212_KEY = os.environ.get("T212_KEY")
T212_SECRET = os.environ.get("T212_SECRET")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")
FINNHUB_KEY = os.environ.get("FINNHUB_KEY")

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

alpaca_client = StockHistoricalDataClient(ALPACA_KEY, ALPACA_SECRET)
t212_auth = HTTPBasicAuth(T212_KEY, T212_SECRET)
T212_BASE_URL = "https://demo.trading212.com/api/v0"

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
    req = StockBarsRequest(symbol_or_symbols="SPY", timeframe=TimeFrame.Day, start=datetime.now() - timedelta(days=365), feed='iex')
    bars = alpaca_client.get_stock_bars(req)
    df = bars.df.reset_index(level=0, drop=True)
    df.ta.sma(length=200, append=True)
    return df.iloc[-1]['close'] > df.iloc[-1]['SMA_200']

# --- EJECUCIÓN PRINCIPAL (SIN BUCLE) ---
if not es_dia_de_bolsa_manana():
    print("⏳ Mañana es fin de semana o festivo. El bot no operará hoy.")
    enviar_telegram("💤 <b>Bot inactivo</b>: Mañana es fin de semana o festivo en la bolsa.")
    exit()

if not mercado_general_alcista():
    print("🚨 Mercado general en caída (SPY < SMA200). Abortando compras.")
    enviar_telegram("🚨 <b>Alerta Macro</b>: El mercado (SPY) está en tendencia bajista. No se comprará hoy.")
    exit()

url_gov = "https://www.govgreed.com/api/v1/sample/signals"
respuesta = requests.get(url_gov)
señales = respuesta.json().get('data', [])
señales_ordenadas = sorted(señales, key=lambda x: x.get('master_score', 0), reverse=True)

saldo_actual_eur = obtener_saldo_eur()
cambio_usd = obtener_cambio_eur_usd()
cooldowns = cargar_cooldowns()
operaciones_realizadas = 0
sectores_comprados_hoy = []

for señal in señales_ordenadas:
    if operaciones_realizadas >= MAX_OPERACIONES_DIA: break
    ticker_base = señal['ticker']
    ticker_t212 = f"{ticker_base}_US_EQ"
    
    if ticker_base in cooldowns:
        fecha_stop = datetime.strptime(cooldowns[ticker_base], '%Y-%m-%d')
        if datetime.now() - fecha_stop < timedelta(days=DIAS_COOLDOWN): continue

    sector_actual = SECTOR_MAP.get(ticker_base, "OTROS")
    if sector_actual in sectores_comprados_hoy: continue

    print(f"--- Analizando {ticker_base} ---")
    sentimiento = sentimiento_noticias(ticker_base)
    if sentimiento < -0.3: continue

    req = StockBarsRequest(symbol_or_symbols=ticker_base, timeframe=TimeFrame.Day, start=datetime.now() - timedelta(days=365), feed='iex')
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
    
    if señal['direction'] == 'BULLISH' and alcista:
        distancia_stop_usd = u['ATRr_14'] * 2.0
        riesgo_eur = saldo_actual_eur * RIESGO_POR_OPERACION
        cantidad_por_riesgo = (riesgo_eur * cambio_usd) / distancia_stop_usd
        cantidad_maxima = ((saldo_actual_eur * MAX_INVERSION_POR_OPERACION) * cambio_usd) / u['close']
        cantidad_a_comprar = round(min(cantidad_por_riesgo, cantidad_maxima), 4)
        
        if cantidad_a_comprar > 0:
            orden = {"ticker": ticker_t212, "quantity": cantidad_a_comprar}
            if peticion_segura(f"{T212_BASE_URL}/equity/orders/market", auth_obj=t212_auth, metodo="POST", json_data=orden):
                enviar_telegram(f"🟢 <b>COMPRA EJECUTADA</b>\nActivo: {ticker_base}\nCantidad: {cantidad_a_comprar}\nRiesgo: {riesgo_eur:.2f} EUR\n📰 Sentimiento: {sentimiento:.2f}")
                operaciones_realizadas += 1
                sectores_comprados_hoy.append(sector_actual)
                saldo_actual_eur -= (cantidad_a_comprar * u['close'] / cambio_usd)