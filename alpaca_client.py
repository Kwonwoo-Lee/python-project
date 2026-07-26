"""
alpaca_client.py - Alpaca 연결 / 계좌 / 워치리스트 / 주문 모듈
===============================================================
[고친 점]
- (실제로 자주 나는 에러) 예전 코드는 StockBarsRequest에 feed를 지정하지 않았습니다.
  Alpaca 무료(Paper) 계정은 실시간 SIP 피드 구독이 없는 경우가 많아서
  "subscription does not permit querying recent SIP data" 같은 에러가 납니다.
  -> feed=DataFeed.IEX 로 명시해서 무료 계정에서도 동작하게 고쳤습니다.
- 워치리스트를 이름으로 찾아 종목 리스트를 가져오는 함수를 새로 추가했습니다.
- 주문 제출 실패가 프로그램 전체를 죽이지 않도록 종목별 예외처리를 추가했습니다.
- (신규) 나스닥 대형주/ETF처럼 하드코딩된 종목 후보군을 실제 Alpaca에
  상장/거래 가능한 종목인지 검증하는 validate_tradable_symbols()를 추가했습니다.
- (신규) 상위 차트(HTF, 예: 1시간/4시간/일봉) 데이터를 배치로 가져오는
  get_htf_bars_for_symbols()를 추가했습니다. 타임프레임 단위(분/시간/일)에
  따라 필요한 캘린더 기간을 자동으로 추정해서 요청합니다.
- (신규) 비트코인/암호화폐 거래 지원:
  * CryptoHistoricalDataClient 추가
  * get_crypto_bars() / get_crypto_htf_bars() 메서드 추가
  * submit_bracket_order()에서 암호화폐는 TimeInForce.GTC 사용
- (버그 수정) 암호화폐는 Alpaca 브래킷(OTOCO) 주문을 지원하지 않아서 진입 주문이
  계속 실패했습니다. 암호화폐는 시장가 진입만 제출하고, close_position_market()을
  추가해서 trader_engine.py가 손절/익절을 직접 감시하다 청산할 수 있게 했습니다.
- (신규) GUI 오른쪽 패널(잔고/보유 포지션 테이블) 표시를 위해
  get_positions_detailed()를 추가했습니다. 종목/방향/수량/평단가/현재가/
  평가손익 등을 화면에 바로 뿌리기 좋은 dict 리스트로 반환합니다.
"""
from datetime import datetime, timedelta
from typing import Dict, List, Optional

import pandas as pd
import pytz

from alpaca.trading.client import TradingClient
from alpaca.trading.requests import (
    MarketOrderRequest, StopLossRequest, TakeProfitRequest, GetAssetsRequest,
)
from alpaca.trading.enums import (
    OrderSide, TimeInForce, OrderClass, AssetClass, AssetStatus, PositionSide,
)
from alpaca.data.historical import StockHistoricalDataClient, CryptoHistoricalDataClient
from alpaca.data.requests import StockBarsRequest, CryptoBarsRequest
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit
from alpaca.data.enums import DataFeed

from config import is_crypto_symbol


def _estimate_start(timeframe: TimeFrame, bars_needed: int) -> datetime:
    """
    필요한 봉 개수(bars_needed)를 확보하기 위해 얼마나 과거부터 데이터를
    요청해야 하는지 추정합니다. 장이 하루 24시간이 아니고, 주말/공휴일이
    끼기 때문에 넉넉하게 버퍼를 둡니다.
    """
    now = datetime.now(pytz.UTC)
    amount = timeframe.amount
    unit = timeframe.unit

    if unit == TimeFrameUnit.Minute:
        return now - timedelta(minutes=amount * bars_needed * 2 + 60)
    if unit == TimeFrameUnit.Hour:
        # 정규장은 하루 약 6.5시간. 주말/공휴일 버퍼 포함해서 넉넉히.
        trading_days_needed = (amount * bars_needed) / 6.5
        calendar_days = trading_days_needed * 1.6 + 5
        return now - timedelta(days=calendar_days)
    if unit == TimeFrameUnit.Day:
        calendar_days = amount * bars_needed * 1.6 + 10
        return now - timedelta(days=calendar_days)
    # Week / Month 등은 거의 안 쓰지만 대비
    return now - timedelta(days=amount * bars_needed * 35)


class AlpacaClients:
    """trading_client / data_client를 한 번에 들고 다니는 컨테이너"""

    def __init__(self, api_key: str, api_secret: str):
        self.trading_client = TradingClient(api_key, api_secret, paper=True)
        self.data_client = StockHistoricalDataClient(api_key, api_secret)
        # 암호화폐 데이터 클라이언트 (비트코인 등 24시간 시장)
        self.crypto_data_client = CryptoHistoricalDataClient(api_key, api_secret)

    # ---------------- 계좌 ----------------
    def get_account(self):
        return self.trading_client.get_account()

    def get_account_summary(self) -> Optional[dict]:
        """
        GUI 잔고 패널에 바로 쓰기 좋은 형태로 계좌 요약 정보를 반환합니다.
        (현금, 포트폴리오 가치, 매수여력, 당일 손익 등, 모두 USD 기준)
        조회에 실패하면 None을 반환합니다.
        """
        try:
            account = self.trading_client.get_account()
            equity = float(account.equity)
            last_equity = float(account.last_equity) if account.last_equity is not None else equity
            return {
                "cash": float(account.cash),
                "portfolio_value": float(account.portfolio_value),
                "equity": equity,
                "buying_power": float(account.buying_power),
                "day_pl": equity - last_equity,
                "day_pl_pct": ((equity - last_equity) / last_equity * 100) if last_equity else 0.0,
            }
        except Exception:
            return None

    def is_market_open(self) -> bool:
        return self.trading_client.get_clock().is_open

    def get_position_qty(self, symbol: str) -> float:
        try:
            return float(self.trading_client.get_open_position(symbol).qty)
        except Exception:
            return 0.0

    def get_open_position_symbols(self) -> set:
        try:
            positions = self.trading_client.get_all_positions()
            return {p.symbol for p in positions}
        except Exception:
            return set()

    def get_positions_detailed(self) -> List[dict]:
        """
        보유 포지션 목록을 GUI 테이블에 바로 뿌리기 좋은 dict 리스트로 반환합니다.
        각 항목: symbol, is_crypto, side(매수/매도), qty, avg_entry_price,
                current_price, market_value, unrealized_pl, unrealized_plpc(%)
        조회에 실패하거나 보유 포지션이 없으면 빈 리스트를 반환합니다(예외를 던지지 않음).
        """
        try:
            positions = self.trading_client.get_all_positions()
        except Exception:
            return []

        result = []
        for p in positions:
            try:
                current_price = float(p.current_price) if p.current_price is not None else None
                unrealized_pl = float(p.unrealized_pl) if p.unrealized_pl is not None else None
                unrealized_plpc = float(p.unrealized_plpc) * 100 if p.unrealized_plpc is not None else None
                result.append({
                    "symbol": p.symbol,
                    "is_crypto": is_crypto_symbol(p.symbol),
                    "side": "매수" if p.side == PositionSide.LONG else "매도",
                    "qty": float(p.qty),
                    "avg_entry_price": float(p.avg_entry_price),
                    "current_price": current_price,
                    "market_value": float(p.market_value) if p.market_value is not None else None,
                    "unrealized_pl": unrealized_pl,
                    "unrealized_plpc": unrealized_plpc,
                })
            except Exception:
                continue
        return result

    # ---------------- 워치리스트 ----------------
    def get_watchlist_symbols(self, watchlist_name: Optional[str] = None) -> List[str]:
        """
        워치리스트에 있는 종목 심볼 리스트를 반환합니다.
        watchlist_name이 None이면 계좌의 첫 번째 워치리스트를 사용합니다.
        워치리스트가 없으면 빈 리스트를 반환합니다(예외를 던지지 않음).
        """
        watchlists = self.trading_client.get_watchlists()
        if not watchlists:
            return []

        target = None
        if watchlist_name:
            for wl in watchlists:
                if wl.name == watchlist_name:
                    target = wl
                    break
            if target is None:
                raise ValueError(f"'{watchlist_name}' 이름의 워치리스트를 찾을 수 없습니다.")
        else:
            target = watchlists[0]

        # get_watchlists()의 결과에는 assets가 비어 있을 수 있어서, id로 다시 조회
        full = self.trading_client.get_watchlist_by_id(target.id)
        assets = full.assets or []
        symbols = [a.symbol for a in assets if getattr(a, "tradable", True)]
        return symbols

    def list_watchlist_names(self) -> List[str]:
        watchlists = self.trading_client.get_watchlists()
        return [wl.name for wl in watchlists] if watchlists else []

    # ---------------- 종목 유효성 검증 ----------------
    def validate_tradable_symbols(self, symbols: List[str]) -> List[str]:
        """
        후보 종목 리스트(예: 나스닥 대형주+ETF 큐레이션 목록) 중에서
        실제로 Alpaca에서 거래 가능(active + tradable)한 종목만 걸러서 반환합니다.
        상장폐지/거래정지/이름 오타 등으로 인한 주문 실패를 사전에 방지합니다.
        """
        request = GetAssetsRequest(asset_class=AssetClass.US_EQUITY, status=AssetStatus.ACTIVE)
        assets = self.trading_client.get_all_assets(request)
        tradable_set = {a.symbol for a in assets if a.tradable}
        wanted = set(symbols)
        return [s for s in symbols if s in tradable_set and s in wanted]

    def validate_tradable_crypto_symbols(self, symbols: List[str]) -> List[str]:
        """
        암호화폐 후보 심볼 리스트(예: BTC/USD, ETH/USD 등) 중에서
        실제로 Alpaca에서 거래 가능(active + tradable)한 것만 걸러서 반환합니다.
        Alpaca의 암호화폐 자산 symbol은 보통 "BTCUSD"처럼 슬래시 없이 오므로,
        "BTC/USD" 형태로 정규화해서 비교합니다.
        """
        request = GetAssetsRequest(asset_class=AssetClass.CRYPTO, status=AssetStatus.ACTIVE)
        assets = self.trading_client.get_all_assets(request)

        tradable_set = set()
        for a in assets:
            if not a.tradable:
                continue
            sym = a.symbol
            # "BTCUSD" -> "BTC/USD" 형태로 정규화 (이미 슬래시가 있으면 그대로 둠)
            if "/" not in sym and sym.endswith("USD"):
                sym = f"{sym[:-3]}/USD"
            tradable_set.add(sym)

        wanted = set(symbols)
        return [s for s in symbols if s in tradable_set and s in wanted]

    # ---------------- 데이터 (주식) ----------------
    def get_bars_for_symbols(self, symbols: List[str], timeframe, minutes_back: int) -> Dict[str, pd.DataFrame]:
        """
        여러 종목의 분봉(하위 타임프레임, LTF)을 한 번의 요청으로 가져와
        심볼별 DataFrame 딕셔너리로 반환합니다.
        (종목마다 따로 요청하면 워치리스트가 클 때 API 호출 수가 급증하므로 배치 요청)
        """
        start = _estimate_start(timeframe, minutes_back)
        request = StockBarsRequest(
            symbol_or_symbols=symbols,
            timeframe=timeframe,
            start=start,
            feed=DataFeed.IEX,  # 무료/페이퍼 계정 호환
        )
        raw = self.data_client.get_stock_bars(request)
        df = raw.df
        result = {}
        if df is None or df.empty:
            return {s: df for s in symbols}

        df = df.reset_index()
        for symbol in symbols:
            sym_df = df[df["symbol"] == symbol].tail(minutes_back).reset_index(drop=True)
            result[symbol] = sym_df
        return result

    def get_htf_bars_for_symbols(self, symbols: List[str], timeframe, bars_needed: int) -> Dict[str, pd.DataFrame]:
        """
        상위 차트(HTF, 예: 1시간/4시간/일봉) 데이터를 배치로 가져옵니다.
        get_bars_for_symbols와 로직은 같지만, 타임프레임 단위(시간/일)에 맞는
        캘린더 기간을 추정해서 요청한다는 점이 다릅니다.
        """
        start = _estimate_start(timeframe, bars_needed)
        request = StockBarsRequest(
            symbol_or_symbols=symbols,
            timeframe=timeframe,
            start=start,
            feed=DataFeed.IEX,
        )
        raw = self.data_client.get_stock_bars(request)
        df = raw.df
        result = {}
        if df is None or df.empty:
            return {s: df for s in symbols}

        df = df.reset_index()
        for symbol in symbols:
            sym_df = df[df["symbol"] == symbol].tail(bars_needed).reset_index(drop=True)
            result[symbol] = sym_df
        return result

    # ---------------- 데이터 (암호화폐) ----------------
    def get_crypto_bars(self, symbols: List[str], timeframe, minutes_back: int) -> Dict[str, pd.DataFrame]:
        """
        암호화폐(비트코인 등)의 분봉 데이터를 한 번의 요청으로 가져와
        심볼별 DataFrame 딕셔너리로 반환합니다.
        암호화폐는 24시간 거래가 가능하므로 주식과 달리 주말/공휴일 필터가 없습니다.
        """
        start = _estimate_start(timeframe, minutes_back)
        request = CryptoBarsRequest(
            symbol_or_symbols=symbols,
            timeframe=timeframe,
            start=start,
        )
        raw = self.crypto_data_client.get_crypto_bars(request)
        df = raw.df
        result = {}
        if df is None or df.empty:
            return {s: df for s in symbols}

        df = df.reset_index()
        for symbol in symbols:
            sym_df = df[df["symbol"] == symbol].tail(minutes_back).reset_index(drop=True)
            result[symbol] = sym_df
        return result

    def get_crypto_htf_bars(self, symbols: List[str], timeframe, bars_needed: int) -> Dict[str, pd.DataFrame]:
        """
        암호화폐의 상위 차트(HTF, 예: 1시간/4시간/일봉) 데이터를 배치로 가져옵니다.
        """
        start = _estimate_start(timeframe, bars_needed)
        request = CryptoBarsRequest(
            symbol_or_symbols=symbols,
            timeframe=timeframe,
            start=start,
        )
        raw = self.crypto_data_client.get_crypto_bars(request)
        df = raw.df
        result = {}
        if df is None or df.empty:
            return {s: df for s in symbols}

        df = df.reset_index()
        for symbol in symbols:
            sym_df = df[df["symbol"] == symbol].tail(bars_needed).reset_index(drop=True)
            result[symbol] = sym_df
        return result

    # ---------------- 주문 ----------------
    def submit_bracket_order(self, symbol: str, side: OrderSide, qty: float,
                            entry: float, stop: float, target: float):
        """
        진입 주문을 제출합니다.

        [중요] Alpaca는 암호화폐 주문에 브래킷(OTOCO: 진입+손절+익절 동시)
        주문을 지원하지 않습니다 (order_class는 simple만 가능).
        -> 암호화폐는 시장가로 "진입만" 제출하고, 손절/익절은 서버가 아니라
           trader_engine.py가 매 주기마다 현재가를 직접 감시하다가 stop/target에
           닿으면 close_position_market()으로 시장가 청산합니다.
        주식은 기존처럼 브래킷 주문(진입+손절+익절 동시 제출)을 그대로 사용합니다.
        """
        is_crypto = is_crypto_symbol(symbol)

        if is_crypto:
            order_request = MarketOrderRequest(
                symbol=symbol,
                qty=qty,
                side=side,
                time_in_force=TimeInForce.GTC,
                # order_class 지정 안 함 = simple 주문 (브래킷/OCO 아님)
            )
            return self.trading_client.submit_order(order_request)

        order_request = MarketOrderRequest(
            symbol=symbol,
            qty=qty,
            side=side,
            time_in_force=TimeInForce.DAY,
            order_class=OrderClass.BRACKET,
            take_profit=TakeProfitRequest(limit_price=round(target, 2)),
            stop_loss=StopLossRequest(stop_price=round(stop, 2)),
        )
        return self.trading_client.submit_order(order_request)

    def close_position_market(self, symbol: str):
        """
        보유 포지션을 시장가로 전량 청산합니다.
        암호화폐는 브래킷 주문이 안 되므로, trader_engine.py가 손절/익절
        조건 도달을 직접 감지했을 때 이 함수로 포지션을 닫습니다.
        """
        return self.trading_client.close_position(symbol)