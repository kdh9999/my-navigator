"""챗봇이 쓰는 계산 답변. 질문에 맞는 계산을 골라 실제 숫자로 답한다.

AI 키가 있으면 이 결과를 AI에 근거로 넘기고, 없으면 그대로 보여 준다.
"""
import re

import market
import planning
import products
import skills

CLASS_WORDS = [('해외주식', '해외주식'), ('해외 주식', '해외주식'), ('미국 주식', '해외주식'), ('미국주식', '해외주식'), ('채권', '국내채권'),
               ('예금', '예금'), ('적금', '예금'), ('현금', '예금'), ('주식', '국내주식'), ('금', '금')]
UP, DOWN = ('늘', '높', '올리', '올려', '확대', '추가'), ('줄', '낮', '내리', '축소')


def default_returns():
    """자산군별 기본 기대수익률(%). 금은 물가만큼 오른다고 본다."""
    eco = skills.fetch_economic_data()
    values = {'예금': eco['base_rate'], '국내채권': eco['bond_return'], '국내주식': eco['expected_stock_return'],
              '해외주식': eco['expected_stock_return'], '금': eco['inflation_rate']}
    return {k: round(v * 100, 2) for k, v in values.items()}


def _what_if(message, data):
    if not any(w in message for w in UP + DOWN):
        return None
    target = next((c for word, c in CLASS_WORDS if word in message.replace('지금', '').replace('자금', '')), None)
    percent = re.search(r'(\d+(?:\.\d+)?)\s*(?:%|퍼센트|프로)', message)
    if not target or not (percent or '비중' in message):
        return None
    amounts = skills.get_asset_classes(data['asset_container'])
    total = sum(amounts.values())
    if total <= 0:
        return '비중을 바꿔 볼 금융자산이 아직 없어요. 예적금이나 주식, 펀드를 먼저 입력해주세요.'
    change = float(percent.group(1)) if percent else 10
    if any(w in message for w in DOWN):
        change = -change
    returns, history = default_returns(), planning.load_history()
    weights = planning.shift_weight(amounts, target, change)
    before, after = planning.portfolio_metrics(amounts, returns, history), planning.portfolio_metrics(weights, returns, history)
    now = amounts[target] / total * 100
    return (f"{target} 비중을 {now:.0f}%에서 {weights[target]:.0f}%로 바꾸면 이렇게 달라져요.\n"
            f"- 기대수익률: 연 {before['return']:.1f}% → {after['return']:.1f}%\n"
            f"- 변동성: 연 {before['volatility']:.1f}% → {after['volatility']:.1f}%\n"
            f"나머지 자산은 지금 비율대로 나눠 맞췄어요. 기대수익률은 자산 리포트의 기본 가정이고, 변동성은 {history['period']} 월별 가격으로 구했어요. 앞으로의 수익을 뜻하지는 않아요.")


def _rebalancing(message, data):
    profile = skills.analyze_investor_profile(data['profile'].user_id)
    parts = ', '.join(f'{k} {v}%' for k, v in profile['portfolio'].items())
    amounts = skills.get_asset_classes(data['asset_container'])
    total = sum(amounts.values())
    now = ', '.join(f'{k} {v / total * 100:.0f}%' for k, v in amounts.items() if v > 0) if total else '아직 없음'
    return (f"투자 성향은 '{profile['name']}'이에요({profile['based_on']} 기준).\n- 지금 금융자산: {now}\n- 이 성향의 배분 예시: {parts}\n"
            "\"채권 비중을 10% 늘리면?\"처럼 물어보면 수익률과 변동성이 어떻게 달라지는지 계산해 드려요.")


def _spending(message, data):
    comparison = skills.compare_spending(data['profile'], data['asset_container'])
    if 'error' in comparison:
        return None
    over = sorted(((k, v) for k, v in comparison['details'].items() if v['diff'] > 0), key=lambda x: -x[1]['diff'])[:3]
    lines = [f"한 달 지출은 {comparison['user_total']:,}만원이고, {comparison['basis']} 평균은 {comparison['average_total']:,}만원(세금·보험료 포함)이에요."]
    if over:
        lines.append('평균보다 많이 쓰는 항목이에요.')
        lines += [f"- {k}: {v['user']:,}만원 (평균보다 {v['diff']:,}만원 많음)" for k, v in over]
    else:
        lines.append('비교한 항목은 모두 평균 이하예요.')
    lines.append('목표 금액과 기간을 알려주시면 항목별로 얼마를 줄일지 리포트에서 계산해 드려요.')
    return '\n'.join(lines)


def _products(message, data):
    horizon = next((v for w, v in (('단기', '단기'), ('중기', '중기'), ('장기', '장기'), ('결혼', '중기')) if w in message), None)
    risk = next((r for r in ('저위험', '중위험', '고위험') if r in message), None) or ('저위험' if '안정' in message else None)
    keyword = next((w for w in ('배당', '반도체', 'IT', '기술주', '미국', '채권', '예금', '적금', '리츠', '금 ', '국내') if w in message), None)
    keyword = {'기술주': 'IT', '금 ': '금'}.get(keyword, keyword)
    if '배당' in message:
        risk = None  # 배당 상품도 대부분 주식이라 저위험으로 거르면 남는 것이 없다.
    found = products.search(horizon, risk, keyword)[:4]
    if not found:
        return '조건에 맞는 상품 예시가 없어요. 자산 리포트의 "금융상품 찾기"에서 기간과 위험을 바꿔 보세요.'
    note = '배당 상품도 주식이라 원금이 줄 수 있어요. ' if '배당' in message else ''
    return ('조건에 맞는 상품 예시예요.\n' + '\n'.join(f"- {p['name']} ({p['type']}, {p['risk']}): {p['desc']}" for p in found)
            + f'\n{note}가입을 권하는 것은 아니니, 수수료와 위험을 확인하고 결정하세요.')


def _retirement(message, data):
    saved = (data['profile'].plan_inputs or {}).get('retirement')
    if not saved:
        return '은퇴 나이와 노후 생활비를 정하면 필요한 자금과 부족한 금액을 계산할 수 있어요. 위쪽 "은퇴·세금" 화면에서 입력하고 저장해주세요.'
    result = planning.plan_retirement(age=data['profile'].age, financial_assets=data['financial_assets'], **saved)
    lines = [f"{saved['retire_age']}세에 은퇴해 월 {saved['monthly_cost']:,.0f}만원을 쓰는 계획이에요. 금액은 현재 물가 기준이에요.",
             f"- 은퇴할 때 필요한 돈: {result['needed']:,}만원",
             f"- 지금처럼 모으면: {result['ready']:,}만원 (준비율 {result['ready_rate']:.0f}%)"]
    if result['extra_monthly']:
        lines.append(f"- 부족분을 채우려면 매달 {result['extra_monthly']:,}만원을 더 모아야 해요.")
    return '\n'.join(lines)


def _tax(message, data):
    gross = data['profile'].annual_earn
    if not gross:
        return None
    saved = (data['profile'].plan_inputs or {}).get('tax', {'dependents': 1})
    result = planning.plan_tax(gross, **saved)
    return (f"총급여 {gross:,}만원으로 어림한 {result['year']}년 세금이에요.\n- 소득세와 지방소득세: 연 {result['tax']:,.0f}만원\n"
            f"- 4대보험: 연 {result['insurance']:,.0f}만원\n- 월 실수령액: 약 {result['net_monthly']:,.0f}만원\n"
            f"- 연금저축과 IRP 한도를 다 채우면 세금이 {result['pension_room_saving']:,.0f}만원 더 줄어요(더 넣을 수 있는 금액 {result['pension_room']:,.0f}만원).\n"
            '근로소득만 있다고 보고 계산했어요. 자세한 조건은 "은퇴·세금" 화면에서 바꿀 수 있어요.')


def _market(message, data):
    indices = market.get_indices()
    if not indices:
        return '지금은 시장 지표를 불러오지 못했어요. 잠시 후 다시 물어봐 주세요.'
    lines = [f"- {i['name']}: {i['price']:,.2f} ({i['change']:+.2f}%, {i['date']})" for i in indices]
    share = data['portfolio'].get('주식', 0) + data['portfolio'].get('펀드', 0)
    return '최근 시장 지표예요.\n' + '\n'.join(lines) + f'\n총자산에서 주식과 펀드가 차지하는 비중은 {share:.0f}%예요.'


def _loan(message, data):
    loans = data['asset_container'].loans
    if not loans:
        return '입력된 대출이 없어요.'
    first = max(loans, key=lambda l: l.interest_rate)
    lines = [f"대출은 모두 {data['total_loans']:,}만원이고, 1년 이자는 약 {sum(l.principal_amount * l.interest_rate / 100 for l in loans):,.0f}만원이에요."]
    if len(loans) > 1:
        lines.append(f"여유 자금이 생기면 이자율이 가장 높은 '{first.loan_name}'({first.interest_rate}%)부터 갚는 편이 이자를 가장 많이 줄여요.")
    if first.months_left:
        plan = planning.plan_loan(first.principal_amount, first.interest_rate, first.months_left, 10)
        lines.append(f"'{first.loan_name}'에 매달 10만원씩 더 갚으면 {plan['saved_months']}개월 일찍 끝나고 이자를 {plan['saved_interest']:,.0f}만원 줄일 수 있어요(중도상환수수료 제외).")
    return '\n'.join(lines)


def _status(message, data):
    score = skills.analyze_financial_health_score(data['profile'].user_id)
    lines = [f"순자산은 {data['net_assets']:,.0f}만원이에요. 총자산 {data['total_assets']:,.0f}만원에서 대출 {data['total_loans']:,}만원을 뺀 값이에요.",
             f"재무 건전성 점수는 100점 중 {score['score']}점이에요."]
    lines += [f"- {d['label']}: {d['value']} ({d['score']}/{d['max_score']}점)" for d in score['details'].values()]
    return '\n'.join(lines)


# 위에서부터 살펴보고 처음 맞는 계산을 쓴다.
TOPICS = [
    (('비중', '늘리', '늘려', '줄이면', '줄여', '높이', '낮추'), _what_if),
    (('은퇴', '노후', '국민연금'), _retirement),
    (('세금', '연말정산', '환급', '세액공제', '실수령', 'IRP', '연금저축'), _tax),
    (('대출', '상환', '빚', '이자'), _loan),
    (('상품', 'ETF', '예금 추천', '적금 추천', '펀드 추천', '배당주'), _products),
    (('지출', '소비', '아껴', '아끼', '절약', '돈이 어디', '돈을 너무'), _spending),
    (('포트폴리오', '비중', '리밸런싱', '성향', '투자'), _rebalancing),
    (('시장', '코스피', '코스닥', '환율', '증시', '나스닥', 'S&P'), _market),
    (('자산', '현황', '점수', '재무 상태', '진단'), _status),
]
SUGGESTIONS = ['내 재무 상태 진단해줘', '지출을 어디서 줄일까?', '채권 비중을 10% 늘리면?', '연말정산 환급 늘리는 법', '오늘 시장은 어때?']


def answer(message, user_data):
    """질문에 맞는 계산 결과. 맞는 주제가 없으면 None."""
    for words, handler in TOPICS:
        if any(w in message for w in words):
            reply = handler(message, user_data)
            if reply:
                return reply
    return None
