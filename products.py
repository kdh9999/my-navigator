"""금융상품 찾기. 상품 예시는 data/products.json에서, 예적금 금리는 금융감독원 '금융상품한눈에'에서 가져온다."""
import json
import logging
import os
import time

import requests

CATALOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'products.json')
FINLIFE_URL = 'https://finlife.fss.or.kr/finlifeapi/{}.json'
FINLIFE_KINDS = {'deposit': 'depositProductsSearch', 'saving': 'savingProductsSearch'}
CACHE_SECONDS = 3600

# 추천 포트폴리오의 항목 이름을 상품의 자산군으로 잇는다.
CLASS_OF = {'예금': '예금', '국내채권': '국내채권', '안정배당주': '국내주식', '가치주': '국내주식', '성장주': '국내주식',
            '해외주식': '해외주식', '대체투자': '금', '부동산(리츠)': '부동산'}

logger = logging.getLogger(__name__)
_cache = {}

with open(CATALOG_PATH, encoding='utf-8') as f:
    CATALOG = json.load(f)


def search(horizon=None, risk=None, keyword=None):
    """기간(단기, 중기, 장기), 위험(저위험, 중위험, 고위험), 키워드로 상품 예시를 찾는다."""
    keyword = (keyword or '').strip().lower()
    return [p for p in CATALOG
            if (not horizon or p['horizon'] == horizon) and (not risk or p['risk'] == risk)
            and (not keyword or keyword in ' '.join([p['name'], p['type'], p['asset_class'], *p['tags']]).lower())]


def for_portfolio(portfolio):
    """추천 포트폴리오에 들어 있는 자산군의 상품 예시"""
    classes = {CLASS_OF[name] for name in portfolio}
    return [p for p in CATALOG if p['asset_class'] in classes]


def get_bank_products(kind, months, api_key, limit=5):
    """은행 예금(deposit) 또는 적금(saving)을 최고 금리순으로 돌려준다. 실패하면 None."""
    if not api_key:
        return None
    saved = _cache.get(kind)
    if not saved or time.monotonic() > saved[0]:
        try:
            response = requests.get(FINLIFE_URL.format(FINLIFE_KINDS[kind]), timeout=8,
                                    params={'auth': api_key, 'topFinGrpNo': '020000', 'pageNo': 1})
            response.raise_for_status()
            result = response.json()['result']
            if result.get('err_cd') != '000':
                raise ValueError(result.get('err_msg'))
            saved = (time.monotonic() + CACHE_SECONDS, (result['baseList'], result['optionList']))
        except (requests.RequestException, ValueError, KeyError) as e:
            # 주소에 인증키가 들어 있으므로 예외 내용은 기록하지 않는다.
            logger.warning('금융상품한눈에 조회 실패: %s', type(e).__name__)
            return None
        _cache[kind] = saved

    products, options = saved[1]
    info = {(p['fin_co_no'], p['fin_prdt_cd']): p for p in products}
    best = {}
    for o in options:
        key = (o['fin_co_no'], o['fin_prdt_cd'])
        if key not in info or str(o['save_trm']) != str(months) or o.get('intr_rate') is None:
            continue
        top = o.get('intr_rate2') or o['intr_rate']
        if key not in best or top > best[key]['top_rate']:
            best[key] = {'bank': info[key]['kor_co_nm'], 'name': info[key]['fin_prdt_nm'], 'rate': o['intr_rate'], 'top_rate': top}
    return sorted(best.values(), key=lambda p: -p['top_rate'])[:limit]
