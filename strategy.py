"""
strategy.py - IFVG + PO3 전략 로직
===================================
원래 ifvg_po3_trader.py에 있던 판단 로직을 그대로 옮기되,
- 전역 변수(SYMBOL, RR_MIN, _traded_zone_ids)에 의존하지 않고
- 필요한 값을 인자로 받는 "순수 함수"로 바꿔서
여러 종목을 동시에 안전하게 처리할 수 있도록 모듈화했습니다.

[고친 점]
- (버그) 예전 코드는 FVG id를 "bull_5" 처럼 종목 이름 없이 만들었습니다.
  종목별로 따로 관리하면 문제없지만, 혹시라도 여러 종목 데이터를 한 번에
  합쳐서 처리하게 되면 서로 다른 종목의 구간이 같은 id로 충돌할 수 있었습니다.
  -> id에 symbol을 포함시켜 원천적으로 방지했습니다.
- (신규) 암호화폐(비트코인 등) 지원: is_crypto 파라미터를 추가해
  암호화폐는 킬존 시간외(24시간)에도 거래 가능하도록 수정했습니다.
"""
from datetime import datetime, time as dtime
from typing import Optional

import pandas as pd
import pytz
from alpaca.trading.enums import OrderSide


def find_fvgs(df: pd.DataFrame, symbol: str):
    """3봉 패턴으로 FVG 목록 생성"""
    fvgs = []
    for i in range(2, len(df)):
        c1, c3 = df.iloc[i - 2], df.iloc[i]
        # 불리시 FVG: 1번봉 고가 < 3번봉 저가
        if c1["high"] < c3["low"]:
            fvgs.append({
                "id": f"{symbol}_bull_{i}",
                "type": "bullish",
                "top": c3["low"],
                "bottom": c1["high"],
                "formed_idx": i,
                "inverted": False,
                "inverted_idx": None,
            })
        # 베어리시 FVG: 1번봉 저가 > 3번봉 고가
        if c1["low"] > c3["high"]:
            fvgs.append({
                "id": f"{symbol}_bear_{i}",
                "type": "bearish",
                "top": c1["low"],
                "bottom": c3["high"],
                "formed_idx": i,
                "inverted": False,
                "inverted_idx": None,
            })
    return fvgs


def mark_inversions(fvgs, df: pd.DataFrame):
    """각 FVG 이후 종가가 반대 방향으로 완전히 이탈하면 IFVG로 전환 표시"""
    for fvg in fvgs:
        for j in range(fvg["formed_idx"] + 1, len(df)):
            close = df.iloc[j]["close"]
            if fvg["type"] == "bullish" and close < fvg["bottom"]:
                fvg["inverted"] = True
                fvg["inverted_idx"] = j
                break
            if fvg["type"] == "bearish" and close > fvg["top"]:
                fvg["inverted"] = True
                fvg["inverted_idx"] = j
                break
    return fvgs


def detect_recent_sweep(df: pd.DataFrame, lookback: int):
    """가장 최근 봉이 직전 스윙 고점/저점을 wick으로 살짝 뚫고 반대로 마감했는지 확인"""
    if len(df) < lookback + 2:
        return None

    window = df.iloc[-(lookback + 1):-1]  # 최근 봉 제외, 스윙 기준
    last = df.iloc[-1]

    swing_high = window["high"].max()
    swing_low = window["low"].min()

    # 고점 스윍 후 하락 마감 -> 숏 방향 스윍 (베어리시 신호 후보)
    if last["high"] > swing_high and last["close"] < swing_high:
        return {"direction": "bearish", "sweep_level": swing_high, "swept_extreme": last["high"]}

    # 저점 스윍 후 상승 마감 -> 롱 방향 스윍 (불리시 신호 후보)
    if last["low"] < swing_low and last["close"] > swing_low:
        return {"direction": "bullish", "sweep_level": swing_low, "swept_extreme": last["low"]}

    return None


def in_killzone(now_utc: datetime, ny_tz: pytz.BaseTzInfo,
                 killzone_start: dtime, killzone_end: dtime) -> bool:
    now_ny = now_utc.astimezone(ny_tz).time()
    return killzone_start <= now_ny <= killzone_end


# =========================================================
# 상위 차트(HTF) 추세 판단
# =========================================================
def htf_bias(df_htf: pd.DataFrame, fast: int = 20, slow: int = 50) -> Optional[str]:
    """
    상위 타임프레임(예: 1시간/4시간/일봉) 데이터로 큰 추세 방향을 판단합니다.
    EMA(fast) vs EMA(slow) 배열 + 현재가 위치로 판단하는 단순하지만 견고한 방식:
      - EMA(fast) > EMA(slow) 이고 종가가 EMA(fast) 위 -> 'bullish'
      - EMA(fast) < EMA(slow) 이고 종가가 EMA(fast) 아래 -> 'bearish'
      - 그 외(추세 불분명, 데이터 부족)는 None
    None을 반환하면 "상위 추세를 확신할 수 없음"을 의미하며, 호출 측에서
    이 경우 보수적으로 진입을 보류하는 데 사용합니다.
    """
    if df_htf is None or len(df_htf) < slow + 1:
        return None

    close = df_htf["close"]
    ema_fast = close.ewm(span=fast, adjust=False).mean()
    ema_slow = close.ewm(span=slow, adjust=False).mean()

    last_close = close.iloc[-1]
    last_fast = ema_fast.iloc[-1]
    last_slow = ema_slow.iloc[-1]

    if last_fast > last_slow and last_close > last_fast:
        return "bullish"
    if last_fast < last_slow and last_close < last_fast:
        return "bearish"
    return None


def _build_signal(symbol: str, zone_id: str, side: OrderSide,
                   entry: float, stop: float, rr_min: float,
                   min_stop_distance_pct: float = 0.0):
    """
    entry/stop/rr_min으로부터 target을 계산해 신호 딕셔너리를 만드는 공통 헬퍼.
    min_stop_distance_pct(예: 0.0015 = 진입가의 0.15%)보다 손절폭이 좁으면
    신호를 만들지 않고 None을 반환합니다. 손절폭이 너무 좁으면, 신호 계산에
    쓴 봉 데이터와 실제 주문 제출 시점의 실시간 시세 차이만으로도 손절가가
    무효가 되기 쉽기 때문입니다(특히 변동성 큰 크립토에서 자주 발생).
    """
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


def generate_signal(df: pd.DataFrame, symbol: str, traded_zone_ids: set,
                     swing_lookback: int, rr_min: float,
                     ny_tz: pytz.BaseTzInfo, killzone_start: dtime, killzone_end: dtime,
                     now_utc: Optional[datetime] = None,
                     htf_trend: Optional[str] = None, use_htf_filter: bool = False,
                     is_crypto: bool = False, min_stop_distance_pct: float = 0.0):
    """
    스윙(PO3 스윕) + IFVG + 킬존을 결합해 진입 신호를 만듭니다.

    [변경] 예전에는 "PO3 스윕"과 "IFVG 재진입"이 반드시 동시에 만족해야만
    진입했습니다. 지금은 둘 중 하나만 만족해도 진입하도록 바꿨습니다.
    우선순위는 다음과 같습니다 (신뢰도 높은 순):
      1) PO3 스윕 + 그 방향과 일치하는 IFVG 안에 현재가가 있는 경우 (기존 로직, 가장 강한 신호)
      2) PO3 스윕만 있는 경우 (IFVG 조건 없이 스윕 방향으로 바로 진입)
      3) IFVG(재진입)만 있는 경우 (스윕 조건 없이 IFVG 안에 있으면 진입)
    각 케이스마다 zone_id를 다르게 부여해서 traded_zone_ids로 중복 진입을 막습니다.

    traded_zone_ids: 이 종목에서 이미 진입한 구간 id 집합 (중복 진입 방지)
    htf_trend: 상위 차트(HTF) 추세 ('bullish' / 'bearish' / None)
    use_htf_filter: True면 신호 방향이 상위 추세와 같은 방향일 때만 진입을 허용합니다
                    (추세와 반대로 들어가는 진입을 걸러냄). htf_trend가 None(추세
                    불분명/데이터 부족)이면 안전하게 진입을 보류합니다.
    is_crypto: True면 암호화폐(비트코인 등)로 간주하여 킬존 시간외에도
               거래 가능 (암호화폐는 24시간 거래 가능).
    min_stop_distance_pct: 진입가 대비 손절폭이 이 비율보다 좁으면 신호를 만들지
                    않습니다(예: 0.0015 = 0.15%). 0이면 검증하지 않습니다.
    """
    now_utc = now_utc or datetime.now(pytz.UTC)

    # 암호화폐는 킬존 시간외에도 거래 가능 (24시간 시장)
    if not is_crypto and not in_killzone(now_utc, ny_tz, killzone_start, killzone_end):
        return None

    if use_htf_filter and htf_trend is None:
        return None

    sweep = detect_recent_sweep(df, swing_lookback)
    fvgs = find_fvgs(df, symbol)
    fvgs = mark_inversions(fvgs, df)
    last_close = df.iloc[-1]["close"]
    last_idx = len(df) - 1

    sweep_ok = sweep is not None and (not use_htf_filter or sweep["direction"] == htf_trend)

    # ---- 1) PO3 스윕 + IFVG 둘 다 만족 (기존 로직, 가장 강한 신호) ----
    if sweep_ok:
        wants_type = "bearish" if sweep["direction"] == "bullish" else "bullish"
        for fvg in reversed(fvgs):
            if not fvg["inverted"] or fvg["id"] in traded_zone_ids:
                continue
            if fvg["type"] != wants_type:
                continue
            if fvg["bottom"] <= last_close <= fvg["top"]:
                side = OrderSide.BUY if sweep["direction"] == "bullish" else OrderSide.SELL
                signal = _build_signal(symbol, fvg["id"], side, last_close,
                                        sweep["swept_extreme"], rr_min, min_stop_distance_pct)
                if signal:
                    return signal

    # ---- 2) PO3 스윕만 만족 (IFVG 없이 스윕 방향으로 진입) ----
    if sweep_ok:
        zone_id = f"{symbol}_po3only_{last_idx}"
        if zone_id not in traded_zone_ids:
            side = OrderSide.BUY if sweep["direction"] == "bullish" else OrderSide.SELL
            signal = _build_signal(symbol, zone_id, side, last_close,
                                    sweep["swept_extreme"], rr_min, min_stop_distance_pct)
            if signal:
                return signal

    # ---- 3) IFVG(재진입)만 만족 (스윕 없이 IFVG 안에 있으면 진입) ----
    for fvg in reversed(fvgs):
        if not fvg["inverted"] or fvg["id"] in traded_zone_ids:
            continue
        if not (fvg["bottom"] <= last_close <= fvg["top"]):
            continue

        direction = "bullish" if fvg["type"] == "bullish" else "bearish"
        if use_htf_filter and direction != htf_trend:
            continue

        side = OrderSide.BUY if direction == "bullish" else OrderSide.SELL
        stop = fvg["bottom"] if side == OrderSide.BUY else fvg["top"]
        signal = _build_signal(symbol, fvg["id"], side, last_close, stop, rr_min, min_stop_distance_pct)
        if signal:
            return signal

    return None