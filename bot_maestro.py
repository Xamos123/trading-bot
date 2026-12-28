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
import finnhub
from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
import pandas_market_calendars as mcal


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
DIAS_MAX_SEÑAL_BARGO = 45
UMBRAL_SENTIMIENTO_VENTA = -0.20

# Nuevos filtros extra
DIAS_ANTES_EARNINGS = 3
ATR_MIN_PCT = 0.01
ATR_MAX_PCT = 0.07
MAX_EXTENSION_SMA20 = 1.10
MIN_VELAS_REQUERIDAS = 200
MAX_DIAS_VELA_ANTIGUA = 5

TZ_MADRID = ZoneInfo("Europe/Madrid")
TZ_NY = ZoneInfo("America/New_York")

finnhub_client = finnhub.Client(api_key=FINNHUB_KEY) if FINNHUB_KEY else None
analyzer = SentimentIntensityAnalyzer()

SECTOR_MAP = {
    "AAPL": "TECNOLOGIA", "MSFT": "TECNOLOGIA", "GOOGL": "TECNOLOGIA", "NVDA": "TECNOLOGIA", "TSLA": "TECNOLOGIA",
    "DELL": "TECNOLOGIA", "AMD": "TECNOLOGIA", "QCOM": "TECNOLOGIA", "AMAT": "TECNOLOGIA",
    "BAC": "FINANZAS", "JPM": "FINANZAS", "WFC": "FINANZAS", "C": "FINANZAS", "GS": "FINANZAS", "AXP": "FINANZAS",
    "JNJ": "SALUD", "PFE": "SALUD", "UNH": "SALUD", "MRNA": "SALUD",
    "XOM": "ENERGIA", "CVX": "ENERGIA", "BKR": "ENERGIA",
    "LMT": "DEFENSA", "RTX": "DEFENSA", "GD": "DEFENSA",
    "AMZN": "CONSUMO", "WMT": "CONSUMO", "TGT": "CONSUMO", "DECK": "CONSUMO", "BKNG": "CONSUMO",
    "GEV": "UTILITIES", "VRT": "UTILITIES", "AEE": "UTILITIES", "AEIS": "UTILITIES",
    "CAT": "INDUSTRIAL",
    "ALB": "MATERIALES"
}

# --- 3. CONEXIONES ---
alpaca_client = StockHistoricalDataClient(ALPACA_KEY, ALPACA_SECRET)
t212_auth = HTTPBasicAuth(T212_KEY, T212_SECRET)
T212_BASE_URL = "https://demo.trading212.com/api/v0"

# --- 4. UTILIDADES DE FECHA ---
def ahora_madrid():
    return datetime.now(TZ_MADRID)

def hoy_madrid_str():
    return ahora_madrid().strftime('%Y-%m-%d')

# --- 5. FUNCIONES AUXILIARES ---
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
        fecha_hoy = ahora_madrid().strftime('%Y-%m-%d')
        fecha_ayer = (ahora_madrid() - timedelta(days=2)).strftime('%Y-%m-%d')
        noticias = finnhub_client.company_news(ticker, _from=fecha_ayer, to=fecha_hoy)
        if not noticias:
            return 0.0
        scores = [analyzer.polarity_scores(n.get('headline', ''))['compound'] for n in noticias[:3]]
        return sum(scores) / len(scores) if scores else 0.0
    except Exception:
        return 0.0

def tiene_earnings_proximos(ticker):
    """Devuelve True si el activo presenta resultados en los próximos DIAS_ANTES_EARNINGS días."""
    if not finnhub_client:
        return False
    try:
        desde = hoy_madrid_str()
        hasta = (ahora_madrid() + timedelta(days=DIAS_ANTES_EARNINGS)).strftime('%Y-%m-%d')
        cal = finnhub_client.earnings_calendar(_from=desde, to=hasta, symbol=ticker)
        if isinstance(cal, dict):
            eventos = cal.get('earningsCalendar', []) or []
            return len(eventos) > 0
        return False
    except Exception as e:
        print(f"⚠️ No se pudo comprobar earnings de {ticker}: {e}")
        return False

def peticion_segura(url, auth_obj=None, metodo="GET", json_data=None, headers=None):
    espera = 3
    for intento in range(3):
        try:
            if metodo == "GET":
                resp = requests.get(url, auth=auth_obj, timeout=12, headers=headers)
            elif metodo == "POST":
                resp = requests.post(url, auth=auth_obj, json=json_data, timeout=12, headers=headers)
            elif metodo == "DELETE":
                resp = requests.delete(url, auth=auth_obj, timeout=12, headers=headers)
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
            print(f"Error en {metodo} {url}: {e}")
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

def cargar_cooldowns():
    return cargar_json('cooldowns.json', {})

def guardar_cooldowns(cooldowns):
    guardar_json('cooldowns.json', cooldowns)

def cargar_estado_diario():
    hoy = hoy_madrid_str()
    estado = cargar_json('estado_diario.json', {})
    if estado.get('fecha') == hoy:
        return estado
    return {"fecha": hoy, "operaciones": 0, "sectores": []}

def guardar_estado_diario(estado):
    guardar_json('estado_diario.json', estado)

def cargar_bargo_vistos():
    return cargar_json('bargo_vistos.json', [])

def guardar_bargo_vistos(vistos):
    guardar_json('bargo_vistos.json', vistos[-1000:])

def cargar_cache_sectores():
    return cargar_json('sectores_cache.json', {})

def guardar_cache_sectores(cache):
    guardar_json('sectores_cache.json', cache)

def mapear_industria_a_sector(industria):
    if not industria:
        return "OTROS"
    ind = industria.lower()

    if any(k in ind for k in ["semiconductor", "software", "technology", "hardware", "computer", "electronic", "communication", "media"]):
        return "TECNOLOGIA"
    if any(k in ind for k in ["bank", "financial", "insurance", "capital markets", "asset management", "credit"]):
        return "FINANZAS"
    if any(k in ind for k in ["biotech", "pharma", "health", "medical", "hospital", "life sciences"]):
        return "SALUD"
    if any(k in ind for k in ["oil", "gas", "energy", "coal", "petroleum", "renewable"]):
        return "ENERGIA"
    if any(k in ind for k in ["aerospace", "defense", "military", "weapon"]):
        return "DEFENSA"
    if any(k in ind for k in ["chemical", "mining", "metals", "aluminum", "steel", "gold", "silver", "copper", "materials", "paper", "packaging"]):
        return "MATERIALES"
    if any(k in ind for k in ["retail", "food", "beverage", "consumer", "apparel", "auto", "restaurant", "household", "personal"]):
        return "CONSUMO"
    if any(k in ind for k in ["utility", "utilities", "electric", "water"]):
        return "UTILITIES"
    if any(k in ind for k in ["industrial", "machinery", "transport", "construction", "engineering", "airline", "railroad", "logistics"]):
        return "INDUSTRIAL"
    return "OTROS"

def obtener_sector(ticker):
    cache = cargar_cache_sectores()
    if ticker in cache and cache[ticker] and cache[ticker] != "OTROS":
        return cache[ticker]

    sector = SECTOR_MAP.get(ticker, "OTROS")

    if sector == "OTROS" and finnhub_client:
        try:
            perfil = finnhub_client.company_profile2(symbol=ticker)
            industria = perfil.get('finnhubIndustry', '') if isinstance(perfil, dict) else ''
            sector_dinamico = mapear_industria_a_sector(industria)
            if sector_dinamico != "OTROS":
                sector = sector_dinamico
                cache[ticker] = sector
                guardar_cache_sectores(cache)
        except Exception as e:
            print(f"No se pudo obtener sector de {ticker} vía Finnhub: {e}")

    return sector

def obtener_datos_cuenta():
    resp = peticion_segura(f"{T212_BASE_URL}/equity/account/cash", auth_obj=t212_auth)
    if not resp:
        return None
    try:
        data = resp.json()
        free = float(data.get('free', 0) or 0)
        total = float(data.get('total', free) or free)
        return {"free": free, "total": total, "raw": data}
    except Exception as e:
        print(f"Error interpretando saldo: {e}")
        return None

def obtener_cambio_eur_usd():
    resp = peticion_segura("https://api.frankfurter.app/latest?from=EUR&to=USD")
    if resp:
        try:
            return resp.json()['rates']['USD']
        except Exception:
            pass
    return 1.08

def obtener_cartera_y_ordenes():
    bloqueados = set()
    posiciones_dict = {}

    resp_pos = peticion_segura(f"{T212_BASE_URL}/equity/portfolio", auth_obj=t212_auth)
    if not resp_pos:
        print("❌ No se pudo consultar /equity/portfolio. Abortando por seguridad.")
        return None, None
    try:
        for p in resp_pos.json():
            t212 = (p.get('ticker') or '').strip()
            if not t212:
                continue
            base = t212.replace('_US_EQ', '').strip().upper()
            bloqueados.add(base)
            posiciones_dict[base] = {
                "ticker_t212": t212,
                "quantity": float(p.get('quantity', 0) or 0),
                "currentPrice": float(p.get('currentPrice', 0) or 0),
                "averagePrice": float(p.get('averagePrice', p.get('currentPrice', 0)) or 0),
            }
    except Exception as e:
        print(f"❌ Error leyendo portfolio: {e}. Abortando.")
        return None, None

    resp_ord = peticion_segura(f"{T212_BASE_URL}/equity/orders", auth_obj=t212_auth)
    if not resp_ord:
        print("❌ No se pudo consultar /equity/orders. Abortando por seguridad.")
        return None, None
    try:
        for o in resp_ord.json():
            qty = o.get('quantity', 0) or 0
            t212 = (o.get('ticker') or '').strip()
            if qty > 0 and t212:
                base = t212.replace('_US_EQ', '').strip().upper()
                bloqueados.add(base)
    except Exception as e:
        print(f"❌ Error leyendo órdenes pendientes: {e}. Abortando.")
        return None, None

    return bloqueados, posiciones_dict

def cancelar_stops_ticker(ticker_t212):
    resp = peticion_segura(f"{T212_BASE_URL}/equity/orders", auth_obj=t212_auth)
    if not resp:
        return
    try:
        for o in resp.json():
            if o.get('ticker') == ticker_t212 and o.get('type') == 'STOP':
                oid = o.get('id')
                if oid:
                    peticion_segura(f"{T212_BASE_URL}/equity/orders/{oid}", auth_obj=t212_auth, metodo="DELETE")
    except Exception as e:
        print(f"Error cancelando stops de {ticker_t212}: {e}")

def es_dia_de_bolsa_manana():
    try:
        nyse = mcal.get_calendar('XNYS')
        manana = (ahora_madrid() + timedelta(days=1)).strftime('%Y-%m-%d')
        dias_validos = nyse.valid_days(start_date=manana, end_date=manana)
        return len(dias_validos) > 0
    except Exception as e:
        print(f"⚠️ Error comprobando calendario NYSE: {e}. No se operará por seguridad.")
        return False

def mercado_general_alcista():
    print("Comprobando el estado general del mercado (SPY)...")
    req = StockBarsRequest(
        symbol_or_symbols="SPY",
        timeframe=TimeFrame.Day,
        start=ahora_madrid() - timedelta(days=365),
        feed='iex'
    )
    bars = alpaca_client.get_stock_bars(req)
    df = bars.df.reset_index(level=0, drop=True)
    df.ta.sma(length=200, append=True)
    u = df.iloc[-1]
    spy_close = float(u['close'])
    if u['close'] > u['SMA_200']:
        print(f"✅ Mercado general alcista (SPY {spy_close:.2f} > SMA200). Podemos operar.")
        return True, spy_close
    else:
        print(f"🚨 Mercado general en caída (SPY {spy_close:.2f} < SMA200). Abortando compras.")
        return False, spy_close

def registrar_historial_equity(equity_eur, cash_eur, spy_close):
    historial = cargar_json('historial_equity.json', [])
    hoy = hoy_madrid_str()
    entrada = {
        "fecha": hoy,
        "equity_eur": round(float(equity_eur), 2),
        "cash_eur": round(float(cash_eur), 2),
        "spy_close": round(float(spy_close), 2) if spy_close else None
    }
    actualizado = False
    for i, h in enumerate(historial):
        if h.get("fecha") == hoy:
            historial[i] = entrada
            actualizado = True
            break
    if not actualizado:
        historial.append(entrada)
    guardar_json('historial_equity.json', historial[-1000:])

# --- 6. EJECUCIÓN PRINCIPAL ---
if not es_dia_de_bolsa_manana():
    print("⏳ Mañana es fin de semana o festivo NYSE. El bot no operará hoy.")
    enviar_telegram("💤 <b>Bot inactivo</b>: Mañana es fin de semana o festivo en la bolsa NYSE.")
    exit()

alcista, spy_close = mercado_general_alcista()
if not alcista:
    enviar_telegram("🚨 <b>Alerta Macro</b>: El mercado (SPY) está en tendencia bajista. No se comprará hoy.")
    cuenta = obtener_datos_cuenta()
    if cuenta:
        registrar_historial_equity(cuenta['total'], cuenta['free'], spy_close)
    exit()

# --- 7. DESCARGAR SEÑALES DE BARGO ---
print("Descargando señales reales del Congreso desde Bargo...")
BARGO_BASE_URL = "https://www.bargo.ai/free-apis/congress/v1"
headers_bargo = {"Authorization": f"Bearer {BARGO_API_KEY}"}
params_bargo = {"limit": 50}

bargo_vistos = cargar_bargo_vistos()
vistos_set = set(bargo_vistos)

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
        hoy_dt = ahora_madrid().date()

        for trade in lista_trades:
            ticker = (trade.get('ticker') or '').strip().upper()
            tipo_operacion = (trade.get('type') or '').lower()

            if not ticker or tipo_operacion not in ['purchase', 'sale']:
                continue

            fecha_trade_raw = (
                trade.get('transaction_date') or
                trade.get('transactionDate') or
                trade.get('date') or
                trade.get('filed_date') or
                ''
            )
            fecha_trade_str = str(fecha_trade_raw)[:10] if fecha_trade_raw else ''
            if fecha_trade_str:
                try:
                    fecha_dt = datetime.strptime(fecha_trade_str, '%Y-%m-%d').date()
                    dias = (hoy_dt - fecha_dt).days
                    if dias > DIAS_MAX_SEÑAL_BARGO:
                        continue
                except Exception:
                    pass

            trade_id = trade.get('id') or trade.get('trade_id') or f"{ticker}|{tipo_operacion}|{fecha_trade_str}|{trade.get('amount','')}"
            trade_key = str(trade_id)
            if trade_key in vistos_set:
                continue

            direccion = 'BULLISH' if tipo_operacion == 'purchase' else 'BEARISH'
            señal_adaptada = {
                'ticker': ticker,
                'direction': direccion,
                'master_score': trade.get('perf_pct', 0.0) or 0.0,
                'trade_key': trade_key
            }
            señales_bargo.append(señal_adaptada)

        print(f"Se han procesado {len(señales_bargo)} señales recientes y no vistas.")
    else:
        print(f"Error al conectar con Bargo: {respuesta.status_code} - {respuesta.text[:200]}")
except Exception as e:
    print(f"Error de red con Bargo: {e}")
    señales_bargo = []

señales_ordenadas = sorted(señales_bargo, key=lambda x: x.get('master_score', 0), reverse=True)

tickers_unicos = []
tickers_vistos = set()
for s in señales_ordenadas:
    if s['ticker'] not in tickers_vistos:
        tickers_unicos.append(s)
        tickers_vistos.add(s['ticker'])
señales_ordenadas = tickers_unicos

# --- 8. PREPARAR ESTADO ---
cuenta = obtener_datos_cuenta()
if cuenta is None:
    print("❌ No se pudo obtener el saldo de T212. Abortando.")
    enviar_telegram("❌ <b>Error</b>: No se pudo consultar el saldo en T212. Bot abortado.")
    exit(1)

saldo_free_eur = cuenta['free']
equity_total_eur = cuenta['total']

cambio_usd = obtener_cambio_eur_usd()
cooldowns = cargar_cooldowns()
estado_diario = cargar_estado_diario()

tickers_bloqueados, posiciones_dict = obtener_cartera_y_ordenes()
if tickers_bloqueados is None:
    enviar_telegram("❌ <b>Error</b>: No se pudo consultar cartera/órdenes en T212. Bot abortado.")
    exit(1)

print(f"Saldo disponible: {saldo_free_eur:.2f} EUR | Equity total: {equity_total_eur:.2f} EUR | Cambio: {cambio_usd:.4f} USD")
print(f"Tickers bloqueados (cartera + órdenes pendientes): {sorted(tickers_bloqueados)}")
print(f"Estado diario: {estado_diario}\n")

# --- 9. BUCLE PRINCIPAL ---
for señal in señales_ordenadas:
    ticker_base = señal['ticker']
    direccion = señal['direction']
    trade_key = señal.get('trade_key', '')
    ticker_t212 = f"{ticker_base}_US_EQ"

    # A) Cierre anticipado si está en cartera y llega BEARISH
    if ticker_base in posiciones_dict and direccion == 'BEARISH':
        pos = posiciones_dict[ticker_base]
        sentimiento = sentimiento_noticias(ticker_base)
        print(f"--- {ticker_base} en cartera con señal BEARISH | Sentimiento: {sentimiento:.2f} ---")
        if sentimiento <= UMBRAL_SENTIMIENTO_VENTA:
            qty = pos['quantity']
            print(f"📉 Señal bajista + sentimiento negativo. Cerrando {qty} acciones de {ticker_base}.")
            orden_venta = {"ticker": ticker_t212, "quantity": -abs(qty)}
            resp_venta = peticion_segura(
                f"{T212_BASE_URL}/equity/orders/market",
                auth_obj=t212_auth,
                metodo="POST",
                json_data=orden_venta
            )
            if resp_venta:
                cancelar_stops_ticker(ticker_t212)
                cooldowns[ticker_base] = hoy_madrid_str()
                guardar_cooldowns(cooldowns)
                enviar_telegram(
                    f"🔴 <b>CIERRE POR SEÑAL BAJISTA</b>\n"
                    f"Activo: {ticker_base}\n"
                    f"Cantidad vendida: {qty}\n"
                    f"Sentimiento: {sentimiento:.2f}\n"
                    f"Cooldown de {DIAS_COOLDOWN} días activado."
                )
                del posiciones_dict[ticker_base]
                tickers_bloqueados.discard(ticker_base)
                if trade_key and trade_key not in vistos_set:
                    bargo_vistos.append(trade_key)
                    vistos_set.add(trade_key)
                    guardar_bargo_vistos(bargo_vistos)
            else:
                print(f"No se pudo cerrar {ticker_base}.")
        else:
            print("Señal BEARISH pero sentimiento no es suficientemente negativo. No se vende.")
        continue

    if direccion != 'BULLISH':
        continue

    if estado_diario['operaciones'] >= MAX_OPERACIONES_DIA:
        print(f"🛑 Límite de {MAX_OPERACIONES_DIA} operaciones diarias alcanzado.")
        break

    if ticker_base in tickers_bloqueados:
        print(f"⏸️ {ticker_base} ya está en cartera o tiene orden pendiente. Saltando.")
        continue

    if ticker_base in cooldowns:
        try:
            fecha_stop = datetime.strptime(cooldowns[ticker_base], '%Y-%m-%d')
            if ahora_madrid().replace(tzinfo=None) - fecha_stop < timedelta(days=DIAS_COOLDOWN):
                print(f"⏳ {ticker_base} en cooldown hasta {(fecha_stop + timedelta(days=DIAS_COOLDOWN)).strftime('%Y-%m-%d')}. Saltando.")
                continue
        except Exception:
            pass

    sector_actual = obtener_sector(ticker_base)
    if sector_actual in estado_diario['sectores']:
        print(f"🏭 Sector {sector_actual} ya comprado hoy. Saltando {ticker_base}.")
        continue

    print(f"--- Analizando {ticker_base} (Sector: {sector_actual} | Señal: {direccion}) ---")

    sentimiento = sentimiento_noticias(ticker_base)
    print(f"📰 Sentimiento de noticias: {sentimiento:.2f}")

    if sentimiento < -0.3:
        print("🚫 Noticias muy negativas. Saltando compra.")
        continue

   

    req = StockBarsRequest(
        symbol_or_symbols=ticker_base,
        timeframe=TimeFrame.Day,
        start=ahora_madrid() - timedelta(days=365),
        feed='iex'
    )

    try:
        bars = alpaca_client.get_stock_bars(req)
        df = bars.df.reset_index(level=0, drop=True)

        # NUEVO: datos suficientes y vela reciente
        if df.empty or len(df) < MIN_VELAS_REQUERIDAS:
            print(f"⚠️ Datos insuficientes ({len(df)} velas) para {ticker_base}. Saltando.")
            continue

        ultima_fecha = df.index[-1].date()
        if (ahora_madrid().date() - ultima_fecha).days > MAX_DIAS_VELA_ANTIGUA:
            print(f"⚠️ Última vela antigua ({ultima_fecha}) para {ticker_base}. Saltando.")
            continue

        df.ta.sma(length=20, append=True)
        df.ta.sma(length=50, append=True)
        df.ta.sma(length=200, append=True)
        df.ta.rsi(length=14, append=True)
        df.ta.macd(append=True)
        df.ta.adx(length=14, append=True)
        df.ta.atr(length=14, append=True)
        df.ta.atr(length=22, append=True)

        u = df.iloc[-1]

        # NUEVO: filtro de volatilidad (ATR%)
        close_val = float(u['close'])
        atr_pct = (float(u['ATRr_14']) / close_val) if close_val > 0 else 0
        if atr_pct < ATR_MIN_PCT:
            print(f"🚫 Volatilidad demasiado baja (ATR {atr_pct*100:.2f}% < {ATR_MIN_PCT*100:.1f}%). Saltando.")
            continue
        if atr_pct > ATR_MAX_PCT:
            print(f"🚫 Volatilidad demasiado alta (ATR {atr_pct*100:.2f}% > {ATR_MAX_PCT*100:.1f}%). Saltando.")
            continue

        # NUEVO: filtro de sobreextensión respecto a SMA20
        sma20_val = float(u['SMA_20']) if pd.notna(u['SMA_20']) else 0
        extension = (close_val / sma20_val) if sma20_val > 0 else 0
        if extension > MAX_EXTENSION_SMA20:
            print(f"🚫 Sobreextendido (close/SMA20={extension:.2f} > {MAX_EXTENSION_SMA20}). Saltando.")
            continue

        alcista = (
            (u['ADX_14'] > 20) and
            (u['close'] > u['SMA_200']) and
            (u['close'] > u['SMA_20']) and
            (u['SMA_20'] > u['SMA_50']) and
            (u['RSI_14'] > 45) and
            (u['MACD_12_26_9'] > u['MACDs_12_26_9'])
        )

        if alcista:
            print("✅ COINCIDENCIA ALCISTA.")

             # NUEVO: filtro de earnings próximos
    if tiene_earnings_proximos(ticker_base):
        print(f"🚫 {ticker_base} presenta resultados en los próximos {DIAS_ANTES_EARNINGS} días. Saltando compra.")
        continue

            maximo_22 = float(df['high'].rolling(window=22).max().iloc[-1])
            atr_22 = float(u['ATRr_22'])
            stop_estimado = maximo_22 - (atr_22 * 3.0)
            stop_estimado = min(stop_estimado, close_val * 0.98)
            distancia_stop_usd = close_val - stop_estimado
            if distancia_stop_usd <= 0:
                distancia_stop_usd = float(u['ATRr_14']) * 2.0

            riesgo_eur = saldo_free_eur * RIESGO_POR_OPERACION
            cantidad_por_riesgo = (riesgo_eur * cambio_usd) / distancia_stop_usd
            cantidad_maxima = ((saldo_free_eur * MAX_INVERSION_POR_OPERACION) * cambio_usd) / close_val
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
                    f"Riesgo estimado: {riesgo_eur:.2f} EUR\n"
                    f"📰 Sentimiento: {sentimiento:.2f}\n"
                    f"<i>Si el mercado está cerrado, se ejecutará en la próxima apertura.</i>"
                )

                estado_diario['operaciones'] += 1
                estado_diario['sectores'].append(sector_actual)
                guardar_estado_diario(estado_diario)

                cooldowns[ticker_base] = hoy_madrid_str()
                guardar_cooldowns(cooldowns)

                if trade_key and trade_key not in vistos_set:
                    bargo_vistos.append(trade_key)
                    vistos_set.add(trade_key)
                    guardar_bargo_vistos(bargo_vistos)

                tickers_bloqueados.add(ticker_base)
                saldo_free_eur -= (cantidad_a_comprar * close_val / cambio_usd)
            else:
                print(f"Error al comprar {ticker_base} tras varios intentos.")
        else:
            print("❌ Sin coincidencia técnica. No se opera.")
    except Exception as e:
        print(f"Error analizando {ticker_base}: {e}")
    print("-" * 50)

# --- 10. REGISTRAR EQUITY VS SPY ---
try:
    registrar_historial_equity(equity_total_eur, saldo_free_eur, spy_close)
    print(f"📊 Historial actualizado: Equity {equity_total_eur:.2f} EUR | SPY {spy_close:.2f}")
except Exception as e:
    print(f"Error registrando historial de equity: {e}")
