        elif data.action == "UPDATE_SL":
            res_pos = session.get_positions(category="linear", symbol=symbol)
            positions = res_pos.get("result", {}).get("list", [])
            if not positions or float(positions[0].get("size", 0.0)) <= 0:
                return {"status": "ignored", "message": "Brak otwartej pozycji do aktualizacji SL"}

            pos = positions[0]
            side = pos.get("side")  # "Buy" dla Long, "Sell" dla Short
            current_sl = float(pos.get("stopLoss") or 0.0)

            if data.sl_price <= 0:
                return {"status": "error", "message": "Nieprawidłowa cena sl_price"}

            sl_rounded = round(data.sl_price, cfg["price_decimals"])

            # Zabezpieczenie: blokuj przesunięcie SL w stronę straty
            if side == "Buy" and current_sl > 0 and sl_rounded <= current_sl:
                return {"status": "ignored", "message": f"Nowy SL ({sl_rounded}) nie jest wyższy niż obecny ({current_sl})"}
            if side == "Sell" and current_sl > 0 and sl_rounded >= current_sl:
                return {"status": "ignored", "message": f"Nowy SL ({sl_rounded}) nie jest niższy niż obecny ({current_sl})"}

            res = session.set_trading_stop(
                category="linear",
                symbol=symbol,
                stopLoss=str(sl_rounded),
                slTriggerBy="LastPrice",
                positionIdx=0,
            )
            return {
                "status": "sl_updated",
                "old_sl": current_sl,
                "new_sl": sl_rounded,
                "response": res,
            }
