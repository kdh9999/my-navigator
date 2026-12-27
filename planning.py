"""은퇴, 세금, 대출, 지출 조정, 자산 비중 계산. DB와 외부 API를 쓰지 않는 순수 계산만 둔다.

금액 단위는 모두 만원이다.
"""
import json
import math
import os
from datetime import date

ASSUMPTION_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'asset_history.json')

# --- 2026년 귀속 세법과 보험료율 ---
TAX_YEAR = 2026
TAX_BRACKETS = [(1400, .06, 0), (5000, .15, 126), (8800, .24, 576), (15000, .35, 1544), (30000, .38, 1994),
                (50000, .40, 2594), (100000, .42, 3594), (math.inf, .45, 6594)]
PENSION_RATE = 0.0475          # 국민연금 근로자 부담
PENSION_MONTHLY_CAP = 659      # 기준소득월액 상한(2026년 7월부터)
HEALTH_RATE = 0.03595          # 건강보험 근로자 부담
LONG_TERM_CARE_RATE = 0.1314   # 건강보험료 대비 장기요양보험료
EMPLOYMENT_RATE = 0.009
PENSION_SAVING_LIMIT = 600     # 연금저축만의 세액공제 한도
PENSION_TOTAL_LIMIT = 900      # 연금저축 + IRP
STANDARD_CREDIT = 13

# --- 국민연금 ---
NPS_A_VALUE = 319.3511         # 전체 가입자 평균소득월액(2026년)
NPS_NEW_FACTOR = 1.29          # 2026년 이후 가입분 비례상수
NPS_MIN_YEARS = 10


def _income_deduction(gross):
    """근로소득공제"""
    if gross <= 500: value = gross * .7
    elif gross <= 1500: value = 350 + (gross - 500) * .4
    elif gross <= 4500: value = 750 + (gross - 1500) * .15
    elif gross <= 10000: value = 1200 + (gross - 4500) * .05
    else: value = 1475 + (gross - 10000) * .02
    return min(value, 2000)

def _progressive_tax(base):
    for limit, rate, deduction in TAX_BRACKETS:
        if base <= limit:
            return max(0, base * rate - deduction)

def _earned_income_credit(gross, tax):
    """근로소득세액공제"""
    credit = tax * .55 if tax <= 130 else 71.5 + (tax - 130) * .3
    if gross <= 3300: cap = 74
    elif gross <= 7000: cap = max(66, 74 - (gross - 3300) * .008)
    elif gross <= 12000: cap = max(50, 66 - (gross - 7000) / 2)
    else: cap = max(20, 50 - (gross - 12000) / 2)
    return min(credit, cap)

def income_tax(gross, deductions, credits=0):
    """공제를 반영한 소득세(지방소득세 제외)"""
    base = max(0, gross - _income_deduction(gross) - deductions)
    tax = _progressive_tax(base)
    return max(0, tax - _earned_income_credit(gross, tax) - credits)

def social_insurance(gross):
    pension = min(gross / 12, PENSION_MONTHLY_CAP) * 12 * PENSION_RATE
    health = gross * HEALTH_RATE
    return {'pension': pension, 'health': health * (1 + LONG_TERM_CARE_RATE), 'employment': gross * EMPLOYMENT_RATE}

def card_deduction(gross, credit_card, check_card, children):
    """신용카드 등 소득공제. 총급여 25%는 공제율이 낮은 신용카드 사용액부터 채운다."""
    threshold = gross * .25
    from_credit = max(0, credit_card - threshold)
    from_check = max(0, check_card - max(0, threshold - credit_card))
    if gross <= 7000: cap = 300 + min(children, 2) * 50
    else: cap = 250 + min(children, 2) * 25
    return min(from_credit * .15 + from_check * .3, cap)

def pension_credit(gross, pension_saving, irp):
    eligible = min(min(pension_saving, PENSION_SAVING_LIMIT) + irp, PENSION_TOTAL_LIMIT)
    return eligible * (.15 if gross <= 5500 else .12)

def rent_credit(gross, rent):
    if gross > 8000: return 0
    return min(rent, 1000) * (.17 if gross <= 5500 else .15)

def child_credit(children):
    if children <= 0: return 0
    return 25 if children == 1 else 55 + (children - 2) * 40

def plan_tax(gross, dependents=1, children=0, older_children=0, pension_saving=0, irp=0, rent=0,
             credit_card=0, check_card=0):
    """근로소득자의 연간 세금과 실수령액을 어림한다. rent는 연간 월세 합계다."""
    insurance = social_insurance(gross)
    common = dependents * 150 + insurance['pension'] + card_deduction(gross, credit_card, check_card, children)

    def total_tax(pension_saving, irp):
        credits = pension_credit(gross, pension_saving, irp) + child_credit(older_children)
        # 건강보험료 공제와 월세 공제를 받거나, 둘 다 포기하고 표준세액공제를 받는다. 유리한 쪽을 고른다.
        special = income_tax(gross, common + insurance['health'] + insurance['employment'], credits + rent_credit(gross, rent))
        standard = income_tax(gross, common, credits + STANDARD_CREDIT)
        return min(special, standard) * 1.1  # 지방소득세 10%

    tax = total_tax(pension_saving, irp)
    room = max(0, PENSION_TOTAL_LIMIT - min(pension_saving, PENSION_SAVING_LIMIT) - irp)
    insurance_total = sum(insurance.values())
    return {
        'year': TAX_YEAR,
        'tax': round(tax, 1),
        'insurance': round(insurance_total, 1),
        'net_yearly': round(gross - tax - insurance_total, 1),
        'net_monthly': round((gross - tax - insurance_total) / 12, 1),
        'pension_credit': round(pension_credit(gross, pension_saving, irp) * 1.1, 1),
        'rent_credit': round(rent_credit(gross, rent) * 1.1, 1),
        'card_deduction': round(card_deduction(gross, credit_card, check_card, children), 1),
        'pension_room': round(room, 1),
        'pension_room_saving': round(tax - total_tax(pension_saving, irp + room), 1),
    }


# --- 국민연금과 은퇴 ---
def _nps_factor(year):
    if year >= 2026: return NPS_NEW_FACTOR
    if year >= 2008: return 1.5 - .015 * (year - 2008)
    return 1.8 if year >= 1999 else 2.4

def pension_start_age(birth_year):
    if birth_year <= 1956: return 61
    if birth_year >= 1969: return 65
    return 62 + (birth_year - 1957) // 4

def estimate_national_pension(age, annual_income, career_years, this_year=None):
    """지금 소득으로 59세까지 낸다고 보고 월 국민연금(현재가치)을 어림한다. 10년 미만이면 0."""
    this_year = this_year or date.today().year
    past = min(career_years, max(0, age - 18))
    future = max(0, 60 - age) if annual_income else 0
    years = past + future
    if years < NPS_MIN_YEARS:
        return 0
    factors = [_nps_factor(this_year - 1 - i) for i in range(past)] + [_nps_factor(this_year + i) for i in range(future)]
    average_income = min(annual_income / 12, PENSION_MONTHLY_CAP)
    # 20년이면 기본연금액의 100%, 1년마다 5%씩 더하거나 뺀다.
    return round(sum(factors) / years * (NPS_A_VALUE + average_income) * .05 * years / 12, 1)

def plan_retirement(age, retire_age, end_age, monthly_cost, national_pension, financial_assets, monthly_saving,
                    annual_return, inflation, pension_age=65):
    """은퇴 자금을 현재 물가 기준으로 계산한다. annual_return과 inflation은 %."""
    real = (1 + annual_return / 100) / (1 + inflation / 100) - 1
    years_to_retire = max(0, retire_age - age)

    def shortage(at_age):
        return max(0, monthly_cost - (national_pension if at_age >= pension_age else 0)) * 12

    def project(saving):
        balance, path = financial_assets, []
        for a in range(age, end_age + 1):
            path.append({'age': a, 'balance': round(max(0, balance))})
            if a < retire_age:
                balance = balance * (1 + real) + saving * 12
            else:
                balance = (balance - shortage(a)) * (1 + real) if balance > shortage(a) else 0
        return path

    start = max(retire_age, age)
    needed = sum(shortage(a) / (1 + real) ** (a - start) for a in range(start, end_age + 1))
    path = project(monthly_saving)
    # 저축은 해마다 연말에 들어간다고 본다.
    growth = (1 + real) ** years_to_retire
    annuity = years_to_retire if abs(real) < 1e-9 else (growth - 1) / real
    ready = financial_assets * growth + monthly_saving * 12 * annuity
    gap = max(0, needed - ready)
    depleted = next((p['age'] for p in path if p['age'] > retire_age and p['balance'] == 0), None)
    return {
        'needed': round(needed), 'ready': round(ready), 'gap': round(gap),
        'ready_rate': 100 if needed <= 0 else round(min(100, max(0, ready / needed * 100)), 1),
        'extra_monthly': math.ceil(gap / annuity / 12) if gap and annuity else 0,
        'can_still_save': years_to_retire > 0,
        'monthly_gap': round(shortage(max(pension_age, retire_age)) / 12, 1),
        'depleted_age': depleted, 'path': path,
    }


# --- 대출 ---
def monthly_payment(principal, rate, months):
    """원리금균등상환의 월 납입액"""
    r = rate / 1200
    return principal / months if r == 0 else principal * r / (1 - (1 + r) ** -months)

def _pay_off(principal, rate, payment):
    """다 갚을 때까지의 개월 수와 총이자. 이자도 못 내면 None."""
    r, months, interest = rate / 1200, 0, 0
    while principal > 0.005:
        charge = principal * r
        if payment <= charge or months > 1200:
            return None
        interest += charge
        principal = principal + charge - payment
        months += 1
    return months, interest

def plan_loan(principal, rate, months, extra=0):
    payment = monthly_payment(principal, rate, months)
    base_interest = payment * months - principal
    result = {'payment': round(payment, 1), 'interest': round(base_interest, 1), 'months': months}
    if extra > 0:
        months_new, interest_new = _pay_off(principal, rate, payment + extra)
        result.update(new_months=months_new, saved_months=max(0, months - months_new),
                      saved_interest=round(max(0, base_interest - interest_new), 1))
    return result


# --- 지출 조정 ---
ADJUSTABLE = ('식비', '교통비', '기타')  # 평균보다 적게 써도 더 줄여 볼 수 있는 항목
FURTHER_CUT = 0.1

def plan_spending(needed, details):
    """매달 needed만큼 더 모으려면 어느 항목을 얼마나 줄일지 정한다.

    평균보다 많이 쓰는 항목에서 넘친 만큼 먼저 줄이고, 모자라면 조정하기 쉬운 항목을 10%까지 더 줄인다.
    """
    left, cuts = max(0, needed), {}
    for name, d in sorted(details.items(), key=lambda x: x[1]['average'] - x[1]['user']):
        cut = min(left, max(0, d['user'] - d['average']))
        cuts[name] = cut
        left -= cut
    room = {n: (details[n]['user'] - cuts[n]) * FURTHER_CUT for n in ADJUSTABLE if n in details}
    total_room = sum(room.values())
    if left > 0 and total_room > 0:
        share = min(1, left / total_room)
        for name, amount in room.items():
            cuts[name] += amount * share
        left -= total_room * share
    items = [{'name': n, 'now': details[n]['user'], 'cut': round(c), 'target': details[n]['user'] - round(c)}
             for n, c in sorted(cuts.items(), key=lambda x: -x[1]) if round(c) > 0]
    covered = sum(i['cut'] for i in items)
    return {'needed': round(needed), 'items': items, 'covered': covered, 'left': max(0, round(needed) - covered)}


# --- 자산 비중 바꿔 보기 ---
CLASSES = ('예금', '국내채권', '국내주식', '해외주식', '금')

def load_history():
    with open(ASSUMPTION_PATH, encoding='utf-8') as f:
        return json.load(f)

def portfolio_metrics(weights, returns, history):
    """비중(%)과 기대수익률(%)로 포트폴리오의 기대수익률과 변동성을 구한다."""
    total = sum(weights.values())
    if total <= 0:
        return {'return': 0, 'volatility': 0}
    w = {k: v / total for k, v in weights.items()}
    vol, corr = history['volatility'], history['correlation']
    variance = sum(w.get(a, 0) * w.get(b, 0) * vol[a] * vol[b] * corr[a][b] for a in CLASSES for b in CLASSES)
    return {'return': round(sum(w.get(k, 0) * returns[k] for k in CLASSES), 2), 'volatility': round(math.sqrt(max(0, variance)), 2)}

def shift_weight(weights, target, change):
    """target 비중을 change %p 바꾸고, 나머지는 지금 비율대로 나눠 합계 100%를 맞춘다."""
    total = sum(weights.values())
    now = {k: weights.get(k, 0) / total * 100 if total else 0 for k in CLASSES}
    new_target = min(100, max(0, now[target] + change))
    others = 100 - now[target]
    if others <= 0:  # 한 자산에만 있으면 줄인 만큼 예금으로 옮긴다.
        result = {k: 0 for k in CLASSES}
        result[target] = new_target
        result['예금' if target != '예금' else '국내채권'] += 100 - new_target
        return result
    return {k: new_target if k == target else now[k] * (100 - new_target) / others for k in CLASSES}

def grow(amount, monthly, annual_return, years):
    """매달 적립하며 복리로 굴린 금액"""
    r = (1 + annual_return / 100) ** (1 / 12) - 1
    n = years * 12
    return round(amount * (1 + r) ** n + monthly * (n if r == 0 else ((1 + r) ** n - 1) / r))
