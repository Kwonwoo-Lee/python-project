"""
strategy_ma.py - 이동평균 크로스 + 눌림목(Pullback) 재진입 전략
==================================================================
IFVG/PO3와는 완전히 다른 방식의 매매법입니다. 흔히 쓰이는
"추세추종 + 눌림목 재진입" 방식으로, 판단 근거가 IFVG/PO3와 겹치지
않아서 신호가 서로 다른 시점에 뜰 수 있습니다.

로직:
1. EMA(fast) vs EMA(slow)로 추세를 판단합니다.
   - EMA(fast) > EMA(slow) -> 상승 추세(bullish)
   - EMA(fast) < EMA(slow) -> 하락 추세(bearish)
2. 추세 방향으로, 직전 봉이 EMA(fast)까지 눌림(되돌림)이 왔다가
   현재 봉 종가가 다시 추세 방향으로 돌아서면(재진입) 신호로 인정합니다.
   - 상승 추세: 직전 봉 저가가 EMA(fast) 이하로 닿았다가, 현재 봉 종가가
     EMA(fast) 위 + 직전 종가보다 높게 마감 -> 매수
   - 하락 추세: 직전 봉 고가가 EMA(fast) 이상으로 닿았다가, 현재 봉 종가가
     EMA(fast) 아래 + 직전 종가보다 낮게 마감 -> 매도
3. 손절은 최근 swing_lookback 구간의 저점/고점, 목표가는 rr_min 기준.

[중요] 이 전략도 "승률을 보장"하지 않습니다. 추세추종 전략은 통상
승률은 낮아도(예: 35~50%) 손익비를 크게 가져가서 장기 기대값을 맞추는
방식입니다. IFVG/PO3와 성격이 다르니, 백테스터(backtest.py)로 실제
성과를 반드시 직접 확인해보세요.
"""
from datetime import datetime
from typing import Optional

import pandas as pd
import pytz
from alpaca.trading.enums import OrderSide

from strategy import in_killzone


def _build_ma_signal(symbol: str, zone_id: str, side: OrderSide,
                      entry: float, stop: float, rr_min: float,
                      min_stop_distance_pct: float = 0.0):
    risk = abs(entry - stop)
    if risk == 0:
        return None
    if min_stop_distance_pct > 0 and risk < entry * min_stop_distance_pct:
        return None
    target = entry + risk * rr_min if side == OrderSide.BUY else entry - risk * rr_min
    return {
        "symbol": symbol,
        "zone_id": zone_id,
        "side": side,
        "entry": entry,
        "stop": stop,
        "target": target,
    }


def generate_ma_signal(df: pd.DataFrame, symbol: str, traded_zone_ids: set,
                        swing_lookback: int, rr_min: float,
                        ny_tz: pytz.BaseTzInfo, killzone_start, killzone_end,
                        now_utc: Optional[datetime] = None,
                        htf_trend: Optional[str] = None, use_htf_filter: bool = False,
                        is_crypto: bool = False, min_stop_distance_pct: float = 0.0,
                        ma_fast: int = 9, ma_slow: int = 21):
    """
    이동평균 크로스 + 눌림목 재진입 신호를 만듭니다. (자세한 로직은 모듈 docstring 참고)
    나머지 파라미터의 의미는 strategy.generate_signal()과 동일합니다.
    """
    now_utc = now_utc or datetime.now(pytz.UTC)

    if not is_crypto and not in_killzone(now_utc, ny_tz, killzone_start, killzone_end):
        return None

    if use_htf_filter and htf_trend is None:
        return None

    min_bars = max(ma_slow, swing_lookback) + 2
    if df is None or len(df) < min_bars:
        return None

    close = df["close"]
    ema_fast = close.ewm(span=ma_fast, adjust=False).mean()
    ema_slow = close.ewm(span=ma_slow, adjust=False).mean()

    if ema_fast.iloc[-1] > ema_slow.iloc[-1]:
        trend = "bullish"
    elif ema_fast.iloc[-1] < ema_slow.iloc[-1]:
        trend = "bearish"
    else:
        return None

    if use_htf_filter and trend != htf_trend:
        return None

    last = df.iloc[-1]
    prev = df.iloc[-2]
    fast_now = ema_fast.iloc[-1]
    fast_prev = ema_fast.iloc[-2]
    last_idx = len(df) - 1

    side = None
    if trend == "bullish":
        touched_pullback = prev["low"] <= fast_prev
        resumed_up = last["close"] > fast_now and last["close"] > prev["close"]
        if touched_pullback and resumed_up:
            side = OrderSide.BUY
    else:
        touched_pullback = prev["high"] >= fast_prev
        resumed_down = last["close"] < fast_now and last["close"] < prev["close"]
        if touched_pullback and resumed_down:
            side = OrderSide.SELL

    if side is None:
        return None

    zone_id = f"{symbol}_macross_{last_idx}"
    if zone_id in traded_zone_ids:
        return None

    # 손절: 최근 swing_lookback 구간의 저점/고점 (직전 봉 이전 구간 기준)
    window = df.iloc[-(swing_lookback + 1):-1]
    if window.empty:
        return None
    stop = window["low"].min() if side == OrderSide.BUY else window["high"].max()
    entry = last["close"]

    return _build_ma_signal(symbol, zone_id, side, entry, stop, rr_min, min_stop_distance_pct)