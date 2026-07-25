"""
symbol_universe.py - 나스닥 대형주 / 유동성 높은 지수 ETF 종목군
=================================================================
사용자가 워치리스트을 따로 관리하지 않아도, "유동성 높은 대형주 + 지수 ETF"를
기본 매매 대상으로 바로 쓸 수 있도록 큐레이션된 목록입니다.

- NASDAQ_LARGE_CAPS: 나스닥(NASDAQ-100 위주) 시가총액 상위 / 거래량 많은 대형주
- LIQUID_ETFS: 지수/섹터 추종 ETF 중 거래량이 아주 많은 것들 (SPY, QQQ 등)
- CRYPTO_SYMBOLS: 암호화폐(비트코인 등) - 킬존 시간외(24시간) 거래 가능

이 리스트는 정적(하드코딩)이라 시간이 지나면 실제 시총 순위와 다소 달라질 수
있습니다. get_validated_universe()가 Alpaca에 실제로 존재하고 거래 가능한
종목만 걸러주므로, 상장폐지/거래정지 종목이 섞여 있어도 자동으로 제외됩니다.
"""
from typing import List

NASDAQ_LARGE_CAPS: List[str] = [
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "GOOG", "META", "AVGO", "TSLA",
    "COST", "NFLX", "ADBE", "AMD", "PEP", "CSCO", "TMUS", "INTC", "INTU",
    "QCOM", "TXN", "AMGN", "HON", "AMAT", "BKNG", "SBUX", "GILD", "MDLZ",
    "ADI", "VRTX", "REGN", "PANW", "LRCX", "MU", "PYPL", "SNPS", "CDNS",
    "KLAC", "MELI", "CRWD", "MAR", "ORLY", "CTAS", "ABNB", "MRVL", "FTNT",
    "DASH", "WDAY", "ADP", "PDD", "ASML",
]

LIQUID_ETFS: List[str] = [
    "QQQ",   # 나스닥 100
    "SPY",   # S&P 500
    "IWM",   # 러셀 2000
    "DIA",   # 다우존스
    "VOO",   # S&P 500 (Vanguard)
    "VTI",   # 미국 전체 시장
    "XLK",   # 기술 섹터
    "XLF",   # 금융 섹터
    "XLE",   # 에너지 섹터
    "SMH",   # 반도체
    "SOXX",  # 반도체
    "ARKK",  # ARK 혁신 ETF (변동성 큼, 유동성은 높음)
]

# 암호화폐(비트코인 등) - 킬존 시간외(24시간) 거래 가능
# Alpaca의 암호화폐 시장에서 거래됨 (심볼 형식: BTC/USD)
CRYPTO_SYMBOLS: List[str] = [
    "BTC/USD",   # 비트코인
]


def get_default_universe(include_stocks: bool = True, include_etfs: bool = True) -> List[str]:
    """중복 제거된 기본 종목 리스트 반환 (원래 순서 유지)"""
    symbols: List[str] = []
    if include_stocks:
        symbols.extend(NASDAQ_LARGE_CAPS)
    if include_etfs:
        symbols.extend(LIQUID_ETFS)
    seen = set()
    result = []
    for s in symbols:
        if s not in seen:
            seen.add(s)
            result.append(s)
    return result


def get_crypto_universe() -> List[str]:
    """암호화폐(비트코인 등) 종목 리스트 반환"""
    return list(CRYPTO_SYMBOLS)
