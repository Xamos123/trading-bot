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
    "ALPACA_KEY": ALPACA_KEY, "ALPACA_SECRET": ALPACA_SECRET,
    "T212_KEY": T212_KEY, "T212_SECRET": T212_SECRET,
    "TELEGRAM_TOKEN": TELEGRAM_TOKEN, "TELEGRAM_CHAT_ID": TELEGRAM_CHAT_ID,
    "FINNHUB_KEY": FINNHUB_KEY, "BARGO_API_KEY": BARGO_API_KEY,
}
faltan = [k for k, v in variables.items() if not v]
if faltan:
    print(f"❌ Faltan variables de entorno (secrets): {faltan}")
    exit(1)

# Demo: https://demo.trading212.com/api/v0
# Real: https://live.trading212.com/api/v0
T212_BASE_URL = "https://demo.trading212.com/api/v0"

if os.environ.get("STOP_TRADING") == "1" or os.path.exists("STOP_TRADING"):
    print("🛑 STOP_TRADING activo. El bot no operará.")
    exit(0)

# --- 2. CONFIGURACIÓN ---
RIESGO_POR_OPERACION = 0.015
MAX_INVERSION_POR_OPERACION = 0.10
MAX_INVERSION_TOTAL = 0.60
MAX_RIESGO_TOTAL_ABIERTO = 0.045
MAX_OPERACIONES_DIA = 2
MAX_POSICIONES_ABIERTAS = 5
MAX_POSICIONES_POR_SECTOR = 2
DIAS_COOLDOWN = 3
DIAS_MAX_SEÑAL_BARGO = 45
UMBRAL_SENTIMIENTO_VENTA = -0.20

DIAS_ANTES_EARNINGS = 3
ATR_MIN_PCT = 0.01
ATR_MAX_PCT = 0.07
MAX_EXTENSION_SMA20 = 1.10
MIN_VELAS_REQUERIDAS = 200
MAX_DIAS_VELA_ANTIGUA = 5
DIAS_RS = 60
MIN_ADTV_IEX_USD = 300000

SPY_ATR_ALTO = 0.025
SPY_ATR_EXTREMO = 0.035

CIRCUIT_BREAKER_CAIDA = 0.08
DIAS_PAUSA_CIRCUIT_BREAKER = 10
DRAWDOWN_FACTOR_MEDIO = 0.04
DRAWDOWN_FACTOR_ALTO = 0.06

PERMITIR_SECTOR_DESCONOCIDO = False

TZ_MADRID = ZoneInfo("Europe/Madrid")
TZ_NY = ZoneInfo("America/New_York")

finnhub_client = finnhub.Client(api_key=FINNHUB_KEY) if FINNHUB_KEY else None
analyzer = SentimentIntensityAnalyzer()

SECTOR_MAP = {
    "AAPL": "TECNOLOGIA", "MSFT": "TECNOLOGIA", "GOOGL": "TECNOLOGIA", "NVDA": "TECNOLOGIA",
    "TSLA": "TECNOLOGIA", "DELL": "TECNOLOGIA", "AMD": "TECNOLOGIA", "QCOM": "TECNOLOGIA",
    "AMAT": "TECNOLOGIA", "AVGO": "TECNOLOGIA", "STX": "TECNOLOGIA", "PANW": "TECNOLOGIA",
    "TXN": "TECNOLOGIA", "INTC": "TECNOLOGIA",
    "BAC": "FINANZAS", "JPM": "FINANZAS", "WFC": "FINANZAS", "C": "FINANZAS",
    "GS": "FINANZAS", "AXP": "FINANZAS", "V": "FINANZAS", "BOKF": "FINANZAS",
    "JNJ": "SALUD", "PFE": "SALUD", "UNH": "SALUD", "MRNA": "SALUD", "DHR": "SALUD",
    "XOM": "ENERGIA", "CVX": "ENERGIA", "BKR": "ENERGIA", "OKE": "ENERGIA",
    "PSX": "ENERGIA", "MPC": "ENERGIA",
    "LMT": "DEFENSA", "RTX": "DEFENSA", "GD": "DEFENSA",
    "AMZN": "CONSUMO", "WMT": "CONSUMO", "TGT": "CONSUMO", "DECK": "CONSUMO",
    "BKNG": "CONSUMO", "COST": "CONSUMO", "ORLY": "CONSUMO", "KO": "CONSUMO",
    "LOW": "CONSUMO", "NKE": "CONSUMO",
    "GEV": "INDUSTRIAL", "VRT": "INDUSTRIAL", "AEIS": "INDUSTRIAL", "CAT": "INDUSTRIAL",
    "PWR": "INDUSTRIAL", "ETN": "INDUSTRIAL", "ROK": "INDUSTRIAL", "CMI": "INDUSTRIAL",
    "CSX": "INDUSTRIAL",
    "AEE": "UTILITIES", "EVRG": "UTILITIES", "OGE": "UTILITIES",
    "ALB": "MATERIALES", "WELL": "INMOBILIARIO",
    "SPY": "INDICES", "VOO": "INDICES", "IVV": "INDICES", "VTI": "INDICES",
    "VV": "INDICES", "SCHX": "INDICES", "ITOT": "INDICES", "SPLG": "INDICES",
    "DIA": "INDICES", "IWM": "INDICES", "MDY": "INDICES",
    "QQQ": "TECNOLOGIA", "QQQM": "TECNOLOGIA", "ONEQ": "TECNOLOGIA",
    "XLK": "TECNOLOGIA", "VGT": "TECNOLOGIA", "IYW": "TECNOLOGIA",
    "SMH": "TECNOLOGIA", "SOXX": "TECNOLOGIA", "SOXL": "TECNOLOGIA",
    "TQQQ": "TECNOLOGIA", "ARKK": "TECNOLOGIA", "ARKQ": "TECNOLOGIA",
    "ARKW": "TECNOLOGIA", "ARKG": "TECNOLOGIA",
    "XLF": "FINANZAS", "VFH": "FINANZAS", "KRE": "FINANZAS",
    "KBE": "FINANZAS", "KCE": "FINANZAS",
    "XLV": "SALUD", "VHT": "SALUD", "IBB": "SALUD", "XBI": "SALUD", "IHI": "SALUD",
    "XLE": "ENERGIA", "VDE": "ENERGIA", "XOP": "ENERGIA", "OIH": "ENERGIA",
    "XES": "ENERGIA", "USO": "ENERGIA",
    "XLI": "INDUSTRIAL", "VIS": "INDUSTRIAL", "PPA": "INDUSTRIAL",
    "ITA": "DEFENSA", "XAR": "DEFENSA",
    "XLP": "CONSUMO", "XLY": "CONSUMO", "VCR": "CONSUMO",
    "VDC": "CONSUMO", "XRT": "CONSUMO",
    "XLU": "UTILITIES", "VPU": "UTILITIES",
    "XLB": "MATERIALES", "VAW": "MATERIALES", "XME": "MATERIALES",
    "GDX": "MATERIALES", "GDXJ": "MATERIALES", "GLD": "MATERIALES",
    "SLV": "MATERIALES", "COPX": "MATERIALES", "PPLT": "MATERIALES", "PALL": "MATERIALES",
    "XLRE": "INMOBILIARIO", "VNQ": "INMOBILIARIO", "IYR": "INMOBILIARIO",
    "SCHH": "INMOBILIARIO",
    "XLC": "COMUNICACIONES", "VOX": "COMUNICACIONES", "IYZ": "COMUNICACIONES",
    "FCOM": "COMUNICACIONES",
    "TLT": "RENTA_FIJA", "IEF": "RENTA_FIJA", "SHY": "RENTA_FIJA",
    "BND": "RENTA_FIJA", "AGG": "RENTA_FIJA", "HYG": "RENTA_FIJA",
    "LQD": "RENTA_FIJA", "TIP": "RENTA_FIJA",
    "EFA": "INTERNACIONAL", "EEM": "INTERNACIONAL", "VEU": "INTERNACIONAL",
    "VWO": "INTERNACIONAL", "IEFA": "INTERNACIONAL", "IEMG": "INTERNACIONAL",
    "ACWI": "INTERNACIONAL", "URTH": "INTERNACIONAL",
    "SCHD": "INDICES", "VYM": "INDICES", "VIG": "INDICES",
    "JEPI": "INDICES", "JEPQ": "INDICES",
}

alpaca_client = StockHistoricalDataClient(ALPACA_KEY, ALPACA_SECRET)
t212_auth = HTTPBasicAuth(T212_KEY, T212_SECRET)

def ahora_madrid():
    return datetime.now(TZ_MADRID)

def hoy_madrid_str():
    return ahora_madrid().strftime('%Y-%m-%d')

def enviar_telegram(mensaje):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {"chat_id": TELEGRAM_CHAT_ID, "text": mensaje, "parse_mode": "HTML"}
    try:
        requests.post(url, json=payload, timeout=10)
    except Exception as e:
        print(f"Error enviando Telegram: {e}")

def peticion_segura(url, auth_obj=None, metodo="GET", json_data=None, headers=None):
    intentos = 3 if metodo == "GET" else 1
    espera = 3
    for intento in range(intentos):
        try:
            if metodo == "GET":
                resp = requests.get(url, auth=auth_obj, timeout=12, headers=headers)
            elif metodo == "POST":
                resp = requests.post(url, auth=auth_obj, json=json_data, timeout=15, headers=headers)
            elif metodo == "DELETE":
                resp = requests.delete(url, auth=auth_obj, timeout=15, headers=headers)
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
            print(f"Error en {metodo} {url}: {e}")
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

def cargar_meta():
    return cargar_json('posiciones_meta.json', {})

def guardar_meta(meta):
    guardar_json('posiciones_meta.json', meta)

def cargar_circuit_breaker():
    return cargar_json('circuit_breaker.json', {"equity_max": 0.0, "pausado_hasta": ""})

def guardar_circuit_breaker(cb):
    guardar_json('circuit_breaker.json', cb)

def evaluar_circuit_breaker(equity_total_eur):
    cb = cargar_circuit_breaker()
    if float(cb.get('equity_max', 0) or 0) <= 0:
        cb['equity_max'] = equity_total_eur
        cb['pausado_hasta'] = ""
        guardar_circuit_breaker(cb)
    else:
        cb['equity_max'] = max(float(cb.get('equity_max', 0) or 0), equity_total_eur)

    caida = (1 - equity_total_eur / cb['equity_max']) if cb['equity_max'] > 0 else 0
    hoy = hoy_madrid_str()
    pausado_hasta = cb.get('pausado_hasta', '') or ''
    pausa_activa = bool(pausado_hasta and hoy <= pausado_hasta)
    if caida >= CIRCUIT_BREAKER_CAIDA and not pausa_activa:
        pausado_hasta = (ahora_madrid() + timedelta(days=DIAS_PAUSA_CIRCUIT_BREAKER)).strftime('%Y-%m-%d')
        cb['pausado_hasta'] = pausado_hasta
        pausa_activa = True
        enviar_telegram(
            f"🛑 <b>CIRCUIT BREAKER ACTIVADO</b>\n"
            f"Caída del {caida*100:.1f}% desde máximo {cb['equity_max']:.2f} EUR.\n"
            f"Compras pausadas hasta {pausado_hasta}."
        )
    guardar_circuit_breaker(cb)

    if pausa_activa:
        factor_drawdown = 0.0
    elif caida >= DRAWDOWN_FACTOR_ALTO:
        factor_drawdown = 0.25
    elif caida >= DRAWDOWN_FACTOR_MEDIO:
        factor_drawdown = 0.5
    else:
        factor_drawdown = 1.0

    return cb, caida, pausa_activa, pausado_hasta, factor_drawdown

def mapear_industria_a_sector(industria):
    if not industria:
        return "OTROS"
    ind = industria.lower()

    if any(k in ind for k in ["real estate", "reit", "property", "real estate investment"]):
        return "INMOBILIARIO"
    if any(k in ind for k in ["utility", "utilities", "electric utility", "water utility",
                              "multi-utilities", "power generation", "gas distribution"]):
        return "UTILITIES"
    if any(k in ind for k in ["telecom", "communication services", "wireless",
                              "media", "broadcasting", "entertainment"]):
        return "COMUNICACIONES"
    if any(k in ind for k in ["semiconductor", "software", "technology", "hardware",
                              "computer", "electronic", "communication equipment",
                              "it services", "internet"]):
        return "TECNOLOGIA"
    if any(k in ind for k in ["bank", "financial", "insurance", "capital markets",
                              "asset management", "credit", "mortgage"]):
        return "FINANZAS"
    if any(k in ind for k in ["biotech", "pharma", "health", "medical",
                              "hospital", "life sciences", "diagnostics"]):
        return "SALUD"
    if any(k in ind for k in ["oil", "gas", "energy", "coal", "petroleum", "renewable"]):
        return "ENERGIA"
    if any(k in ind for k in ["aerospace", "defense", "military", "weapon"]):
        return "DEFENSA"
    if any(k in ind for k in ["chemical", "mining", "metals", "aluminum", "steel",
                              "gold", "silver", "copper", "materials", "paper",
                              "packaging", "lumber"]):
        return "MATERIALES"
    if any(k in ind for k in ["retail", "food", "beverage", "consumer", "apparel",
                              "auto", "restaurant", "household", "personal",
                              "tobacco", "leisure"]):
        return "CONSUMO"
    if any(k in ind for k in ["industrial", "machinery", "transport", "construction",
                              "engineering", "airline", "railroad", "logistics",
                              "electrical equipment", "building products"]):
        return "INDUSTRIAL"
    if any(k in ind for k in ["exchange traded fund", "etf", "closed-end",
                              "index fund", "trust"]):
        return "INDICES"
    return "OTROS"

def obtener_sector(ticker):
    ticker = (ticker or "").strip().upper()
    if not ticker:
        return None

    if ticker in SECTOR_MAP:
        return SECTOR_MAP[ticker]

    cache = cargar_cache_sectores()
    if ticker in cache and cache[ticker] and cache[ticker] != "OTROS":
        return cache[ticker]

    if finnhub_client:
        try:
            perfil = finnhub_client.company_profile2(symbol=ticker)
            industria = perfil.get('finnhubIndustry', '') if isinstance(perfil, dict) else ''
            sector_dinamico = mapear_industria_a_sector(industria)
            if sector_dinamico != "OTROS":
                cache[ticker] = sector_dinamico
                guardar_cache_sectores(cache)
                return sector_dinamico
        except Exception as e:
            print(f"No se pudo obtener sector de {ticker} vía Finnhub: {e}")

    if PERMITIR_SECTOR_DESCONOCIDO:
        sector_unico = f"SIN_SECTOR_{ticker}"
        cache[ticker] = sector_unico
        guardar_cache_sectores(cache)
        return sector_unico

    return None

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
    stops_por_ticker = {}

    resp_pos = peticion_segura(f"{T212_BASE_URL}/equity/portfolio", auth_obj=t212_auth)
    if not resp_pos:
        print("❌ No se pudo consultar /equity/portfolio. Abortando.")
        return None, None, None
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
        return None, None, None

    resp_ord = peticion_segura(f"{T212_BASE_URL}/equity/orders", auth_obj=t212_auth)
    if not resp_ord:
        print("❌ No se pudo consultar /equity/orders. Abortando.")
        return None, None, None
    try:
        for o in resp_ord.json():
            qty = o.get('quantity', 0) or 0
            t212 = (o.get('ticker') or '').strip()
            if not t212:
                continue
            base = t212.replace('_US_EQ', '').strip().upper()
            if qty > 0:
                bloqueados.add(base)
            if o.get('type') == 'STOP' and qty < 0:
                try:
                    sp = float(o.get('stopPrice', 0) or 0)
                    if sp > 0:
                        tkey = t212.upper()
                        stops_por_ticker[tkey] = max(stops_por_ticker.get(tkey, 0.0), sp)
                except Exception:
                    pass
    except Exception as e:
        print(f"❌ Error leyendo órdenes pendientes: {e}. Abortando.")
        return None, None, None

    return bloqueados, posiciones_dict, stops_por_ticker

def calcular_riesgo_abierto_eur(posiciones_dict, cambio_usd, stops_por_ticker):
    if not posiciones_dict or cambio_usd <= 0:
        return 0.0
    meta = cargar_meta()
    total_usd = 0.0
    for base, pos in posiciones_dict.items():
        t212 = pos['ticker_t212'].strip().upper()
        qty = pos['quantity']
        precio = pos['currentPrice']
        stop = stops_por_ticker.get(t212)
        if stop is None:
            info = meta.get(t212, {})
            stop = float(info.get('stop_inicial_usd', 0) or info.get('stop_estimado_usd', 0) or 0)
        if stop <= 0:
            stop = precio * 0.90
        riesgo = max(0.0, precio - stop) * qty
        total_usd += riesgo
    return total_usd / cambio_usd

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
        print(f"⚠️ Error comprobando calendario NYSE: {e}. No se operará.")
        return False

def mercado_general_alcista():
    print("Comprobando el estado general del mercado (SPY)...")
    req = StockBarsRequest(
        symbol_or_symbols="SPY", timeframe=TimeFrame.Day,
        start=ahora_madrid() - timedelta(days=365), feed='iex'
    )
    bars = alpaca_client.get_stock_bars(req)
    df = bars.df.reset_index(level=0, drop=True)
    df.ta.sma(length=200, append=True)
    df.ta.atr(length=14, append=True)
    u = df.iloc[-1]
    spy_close = float(u['close'])
    try:
        spy_atr_pct = float(u['ATRr_14']) / spy_close if spy_close > 0 else 0.0
    except Exception:
        spy_atr_pct = 0.0

    spy_ret_60 = None
    try:
        if len(df) > DIAS_RS:
            spy_ret_60 = (spy_close / float(df['close'].iloc[-(DIAS_RS + 1)])) - 1
    except Exception:
        spy_ret_60 = None

    if u['close'] > u['SMA_200']:
        print(f"✅ Mercado general alcista (SPY {spy_close:.2f} > SMA200 | ATR% {spy_atr_pct*100:.2f}% | Ret60 {spy_ret_60*100 if spy_ret_60 is not None else 0:.2f}%).")
        return True, spy_close, spy_atr_pct, spy_ret_60
    else:
        print(f"🚨 Mercado en caída (SPY {spy_close:.2f} < SMA200 | ATR% {spy_atr_pct*100:.2f}%).")
        return False, spy_close, spy_atr_pct, spy_ret_60

def registrar_historial_equity(equity_eur, cash_eur, spy_close, spy_atr_pct=None):
    historial = cargar_json('historial_equity.json', [])
    hoy = hoy_madrid_str()
    entrada = {
        "fecha": hoy,
        "equity_eur": round(float(equity_eur), 2),
        "cash_eur": round(float(cash_eur), 2),
        "spy_close": round(float(spy_close), 2) if spy_close else None,
        "spy_atr_pct": round(float(spy_atr_pct), 4) if spy_atr_pct is not None else None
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

# --- 5. EJECUCIÓN PRINCIPAL ---
cuenta = obtener_datos_cuenta()
if cuenta is None:
    enviar_telegram("❌ <b>Error</b>: No se pudo consultar saldo T212. Bot abortado.")
    exit(1)

saldo_free_eur = cuenta['free']
equity_total_eur = cuenta['total']

cb, caida, pausa_activa, pausado_hasta, factor_drawdown = evaluar_circuit_breaker(equity_total_eur)

if not es_dia_de_bolsa_manana():
    print("⏳ Mañana es fin de semana o festivo NYSE.")
    enviar_telegram("💤 <b>Bot inactivo</b>: Mañana es fin de semana o festivo NYSE.")
    exit()

alcista, spy_close, spy_atr_pct, spy_ret_60 = mercado_general_alcista()
if not alcista:
    enviar_telegram("🚨 <b>Alerta Macro</b>: SPY en tendencia bajista. No se compra hoy.")
    registrar_historial_equity(equity_total_eur, saldo_free_eur, spy_close, spy_atr_pct)
    exit()

if spy_atr_pct > SPY_ATR_EXTREMO:
    print(f"🛑 Volatilidad extrema en SPY (ATR% {spy_atr_pct*100:.2f}%). No se compra hoy.")
    enviar_telegram(f"🚨 <b>Volatilidad extrema</b>: ATR de SPY {spy_atr_pct*100:.2f}%. No se comprará hoy.")
    registrar_historial_equity(equity_total_eur, saldo_free_eur, spy_close, spy_atr_pct)
    exit()

factor_volatilidad = 1.0
if spy_atr_pct > SPY_ATR_ALTO:
    factor_volatilidad = 0.5
    print(f"⚠️ Volatilidad alta en SPY (ATR% {spy_atr_pct*100:.2f}%). Riesgo reducido al 50%.")
    enviar_telegram(f"⚠️ <b>Volatilidad alta</b>: ATR SPY {spy_atr_pct*100:.2f}%. Tamaño reducido al 50%.")

# --- 6. BARGO ---
print("Descargando señales de Bargo...")
BARGO_BASE_URL = "https://www.bargo.ai/free-apis/congress/v1"
headers_bargo = {"Authorization": f"Bearer {BARGO_API_KEY}"}
params_bargo = {"limit": 50}

bargo_vistos = cargar_bargo_vistos()
vistos_set = set(bargo_vistos)
señales_bargo = []
try:
    respuesta = requests.get(f"{BARGO_BASE_URL}/trades", headers=headers_bargo, params=params_bargo, timeout=15)
    if respuesta.status_code == 200:
        datos = respuesta.json()
        lista_trades = datos.get('trades', [])
        hoy_dt = ahora_madrid().date()
        for trade in lista_trades:
            ticker = (trade.get('ticker') or '').strip().upper()
            tipo_operacion = (trade.get('type') or '').lower()
            if not ticker or tipo_operacion not in ['purchase', 'sale']:
                continue
            fecha_trade_raw = (trade.get('transaction_date') or trade.get('transactionDate') or trade.get('date') or trade.get('filed_date') or '')
            fecha_trade_str = str(fecha_trade_raw)[:10] if fecha_trade_raw else ''
            if fecha_trade_str:
                try:
                    fecha_dt = datetime.strptime(fecha_trade_str, '%Y-%m-%d').date()
                    if (hoy_dt - fecha_dt).days > DIAS_MAX_SEÑAL_BARGO:
                        continue
                except Exception:
                    pass
            trade_id = trade.get('id') or trade.get('trade_id') or f"{ticker}|{tipo_operacion}|{fecha_trade_str}|{trade.get('amount','')}"
            trade_key = str(trade_id)
            if trade_key in vistos_set:
                continue
            direccion = 'BULLISH' if tipo_operacion == 'purchase' else 'BEARISH'
            señales_bargo.append({
                'ticker': ticker, 'direction': direccion,
                'master_score': trade.get('perf_pct', 0.0) or 0.0, 'trade_key': trade_key
            })
        print(f"Se han procesado {len(señales_bargo)} señales recientes y no vistas.")
    else:
        print(f"Error Bargo: {respuesta.status_code}")
except Exception as e:
    print(f"Error de red con Bargo: {e}")

señales_ordenadas = sorted(señales_bargo, key=lambda x: x.get('master_score', 0), reverse=True)
tickers_unicos, tickers_vistos = [], set()
for s in señales_ordenadas:
    if s['ticker'] not in tickers_vistos:
        tickers_unicos.append(s)
        tickers_vistos.add(s['ticker'])
señales_ordenadas = tickers_unicos

# --- 7. ESTADO ---
cambio_usd = obtener_cambio_eur_usd()
cooldowns = cargar_cooldowns()
estado_diario = cargar_estado_diario()

tickers_bloqueados, posiciones_dict, stops_por_ticker = obtener_cartera_y_ordenes()
if tickers_bloqueados is None:
    enviar_telegram("❌ <b>Error</b>: No se pudo consultar cartera/órdenes. Bot abortado.")
    exit(1)

meta_global = cargar_meta()

inversion_actual_eur = 0.0
if cambio_usd > 0:
    inversion_actual_eur = sum(p['quantity'] * p['currentPrice'] for p in posiciones_dict.values()) / cambio_usd

heat_actual_eur = calcular_riesgo_abierto_eur(posiciones_dict, cambio_usd, stops_por_ticker)

print(f"Saldo disponible: {saldo_free_eur:.2f} EUR | Equity total: {equity_total_eur:.2f} EUR | Inversión: {inversion_actual_eur:.2f} EUR | Heat: {heat_actual_eur:.2f} EUR | Cambio: {cambio_usd:.4f} USD")
print(f"Tickers bloqueados: {sorted(tickers_bloqueados)}")
print(f"Posiciones abiertas ({len(posiciones_dict)}): {sorted(posiciones_dict.keys())}")
print(f"Estado diario: {estado_diario}")
print(f"Circuit breaker: máx {cb['equity_max']:.2f} | caída {caida*100:.2f}% | pausa activa: {pausa_activa} | factor_drawdown: {factor_drawdown}\n")

if pausa_activa:
    print(f"🛑 Circuit breaker activo hasta {pausado_hasta}. No se compran nuevas posiciones.")

# --- 8A. CIERRES POR SEÑAL BAJISTA (independientes de límites de compra) ---
for señal in señales_ordenadas:
    if señal.get('direction') != 'BEARISH':
        continue
    ticker_base = señal['ticker']
    if ticker_base not in posiciones_dict:
        continue
    trade_key = señal.get('trade_key', '')
    ticker_t212 = f"{ticker_base}_US_EQ"
    pos = posiciones_dict[ticker_base]
    sentimiento = sentimiento_noticias(ticker_base)
    print(f"--- {ticker_base} en cartera con BEARISH | Sentimiento: {sentimiento:.2f} ---")
    if sentimiento <= UMBRAL_SENTIMIENTO_VENTA:
        qty = pos['quantity']
        precio_salida = pos['currentPrice']
        precio_entrada = pos['averagePrice']
        print(f"📉 Cerrando {qty} acciones de {ticker_base}.")
        resp_venta = peticion_segura(
            f"{T212_BASE_URL}/equity/orders/market", auth_obj=t212_auth, metodo="POST",
            json_data={"ticker": ticker_t212, "quantity": -abs(qty)}
        )
        if resp_venta:
            cancelar_stops_ticker(ticker_t212)
            cooldowns[ticker_base] = hoy_madrid_str()
            guardar_cooldowns(cooldowns)
            pnl_pct = (precio_salida - precio_entrada) / precio_entrada if precio_entrada > 0 else 0
            enviar_telegram(f"🔴 <b>CIERRE POR SEÑAL BAJISTA</b>\nActivo: {ticker_base}\nCantidad: {qty}\nSentimiento: {sentimiento:.2f}\nPnL: {pnl_pct*100:.2f}%")
            del posiciones_dict[ticker_base]
            tickers_bloqueados.discard(ticker_base)
            if ticker_t212 in meta_global:
                del meta_global[ticker_t212]
                guardar_meta(meta_global)
            if trade_key and trade_key not in vistos_set:
                bargo_vistos.append(trade_key); vistos_set.add(trade_key); guardar_bargo_vistos(bargo_vistos)
        else:
            print(f"No se pudo cerrar {ticker_base}.")
            enviar_telegram(f"⚠️ <b>ERROR CIERRE</b>\nNo se pudo cerrar {ticker_base} por señal bajista. Revisa T212.")
    else:
        print("Sentimiento no suficientemente negativo. No se vende.")
    print("-" * 50)

# Recalcular estado tras posibles cierres
if cambio_usd > 0:
    inversion_actual_eur = sum(p['quantity'] * p['currentPrice'] for p in posiciones_dict.values()) / cambio_usd
heat_actual_eur = calcular_riesgo_abierto_eur(posiciones_dict, cambio_usd, stops_por_ticker)
num_posiciones_abiertas = len(posiciones_dict)

sector_counts = {}
for base, pos in posiciones_dict.items():
    sec = None
    info = meta_global.get(pos['ticker_t212'], {})
    sec = info.get('sector')
    if not sec:
        sec = obtener_sector(base)
    if sec:
        sector_counts[sec] = sector_counts.get(sec, 0) + 1

# --- 8B. COMPRAS BULLISH ---
for señal in señales_ordenadas:
    if señal.get('direction') != 'BULLISH':
        continue

    ticker_base = señal['ticker']
    direccion = 'BULLISH'
    trade_key = señal.get('trade_key', '')
    ticker_t212 = f"{ticker_base}_US_EQ"

    if pausa_activa:
        continue

    if estado_diario['operaciones'] >= MAX_OPERACIONES_DIA:
        print(f"🛑 Límite de {MAX_OPERACIONES_DIA} operaciones diarias alcanzado.")
        break

    if num_posiciones_abiertas >= MAX_POSICIONES_ABIERTAS:
        print(f"🛑 Máximo de {MAX_POSICIONES_ABIERTAS} posiciones abiertas alcanzado.")
        break

    if ticker_base in tickers_bloqueados:
        print(f"⏸️ {ticker_base} ya está en cartera o tiene orden pendiente. Saltando.")
        continue

    if ticker_base in cooldowns:
        try:
            fecha_stop = datetime.strptime(cooldowns[ticker_base], '%Y-%m-%d')
            if ahora_madrid().replace(tzinfo=None) - fecha_stop < timedelta(days=DIAS_COOLDOWN):
                print(f"⏳ {ticker_base} en cooldown. Saltando.")
                continue
        except Exception:
            pass

    sector_actual = obtener_sector(ticker_base)
    if not sector_actual:
        print(f"🚫 {ticker_base} sin sector clasificado (anti-OTROS). Saltando.")
        continue
    if sector_actual in estado_diario['sectores']:
        print(f"🏭 Sector {sector_actual} ya comprado hoy. Saltando {ticker_base}.")
        continue
    if sector_counts.get(sector_actual, 0) >= MAX_POSICIONES_POR_SECTOR:
        print(f"🏭 Sector {sector_actual} ya tiene {sector_counts.get(sector_actual, 0)} posiciones abiertas (máx {MAX_POSICIONES_POR_SECTOR}). Saltando.")
        continue

    print(f"--- Analizando {ticker_base} (Sector: {sector_actual} | Señal: {direccion}) ---")
    sentimiento = sentimiento_noticias(ticker_base)
    print(f"📰 Sentimiento: {sentimiento:.2f}")
    if sentimiento < -0.3:
        print("🚫 Noticias muy negativas. Saltando.")
        continue

    req = StockBarsRequest(symbol_or_symbols=ticker_base, timeframe=TimeFrame.Day,
                           start=ahora_madrid() - timedelta(days=365), feed='iex')
    try:
        bars = alpaca_client.get_stock_bars(req)
        df = bars.df.reset_index(level=0, drop=True)

        if df.empty or len(df) < MIN_VELAS_REQUERIDAS:
            print(f"⚠️ Datos insuficientes ({len(df)} velas). Saltando.")
            continue
        ultima_fecha = df.index[-1].date()
        if (ahora_madrid().date() - ultima_fecha).days > MAX_DIAS_VELA_ANTIGUA:
            print(f"⚠️ Última vela antigua ({ultima_fecha}). Saltando.")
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
        close_val = float(u['close'])

        # Filtro de liquidez (ADTV sobre volumen IEX)
        try:
            vol_avg = df['volume'].rolling(window=20).mean().iloc[-1]
            adtv_usd = float(vol_avg) * close_val if pd.notna(vol_avg) else 0.0
        except Exception:
            adtv_usd = 0.0
        if adtv_usd < MIN_ADTV_IEX_USD:
            print(f"🚫 Liquidez insuficiente (ADTV IEX ${adtv_usd:,.0f} < ${MIN_ADTV_IEX_USD:,.0f}). Saltando.")
            continue

        # Filtro de Fuerza Relativa vs SPY
        if spy_ret_60 is not None and len(df) > DIAS_RS:
            ret_activo_60 = (close_val / float(df['close'].iloc[-(DIAS_RS + 1)])) - 1
            if ret_activo_60 <= spy_ret_60:
                print(f"🚫 RS vs SPY insuficiente (activo {ret_activo_60*100:.2f}% vs SPY {spy_ret_60*100:.2f}%). Saltando.")
                continue

        atr_pct = (float(u['ATRr_14']) / close_val) if close_val > 0 else 0
        if atr_pct < ATR_MIN_PCT:
            print(f"🚫 ATR {atr_pct*100:.2f}% demasiado bajo. Saltando.")
            continue
        if atr_pct > ATR_MAX_PCT:
            print(f"🚫 ATR {atr_pct*100:.2f}% demasiado alto. Saltando.")
            continue

        sma20_val = float(u['SMA_20']) if pd.notna(u['SMA_20']) else 0
        extension = (close_val / sma20_val) if sma20_val > 0 else 0
        if extension > MAX_EXTENSION_SMA20:
            print(f"🚫 Sobreextendido (close/SMA20={extension:.2f}). Saltando.")
            continue

        alcista = (
            (u['ADX_14'] > 20) and (u['close'] > u['SMA_200']) and
            (u['close'] > u['SMA_20']) and (u['SMA_20'] > u['SMA_50']) and
            (u['RSI_14'] > 45) and (u['MACD_12_26_9'] > u['MACDs_12_26_9'])
        )

        if alcista:
            print("✅ COINCIDENCIA ALCISTA.")
            if tiene_earnings_proximos(ticker_base):
                print(f"🚫 {ticker_base} con earnings en próximos {DIAS_ANTES_EARNINGS} días. Saltando.")
                continue

            maximo_22 = float(df['high'].rolling(window=22).max().iloc[-1])
            atr_22 = float(u['ATRr_22'])
            stop_estimado = min(maximo_22 - (atr_22 * 3.0), close_val * 0.98)
            distancia_stop_usd = close_val - stop_estimado
            if distancia_stop_usd <= 0:
                print(f"⚠️ Distancia de stop inválida para {ticker_base}. Saltando.")
                continue

            equity_base = equity_total_eur
            riesgo_eur = equity_base * RIESGO_POR_OPERACION * factor_volatilidad * factor_drawdown

            max_heat_eur = equity_base * MAX_RIESGO_TOTAL_ABIERTO
            disponible_heat = max_heat_eur - heat_actual_eur
            if disponible_heat <= 0:
                print("🛑 Límite de riesgo abierto total alcanzado. Saltando.")
                continue
            riesgo_eur = min(riesgo_eur, disponible_heat)

            max_inv_por_activo = equity_base * MAX_INVERSION_POR_OPERACION
            max_inv_total_restante = max(0.0, equity_base * MAX_INVERSION_TOTAL - inversion_actual_eur)
            max_inv_eur = min(max_inv_por_activo, saldo_free_eur * 0.98, max_inv_total_restante)

            if max_inv_eur <= 0:
                print("🛑 Sin margen de inversión total disponible. Saltando.")
                continue

            cantidad_por_riesgo = (riesgo_eur * cambio_usd) / distancia_stop_usd
            cantidad_maxima = (max_inv_eur * cambio_usd) / close_val
            cantidad_a_comprar = round(min(cantidad_por_riesgo, cantidad_maxima), 4)

            if cantidad_a_comprar <= 0:
                continue

            if cantidad_a_comprar * close_val < 1.0:
                print(f"🚫 Importe de compra < 1 USD ({cantidad_a_comprar*close_val:.2f} USD). Saltando {ticker_base}.")
                continue

            orden = {"ticker": ticker_t212, "quantity": cantidad_a_comprar}
            resp_orden = peticion_segura(f"{T212_BASE_URL}/equity/orders/market",
                                         auth_obj=t212_auth, metodo="POST", json_data=orden)
            if resp_orden:
                print(f"Orden de compra enviada: {cantidad_a_comprar} acciones.")
                enviar_telegram(
                    f"🟢 <b>ORDEN DE COMPRA ENVIADA</b>\nActivo: {ticker_base}\nSector: {sector_actual}\n"
                    f"Cantidad: {cantidad_a_comprar}\nRiesgo: {riesgo_eur:.2f} EUR\nSentimiento: {sentimiento:.2f}\n"
                    f"Factor volatilidad: {factor_volatilidad}\nFactor drawdown: {factor_drawdown}"
                )

                meta_global[ticker_t212] = {
                    "fecha_entrada": hoy_madrid_str(),
                    "precio_entrada": round(close_val, 2),
                    "precio_entrada_senal_usd": round(close_val, 2),
                    "stop_inicial_usd": round(stop_estimado, 2),
                    "R_usd": round(close_val - stop_estimado, 4),
                    "beneficio_parcial_tomado": False,
                    "cantidad": cantidad_a_comprar,
                    "sector": sector_actual,
                    "sentimiento": round(sentimiento, 2),
                    "master_score": round(float(señal.get('master_score', 0) or 0), 4),
                    "stop_estimado_usd": round(stop_estimado, 2),
                    "riesgo_eur": round(riesgo_eur, 2),
                    "slippage_auditado": False,
                    "visto_en_cartera": False
                }
                guardar_meta(meta_global)

                estado_diario['operaciones'] += 1
                estado_diario['sectores'].append(sector_actual)
                guardar_estado_diario(estado_diario)
                cooldowns[ticker_base] = hoy_madrid_str()
                guardar_cooldowns(cooldowns)
                if trade_key and trade_key not in vistos_set:
                    bargo_vistos.append(trade_key); vistos_set.add(trade_key); guardar_bargo_vistos(bargo_vistos)
                tickers_bloqueados.add(ticker_base)
                saldo_free_eur -= (cantidad_a_comprar * close_val / cambio_usd)
                inversion_actual_eur += (cantidad_a_comprar * close_val / cambio_usd)
                heat_actual_eur += riesgo_eur
                sector_counts[sector_actual] = sector_counts.get(sector_actual, 0) + 1
                num_posiciones_abiertas += 1
            else:
                print(f"Error al comprar {ticker_base}.")
                enviar_telegram(
                    f"⚠️ <b>ERROR COMPRA</b>\nActivo: {ticker_base}\nNo se pudo enviar la orden. Revisar T212 / logs."
                )
        else:
            print("❌ Sin coincidencia técnica. No se opera.")
    except Exception as e:
        print(f"Error analizando {ticker_base}: {e}")
    print("-" * 50)

# --- 9. HISTORIAL EQUITY ---
try:
    registrar_historial_equity(equity_total_eur, saldo_free_eur, spy_close, spy_atr_pct)
    print(f"📊 Historial actualizado: Equity {equity_total_eur:.2f} EUR | SPY {spy_close:.2f}")
except Exception as e:
    print(f"Error registrando historial: {e}")
