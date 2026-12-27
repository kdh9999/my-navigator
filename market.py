"""시세와 시장 지표. yfinance(야후 파이낸스)에서 받고 잠시 기억해 둔다."""
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import yfinance as yf

CACHE_SECONDS = 300
FAILED_CACHE_SECONDS = 60
TIMEOUT_SECONDS = 5
INDICES = [('^KS11', '코스피'), ('^KQ11', '코스닥'), ('^GSPC', 'S&P 500'), ('KRW=X', '원/달러 환율')]
SYMBOL_PATTERN = re.compile(r'[A-Z0-9^][A-Z0-9.\-=]{0,14}')

logger = logging.getLogger(__name__)
_cache = {}


def _fetch(symbol):
    history = yf.Ticker(symbol).history(period='5d', timeout=TIMEOUT_SECONDS)
    closes = history['Close'].dropna()
    if closes.empty:
        return None
    price = float(closes.iloc[-1])
    previous = float(closes.iloc[-2]) if len(closes) > 1 else price
    return {'symbol': symbol, 'price': price, 'change': (price / previous - 1) * 100 if previous else 0,
            'date': closes.index[-1].date().isoformat()}


def get_quote(symbol):
    """마지막 가격과 전일 대비 등락률. 받지 못하면 None."""
    saved = _cache.get(symbol)
    if saved and time.monotonic() < saved[0]:
        return saved[1]
    try:
        quote = _fetch(symbol)
    except Exception as e:  # yfinance는 실패 원인마다 다른 예외를 낸다
        logger.warning('시세 조회 실패: %s (%s)', symbol, e)
        quote = None
    _cache[symbol] = (time.monotonic() + (CACHE_SECONDS if quote else FAILED_CACHE_SECONDS), quote)
    return quote


def get_quotes(symbols):
    symbols = list(dict.fromkeys(symbols))
    if not symbols:
        return {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        return dict(zip(symbols, pool.map(get_quote, symbols)))


def get_indices():
    quotes = get_quotes([symbol for symbol, _ in INDICES])
    return [{**quotes[symbol], 'name': name} for symbol, name in INDICES if quotes[symbol]]


def normalize_ticker(text):
    """입력한 종목 코드를 야후 형식으로 바꾼다. 형식이 맞지 않으면 None."""
    text = (text or '').strip().upper()
    if re.fullmatch(r'\d{5}[0-9A-Z]', text):
        text += '.KS'
    return text if SYMBOL_PATTERN.fullmatch(text) else None


def update_stock_prices(stocks):
    """보유 종목의 현재가를 만원 단위 원화로 갱신한다. 갱신한 종목 수를 돌려준다."""
    stocks = [s for s in stocks if s.ticker]
    symbols = [s.ticker for s in stocks]
    if any(s.is_overseas for s in stocks):
        symbols.append('KRW=X')
    quotes = get_quotes(symbols)
    # 여섯 자리 코드는 우선 코스피로 찾고, 없으면 코스닥에서 찾는다.
    retry = {s.ticker: s.ticker[:-3] + '.KQ' for s in stocks if s.ticker.endswith('.KS') and not quotes[s.ticker]}
    kosdaq = get_quotes(retry.values())

    updated = 0
    for stock in stocks:
        quote = quotes[stock.ticker]
        if not quote and kosdaq.get(retry.get(stock.ticker)):
            stock.ticker = retry[stock.ticker]
            quote = kosdaq[stock.ticker]
        rate = 1
        if stock.is_overseas:
            rate = quotes['KRW=X']['price'] if quotes['KRW=X'] else None
        if not quote or not rate:
            continue
        stock.market_price = round(quote['price'] * rate / 10000, 4)
        stock.priced_at = datetime.now(timezone.utc).replace(tzinfo=None)
        updated += 1
    return updated
