"""
symbol_universe.py - 나스닥 대형주 / 유동성 높은 지수 ETF 종목군
=================================================================
사용자가 워치리스트을 따로 관리하지 않아도, "유동성 높은 대형주 + 지수 ETF"를
기본 매매 대상으로 바로 쓸 수 있도록 큐레이션된 목록입니다.

- NASDAQ_LARGE_CAPS: 나스닥(NASDAQ-100 위주) 시가총액 상위 / 거래량 많은 대형주
- LIQUID_ETFS: 지수/섹터 추종 ETF 중 거래량이 아주 많은 것들 (SPY, QQQ 등)
- CRYPTO_COINS: 암호화폐 - 킬존 시간외(24시간) 거래 가능

⚠️ 암호화폐 관련 중요 안내:
"안전한 코인"은 없습니다. 모든 암호화폐는 주식/ETF 대비 변동성이 훨씬
크고, 예측 불가능한 급락이 흔합니다. 아래 목록은 단지 Alpaca에서 실제로
거래 가능하면서 시가총액이 크고 거래 이력이 비교적 오래된 코인들을
모아둔 것일 뿐이며, 특정 코인에 대한 투자 추천이 아닙니다. 반드시
본인 책임 하에, 페이퍼 트레이딩으로 충분히 검증한 뒤 결정하세요.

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

# 암호화폐 - 킬존 시간외(24시간) 거래 가능. Alpaca 페이퍼 계정에서 거래 가능한
# 코인 페어 중, 시가총액이 크고 거래 이력이 비교적 오래된 것들을 모았습니다.
# (심볼 형식: "코인/USD". "안전"을 의미하지 않으며, 전부 고위험 자산입니다.)
CRYPTO_COINS = {
    "BTC/USD": "비트코인 - 시가총액 1위, 가장 오래되고(2009~) 유동성이 가장 높음",
    "ETH/USD": "이더리움 - 시가총액 2위, 스마트컨트랙트 플랫폼(2015~)",
    "LTC/USD": "라이트코인 - 2011년부터 거래된 초기 코인 중 하나",
    "BCH/USD": "비트코인캐시 - 2017년 비트코인에서 분리(하드포크)",
    "LINK/USD": "체인링크 - 오라클 네트워크, 시가총액 상위권",
    "UNI/USD": "유니스왑 - 대표적인 탈중앙화 거래소(DEX) 토큰",
    "AAVE/USD": "에이브 - 대표적인 탈중앙화 대출(렌딩) 프로토콜 토큰",
    "AVAX/USD": "아발란체 - 레이어1 스마트컨트랙트 플랫폼",
    "DOGE/USD": "도지코인 - 밈코인, 변동성이 특히 큰 편",
}

CRYPTO_SYMBOLS: List[str] = list(CRYPTO_COINS.keys())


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
    """암호화폐 종목 심볼 리스트 반환"""
    return list(CRYPTO_SYMBOLS)


def get_crypto_universe_with_info() -> dict:
    """
    암호화폐 심볼 -> 한 줄 설명 딕셔너리 반환.
    GUI에서 코인을 고를 때 각 코인이 뭔지 보여주기 위한 용도입니다.
    """
    return dict(CRYPTO_COINS)