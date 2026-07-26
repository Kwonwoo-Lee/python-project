"""
trader_engine.py - 멀티 종목 매매 엔진
======================================
[고친 점 / 새로 추가한 점]
- 예전 코드는 SYMBOL 하나만 검사했습니다. 이 모듈은 워치리스트에 있는
  "모든 종목"을 매 주기마다 순회하며 신호를 검사하도록 새로 작성했습니다.
- 종목마다 이미 진입한 IFVG 구간(zone_id)을 따로 기억해야 하므로,
  종목별로 독립된 traded_zone_ids 집합을 관리합니다.
- (실전 안전장치) 예전 코드는 계좌 전체에 몇 개까지 포지션을 잡을지 제한이
  없었습니다. 워치리스트를 통째로 스캔하면 한 번에 너무 많은 종목에 동시
  진입할 위험이 있어서 max_concurrent_positions로 상한을 뒀습니다.
- (버그 수정) 예전 코드는 한 종목에서 주문 제출이 실패하면(예외 발생)
  bare try/except가 run_once() 전체를 감싸고 있어서 그 뒤 종목들도 이번
  주기에 아예 검사되지 않았습니다. 이제 종목 단위로 예외를 잡아서 한 종목의
  오류가 다른 종목 검사를 막지 않습니다.
- (성능) 계좌 상태 / 장 개장 여부는 주기당 1번만 확인하고, 여러 종목의
  분봉은 배치 요청으로 한 번에 가져옵니다(API 호출 수 절약).
- (신규) 상위 차트(HTF) 추세 필터: settings.use_htf_filter가 True면,
  하위 타임프레임(LTF, 예: 1분봉) 신호가 나기 전에 먼저 상위 타임프레임
  (예: 1시간봉) 데이터로 큰 추세 방향(EMA20/50 기반)을 계산하고, 그
  추세와 같은 방향의 신호만 진입을 허용합니다. HTF 데이터를 아예 못
  가져온 주기에는 안전하게 이번 주기 신규 진입을 건너뜁니다.
- (신규) 비트코인/암호화폐 거래 지원:
  * 암호화폐는 24시간 시장이므로 장이 닫혀도 거래 가능
  * run_once()에서 장이 닫힌 경우 주식 종목은 제외하고 암호화폐만 처리
  * 주식 데이터와 암호화폐 데이터를 각각 다른 클라이언트로 분리 조회
  * _check_symbol()에 is_crypto 플래그를 전달하여 킬존 체크를 건너뜀
- (버그 수정) Alpaca는 암호화폐 주문에 브래킷(OTOCO) 주문을 지원하지 않아서
  ("crypto orders not allowed for advanced order_class: otoco") 주문이 계속
  실패했습니다. 이제 암호화폐는 시장가로 "진입만" 제출하고, 손절/익절 가격을
  self._crypto_trade_state에 기억해뒀다가 매 주기마다 현재가와 비교해서
  도달하면 close_position_market()으로 직접 시장가 청산합니다(수동 브래킷).
"""
import logging
from typing import Dict, List

import pytz
from alpaca.trading.enums import OrderSide

from alpaca_client import AlpacaClients
from config import Settings, is_crypto_symbol
import strategy
import strategy_ma

log = logging.getLogger("ifvg_po3")


class TraderEngine:
    def __init__(self, clients: AlpacaClients, settings: Settings):
        self.clients = clients
        self.settings = settings
        self.ny_tz = pytz.timezone(settings.ny_tz_name)
        # 종목별로 이미 진입한 IFVG 구간 id를 따로 저장 (중복 진입 방지)
        self._traded_zone_ids: Dict[str, set] = {s: set() for s in settings.symbols}
        # 암호화폐는 브래킷 주문이 안 되므로, 진입 시 손절/익절 가격을 여기 기억해뒀다가
        # run_once()가 매 주기마다 직접 감시합니다. {symbol: {"side":, "stop":, "target":}}
        self._crypto_trade_state: Dict[str, dict] = {}

    def ensure_symbol_state(self, symbol: str):
        if symbol not in self._traded_zone_ids:
            self._traded_zone_ids[symbol] = set()

    def run_once(self):
        settings = self.settings
        clients = self.clients

        # 암호화폐는 24시간 거래 가능하므로, 장이 닫혀도 암호화폐만 처리
        market_open = clients.is_market_open()
        if not market_open:
            crypto_symbols = [s for s in settings.symbols if is_crypto_symbol(s)]
            if not crypto_symbols:
                log.debug("장이 열려있지 않습니다. 대기.")
                return
            log.debug("장이 닫혀있지만 암호화폐(%s)는 24시간 거래 가능 - 암호화폐만 처리.",
                     ", ".join(crypto_symbols))

        if not settings.symbols:
            log.warning("검사할 종목이 없습니다. 워치리스트를 확인해주세요.")
            return

        open_positions = clients.get_open_position_symbols()

        # 장이 닫힌 경우 주식 종목은 제외하고 암호화폐만 처리
        if not market_open:
            active_symbols = [s for s in settings.symbols if is_crypto_symbol(s)]
        else:
            active_symbols = list(settings.symbols)

        if not active_symbols:
            return

        # 종목을 주식과 암호화폐로 분리하여 각각 다른 클라이언트로 데이터 조회
        stock_symbols = [s for s in active_symbols if not is_crypto_symbol(s)]
        crypto_symbols = [s for s in active_symbols if is_crypto_symbol(s)]

        bars_by_symbol: Dict = {}

        # 주식 데이터 조회
        if stock_symbols:
            try:
                stock_bars = clients.get_bars_for_symbols(
                    stock_symbols, settings.timeframe, settings.bars_lookback_min
                )
                bars_by_symbol.update(stock_bars)
            except Exception as e:
                log.error("분봉(LTF) 주식 데이터 조회 실패: %s", e, exc_info=True)

        # 암호화폐 데이터 조회
        if crypto_symbols:
            try:
                crypto_bars = clients.get_crypto_bars(
                    crypto_symbols, settings.timeframe, settings.bars_lookback_min
                )
                bars_by_symbol.update(crypto_bars)
            except Exception as e:
                log.error("분봉(LTF) 암호화폐 데이터 조회 실패: %s", e, exc_info=True)

        # 암호화폐는 브래킷 주문이 안 되므로, 보유 중인 암호화폐 포지션의
        # 손절/익절 도달 여부를 매 주기마다 직접 감시해서 필요하면 시장가로 청산합니다.
        # (동시 보유 포지션 상한과 무관하게, 신규 진입 여부와 별개로 항상 수행)
        self._manage_open_crypto_trades(bars_by_symbol, open_positions)

        if len(open_positions) >= settings.max_concurrent_positions:
            log.info(
                "동시 보유 포지션 상한(%d개) 도달 - 이번 주기는 신규 진입을 건너뜁니다. (보유 중: %s)",
                settings.max_concurrent_positions, ", ".join(sorted(open_positions)) or "없음",
            )
            return

        # 상위 차트(HTF) 추세 필터
        htf_by_symbol = {}
        if settings.use_htf_filter:
            if stock_symbols:
                try:
                    htf_bars = clients.get_htf_bars_for_symbols(
                        stock_symbols, settings.htf_timeframe, settings.htf_lookback_bars
                    )
                    for symbol in stock_symbols:
                        htf_by_symbol[symbol] = strategy.htf_bias(htf_bars.get(symbol))
                except Exception as e:
                    log.error("상위 차트(HTF) 주식 데이터 조회 실패: %s", e, exc_info=True)

            if crypto_symbols:
                try:
                    htf_bars = clients.get_crypto_htf_bars(
                        crypto_symbols, settings.htf_timeframe, settings.htf_lookback_bars
                    )
                    for symbol in crypto_symbols:
                        htf_by_symbol[symbol] = strategy.htf_bias(htf_bars.get(symbol))
                except Exception as e:
                    log.error("상위 차트(HTF) 암호화폐 데이터 조회 실패: %s", e, exc_info=True)

        for symbol in active_symbols:
            try:
                self._check_symbol(
                    symbol,
                    bars_by_symbol.get(symbol),
                    open_positions,
                    htf_by_symbol.get(symbol),
                    is_crypto=is_crypto_symbol(symbol),
                )
            except Exception as e:
                log.error("[%s] 처리 중 오류: %s", symbol, e, exc_info=True)

    def _manage_open_crypto_trades(self, bars_by_symbol: Dict, open_positions: set):
        """
        암호화폐는 Alpaca 브래킷(OTOCO) 주문을 지원하지 않으므로, 진입 시
        _crypto_trade_state에 저장해둔 손절/익절 가격을 최신 종가와 비교해서
        도달했으면 close_position_market()으로 시장가 청산합니다.
        """
        clients = self.clients
        for symbol in list(self._crypto_trade_state.keys()):
            if symbol not in open_positions:
                # 이미 청산되었거나(예: 수동 청산) 더 이상 보유 중이 아니면 추적 종료
                self._crypto_trade_state.pop(symbol, None)
                continue

            df = bars_by_symbol.get(symbol)
            if df is None or df.empty:
                continue

            state = self._crypto_trade_state[symbol]
            side = state["side"]
            stop = state["stop"]
            target = state["target"]
            last_close = df.iloc[-1]["close"]

            hit_stop = (side == OrderSide.BUY and last_close <= stop) or \
                       (side == OrderSide.SELL and last_close >= stop)
            hit_target = (side == OrderSide.BUY and last_close >= target) or \
                         (side == OrderSide.SELL and last_close <= target)

            if not (hit_stop or hit_target):
                continue

            reason = "손절" if hit_stop else "익절"
            try:
                clients.close_position_market(symbol)
                log.info("[%s] %s 도달(종가 %.2f, 손절 %.2f / 익절 %.2f) - 포지션 청산 주문 제출",
                         symbol, reason, last_close, stop, target)
            except Exception as e:
                log.error("[%s] 포지션 청산 실패: %s", symbol, e, exc_info=True)
            finally:
                # 청산 시도 후에는 더 이상 이 상태로 추적하지 않음(중복 청산 시도 방지)
                self._crypto_trade_state.pop(symbol, None)

    def _check_symbol(self, symbol: str, df, open_positions: set, htf_trend: str = None,
                      is_crypto: bool = False):
        settings = self.settings
        clients = self.clients
        self.ensure_symbol_state(symbol)

        if symbol in open_positions:
            log.debug("[%s] 이미 포지션 보유 중 - 신규 진입 스킵.", symbol)
            return

        if df is None or df.empty or len(df) < settings.swing_lookback + 5:
            log.debug("[%s] 데이터 부족. 대기.", symbol)
            return

        signal = None
        if settings.use_ifvg_po3:
            signal = strategy.generate_signal(
                df=df,
                symbol=symbol,
                traded_zone_ids=self._traded_zone_ids[symbol],
                swing_lookback=settings.swing_lookback,
                rr_min=settings.rr_min,
                ny_tz=self.ny_tz,
                killzone_start=settings.killzone_start,
                killzone_end=settings.killzone_end,
                htf_trend=htf_trend,
                use_htf_filter=settings.use_htf_filter,
                is_crypto=is_crypto,
                min_stop_distance_pct=settings.min_stop_distance_pct,
            )

        if signal is None and settings.use_ma_cross:
            signal = strategy_ma.generate_ma_signal(
                df=df,
                symbol=symbol,
                traded_zone_ids=self._traded_zone_ids[symbol],
                swing_lookback=settings.swing_lookback,
                rr_min=settings.rr_min,
                ny_tz=self.ny_tz,
                killzone_start=settings.killzone_start,
                killzone_end=settings.killzone_end,
                htf_trend=htf_trend,
                use_htf_filter=settings.use_htf_filter,
                is_crypto=is_crypto,
                min_stop_distance_pct=settings.min_stop_distance_pct,
                ma_fast=settings.ma_fast,
                ma_slow=settings.ma_slow,
            )

        if signal is None:
            htf_note = f" (HTF 추세: {htf_trend or '불분명'})" if settings.use_htf_filter else ""
            log.debug("[%s] 현재가 %.2f - 조건 미충족%s. 대기.", symbol, df.iloc[-1]["close"], htf_note)
            return

        strat_name = "MA크로스" if "_macross_" in signal["zone_id"] else "IFVG/PO3"

        # 암호화폐는 공매도(숏)가 불가능합니다 - 보유한 수량만큼만 매도할 수 있습니다.
        # 매도 신호인데 실제 보유 수량이 없으면(항상 그럴 수밖에 없음: 이미 포지션이
        # 있었다면 위에서 진입 자체를 스킵했으므로), 주문을 시도하지 않고 건너뜁니다.
        if is_crypto and signal["side"] == OrderSide.SELL:
            held_qty = clients.get_position_qty(symbol)
            if held_qty <= 0:
                log.info(
                    "[%s] 매도 신호(%s)가 나왔지만 암호화폐는 공매도가 불가능하고 보유 수량이 0입니다. "
                    "이 신호는 건너뜁니다.", symbol, strat_name,
                )
                self._traded_zone_ids[symbol].add(signal["zone_id"])
                return

        log.info("[%s] 신호 감지(%s): %s", symbol, strat_name, signal)
        try:
            order = clients.submit_bracket_order(
                symbol=symbol,
                side=signal["side"],
                qty=settings.qty,
                entry=signal["entry"],
                stop=signal["stop"],
                target=signal["target"],
            )
            log.info(
                "[%s] 진입: %s | 진입가 %.2f 손절 %.2f 익절 %.2f (order_id=%s)",
                symbol, signal["side"], signal["entry"], signal["stop"], signal["target"], order.id,
            )
            self._traded_zone_ids[symbol].add(signal["zone_id"])

            if is_crypto:
                # 암호화폐는 브래킷 주문이 아니라 시장가 진입만 제출됐으므로,
                # 손절/익절 가격을 기억해뒀다가 다음 주기부터 직접 감시합니다.
                self._crypto_trade_state[symbol] = {
                    "side": signal["side"],
                    "stop": signal["stop"],
                    "target": signal["target"],
                }
        except Exception as e:
            log.error("[%s] 주문 제출 실패: %s", symbol, e, exc_info=True)