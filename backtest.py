"""
backtest.py - 전략 백테스터
=============================
IFVG/PO3, 이동평균 크로스 전략을 과거 데이터로 시뮬레이션해서
실제 승률 / 손익비(R) / 최대낙폭 / 최대 연속 손실을 계산합니다.
"감"이 아니라 숫자로 전략 성과를 확인하기 위한 도구입니다.

[중요한 단순화 / 가정] - 실제 결과와 다를 수 있습니다
- 체결가는 신호가 뜬 봉의 종가로 가정합니다 (실제 슬리피지는 반영 안 함).
- 손절/익절 도달 여부는 이후 봉들의 저가/고가로 판단하고, 한 봉 안에서
  손절/익절이 동시에 닿을 수 있는 경우 보수적으로 "손절이 먼저 닿았다"고
  가정합니다(실제로는 어느 쪽이 먼저인지 봉 데이터만으로는 알 수 없음).
- 종목당 동시에 최대 1개 포지션만 시뮬레이션합니다(계좌 전체 동시보유
  제한, 수수료, 슬리피지는 반영하지 않습니다).
- HTF(상위 차트) 필터를 켜면 봉마다 상위 추세를 다시 계산하므로 느려집니다.
- ⚠️ 과거 성과가 미래 성과를 보장하지 않습니다. 이 결과는 참고용이며,
  "승률 80%" 같은 결과가 나왔다면 과최적화(운 좋게 그 구간에만 맞음)를
  의심해야 합니다. 실거래 전 반드시 페이퍼 트레이딩으로 추가 검증하세요.
"""
import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import pandas as pd
import pytz
from alpaca.trading.enums import OrderSide

import strategy
import strategy_ma
from config import Settings, is_crypto_symbol

log = logging.getLogger("ifvg_po3.backtest")


@dataclass
class Trade:
    symbol: str
    strategy_name: str
    side: OrderSide
    entry_time: object
    entry_price: float
    stop: float
    target: float
    exit_time: object = None
    exit_price: Optional[float] = None
    result: str = "open"  # "win" / "loss" / "open"
    r_multiple: float = 0.0


@dataclass
class BacktestSummary:
    symbol: str
    total_trades: int = 0
    wins: int = 0
    losses: int = 0
    open_trades: int = 0
    win_rate_pct: float = 0.0
    avg_r: float = 0.0
    total_r: float = 0.0
    max_drawdown_r: float = 0.0
    max_consecutive_losses: int = 0

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "total_trades": self.total_trades,
            "wins": self.wins,
            "losses": self.losses,
            "open_trades": self.open_trades,
            "win_rate_pct": self.win_rate_pct,
            "avg_r": self.avg_r,
            "total_r": self.total_r,
            "max_drawdown_r": self.max_drawdown_r,
            "max_consecutive_losses": self.max_consecutive_losses,
        }


def _htf_bias_at(htf_df: Optional[pd.DataFrame], cutoff_time, lookback_bars: int) -> Optional[str]:
    """cutoff_time 시점까지의 HTF 봉만 사용해서 그 시점의 상위 추세를 계산합니다."""
    if htf_df is None or htf_df.empty:
        return None
    sub = htf_df[htf_df["timestamp"] <= cutoff_time].tail(lookback_bars)
    return strategy.htf_bias(sub)


def simulate_symbol(df: pd.DataFrame, symbol: str, settings: Settings,
                     htf_df: Optional[pd.DataFrame] = None) -> List[Trade]:
    """
    한 종목에 대해 봉을 하나씩 늘려가며(워크포워드) 신호를 검사하고,
    포지션이 열리면 이후 봉들에서 손절/익절 도달 여부를 확인합니다.
    """
    is_crypto = is_crypto_symbol(symbol)
    ny_tz = pytz.timezone(settings.ny_tz_name)
    trades: List[Trade] = []
    traded_zone_ids: set = set()
    open_trade: Optional[Trade] = None

    min_bars = max(settings.swing_lookback, settings.ma_slow) + 5
    if len(df) <= min_bars:
        return trades

    for i in range(min_bars, len(df)):
        window = df.iloc[: i + 1]
        bar = df.iloc[i]
        bar_time = bar["timestamp"]

        # ---- 열려 있는 포지션이 있으면 이번 봉에서 청산되는지 먼저 확인 ----
        if open_trade is not None:
            hit_stop = (open_trade.side == OrderSide.BUY and bar["low"] <= open_trade.stop) or \
                       (open_trade.side == OrderSide.SELL and bar["high"] >= open_trade.stop)
            hit_target = (open_trade.side == OrderSide.BUY and bar["high"] >= open_trade.target) or \
                         (open_trade.side == OrderSide.SELL and bar["low"] <= open_trade.target)

            if hit_stop or hit_target:
                if hit_stop:
                    # 둘 다 닿았어도 보수적으로 손절이 먼저 닿은 걸로 처리
                    open_trade.exit_price = open_trade.stop
                    open_trade.result = "loss"
                    open_trade.r_multiple = -1.0
                else:
                    open_trade.exit_price = open_trade.target
                    open_trade.result = "win"
                    risk = abs(open_trade.entry_price - open_trade.stop)
                    reward = abs(open_trade.exit_price - open_trade.entry_price)
                    open_trade.r_multiple = (reward / risk) if risk else 0.0
                open_trade.exit_time = bar_time
                trades.append(open_trade)
                open_trade = None
            continue  # 종목당 동시 1포지션만 시뮬레이션 (보유 중엔 신규 검사 안 함)

        # ---- 신규 신호 검사 ----
        htf_trend = None
        if settings.use_htf_filter:
            htf_trend = _htf_bias_at(htf_df, bar_time, settings.htf_lookback_bars)

        signal = None
        strat_name = None

        if settings.use_ifvg_po3:
            signal = strategy.generate_signal(
                df=window, symbol=symbol, traded_zone_ids=traded_zone_ids,
                swing_lookback=settings.swing_lookback, rr_min=settings.rr_min,
                ny_tz=ny_tz, killzone_start=settings.killzone_start, killzone_end=settings.killzone_end,
                now_utc=bar_time, htf_trend=htf_trend, use_htf_filter=settings.use_htf_filter,
                is_crypto=is_crypto, min_stop_distance_pct=settings.min_stop_distance_pct,
            )
            strat_name = "IFVG/PO3"

        if signal is None and settings.use_ma_cross:
            signal = strategy_ma.generate_ma_signal(
                df=window, symbol=symbol, traded_zone_ids=traded_zone_ids,
                swing_lookback=settings.swing_lookback, rr_min=settings.rr_min,
                ny_tz=ny_tz, killzone_start=settings.killzone_start, killzone_end=settings.killzone_end,
                now_utc=bar_time, htf_trend=htf_trend, use_htf_filter=settings.use_htf_filter,
                is_crypto=is_crypto, min_stop_distance_pct=settings.min_stop_distance_pct,
                ma_fast=settings.ma_fast, ma_slow=settings.ma_slow,
            )
            strat_name = "MA크로스"

        if signal is None:
            continue

        traded_zone_ids.add(signal["zone_id"])
        open_trade = Trade(
            symbol=symbol, strategy_name=strat_name, side=signal["side"],
            entry_time=bar_time, entry_price=signal["entry"],
            stop=signal["stop"], target=signal["target"],
        )

    return trades


def summarize(trades: List[Trade], symbol: str) -> BacktestSummary:
    closed = [t for t in trades if t.result in ("win", "loss")]
    wins = [t for t in closed if t.result == "win"]
    losses = [t for t in closed if t.result == "loss"]
    open_trades = [t for t in trades if t.result == "open"]

    summary = BacktestSummary(symbol=symbol)
    summary.total_trades = len(closed)
    summary.wins = len(wins)
    summary.losses = len(losses)
    summary.open_trades = len(open_trades)
    summary.win_rate_pct = (len(wins) / len(closed) * 100) if closed else 0.0
    summary.total_r = sum(t.r_multiple for t in closed)
    summary.avg_r = (summary.total_r / len(closed)) if closed else 0.0

    # 누적 R 기준 최대낙폭 + 최대 연속 손실
    cum = 0.0
    peak = 0.0
    max_dd = 0.0
    consec_losses = 0
    max_consec_losses = 0
    for t in closed:
        cum += t.r_multiple
        peak = max(peak, cum)
        max_dd = max(max_dd, peak - cum)
        if t.result == "loss":
            consec_losses += 1
            max_consec_losses = max(max_consec_losses, consec_losses)
        else:
            consec_losses = 0
    summary.max_drawdown_r = max_dd
    summary.max_consecutive_losses = max_consec_losses
    return summary


def run_backtest(clients, settings: Settings, symbols: List[str],
                  timeframe, bars_needed: int) -> Dict[str, dict]:
    """
    여러 종목에 대해 백테스트를 실행하고, 종목별 + 전체 합계(__overall__) 요약을 반환합니다.
    clients: alpaca_client.AlpacaClients 인스턴스. 데이터 조회만 사용하며 실제 주문은 절대 내지 않습니다.
    """
    stock_symbols = [s for s in symbols if not is_crypto_symbol(s)]
    crypto_symbols = [s for s in symbols if is_crypto_symbol(s)]

    bars_by_symbol: Dict[str, pd.DataFrame] = {}
    if stock_symbols:
        bars_by_symbol.update(clients.get_bars_for_symbols(stock_symbols, timeframe, bars_needed))
    if crypto_symbols:
        bars_by_symbol.update(clients.get_crypto_bars(crypto_symbols, timeframe, bars_needed))

    htf_by_symbol: Dict[str, pd.DataFrame] = {}
    if settings.use_htf_filter:
        htf_bars_needed = settings.htf_lookback_bars * 5  # 워크포워드 계산용으로 넉넉히 확보
        if stock_symbols:
            htf_by_symbol.update(
                clients.get_htf_bars_for_symbols(stock_symbols, settings.htf_timeframe, htf_bars_needed)
            )
        if crypto_symbols:
            htf_by_symbol.update(
                clients.get_crypto_htf_bars(crypto_symbols, settings.htf_timeframe, htf_bars_needed)
            )

    results: Dict[str, dict] = {}
    all_trades: List[Trade] = []

    for symbol in symbols:
        df = bars_by_symbol.get(symbol)
        if df is None or df.empty or len(df) < 50:
            results[symbol] = {"error": "데이터 부족 (봉 개수가 너무 적음)"}
            continue
        htf_df = htf_by_symbol.get(symbol)
        trades = simulate_symbol(df, symbol, settings, htf_df)
        all_trades.extend(trades)
        results[symbol] = summarize(trades, symbol).to_dict()

    results["__overall__"] = summarize(all_trades, "전체 합계").to_dict()
    return results


def format_report(results: Dict[str, dict]) -> str:
    """콘솔/GUI 팝업에 바로 쓸 수 있는 텍스트 리포트를 만듭니다."""
    lines = ["=== 백테스트 결과 (참고용 - 과거 성과가 미래를 보장하지 않습니다) ===", ""]
    for symbol, r in results.items():
        if symbol == "__overall__":
            continue
        if "error" in r:
            lines.append(f"[{symbol}] {r['error']}")
            continue
        lines.append(
            f"[{symbol}] 거래 {r['total_trades']}회 | 승률 {r['win_rate_pct']:.1f}% | "
            f"평균 {r['avg_r']:.2f}R | 총 {r['total_r']:.2f}R | "
            f"최대낙폭 {r['max_drawdown_r']:.2f}R | 최대연속손실 {r['max_consecutive_losses']}회"
        )

    ov = results.get("__overall__")
    if ov:
        lines.append("")
        lines.append("--- 전체 합계 ---")
        lines.append(
            f"거래 {ov['total_trades']}회 | 승률 {ov['win_rate_pct']:.1f}% | "
            f"평균 {ov['avg_r']:.2f}R | 총 {ov['total_r']:.2f}R | "
            f"최대낙폭 {ov['max_drawdown_r']:.2f}R | 최대연속손실 {ov['max_consecutive_losses']}회"
        )
    return "\n".join(lines)


if __name__ == "__main__":
    import os
    from alpaca_client import AlpacaClients

    logging.basicConfig(level=logging.INFO)

    api_key = os.getenv("ALPACA_API_KEY", "").strip()
    api_secret = os.getenv("ALPACA_SECRET_KEY", "").strip()
    if not api_key or not api_secret:
        print("환경변수 ALPACA_API_KEY / ALPACA_SECRET_KEY 를 설정한 뒤 실행해주세요.")
        raise SystemExit(1)

    settings = Settings(api_key=api_key, api_secret=api_secret)
    clients = AlpacaClients(api_key, api_secret)

    raw = input("백테스트할 종목(쉼표로 구분, 예: AAPL,MSFT,BTC/USD): ").strip()
    symbols = [s.strip() for s in raw.split(",") if s.strip()]
    if not symbols:
        print("종목을 최소 1개 입력해주세요.")
        raise SystemExit(1)

    bars_raw = input(f"불러올 봉 개수 (기본 {settings.backtest_lookback_bars}): ").strip()
    bars_needed = int(bars_raw) if bars_raw else settings.backtest_lookback_bars

    results = run_backtest(clients, settings, symbols, settings.timeframe, bars_needed)
    print()
    print(format_report(results))