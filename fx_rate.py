"""
fx_rate.py - USD/CAD 환율 조회 (표시용)
=========================================
GUI에서 계좌 잔고/포지션 손익을 USD와 함께 CAD로도 참고할 수 있도록
환율을 가져오는 작은 헬퍼입니다.

- 무료 공개 API(open.er-api.com, 키 불필요)를 사용합니다.
- 매번 새로 요청하면 느려지고 API를 과도하게 호출하게 되므로,
  일정 시간(기본 10분) 동안은 캐시된 값을 재사용합니다.
- 인터넷 연결이 안 되거나 API가 실패해도 프로그램이 죽지 않도록
  실패 시 예외를 던지지 않고 None(또는 이전 캐시값)을 반환합니다.
  화면에서는 None이면 "환율 조회 실패 - USD만 표시" 등으로 처리하세요.
- 여기서 표시되는 환율은 참고용이며, 실제 환전/거래 환율과 다를 수 있습니다.
"""
import time
from typing import Optional

import requests

_CACHE = {"rate": None, "ts": 0.0}
_CACHE_TTL_SEC = 600  # 10분 동안은 새로 요청하지 않고 캐시 사용
_API_URL = "https://open.er-api.com/v6/latest/USD"


def get_usd_to_cad_rate(timeout: float = 5.0) -> Optional[float]:
    """
    1 USD 당 CAD 환율을 반환합니다. (예: 1.36 -> 1달러 = 1.36 캐나다달러)
    조회에 실패하면 마지막으로 성공했던 캐시값을(있다면) 반환하고,
    캐시조차 없으면 None을 반환합니다.
    """
    now = time.time()
    if _CACHE["rate"] is not None and (now - _CACHE["ts"]) < _CACHE_TTL_SEC:
        return _CACHE["rate"]

    try:
        resp = requests.get(_API_URL, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
        rate = float(data["rates"]["CAD"])
        _CACHE["rate"] = rate
        _CACHE["ts"] = now
        return rate
    except Exception:
        # 네트워크 오류 등 - 예전 캐시값이라도 있으면 그거라도 반환
        return _CACHE["rate"]
