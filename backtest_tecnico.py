import os
from datetime import datetime, timedelta
import pandas as pd
import pandas_ta_classic as ta
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame

ALPACA_KEY = os.environ.get("ALPACA_KEY")
ALPACA_SECRET = os.environ.get("ALPACA_SECRET")
if not ALPACA_KEY or not ALPACA_SECRET:
    raise SystemExit("Faltan ALPACA_KEY / ALPACA_SECRET")

client = StockHistoricalDataClient(ALPACA_KEY, ALPACA_SECRET)

TICKERS = [
    "AAPL", "MSFT", "NVDA", "AVGO", "DELL", "AMD", "QCOM", "AMAT",
    "CAT", "GEV", "VRT", "AXP", "JPM", "XOM", "CVX", "BKR",
    "AMZN", "WMT", "DECK", "BKNG", "ALB", "AEE", "WELL"
]
BENCH = "SPY"
START_DAYS = 900

def descargar(ticker):
    req = StockBarsRequest(
        symbol_or_symbols=ticker,
        timeframe=TimeFrame.Day,
        start=datetime.now() - timedelta(days=START_DAYS),
        feed='iex'
    )
    bars = client.get_stock_bars(req)
    df = bars.df.reset_index(level=0, drop=True)
    return df

def backtest_ticker(df):
    if df is None or len(df) < 220:
        return []

    df = df.copy()
    df.ta.sma(length=20, append=True)
    df.ta.sma(length=50, append=True)
    df.ta.sma(length=200, append=True)
    df.ta.rsi(length=14, append=True)
    df.ta.macd(append=True)
    df.ta.adx(length=14, append=True)
    df.ta.atr(length=14, append=True)
    df.ta.atr(length=22, append=True)

    resultados = []
    en_pos = False
    entry_price = 0.0
    stop = 0.0
    fecha_entrada = 0
    parcial = False
    qty = 1.0

    for i in range(200, len(df)):
        row = df.iloc[i]
        close = float(row['close'])
        high = float(row['high'])
        low = float(row['low'])

        if not en_pos:
            if pd.isna(row.get('SMA_200')) or pd.isna(row.get('SMA_20')) or pd.isna(row.get('SMA_50')):
                continue
            atr_pct = float(row['ATRr_14']) / close if close > 0 else 0
            if atr_pct < 0.01 or atr_pct > 0.07:
                continue
            sma20 = float(row['SMA_20'])
            if sma20 > 0 and close / sma20 > 1.10:
                continue
            alcista = (
                (float(row['ADX_14']) > 20) and
                (close > float(row['SMA_200'])) and
                (close > sma20) and
                (sma20 > float(row['SMA_50'])) and
                (float(row['RSI_14']) > 45) and
                (float(row['MACD_12_26_9']) > float(row['MACDs_12_26_9']))
            )
            if not alcista:
                continue

            max22 = float(df['high'].iloc[i-21:i+1].max())
            atr22 = float(row['ATRr_22'])
            stop = min(max22 - 3.0 * atr22, close * 0.98)
            if stop <= 0 or stop >= close:
                continue
            en_pos = True
            entry_price = close
            fecha_entrada = i
            parcial = False
            qty = 1.0
        else:
            # Actualizar stop Chandelier
            max22 = float(df['high'].iloc[i-21:i+1].max())
            atr22 = float(row['ATRr_22'])
            nuevo_stop = min(max22 - 3.0 * atr22, close * 0.98)
            if parcial:
                nuevo_stop = max(nuevo_stop, entry_price * 1.001)
            if nuevo_stop > stop:
                stop = nuevo_stop

            # Salida por stop
            if low <= stop:
                salida = stop
                if parcial:
                    pnl = 0.5 * 0.10 + 0.5 * (salida / entry_price - 1)
                else:
                    pnl = salida / entry_price - 1
                resultados.append({"pnl_pct": pnl, "parcial": parcial})
                en_pos = False
                continue

            # Beneficio parcial
            if not parcial and high >= entry_price * 1.10:
                parcial = True
                qty = 0.5
                stop = max(stop, entry_price * 1.001)

            # Salida por tiempo
            if i - fecha_entrada >= 15 and (close / entry_price - 1) < 0.01:
                salida = close
                if parcial:
                    pnl = 0.5 * 0.10 + 0.5 * (salida / entry_price - 1)
                else:
                    pnl = salida / entry_price - 1
                resultados.append({"pnl_pct": pnl, "parcial": parcial})
                en_pos = False
                continue

    if en_pos:
        close = float(df.iloc[-1]['close'])
        if parcial:
            pnl = 0.5 * 0.10 + 0.5 * (close / entry_price - 1)
        else:
            pnl = close / entry_price - 1
        resultados.append({"pnl_pct": pnl, "parcial": parcial})

    return resultados

def main():
    todos = []
    por_ticker = {}
    for t in TICKERS:
        try:
            df = descargar(t)
            res = backtest_ticker(df)
            if res:
                pnl_medio = sum(r['pnl_pct'] for r in res) / len(res)
                por_ticker[t] = {"trades": len(res), "pnl_medio_pct": round(pnl_medio * 100, 2)}
                todos.extend(res)
                print(f"{t}: {len(res)} operaciones | PnL medio {pnl_medio*100:.2f}%")
            else:
                print(f"{t}: sin operaciones")
        except Exception as e:
            print(f"{t}: error {e}")

    if todos:
        total = len(todos)
        ganadores = sum(1 for r in todos if r['pnl_pct'] > 0)
        pnl_total = sum(r['pnl_pct'] for r in todos)
        print("\n=== RESUMEN ===")
        print(f"Operaciones: {total}")
        print(f"Win rate: {ganadores/total*100:.2f}%")
        print(f"PnL medio por operación: {pnl_total/total*100:.2f}%")
        print(f"Suma PnL: {pnl_total*100:.2f}% (no compuesto)")
    else:
        print("No se generaron operaciones en el backtest.")

    try:
        spy = descargar(BENCH)
        if spy is not None and len(spy) > 1:
            ret_spy = (float(spy.iloc[-1]['close']) / float(spy.iloc[0]['close']) - 1) * 100
            print(f"SPY buy&hold en el periodo: {ret_spy:.2f}%")
    except Exception as e:
        print(f"No se pudo calcular benchmark SPY: {e}")

if __name__ == "__main__":
    main()
