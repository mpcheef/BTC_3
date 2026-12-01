import os
from fastapi import FastAPI, HTTPException, BackgroundTasks
from pydantic import BaseModel
from pybit.unified_trading import HTTP

app = FastAPI()

API_KEY = os.getenv("BYBIT_API_KEY")
API_SECRET = os.getenv("BYBIT_API_SECRET")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET")
USE_TESTNET = os.getenv("BYBIT_TESTNET", "true").lower() == "true"

session = HTTP(
    testnet=USE_TESTNET,
    api_key=API_KEY,
    api_secret=API_SECRET,
)

# Konfiguracja precyzji dla obsługiwanych par (ilość miejsc po przecinku)
SYMBOL_CONFIG = {
    "BTCUSDT": {"qty_decimals": 3, "min_qty": 0.001, "price_decimals": 1},
    "ETHUSDT": {"qty_decimals": 2, "min_qty": 0.01, "price_decimals": 2},
}

# [NOWE] Na Testnecie IndexPrice chroni przed szpilami w płytkim arkuszu zleceń
SL_TRIGGER_TYPE = "IndexPrice" if USE_TESTNET else "LastPrice"

class WebhookPayload(BaseModel):
    secret: str
    symbol: str
    action: str
    risk_pct: float = 2.5
    stop_distance: float = 0.0
    sl_price: float = 0.0
    entry_price: float = 0.0
    exit_price: float = 0.0

def ensure_leverage(symbol: str, leverage: str = "5"):
    try:
        session.set_leverage(
            category="linear",
            symbol=symbol,
            buyLeverage=leverage,
            sellLeverage=leverage,
        )
    except Exception:
        pass

def get_usdt_balance() -> float:
    res = session.get_wallet_balance(accountType="UNIFIED", coin="USDT")
    account_list = res.get("result", {}).get("list", [])
    first_account = next(iter(account_list), None)
    if not first_account:
        return 0.0
    coins = first_account.get("coin", [])
    for c in coins:
        if c.get("coin") == "USDT":
            return float(c.get("walletBalance", 0.0))
    return 0.0

# [NOWE] Pobiera nie tylko rozmiar, ale też stronę pozycji i aktualny SL z Bybit
def get_open_position_details(symbol: str) -> dict:
    res = session.get_positions(category="linear", symbol=symbol)
    positions = res.get("result", {}).get("list", [])
    first_pos = next(iter(positions), None)
    if not first_pos:
        return {"size": 0.0, "side": "", "stop_loss": 0.0}

    size = float(first_pos.get("size", 0.0) or 0.0)
    side = first_pos.get("side", "")
    sl_raw = first_pos.get("stopLoss", "")
    current_sl = float(sl_raw) if sl_raw else 0.0
    return {"size": size, "side": side, "stop_loss": current_sl}

def execute_bybit_logic(data: WebhookPayload):
    try:
        symbol = data.symbol
        cfg = SYMBOL_CONFIG.get(symbol, {"qty_decimals": 3, "min_qty": 0.001, "price_decimals": 1})
        ensure_leverage(symbol, "5")

        if data.action in ["OPEN_LONG", "OPEN_SHORT"]:
            pos = get_open_position_details(symbol)
            if pos["size"] > 0:
                print({"status": "ignored", "message": "Pozycja jest już otwarta"}, flush=True)
                return

            balance = get_usdt_balance()
            if balance <= 10:
                print({"status": "error", "message": f"Zbyt niskie saldo USDT: {balance}"}, flush=True)
                return

            if data.stop_distance <= 0 or data.entry_price <= 0:
                print({"status": "error", "message": "Nieprawidłowa wartość stop_distance lub entry_price"}, flush=True)
                return

            # Wyliczenie wielkości pozycji z limitem dla dźwigni 5x (bezpieczny mnożnik 4.5x)
            risk_usdt = balance * (data.risk_pct / 100.0)
            raw_qty = risk_usdt / data.stop_distance
            max_safe_qty = (balance * 4.5) / data.entry_price
            final_raw_qty = min(raw_qty, max_safe_qty)

            qty = max(cfg["min_qty"], round(final_raw_qty, cfg["qty_decimals"]))
            sl_rounded = round(data.sl_price, cfg["price_decimals"])
            side = "Buy" if data.action == "OPEN_LONG" else "Sell"

            order = session.place_order(
                category="linear",
                symbol=symbol,
                side=side,
                orderType="Market",
                qty=str(qty),
                stopLoss=str(sl_rounded),
                slTriggerBy=SL_TRIGGER_TYPE,
            )
            print({
                "status": "opened",
                "side": side,
                "qty": qty,
                "sl_price": sl_rounded,
                "trigger": SL_TRIGGER_TYPE,
                "balance_usdt": balance,
                "order": order,
            }, flush=True)
            return

        elif data.action == "UPDATE_SL":
            pos = get_open_position_details(symbol)
            current_qty = pos["size"]
            current_side = pos["side"]
            current_sl = pos["stop_loss"]

            if current_qty <= 0:
                print({"status": "ignored", "message": "Brak otwartej pozycji do aktualizacji SL"}, flush=True)
                return

            if data.sl_price <= 0:
                print({"status": "error", "message": "Nieprawidłowa cena sl_price"}, flush=True)
                return

            sl_rounded = round(data.sl_price, cfg["price_decimals"])

            # [NOWE] Twarda blokada przed poszerzeniem (oddaleniem) Stop Lossa
            if current_sl > 0:
                if current_side == "Buy" and sl_rounded <= current_sl:
                    print({
                        "status": "ignored",
                        "message": f"Odrzucono poszerzenie SL dla Long: nowy ({sl_rounded}) <= obecny ({current_sl})"
                    }, flush=True)
                    return
                if current_side == "Sell" and sl_rounded >= current_sl:
                    print({
                        "status": "ignored",
                        "message": f"Odrzucono poszerzenie SL dla Short: nowy ({sl_rounded}) >= obecny ({current_sl})"
                    }, flush=True)
                    return

            res = session.set_trading_stop(
                category="linear",
                symbol=symbol,
                stopLoss=str(sl_rounded),
                slTriggerBy=SL_TRIGGER_TYPE,
                positionIdx=0,
            )
            print({
                "status": "sl_updated",
                "old_sl": current_sl,
                "new_sl": sl_rounded,
                "response": res,
            }, flush=True)
            return

        elif data.action in ["CLOSE_LONG", "CLOSE_SHORT"]:
            pos = get_open_position_details(symbol)
            current_qty = pos["size"]
            if current_qty <= 0:
                print({"status": "ignored", "message": "Brak otwartej pozycji (prawdopodobnie zamknięta przez SL)"}, flush=True)
                return

            close_side = "Sell" if data.action == "CLOSE_LONG" else "Buy"
            order = session.place_order(
                category="linear",
                symbol=symbol,
                side=close_side,
                orderType="Market",
                qty=str(current_qty),
                reduceOnly=True,
            )
            print({
                "status": "closed",
                "side": close_side,
                "qty": current_qty,
                "order": order,
            }, flush=True)
            return

        print({"status": "ignored", "message": "Nieznana akcja"}, flush=True)

    except Exception as e:
        print({"status": "bybit_error", "details": str(e)}, flush=True)

@app.api_route("/health", methods=["GET", "HEAD"])
def health_check():
    return {"status": "ok", "mode": "TESTNET" if USE_TESTNET else "REAL", "sl_trigger": SL_TRIGGER_TYPE}

@app.post("/webhook")
def receive_webhook(data: WebhookPayload, background_tasks: BackgroundTasks):
    if not WEBHOOK_SECRET or data.secret != WEBHOOK_SECRET:
        raise HTTPException(status_code=403, detail="Nieprawidłowe hasło webhooka")

    background_tasks.add_task(execute_bybit_logic, data)
    return {"status": "accepted", "message": "Webhook odebrany"}
