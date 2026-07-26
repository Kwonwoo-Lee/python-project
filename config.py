"""
config.py - 설정값 모듈
=======================
[고친 점]
- (심각한 버그/보안 문제) 예전 코드는 API_KEY / API_SECRET이 소스코드에
  그대로 박혀 있었습니다. 게다가 SECRET 값 끝에 공백(" ")이 하나 섞여 있어서
  실제로 그 키를 그대로 썼다면 인증(401 Unauthorized)이 계속 실패했을 겁니다.
  -> 키는 절대 코드에 넣지 않고, GUI 입력 또는 환경변수로만 받도록 바꿨습니다.
- 여러 종목(워치리스트)을 동시에 다뤄야 하므로, SYMBOL 하나만 있던 전역 변수 대신
  symbols: list[str] 로 변경했습니다.
- (신규) 비트코인/암호화폐 거래 지원:
  * BTC_SYMBOL 상수와 is_crypto_symbol() 헬퍼 추가
  * qty를 float로 변경 (암호화폐는 소수 단위 거래 가능)
  * 암호화폐는 킬존 시간외(24시간) 거래 가능
- (버그 수정) 크립토(특히 변동성 큰 시간대)에서 스윙 스윕 폭이 너무 좁게
  잡히면, 신호 계산에 쓴 봉 데이터와 실제 주문 제출 시점의 실시간 시세
  차이만으로도 손절가가 이미 무효가 되는 경우가 있었습니다
  ("stop_loss.stop_price must be <= base_price - 0.01" 에러).
  -> min_stop_distance_pct(최소 손절폭 비율)를 추가해서, 진입가 대비
     손절폭이 이 비율보다 좁은 신호는 아예 만들지 않도록 했습니다.
- (신규) 매매 방법을 하나 더 추가했습니다: 이동평균 크로스 + 눌림목
  재진입(strategy_ma.py). use_ifvg_po3 / use_ma_cross로 각 전략을
  독립적으로 켜고 끌 수 있고, 최소 하나는 켜져 있어야 합니다.
  (참고: "무조건 이기는" 전략은 존재하지 않습니다. 여러 전략을 추가하는 건
  선택의 폭을 넓히는 것이지 승률을 보장하는 게 아닙니다.)
"""
import os
from dataclasses import dataclass, field
from datetime import time as dtime
from typing import List, Optional

from alpaca.data.timeframe import TimeFrame, TimeFrameUnit


# =========================================================
# 비트코인 / 암호화폐 관련 상수
# =========================================================
# Alpaca에서 비트코인을 거래할 때 쓰는 심볼 형식 (BTC/USD)
BTC_SYMBOL: str = "BTC/USD"


def is_crypto_symbol(symbol: str) -> bool:
    """
    심볼이 암호화폐인지 판별합니다.
    Alpaca의 암호화폐 심볼은 'BTC/USD'처럼 '/'를 포함합니다.
    """
    return "/" in symbol


@dataclass
class Settings:
    # 키는 기본적으로 비워두고, 환경변수가 있으면 그걸 씁니다.
    api_key: str = field(default_factory=lambda: os.getenv("ALPACA_API_KEY", "").strip())
    api_secret: str = field(default_factory=lambda: os.getenv("ALPACA_SECRET_KEY", "").strip())

    # 매매 대상 종목 리스트. GUI에서 "워치리스트 불러오기"를 누르면 여기 채워집니다.
    symbols: List[str] = field(default_factory=list)
    watchlist_name: Optional[str] = None  # None이면 계좌의 첫 번째 워치리스트 사용

    timeframe: TimeFrame = TimeFrame.Minute
    bars_lookback_min: int = 300
    swing_lookback: int = 10
    qty: float = 1.0  # float로 변경: 암호화폐는 소수 단위 거래 가능
    rr_min: float = 1.5
    check_interval_sec: int = 60

    # (신규) 진입가 대비 손절폭이 이 비율(예: 0.0015 = 0.15%)보다 좁으면
    # 신호를 만들지 않습니다. 특히 크립토처럼 변동성이 큰 종목에서, 신호 계산에
    # 쓴 봉 데이터와 실제 주문 제출 시점의 실시간 시세 차이만으로 손절가가
    # 무효가 되는 걸 막기 위한 안전장치입니다.
    min_stop_distance_pct: float = 0.0015

    # ---------------------------------------------------
    # 매매 방법(전략) 선택 - 여러 개를 동시에 켤 수 있으며,
    # 켜진 전략 중 하나라도 신호를 내면 진입합니다.
    # ---------------------------------------------------
    use_ifvg_po3: bool = True   # IFVG + PO3 스윕 (기존 전략)
    use_ma_cross: bool = True   # 이동평균 크로스 + 눌림목 재진입 (신규 전략)
    ma_fast: int = 9
    ma_slow: int = 21

    # (신규) 백테스트에서 기본으로 불러올 봉 개수
    backtest_lookback_bars: int = 2000

    # 동시에 여러 종목을 스캔할 때 한 번에 걸어두는 최대 포지션 수
    # (계좌 전체가 한 번에 너무 많은 종목에 물리는 걸 방지)
    max_concurrent_positions: int = 5

    # 상위 차트(HTF) 추세 필터
    use_htf_filter: bool = True
    htf_timeframe: TimeFrame = field(default_factory=lambda: TimeFrame(1, TimeFrameUnit.Hour))
    htf_lookback_bars: int = 100  # HTF 추세 판단(EMA20/50)에 쓸 봉 개수

    # PO3 킬존 (뉴욕 시간 기준)
    killzone_start: dtime = dtime(9, 30)
    killzone_end: dtime = dtime(11, 0)
    ny_tz_name: str = "America/New_York"

    def validate(self) -> Optional[str]:
        """설정값 검증. 문제 있으면 에러 메시지, 없으면 None."""
        if not self.api_key or not self.api_secret:
            return "API Key / Secret Key를 입력해주세요."
        if not self.symbols:
            return "매매할 종목이 없습니다. 워치리스트를 불러오거나 종목을 직접 입력해주세요."
        if self.rr_min <= 0:
            return "최소 손익비(RR)는 0보다 커야 합니다."
        if self.qty <= 0:
            return "매매 수량은 0보다 커야 합니다."
        if self.check_interval_sec < 5:
            return "체크 주기는 최소 5초 이상이어야 합니다."
        if self.min_stop_distance_pct < 0:
            return "최소 손절폭 비율은 0 이상이어야 합니다."
        if not self.use_ifvg_po3 and not self.use_ma_cross:
            return "매매 방법을 최소 1개는 켜야 합니다 (IFVG/PO3 또는 MA크로스)."
        return None