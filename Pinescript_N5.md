//@version=5
strategy("N5 BTCUSDT 4H Trend + ADX [Render API Webhook]", overlay=true, initial_capital=100, currency=currency.USDT, default_qty_type=strategy.cash, margin_long=20, margin_short=20, commission_type=strategy.commission.percent, commission_value=0.055, slippage=2)

// === 1. ZARZĄDZANIE RYZYKIEM I AUTORYZACJA ===
riskPerTrade = input.float(2.5, "Ryzyko na transakcję (% salda na Bybit)", minval=0.5, maxval=5.0, step=0.1)
webhookSecret = input.string("LIS", "Hasło autoryzacji dla serwera Render")

// === 2. PARAMETRY STRATEGII ===
donchianLen = input.int(24, "Okres wybicia (świece 4H)", minval=10)
emaFilterLen = input.int(200, "Filtr głównego trendu (EMA)", minval=50)
atrLen = input.int(14, "Okres zmienności ATR", minval=5)
atrMult = input.float(3.0, "Mnożnik ATR dla Stop Lossa", minval=1.0, step=0.1)

// === 3. FILTR SIŁY TRENDU (ADX) ===
useAdx = input.bool(true, "Włącz filtr ADX (unikaj konsolidacji)")
adxLen = input.int(14, "Okres ADX", minval=5)
adxThreshold = input.int(20, "Minimalny poziom ADX dla wejścia", minval=10, maxval=40)

// === 4. OBLICZENIA WSKAŹNIKÓW (Poprzednia świeca) ===
prevHigh = high[1]
prevLow = low[1]
upperBand = ta.highest(prevHigh, donchianLen)
lowerBand = ta.lowest(prevLow, donchianLen)
emaTrend = ta.ema(close, emaFilterLen)
atr = ta.atr(atrLen)
[diPlus, diMinus, adx] = ta.dmi(adxLen, adxLen)

// === 5. WARUNKI WEJŚCIA ===
adxCondition = useAdx ? (adx > adxThreshold) : true
longCondition = ta.crossover(close, upperBand) and close > emaTrend and adxCondition
shortCondition = ta.crossunder(close, lowerBand) and close < emaTrend and adxCondition

// === 6. OBLICZENIA DO BACKTESTU I DLA SERWERA RENDER ===
stopDistance = atr * atrMult
riskAmount = strategy.equity * (riskPerTrade / 100)
rawQty = riskAmount / stopDistance
positionSize = math.max(0.001, math.round(rawQty * 1000) / 1000)

longSlPrice = close - stopDistance
shortSlPrice = close + stopDistance

// === 7. SZABLONY JSON DLA SERWERA NA RENDER ===
msgOpenLong = '{"secret": "' + webhookSecret + '", "symbol": "BTCUSDT", "action": "OPEN_LONG", "risk_pct": ' + str.tostring(riskPerTrade) + ', "stop_distance": ' + str.tostring(stopDistance) + ', "sl_price": ' + str.tostring(longSlPrice) + ', "entry_price": ' + str.tostring(close) + '}'
msgOpenShort = '{"secret": "' + webhookSecret + '", "symbol": "BTCUSDT", "action": "OPEN_SHORT", "risk_pct": ' + str.tostring(riskPerTrade) + ', "stop_distance": ' + str.tostring(stopDistance) + ', "sl_price": ' + str.tostring(shortSlPrice) + ', "entry_price": ' + str.tostring(close) + '}'
msgCloseLong = '{"secret": "' + webhookSecret + '", "symbol": "BTCUSDT", "action": "CLOSE_LONG", "exit_price": ' + str.tostring(close) + '}'
msgCloseShort = '{"secret": "' + webhookSecret + '", "symbol": "BTCUSDT", "action": "CLOSE_SHORT", "exit_price": ' + str.tostring(close) + '}'

// === 8. EGZEKUCJA ZLECEŃ ===
var float trailStop = na
var int entryBar = na

if (longCondition and strategy.position_size == 0)
    trailStop := longSlPrice
    entryBar := bar_index
    strategy.entry("Long", strategy.long, qty=positionSize, alert_message=msgOpenLong)

if (shortCondition and strategy.position_size == 0)
    trailStop := shortSlPrice
    entryBar := bar_index
    strategy.entry("Short", strategy.short, qty=positionSize, alert_message=msgOpenShort)

// === 9. UJEDNOLICONY KROCZĄCY STOP LOSS I AKTUALIZACJA NA BYBIT ===
if (strategy.position_size > 0)
    // Wyznaczamy nowy SL TYLKO na zamknięciu świecy (tak samo w backteście i na żywo)
    if (barstate.isconfirmed and bar_index > strategy.opentrades.entry_bar_index(0))
        newStop = close - stopDistance
        prevTrailStop = trailStop
        trailStop := na(trailStop) ? newStop : math.max(trailStop, newStop)
        
        if (not na(prevTrailStop) and trailStop > prevTrailStop)
            msgUpdateSl = '{"secret": "' + webhookSecret + '", "symbol": "BTCUSDT", "action": "UPDATE_SL", "sl_price": ' + str.tostring(trailStop) + '}'
            alert(msgUpdateSl, alert.freq_once_per_bar_close)
            
    strategy.exit("Exit Long", "Long", stop=trailStop, alert_message=msgCloseLong)

else if (strategy.position_size < 0)
    // Wyznaczamy nowy SL TYLKO na zamknięciu świecy (tak samo w backteście i na żywo)
    if (barstate.isconfirmed and bar_index > strategy.opentrades.entry_bar_index(0))
        newStop = close + stopDistance
        prevTrailStop = trailStop
        trailStop := na(trailStop) ? newStop : math.min(trailStop, newStop)
        
        if (not na(prevTrailStop) and trailStop < prevTrailStop)
            msgUpdateSl = '{"secret": "' + webhookSecret + '", "symbol": "BTCUSDT", "action": "UPDATE_SL", "sl_price": ' + str.tostring(trailStop) + '}'
            alert(msgUpdateSl, alert.freq_once_per_bar_close)
            
    strategy.exit("Exit Short", "Short", stop=trailStop, alert_message=msgCloseShort)

else
    trailStop := na

// === 10. WIZUALIZACJA ===
plot(upperBand, "Poziom wybicia Long", color=color.new(color.green, 40))
plot(lowerBand, "Poziom wybicia Short", color=color.new(color.red, 40))
plot(emaTrend, "EMA 200 (Filtr trendu)", color=color.orange, linewidth=2)
plot(strategy.position_size != 0 ? trailStop : na, "Kroczący Stop Loss", color=color.fuchsia, style=plot.style_linebr, linewidth=2)
