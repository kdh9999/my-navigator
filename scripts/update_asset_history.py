"""data/asset_history.json을 최신 월별 가격으로 다시 만든다.

최근 10년의 월별 수익률로 자산군별 연 변동성과 상관계수를 구한다. 해외주식은 원화로 바꿔 계산한다.
"""
import json
import os
import sys

import pandas as pd
import yfinance as yf

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from planning import ASSUMPTION_PATH, CLASSES  # noqa: E402

# 금은 국내 상장 ETF의 기간이 짧아 GLD를 원화로 바꿔 쓴다.
SOURCES = {'국내채권': '114260.KS', '국내주식': '069500.KS', '해외주식': 'SPY', '금': 'GLD'}


def monthly(symbol):
    # 야후의 월별 환율에는 0.115원처럼 잘못된 값이 섞여 있어, 일별 가격에서 월말 값을 고른다.
    prices = yf.Ticker(symbol).history(period='10y', interval='1d', auto_adjust=True)['Close'].dropna()
    prices.index = prices.index.tz_localize(None).to_period('M')
    return prices.groupby(level=0).last()


def main():
    rate = monthly('KRW=X')
    prices = pd.DataFrame({name: monthly(s) * (1 if s.endswith('.KS') else rate) for name, s in SOURCES.items()}).dropna()
    returns = prices.pct_change().dropna()
    if returns.abs().max().max() > 0.5:
        raise SystemExit('한 달에 50% 넘게 움직인 값이 있습니다. 받은 가격을 확인하세요.')
    returns['예금'] = 0.0
    years = len(returns) / 12
    corr = returns[list(CLASSES)].corr().fillna(0)
    data = {
        'period': f'{returns.index[0]} ~ {returns.index[-1]}',
        'sources': {'예금': '변동성 0으로 가정', **SOURCES},
        'past_return': {n: round(((prices[n].iloc[-1] / prices[n].iloc[0]) ** (1 / years) - 1) * 100, 1) for n in SOURCES},
        'volatility': {n: round(returns[n].std() * 12 ** .5 * 100, 1) for n in CLASSES},
        'correlation': {a: {b: 1.0 if a == b else round(corr.loc[a, b], 2) for b in CLASSES} for a in CLASSES},
    }
    with open(ASSUMPTION_PATH, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write('\n')
    print(json.dumps(data, ensure_ascii=False))


if __name__ == '__main__':
    main()
