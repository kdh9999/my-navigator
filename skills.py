import pandas as pd
from models import UserProfile
import os
from datetime import date

import numpy as np
import requests

import planning

# --- 파일 경로를 절대 경로로 참조 ---
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_FOLDER_PATH = os.path.join(BASE_DIR, 'data')


# --- Helper Function to categorize age ---
def _get_age_group(age):
    """나이를 CSV의 카테고리로 변환하는 도우미 함수"""
    if not age: return "(가구주 연령) 39세 이하"
    if age <= 29: return "(가구주 연령) 29세 이하"
    if 30 <= age <= 39: return "(가구주 연령) 30-39세"
    if 40 <= age <= 49: return "(가구주 연령) 40-49세"
    if 50 <= age <= 59: return "(가구주 연령) 50-59세"
    return "(가구주 연령) 60세 이상"

def _get_comparison_group(profile):
    """통계 비교 기준을 (CSV 특성 이름, 화면 이름)으로 돌려준다.

    통계는 가구 단위라서 가구원 수를 알면 같은 가구원 수의 평균과 비교한다.
    연령과 가구원 수를 함께 나눈 통계는 없으므로 둘 중 하나만 쓴다.
    """
    size = profile.household_size
    if size:
        name = '5인 이상' if size >= 5 else f'{size}인'
        return f'(가구원수) {name}', f'{name} 가구'
    group = _get_age_group(profile.age)
    return group, group.replace('(가구주 연령) ', '가구주 ') + ' 가구'

# 통계의 '기타지출'에 해당하는 입력 항목
OTHER_SPENDING = ('문화여가비', '의류미용비', '육아비', '반려동물비', '여행비', '취미여가비', '기타')

# --- NumPy 2.0 호환성을 위한 타입 변환 함수 ---
def convert_numpy_types(data):
    """재귀적으로 순회하며 numpy 타입을 파이썬 기본 타입으로 변환"""
    if isinstance(data, dict):
        return {k: convert_numpy_types(v) for k, v in data.items()}
    if isinstance(data, list):
        return [convert_numpy_types(i) for i in data]
    if isinstance(data, np.integer):
        return int(data)
    if isinstance(data, np.floating):
        return float(data)
    return data

# --- AI 리포트 코멘트 생성 함수 ---
def generate_ai_report_comment(analysis_type, context, api_key, tuning_id):
    """네이버 클로바X API를 호출하여 간결하고 핵심적인 리포트 코멘트를 생성합니다."""
    if not api_key or not tuning_id:
        return "AI 의견은 서버에 HyperCLOVA X API 키를 넣으면 나옵니다. 화면의 금액과 점수는 키 없이 계산한 값입니다."

    system_prompt = (
        "당신은 데이터 기반의 핵심만 전달하는 재무 분석 AI입니다. "
        "불필요한 미사여구와 인사말을 모두 제외하고, 주어진 데이터에 대한 핵심 분석과 구체적인 해결 방안만 제시하세요. "
        "모든 답변은 반드시 한글 공백 포함 400자 이내로 생성해야 합니다."
    )
    user_prompt = ""

    if analysis_type == 'spending':
        user_prompt = (
            f"## 문제\n"
            f"목표 달성을 위해 월 {context['additional_savings_needed']:,.0f}만원의 추가 저축이 필요함.\n\n"
            f"## 참고 데이터: 월 소비 현황\n"
            f"{context['spending_details_str']}\n\n"
            f"## 지시사항\n"
            f"위 문제를 해결하기 위한 '소비 개선 실행 계획'을 구체적인 행동 중심으로 2~3가지 제안하세요. "
            f"평균보다 지출이 많은 항목을 우선적으로 공략해야 합니다. (예: OOO 항목 월 X만원 절약, XX 대신 OO하기)"
        )
    elif analysis_type == 'assets':
        user_prompt = (
            f"## 분석 데이터\n"
            f"- 나의 목표: {context['timeline']}년 후 {context['target_amount']:,}만원\n"
            f"- 비교 대상: {context['future_age']}세 대한민국 가구 평균 순자산 약 {context['avg_future_net_assets']:,}만원\n\n"
            f"## 지시사항\n"
            f"사용자의 목표가 미래의 대한민국 평균 대비 어느 수준인지 객관적으로 평가하고, 이 목표가 갖는 의미를 간결하게 분석해주세요. "
            f"긍정적/부정적 평가와 함께, 이 목표를 달성하기 위한 가장 중요한 '핵심 전략' 1가지를 제시하세요."
        )
    elif analysis_type == 'spending_item':
        user_prompt = (
            f"## 분석 항목: {context['category']}\n"
            f"- 나의 지출: 월 {context['user_amount']:,}만원\n"
            f"- {context['basis']} 평균 지출: 월 {context['avg_amount']:,}만원\n\n"
            f"## 지시사항\n"
            f"'{context['category']}' 항목의 지출을 줄일 수 있는 구체적이고 실천 가능한 '액션 플랜' 2가지를 제안하세요. "
            f"상황을 분석하고, 단순히 '줄이세요'가 아닌 'OO 대신 XX하기' 또는 'OOO를 활용하여 월 X만원 절약하기'와 같이 현실적인 대안을 제시해야 합니다."
        )
    elif analysis_type == 'portfolio':
        user_prompt = (
            f"## 분석 데이터\n"
            f"- 진단된 투자 성향: {context['investor_profile']}\n"
            f"- 현재 포트폴리오: {context['current_portfolio']}\n"
            f"- 추천 포트폴리오: {context['recommended_portfolio']}\n\n"
            f"## 지시사항\n"
            f"'{context['investor_profile']}' 성향의 사용자를 위해, '현재 포트폴리오'를 '추천 포트폴리오'로 변경해야 하는 핵심 이유를 1~2문장으로 설명해주세요. "
            f"어떤 자산 비중을 어떻게 조정하여 {context['goal']}을 달성할 수 있는지 구체적으로 언급해야 합니다. (예: 안정적인 성장을 위해 예금 비중을 줄이고 우량주 비중을 늘려...) "
        )

    api_url = f"https://clovastudio.stream.ntruss.com/v2/tasks/{tuning_id}/chat-completions"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json; charset=utf-8"}
    messages = [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}]
    payload = {"messages": messages, "topP": 0.8, "topK": 0, "maxTokens": 256, "temperature": 0.6}

    try:
        response = requests.post(api_url, headers=headers, json=payload, timeout=10)
        response.raise_for_status()
        result_data = response.json()
        return result_data.get('result', {}).get('message', {}).get('content', 'AI 코멘트 생성에 실패했습니다.')
    except Exception as e:
        print(f"HyperCLOVA X API Error: {e}")
        return "AI 서버와 통신 중 오류가 발생했습니다. 잠시 후 다시 시도해주세요."

# --- get_user_data 함수 ---
def get_user_data(user_id):
    """DB에서 실제 사용자 데이터를 가져와 분석용 포맷으로 가공"""
    profile = UserProfile.query.filter_by(user_id=user_id).first()
    if not profile or not profile.asset_container:
        return None

    asset_db = profile.asset_container
    stock_total = round(sum(s.value for s in asset_db.stocks))
    fund_total = sum(f.value for f in asset_db.funds)
    loan_total = sum(l.principal_amount for l in asset_db.loans)
    
    savings = getattr(asset_db, 'savings_amount', 0)
    stocks = stock_total
    real_estate = getattr(asset_db, 'real_estate_value', 0)
    private_pension = getattr(asset_db, 'private_pension_value', 0)
    
    national_pension = 0
    if profile.annual_earn and profile.career_years:
        national_pension = round(profile.annual_earn * 0.09 * profile.career_years)

    total_assets = savings + stocks + fund_total + real_estate + private_pension + national_pension
    net_assets = total_assets - loan_total
    
    portfolio = {
        "예금": (savings / total_assets * 100) if total_assets > 0 else 0,
        "주식": (stocks / total_assets * 100) if total_assets > 0 else 0,
        "펀드": (fund_total / total_assets * 100) if total_assets > 0 else 0,
        "부동산": (real_estate / total_assets * 100) if total_assets > 0 else 0,
        "개인/퇴직연금": (private_pension / total_assets * 100) if total_assets > 0 else 0,
        "국민연금(예상)": (national_pension / total_assets * 100) if total_assets > 0 else 0,
    }
    portfolio = {k: v for k, v in portfolio.items() if v > 0.1}

    portfolio_details = {
        "예금": savings, "주식": stocks, "펀드": fund_total, "부동산": real_estate,
        "개인/퇴직연금": private_pension, "국민연금(예상)": national_pension
    }
    
    total_variable_expense = sum(e.amount for e in asset_db.variable_expenses)
    total_monthly_spending = asset_db.fixed_expense + total_variable_expense
    
    monthly_income = profile.net_monthly_income or ((profile.annual_earn / 12) if profile.annual_earn else 0)
    monthly_investment = monthly_income - total_monthly_spending if monthly_income > 0 else 0
    
    return {
        'profile': profile, 'asset_container': asset_db, 
        'portfolio': portfolio,
        'portfolio_details': portfolio_details,
        'total_assets': total_assets,
        'total_loans': loan_total, 
        'net_assets': net_assets,
        'monthly_income': monthly_income, 
        'total_monthly_spending': total_monthly_spending,
        'monthly_investment': monthly_investment if monthly_investment > 0 else 0,
        # 은퇴 자금으로 바로 쓸 수 있는 자산. 사는 집과 국민연금 예상액은 뺀다.
        'financial_assets': savings + stocks + fund_total + private_pension,
    }

def get_asset_classes(asset_container):
    """비중을 조정할 수 있는 금융자산을 자산군별 금액으로 나눈다. 종목 코드가 없는 주식은 국내주식으로 본다."""
    amounts = dict.fromkeys(planning.CLASSES, 0)
    amounts['예금'] = asset_container.savings_amount or 0
    for stock in asset_container.stocks:
        amounts['해외주식' if stock.is_overseas else '국내주식'] += stock.value
    for fund in asset_container.funds:
        amounts[fund.asset_class] += fund.value
    return amounts

# --- Dashboard용 분석 함수들 ---
def analyze_income_spending_ratio(user_data):
    if not user_data or user_data['monthly_income'] <= 0: return {'labels': ['정보없음'], 'values': [100], 'details': {}}
    spending_ratio = user_data['total_monthly_spending']
    investment_ratio = user_data['monthly_investment']
    if spending_ratio < 0: spending_ratio = 0
    if investment_ratio < 0: investment_ratio = 0
    details = {'소비': spending_ratio, '저축/투자': investment_ratio}
    return {'labels': ['소비', '저축/투자'], 'values': [spending_ratio, investment_ratio], 'details': details}

# 2024년 가계금융복지조사 전체 가구 평균(만원, 2023년 연간). 소득은 연령대별 자료가 이 저장소에 없어 전체 평균만 쓴다.
ALL_HOUSEHOLD_INCOME = 7185
ALL_HOUSEHOLD_SPENDING = 3166 + 1321  # 소비지출 + 비소비지출
AVERAGE_SAVINGS_RATE = (1 - ALL_HOUSEHOLD_SPENDING / ALL_HOUSEHOLD_INCOME) * 100

def _relative_score(mine, average):
    """평균과 같으면 50점, 두 배면 67점, 절반이면 33점이 되는 0~100점"""
    mine, average = max(0, mine), max(0, average)
    return round(mine / (mine + average) * 100) if mine + average > 0 else 50

def get_radar_chart_data(user_data, asset_comp, spending_comp):
    """[대시보드용] 다섯 항목을 평균 50점 기준의 점수로 바꾼다."""
    if 'error' in asset_comp or 'error' in spending_comp:
        return {'error': '평균 데이터 조회 중 오류가 발생했습니다.'}

    avg_assets, avg_loans = asset_comp['average_assets'], asset_comp['average_loans']
    my_debt = user_data['total_loans'] / user_data['total_assets'] * 100 if user_data['total_assets'] > 0 else (100 if user_data['total_loans'] else 0)
    avg_debt = avg_loans / avg_assets * 100 if avg_assets else 0
    income = user_data['monthly_income']
    my_saving = user_data['monthly_investment'] / income * 100 if income > 0 else 0
    my_spending, avg_spending = user_data['total_monthly_spending'], spending_comp['average_total']
    rows = [
        ('총자산', _relative_score(user_data['total_assets'], avg_assets), f"{user_data['total_assets']:,.0f}만원", f'{avg_assets:,.0f}만원'),
        ('순자산', _relative_score(user_data['net_assets'], avg_assets - avg_loans), f"{user_data['net_assets']:,.0f}만원", f'{avg_assets - avg_loans:,.0f}만원'),
        ('저축률', _relative_score(my_saving, AVERAGE_SAVINGS_RATE), f'{my_saving:.1f}%', f'{AVERAGE_SAVINGS_RATE:.1f}% (전체 가구)'),
        # 부채와 소비는 적을수록 점수가 높다.
        ('부채 건전성', _relative_score(avg_debt, my_debt), f'부채비율 {my_debt:.1f}%', f'부채비율 {avg_debt:.1f}%'),
        ('소비 건전성', _relative_score(avg_spending, my_spending), f'월 {my_spending:,.0f}만원', f'월 {avg_spending:,.0f}만원'),
    ]
    return {'labels': [r[0] for r in rows], 'user_data': [r[1] for r in rows], 'avg_data': [50] * len(rows),
            'user_text': [r[2] for r in rows], 'avg_text': [r[3] for r in rows]}

def compare_spending(user_profile, user_assets):
    """[대시보드용] 사용자의 소비를 연령대별 평균과 비교합니다."""
    try:
        path1 = os.path.join(DATA_FOLDER_PATH, '소비지출1.csv')
        path2 = os.path.join(DATA_FOLDER_PATH, '소비지출2.csv')
        df1 = pd.read_csv(path1, encoding='cp949', header=[0, 1])
        df1.columns = ['특성', '항목', '평균', '중앙값']
        df1['평균'] = pd.to_numeric(df1['평균'], errors='coerce').fillna(0)
        df2 = pd.read_csv(path2, encoding='cp949', header=[0, 1])
        df2.columns = ['특성', '항목', '평균', '중앙값']
        df2['평균'] = pd.to_numeric(df2['평균'], errors='coerce').fillna(0)
        group, basis = _get_comparison_group(user_profile)
        avg_data1 = df1[df1['특성'] == group]
        avg_data2 = df2[df2['특성'] == group]
        user_total_spending = user_assets.fixed_expense + sum(v.amount for v in user_assets.variable_expenses)
        comparison = {}
        categories_to_compare = {
            '식비': ['식료품', avg_data1], '주거비': ['주거비', avg_data1], '교육비': ['교육비', avg_data1],
            '의료비': ['의료비', avg_data1], '교통비': ['교통비', avg_data1],
            '금융비용': ['이자비용', avg_data2], '기타': ['기타지출', avg_data1]
        }
        for user_cat, (csv_cat, df) in categories_to_compare.items():
            source = OTHER_SPENDING if user_cat == '기타' else (user_cat,)
            user_amount = sum(e.amount for e in user_assets.variable_expenses if e.category.value in source)
            avg_row = df[df['항목'] == csv_cat]
            avg_amount = avg_row['평균'].iloc[0] / 12 if not avg_row.empty else 0
            comparison[user_cat] = {'user': round(user_amount), 'average': round(avg_amount), 'diff': round(user_amount - avg_amount)}
        avg_total_row1 = avg_data1[avg_data1['항목'] == '소비지출']
        avg_total1 = avg_total_row1['평균'].iloc[0] / 12 if not avg_total_row1.empty else 0
        avg_total_row2 = avg_data2[avg_data2['항목'] == '비소비지출']
        avg_total2 = avg_total_row2['평균'].iloc[0] / 12 if not avg_total_row2.empty else 0
        total_average = avg_total1 + avg_total2
        return {'user_total': round(user_total_spending), 'average_total': round(total_average), 'basis': basis, 'details': comparison}
    except (FileNotFoundError, IndexError) as e:
        return {"error": f"소비 데이터 분석 중 오류 발생: {e}"}

def compare_assets(user_id):
    """[대시보드용] 사용자의 자산을 연령대별 평균과 비교합니다."""
    try:
        user_data = get_user_data(user_id)
        if not user_data: return {"error": "사용자 자산 정보를 찾을 수 없습니다."}
        asset_file_path = os.path.join(DATA_FOLDER_PATH, '2024_가구특성별_자산·부채.csv')
        df = pd.read_csv(asset_file_path, encoding='cp949', header=[0, 1])
        df.columns = ['특성', '항목', '평균', '중앙값', '보유비율']
        df['평균'] = pd.to_numeric(df['평균'], errors='coerce').fillna(0)
        group, basis = _get_comparison_group(user_data['profile'])
        avg_assets_row = df[(df['특성'] == group) & (df['항목'] == '자산')]
        avg_assets = avg_assets_row['평균'].iloc[0] if not avg_assets_row.empty else 0
        avg_loans_row = df[(df['특성'] == group) & (df['항목'] == '부채')]
        avg_loans = avg_loans_row['평균'].iloc[0] if not avg_loans_row.empty else 0
        return {
            'basis': basis,
            'user_assets': round(user_data['total_assets']), 'average_assets': round(avg_assets),
            'user_loans': round(user_data['total_loans']), 'average_loans': round(avg_loans)
        }
    except (FileNotFoundError, IndexError) as e:
        return {"error": f"자산 데이터 분석 중 오류 발생: {e}"}

def analyze_financial_health(user_id):
    """[대시보드용] 사용자의 순자산, 소득 분위 등을 분석하여 재정 건전성 점검"""
    try:
        user_data = get_user_data(user_id)
        if not user_data: return {"error": "사용자 정보를 찾을 수 없습니다."}
        asset_file_path = os.path.join(DATA_FOLDER_PATH, '2024_가구특성별_자산·부채.csv')
        df = pd.read_csv(asset_file_path, encoding='cp949', header=[0, 1])
        df.columns = ['특성', '항목', '평균', '중앙값', '보유비율']
        df['평균'] = pd.to_numeric(df['평균'], errors='coerce').fillna(0)
        net_asset_quintiles = {'1분위': 8000, '2분위': 20000, '3분위': 40000, '4분위': 70000, '5분위': float('inf')}
        user_net_assets = user_data['net_assets']
        user_quintile = ''
        for q, boundary in net_asset_quintiles.items():
            if user_net_assets <= boundary:
                user_quintile = q; break
        debt_to_asset_ratio = (user_data['total_loans'] / user_data['total_assets'] * 100) if user_data['total_assets'] > 0 else 0
        suggestion = ""
        if debt_to_asset_ratio > 50: suggestion = f"총자산 대비 부채 비율이 {debt_to_asset_ratio:.1f}%로 다소 높은 편입니다. 추가적인 투자보다는 부채 상환 계획을 우선적으로 고려해보시는 것을 권장합니다."
        elif user_data['monthly_investment'] > user_data['monthly_income'] * 0.5: suggestion = "월 소득 대비 저축 및 투자 가능 금액이 매우 양호합니다. 비상자금 6개월분을 먼저 채우고, 남는 금액은 목표 기간에 맞춰 나눠 보세요."
        else: suggestion = "안정적인 재무 상태를 유지하고 계십니다. 현재 포트폴리오를 유지하며 꾸준히 자산을 관리하는 것이 좋겠습니다."
        return {"net_assets": round(user_net_assets), "quintile": user_quintile, "debt_to_asset_ratio": round(debt_to_asset_ratio, 2), "suggestion": suggestion}
    except (FileNotFoundError, IndexError) as e:
         return {"error": f"재정 건전성 분석 중 오류 발생: {e}"}

# --- Report용 분석 함수들 ---

# ✅ [복원] /report 경로에서 필요한 함수
def analyze_spending_for_report(user_id, target_amount, timeline):
    """[리포트용] 소비를 통계와 비교하고, 목표에 필요한 지출 조정안을 계산합니다."""
    user_data = get_user_data(user_id)
    if not user_data: return {"error": "사용자 데이터를 찾을 수 없습니다."}

    try:
        path1 = os.path.join(DATA_FOLDER_PATH, '소비지출1.csv')
        df1 = pd.read_csv(path1, encoding='cp949', header=[0, 1])
        df1.columns = ['특성', '항목', '평균', '중앙값']
        df1['평균'] = pd.to_numeric(df1['평균'], errors='coerce').fillna(0) / 12
        group, basis = _get_comparison_group(user_data['profile'])
        avg_data = df1[df1['특성'] == group]
        user_spending = {e.category.value: e.amount for e in user_data['asset_container'].variable_expenses}
        category_map = {'식료품': '식비', '주거비': '주거비', '교육비': '교육비', '의료비': '의료비', '교통비': '교통비', '기타지출': '기타'}
        csv_categories = list(category_map.keys())
        
        chart_data = {'labels': [], 'user_data': [], 'avg_data': []}
        details = {}
        spending_details_list = []

        for csv_cat in csv_categories:
            db_cat = category_map[csv_cat]
            source = OTHER_SPENDING if db_cat == '기타' else (db_cat,)
            user_val = sum(user_spending.get(c, 0) for c in source)
            avg_row = avg_data[avg_data['항목'] == csv_cat]
            avg_val = avg_row['평균'].iloc[0] if not avg_row.empty else 0

            chart_data['labels'].append(csv_cat)
            chart_data['user_data'].append(user_val)
            chart_data['avg_data'].append(avg_val)
            details[csv_cat] = {'user': user_val, 'average': avg_val}
            spending_details_list.append(f"- {csv_cat}: 나의 지출 {user_val:,.0f}만원, 평균 지출 {avg_val:,.0f}만원")
        
        spending_details_str = "\n".join(spending_details_list)

        required_monthly_investment = (target_amount - user_data['net_assets']) / (timeline * 12) if timeline > 0 else 0
        additional_savings_needed = required_monthly_investment - user_data['monthly_investment']
        if additional_savings_needed < 0: additional_savings_needed = 0

        plan_details = {category_map[k]: v for k, v in details.items()}
        plan = planning.plan_spending(additional_savings_needed, plan_details)
        plan.update(required=round(max(0, required_monthly_investment)), saving=round(user_data['monthly_investment']))

        ai_context = {"additional_savings_needed": additional_savings_needed, "spending_details_str": spending_details_str}
        return convert_numpy_types({"chart_data": chart_data, "details": details, "basis": basis, "plan": plan, "ai_context": ai_context})

    except Exception as e:
        return {"error": f"리포트용 소비 데이터 분석 중 오류: {e}"}

# ✅ [복원] /report 경로에서 필요한 함수
def analyze_assets_for_report(user_id, target_amount, timeline):
    """[리포트용] 사용자의 미래 목표 자산을 대한민국 평균과 비교합니다."""
    user_data = get_user_data(user_id)
    if not user_data or not user_data['profile']: return {"error": "사용자 데이터를 찾을 수 없습니다."}

    try:
        asset_path = os.path.join(DATA_FOLDER_PATH, '2024_가구특성별_자산·부채.csv')
        df_asset = pd.read_csv(asset_path, encoding='cp949', header=[0, 1])
        df_asset.columns = ['특성', '항목', '평균', '중앙값', '보유비율']
        df_asset['평균'] = pd.to_numeric(df_asset['평균'], errors='coerce').fillna(0)

        future_age = user_data['profile'].age + timeline
        future_age_group = _get_age_group(future_age)
        avg_asset_data = df_asset[df_asset['특성'] == future_age_group]
        
        avg_future_net_assets = 0
        if not avg_asset_data.empty:
            avg_assets = avg_asset_data[avg_asset_data['항목'] == '자산']['평균'].iloc[0]
            avg_loans = avg_asset_data[avg_asset_data['항목'] == '부채']['평균'].iloc[0]
            avg_future_net_assets = avg_assets - avg_loans

        ai_context = {"timeline": timeline, "target_amount": target_amount, "future_age": future_age, "avg_future_net_assets": avg_future_net_assets}
        chart_labels = [f"나의 {timeline}년 후 목표", f"{future_age}세 평균 순자산", "나의 현재 순자산"]
        chart_data_values = [target_amount, avg_future_net_assets, user_data['net_assets']]

        return convert_numpy_types({
            "comparison_chart": {"labels": chart_labels, "data": chart_data_values},
            "ai_context": ai_context,
        })
    except Exception as e:
        return {"error": f"리포트용 자산 데이터 분석 중 오류: {e}"}

def analyze_spending_item_for_report(user_id, category, api_key, tuning_id):
    """[NEW] 특정 소비 항목에 대한 분석 및 AI 코멘트 생성"""
    user_data = get_user_data(user_id)
    if not user_data:
        return {"error": "사용자 데이터를 찾을 수 없습니다."}

    try:
        spending_comparison = compare_spending(user_data['profile'], user_data['asset_container'])
        if 'error' in spending_comparison:
            return spending_comparison

        category_map = {
            '식료품': '식비', '주거비': '주거비', '교육비': '교육비', 
            '의료비': '의료비', '교통비': '교통비', '기타지출': '기타'
        }
        internal_category_name = category_map.get(category, category)
        
        item_data = spending_comparison['details'].get(internal_category_name)
        if not item_data:
            category_map_reverse = {v: k for k, v in category_map.items()}
            csv_cat_name = category_map_reverse.get(category, category)
            item_data = spending_comparison['details'].get(csv_cat_name)
            if not item_data:
                return {"error": f"'{category}' 항목에 대한 데이터를 찾을 수 없습니다."}

        user_amount = item_data['user']
        avg_amount = item_data['average']

        ai_context = {
            "category": category,
            "user_amount": user_amount,
            "avg_amount": avg_amount,
            "basis": spending_comparison['basis']
        }
        
        diff = user_amount - avg_amount
        summary = f"월 {user_amount:,}만원으로 {spending_comparison['basis']} 평균({avg_amount:,}만원)"
        if diff > 0:
            summary += f"보다 {diff:,}만원 많습니다. 평균까지 줄이면 1년에 {diff * 12:,}만원을 더 모을 수 있습니다."
        else:
            summary += f"보다 {-diff:,}만원 적습니다." if diff else "과 같습니다."
        if api_key and tuning_id:
            summary += "\n\n" + generate_ai_report_comment('spending_item', ai_context, api_key, tuning_id)

        return {"suggestion": summary}

    except Exception as e:
        return {"error": f"'{category}' 항목 분석 중 오류 발생: {e}"}

def analyze_financial_health_score(user_id):
    """
    [NEW] 재무 건전성 점수를 보수적인 기준으로 산출합니다.
    """
    user_data = get_user_data(user_id)
    if not user_data:
        return {"error": "사용자 데이터를 찾을 수 없습니다."}

    liquidity_ratio = 0
    if user_data['total_monthly_spending'] > 0:
        savings = user_data['asset_container'].savings_amount
        liquidity_ratio = savings / user_data['total_monthly_spending']
    
    liquidity_score = round(min(30, (liquidity_ratio / 6) * 30))

    debt_ratio = 100
    if user_data['total_assets'] > 0:
        debt_ratio = (user_data['total_loans'] / user_data['total_assets']) * 100
    
    if debt_ratio <= 20:
        solvency_score = 30
    elif debt_ratio >= 60:
        solvency_score = 0
    else:
        solvency_score = round(30 * (1 - (debt_ratio - 20) / (60 - 20)))

    savings_rate = 0
    if user_data['monthly_income'] > 0:
        savings_rate = (user_data['monthly_investment'] / user_data['monthly_income']) * 100
        
    if savings_rate >= 50:
        growth_score = 40
    elif savings_rate <= 10:
        growth_score = 0
    else:
        growth_score = round(40 * (savings_rate - 10) / (50 - 10))

    total_score = liquidity_score + solvency_score + growth_score

    return {
        "score": total_score,
        "details": {
            "liquidity": {
                "label": "유동성 (비상자금)", "value": f"{liquidity_ratio:.1f} 개월",
                "score": liquidity_score, "max_score": 30, "criteria": "예적금 / 월 소비액 (6개월 이상 권장)"
            },
            "solvency": {
                "label": "안정성 (부채비율)", "value": f"{debt_ratio:.1f} %",
                "score": solvency_score, "max_score": 30, "criteria": "총부채 / 총자산 (40% 미만 권장)"
            },
            "growth": {
                "label": "성장성 (저축률)", "value": f"{savings_rate:.1f} %",
                "score": growth_score, "max_score": 40, "criteria": "월 저축·투자액 / 월 소득 (30% 이상 권장)"
            }
        }
    }


# --- Report2용 고도화된 분석 함수들 ---
def build_portfolio_context(user_id):
    """[Report2용] 포트폴리오 조정 의견을 AI에 물을 때 넘길 값"""
    investor_profile_data = analyze_investor_profile(user_id)
    profile_name = investor_profile_data.get('name', '알 수 없음')
    current_portfolio_str = ", ".join([f"{k}: {v:.1f}%" for k, v in investor_profile_data.get('current_portfolio', {}).items()])
    recommended_portfolio_str = ", ".join([f"{k}: {v}%" for k, v in investor_profile_data.get('portfolio', {}).items()])
    
    goal = ""
    if '안정' in profile_name:
        goal = "안정적인 자산 보존"
    elif '중립' in profile_name:
        goal = "안정성과 수익성의 균형"
    else:
        goal = "적극적인 자산 증식"

    return {
        "investor_profile": profile_name,
        "current_portfolio": current_portfolio_str,
        "recommended_portfolio": recommended_portfolio_str,
        "goal": goal
    }

def fetch_economic_data():
    """시뮬레이션 기본 가정. 사용자가 화면에서 바꿀 수 있다."""
    return {
        'base_rate': 0.035, 'inflation_rate': 0.02, 
        'expected_stock_return': 0.08, 'bond_return': 0.04,
        'real_estate_return': 0.04, 'pension_return': 0.06
    }

DEFAULT_RETIRE_AGE = 65
DEFAULT_PENSION_INCOME = 2000  # 은퇴 설계를 저장하지 않았을 때 쓰는 연간 연금 수입(만원)

def simulate_future_assets_advanced(user_id, years=30, return_shift=0, inflation=None):
    """지금 구성과 저축을 유지할 때의 순자산. return_shift는 수익률 가정을 더하거나 빼는 값(0.02 = 2%p)."""
    user_data = get_user_data(user_id)
    if not user_data: return {"error": "User data not found"}

    eco_data = fetch_economic_data()
    inflation_rate = eco_data['inflation_rate'] if inflation is None else inflation
    income_growth_rate = {'20s': 0.07, '30s': 0.05, '40s': 0.03, '50s': 0.01, '60s+': -0.02}
    profile = user_data['profile']
    plan = (profile.plan_inputs or {}).get('retirement', {})
    retire_age = plan.get('retire_age', DEFAULT_RETIRE_AGE)
    pension_income = plan['national_pension'] * 12 if 'national_pension' in plan else DEFAULT_PENSION_INCOME
    pension_age = planning.pension_start_age(date.today().year - profile.age)
    age = profile.age
    annual_income = user_data['monthly_income'] * 12
    monthly_spending = user_data['total_monthly_spending']

    portfolio = user_data['portfolio']
    rates = {'예금': eco_data['base_rate'], '주식': eco_data['expected_stock_return'], '펀드': eco_data['expected_stock_return'],
             '부동산': eco_data['real_estate_return'], '개인/퇴직연금': eco_data['pension_return']}
    expected_return = sum(portfolio.get(k, 0) / 100 * max(0, r + return_shift) for k, r in rates.items())

    assets, events = [], []
    net_assets = user_data['net_assets']
    for i in range(years + 1):
        current_age = age + i
        assets.append(round(net_assets))
        if i == 0: events.append({'year': i, 'age': current_age, 'label': '현재', 'value': net_assets})
        if current_age == 45: events.append({'year': i, 'age': current_age, 'label': '소득 정점기', 'value': net_assets})
        if current_age == retire_age: events.append({'year': i, 'age': current_age, 'label': '은퇴', 'value': net_assets})
        if current_age < retire_age:
            income = annual_income
            age_group = f"{max(20, current_age // 10 * 10)}s" if current_age < 60 else "60s+"
            annual_income *= 1 + income_growth_rate[age_group]
        else:
            # 국민연금은 물가에 맞춰 오른다.
            income = pension_income * (1 + inflation_rate) ** i if current_age >= pension_age else 0
        # 지출이 소득보다 많은 해(주로 은퇴 후)에는 모아 둔 자산이 줄어든다.
        net_assets += income - monthly_spending * 12
        monthly_spending *= 1 + inflation_rate
        if net_assets > 0:
            net_assets *= 1 + expected_return
    return {'labels': [f"{age+i}세" for i in range(years + 1)], 'assets': assets, 'events': events,
            'expected_return': round(expected_return * 100, 1), 'inflation': round(inflation_rate * 100, 1)}

def analyze_investor_profile(user_id):
    user_data = get_user_data(user_id)
    if not user_data: return {"error": "User data not found"}
    age = user_data['profile'].age
    debt_ratio = (user_data['total_loans'] / user_data['total_assets'] * 100) if user_data['total_assets'] > 0 else 0
    investment_ratio = (user_data['monthly_investment'] / user_data['monthly_income'] * 100) if user_data['monthly_income'] > 0 else 0
    score = 0
    if age < 30: score += 30
    elif age < 40: score += 20
    elif age < 50: score += 10
    if debt_ratio < 20: score += 20
    elif debt_ratio < 40: score += 10
    if investment_ratio > 40: score += 30
    elif investment_ratio > 20: score += 15
    
    based_on = '나이, 부채비율, 저축률'
    if user_data['profile'].risk_score is not None:
        # 감당할 여력(재무 상태)과 감수할 의사(문답) 중 낮은 쪽을 따른다. 재무 상태 점수는 80점이 최고라 100점으로 늘린다.
        score = min(round(score / 80 * 100), user_data['profile'].risk_score)
        based_on = '재무 상태와 투자 성향 문답'

    current_portfolio = user_data['portfolio']

    profiles = {
        '안정형': {'min': 0, 'desc': '원금 손실 위험을 최소화하고 국채, 예금 등 확실한 수익을 추구합니다.', 'portfolio': {'예금': 40, '국내채권': 40, '안정배당주': 10, '부동산(리츠)': 10}},
        '안정추구형': {'min': 20, 'desc': '낮은 위험 내에서 안정적인 수익률을 목표로 하며, 채권과 우량주에 분산 투자합니다.', 'portfolio': {'예금': 30, '국내채권': 30, '가치주': 25, '해외주식': 15}},
        '위험중립형': {'min': 40, 'desc': '위험과 기대수익의 균형을 맞추며, 주식과 채권, 대체 투자를 혼합합니다.', 'portfolio': {'예금': 15, '국내채권': 15, '성장주': 40, '해외주식': 20, '대체투자': 10}},
        '적극투자형': {'min': 60, 'desc': '손실 위험을 감수하고 높은 자본 수익을 추구하며, 성장주와 해외 주식 비중을 늘립니다.', 'portfolio': {'예금': 5, '성장주': 50, '해외주식': 30, '대체투자': 15}},
        '공격투자형': {'min': 80, 'desc': '고위험/고수익을 목표로 기술주, 신흥국 등 변동성이 큰 자산에 집중 투자합니다.', 'portfolio': {'성장주': 40, '해외주식': 40, '대체투자': 20}},
        '초고위험 투자형': {'min': 100, 'desc': '최고의 수익을 위해 극심한 위험도 감수하며, 파생상품 등 초고위험 자산에 투자합니다.', 'portfolio': {'해외주식': 50, '대체투자': 50}}
    }
    for name, data in profiles.items():
        if score >= data['min']:
            user_profile = {'name': name, 'description': data['desc'], 'portfolio': data['portfolio']}
    user_profile.update(current_portfolio=current_portfolio, score=score, based_on=based_on)
    return user_profile
