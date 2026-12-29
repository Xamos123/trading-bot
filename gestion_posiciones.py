            ordenes_actuales = obtener_ordenes_stop(ticker_t212)

            if not ordenes_actuales:
                if colocar_stop(ticker_t212, nuevo_stop, cantidad):
                    print(f"Stop inicial colocado para {ticker_alpaca}: {nuevo_stop} ({cantidad} acc.)")
                    enviar_telegram(
                        f"🛡️ <b>STOP INICIAL COLOCADO</b>\nActivo: {ticker_alpaca}\nStop: {nuevo_stop} USD\nCantidad: {cantidad} acc."
                    )
            else:
                max_stop_existente = max([float(o.get('stopPrice', 0) or 0) for o in ordenes_actuales])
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
                            f"🛡️ <b>STOP ACTUALIZADO</b>\nActivo: {ticker_alpaca}\nNuevo Stop: {nuevo_stop} USD\nCantidad protegida: {cantidad} acc."
                        )
