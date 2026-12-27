from flask import Flask, request, jsonify, render_template, redirect, url_for, session, flash, g
from models import (db, Users, UserProfile, UserAssets, Stock, Fund, Loan, VariableExpense, ExpenseCategoryEnum,
                    ChatMessage, Goal, AssetSnapshot)
import assistant
import crypto
import importer
import market
import planning
import products
import skills
import functools
from itertools import zip_longest
import math
import re
import requests
import os
import secrets
from datetime import date, datetime, timedelta, timezone
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env'))

app = Flask(__name__)
# SECRET_KEY가 없으면 실행할 때마다 임시 키를 만든다. 이 경우 서버를 다시 켜면 로그인이 풀린다.
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY') or secrets.token_hex(32)
app.config['SQLALCHEMY_DATABASE_URI'] = os.environ.get('DATABASE_URL') or 'sqlite:///mynavigator.db'
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['MAX_CONTENT_LENGTH'] = 5 * 1024 * 1024
app.json.sort_keys = False  # 그래프 항목이 계산한 순서대로 나오게 한다
db.init_app(app)
crypto.init_key(os.path.join(app.instance_path, 'data.key'), os.environ.get('DATA_KEY'))

def init_db():
    """테이블을 만들고, 예전 버전 DB에는 새로 생긴 컬럼을 더한 뒤 평문으로 남은 값을 암호화한다."""
    db.create_all()
    inspector = inspect(db.engine)
    quote = db.engine.dialect.identifier_preparer.quote
    for table in db.metadata.sorted_tables:
        existing = {c['name'] for c in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name not in existing:
                kind = column.type.compile(db.engine.dialect)
                db.session.execute(text(f'ALTER TABLE {quote(table.name)} ADD COLUMN {quote(column.name)} {kind}'))
        for column in table.columns:
            if not isinstance(column.type, crypto.Encrypted):
                continue
            name = quote(column.name)
            plain = db.session.execute(text(
                f"SELECT id, {name} FROM {quote(table.name)} WHERE {name} IS NOT NULL AND {name} NOT LIKE '{crypto.PREFIX}%'")).all()
            for row_id, value in plain:
                db.session.execute(text(f'UPDATE {quote(table.name)} SET {name} = :value WHERE id = :id'),
                                   {'value': crypto.encrypt(value), 'id': row_id})
    db.session.commit()

with app.app_context():
    init_db()

class InvalidInput(ValueError):
    """사용자에게 그대로 보여 줄 수 있는 입력 오류"""

def parse_number(value, label, cast=int, minimum=0):
    """폼 입력을 숫자로 바꾼다. 빈 값은 0으로 본다."""
    try:
        number = cast(value or 0)
        in_range = minimum <= number <= 10**12
    except (TypeError, ValueError, OverflowError):
        raise InvalidInput(f'{label}은(는) 숫자로 입력해주세요.')
    if not in_range:
        raise InvalidInput(f'{label} 값을 다시 확인해주세요.')
    return number

def parse_goal(message):
    """문장에서 목표 기간(년)과 금액(만원)을 찾는다. 없으면 None."""
    year_match = re.search(r'(\d+)\s*년', message)
    timeline = int(year_match.group(1)) if year_match else None

    amount = None
    number = r'(\d[\d,]*(?:\.\d+)?)'
    eok = re.search(number + r'\s*억', message)
    rest = message[eok.end():] if eok else message
    # '1억 5천만원'처럼 억 바로 뒤에 붙은 금액만 더한다.
    prefix = r'^\s*' if eok else ''
    man = re.search(prefix + number + r'\s*(천만|백만|천|만)', rest)
    if eok or man:
        total = 0
        if eok:
            total += float(eok.group(1).replace(',', '')) * 10000
        if man:
            unit = {'천만': 1000, '천': 1000, '백만': 100, '만': 1}[man.group(2)]
            total += float(man.group(1).replace(',', '')) * unit
        amount = round(total)
    return timeline or None, amount or None

def parse_ticker(value):
    """종목 코드를 확인한다. 비워 두면 None."""
    if not (value or '').strip():
        return None
    ticker = market.normalize_ticker(value)
    if ticker is None:
        raise InvalidInput(f'종목 코드 "{value[:20]}"을(를) 다시 확인해주세요. 예: 005930, AAPL')
    return ticker

def parse_asset_class(value):
    if value not in planning.CLASSES:
        raise InvalidInput('펀드 종류를 다시 선택해주세요.')
    return value

def parse_fields(data, fields):
    """{이름: (화면 이름, 최솟값, 최댓값)} 규칙으로 입력을 실수로 바꾼다."""
    values = {}
    for name, (label, low, high) in fields.items():
        number = parse_number(data.get(name), label, cast=float, minimum=low)
        if number > high:
            raise InvalidInput(f'{label} 값을 다시 확인해주세요.')
        values[name] = int(number) if number.is_integer() else number
    return values

def record_snapshot():
    """오늘의 자산을 기록한다. 같은 날 다시 부르면 덮어쓴다."""
    data = skills.get_user_data(g.user.id)
    if data is None:
        return
    today = date.today()
    snapshot = AssetSnapshot.query.filter_by(user_id=g.user.id, day=today).first()
    if snapshot is None:
        snapshot = AssetSnapshot(user_id=g.user.id, day=today)
        db.session.add(snapshot)
    snapshot.total_assets, snapshot.total_loans = data['total_assets'], data['total_loans']
    try:
        db.session.commit()
    except IntegrityError:  # 두 화면이 동시에 오늘 기록을 만든 경우
        db.session.rollback()

def goal_progress(goal, user_data):
    """목표 진행률과 남은 기간. 시작할 때의 순자산에서 목표까지 온 거리로 계산한다."""
    now, start = user_data['net_assets'], goal.start_net_assets
    distance = goal.amount - start
    rate = 100 if now >= goal.amount else max(0, (now - start) / distance * 100) if distance > 0 else 0
    passed = (date.today() - goal.created_on).days / 365.25
    months_left = max(0, math.ceil((goal.years - passed) * 12))
    remaining = max(0, goal.amount - now)
    required = remaining / months_left if months_left else 0
    return {'id': goal.id, 'name': goal.name, 'amount': goal.amount, 'years': goal.years, 'rate': round(rate, 1),
            'expected': round(min(100, passed / goal.years * 100), 1), 'remaining': round(remaining), 'months_left': months_left,
            'required': round(required), 'on_track': user_data['monthly_investment'] >= required,
            'created_on': goal.created_on.isoformat()}

def call_clova(messages, user_id, temperature):
    """HyperCLOVA X에 답변을 요청한다. 실패하면 requests 예외를 그대로 올린다."""
    response = requests.post(
        f"https://clovastudio.stream.ntruss.com/v2/tasks/{TUNING_JOB_ID}/chat-completions",
        headers={"Authorization": f"Bearer {CLOVA_STUDIO_TEST_API_KEY}", "Content-Type": "application/json; charset=utf-8"},
        json={"messages": messages, "topP": 0.8, "topK": 0, "maxTokens": 1024,
              "temperature": temperature, "userId": str(user_id)},
        timeout=AI_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    return response.json().get('result', {}).get('message', {}).get('content')

# --- API 키 및 튜닝 ID 로드 (환경 변수 또는 .env) ---
CLOVA_STUDIO_TEST_API_KEY = os.environ.get("CLOVA_STUDIO_TEST_API_KEY")
TUNING_JOB_ID = os.environ.get("TUNING_JOB_ID")

if not CLOVA_STUDIO_TEST_API_KEY or not TUNING_JOB_ID:
    print("안내: CLOVA_STUDIO_TEST_API_KEY 또는 TUNING_JOB_ID가 없어 AI 답변 대신 계산 결과로 답합니다.")

# 금융감독원 금융상품한눈에 인증키. 없으면 예적금 금리 비교만 쉰다.
FINLIFE_API_KEY = os.environ.get("FINLIFE_API_KEY")

AI_TIMEOUT_SECONDS = 30
SIMULATION_STEP_YEARS = 5
CHAT_SHOW_LIMIT = 40  # 챗봇 화면에 다시 보여 주는 메시지 수
PRICE_MAX_AGE = timedelta(minutes=15)
SNAPSHOT_LIMIT = 365  # 순자산 그래프에 쓰는 기록 수
CHAT_HISTORY_LIMIT = 10  # AI에 함께 보내는 지난 메시지 수

# --- Jinja2 커스텀 필터 ---
@app.template_filter('number_format')
def number_format_filter(value):
    if isinstance(value, (int, float)):
        return f"{value:,.0f}"
    return value

@app.template_filter('price')
def price_filter(value):
    """만원 단위 단가. 소수는 필요한 만큼만 보인다."""
    return f"{value:,.2f}".rstrip('0').rstrip('.')

# --- 사용자 인증 기능 ---
@app.before_request
def load_logged_in_user():
    user_id = session.get('user_id')
    if user_id is None:
        g.user = None
    else:
        g.user = db.session.get(Users, user_id)

def login_required(view):
    @functools.wraps(view)
    def wrapped_view(**kwargs):
        if g.user is None:
            return redirect(url_for('login'))
        return view(**kwargs)
    return wrapped_view

# --- 회원가입, 로그인, 로그아웃 라우트 ---
@app.route('/register', methods=('GET', 'POST'))
def register():
    if request.method == 'POST':
        username = request.form['username']; password = request.form['password']; error = None
        if not username: error = '사용자 이름이 필요합니다.'
        elif not password: error = '비밀번호가 필요합니다.'
        elif Users.query.filter_by(username=username).first() is not None:
            error = f'사용자 "{username}"은(는) 이미 존재합니다.'
        if error is None:
            new_user = Users(username=username); new_user.set_password(password)
            db.session.add(new_user); db.session.commit()
            return redirect(url_for('login'))
        flash(error)
    return render_template('register.html')

@app.route('/login', methods=('GET', 'POST'))
def login():
    if request.method == 'POST':
        username = request.form['username']; password = request.form['password']; error = None
        user = Users.query.filter_by(username=username).first()
        if user is None or not user.check_password(password):
            error = '사용자 이름 또는 비밀번호가 올바르지 않습니다.'
        if error is None:
            session.clear(); session['user_id'] = user.id
            return redirect(url_for('intro'))
        flash(error)
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))


# --- 핵심 서비스 라우트 ---
@app.route('/')
def intro():
    # 사용자가 로그인하지 않았으면 home.html을 보여줍니다.
    if g.user is None:
        return render_template('home.html')

    # 로그인한 사용자는 기존 로직에 따라 적절한 페이지로 안내합니다.
    if g.user.profile and g.user.profile.asset_container:
        return redirect(url_for('show_dashboard'))
    return redirect(url_for('form1'))

@app.route('/about')
def about():
    return render_template('about.html')

@app.route('/form1', methods=('GET', 'POST'))
@login_required
def form1():
    profile = g.user.profile or UserProfile(user_id=g.user.id)
    if request.method == 'POST':
        try:
            values = {
                'age': parse_number(request.form.get('age'), '나이', minimum=1),
                'annual_earn': parse_number(request.form.get('annual_earn'), '연수익'),
                'career_years': parse_number(request.form.get('career_years'), '경력'),
                'job_average': parse_number(request.form.get('job_average'), '평균 연봉'),
                'net_monthly_income': parse_number(request.form.get('net_monthly_income'), '월 실수령액', cast=float) or None,
                'household_size': parse_number(request.form.get('household_size'), '가구원 수') or None,
            }
            if values['age'] > 120:
                raise InvalidInput('나이 값을 다시 확인해주세요.')
        except InvalidInput as e:
            flash(str(e))
            return redirect(url_for('form1'))
        for name, value in values.items():
            setattr(profile, name, value)
        db.session.add(profile); db.session.commit()
        return redirect(url_for('form2'))
    return render_template('form1.html', profile=profile)

@app.route('/form2', methods=('GET', 'POST'))
@login_required
def form2():
    if g.user.profile is None:
        flash('기본 정보를 먼저 입력해주세요.')
        return redirect(url_for('form1'))
    asset_container = g.user.profile.asset_container
    if request.method == 'POST':
        form = request.form
        try:
            values = {
                'real_estate_value': parse_number(form.get('real_estate_value'), '부동산 총액'),
                'private_pension_value': parse_number(form.get('private_pension_value'), '연금 납입액'),
                'savings_amount': parse_number(form.get('savings_amount'), '예금/적금 총액'),
                'fixed_expense': parse_number(form.get('fixed_expense'), '월 고정 지출'),
            }
            stocks = [
                Stock(item_name=name, quantity=parse_number(qty, '주식 수량'), average_purchase_price=parse_number(price, '평균 매수가', cast=float),
                      ticker=parse_ticker(ticker))
                for name, qty, price, ticker in zip_longest(form.getlist('stock_item_name'), form.getlist('stock_quantity'),
                                                            form.getlist('stock_avg_price'), form.getlist('stock_ticker'))
                if name and qty and price
            ]
            funds = [
                Fund(fund_name=name, asset_class=parse_asset_class(kind), principal=parse_number(principal, '펀드 투자 원금'),
                     value=parse_number(value, '펀드 평가액'))
                for name, kind, principal, value in zip(form.getlist('fund_name'), form.getlist('fund_class'),
                                                        form.getlist('fund_principal'), form.getlist('fund_value'))
                if name and principal and value
            ]
            loans = [
                Loan(loan_name=name, principal_amount=parse_number(principal, '대출 원금'), interest_rate=parse_number(rate, '이자율', cast=float),
                     months_left=parse_number(months, '남은 기간') or None)
                for name, principal, rate, months in zip_longest(form.getlist('loan_name'), form.getlist('loan_principal'),
                                                                 form.getlist('loan_rate'), form.getlist('loan_months'))
                if name and principal and rate
            ]
            expenses = []
            for category in ExpenseCategoryEnum:
                amount = parse_number(form.get(f'expense_{category.name}'), category.value)
                if amount > 0:
                    expenses.append(VariableExpense(category=category, amount=amount))
        except InvalidInput as e:
            flash(str(e))
            return redirect(url_for('form2'))

        if asset_container is None:
            asset_container = UserAssets(profile=g.user.profile)
            db.session.add(asset_container)
        for name, value in values.items():
            setattr(asset_container, name, value)
        # delete-orphan 설정으로 이전 목록은 함께 지워진다.
        asset_container.stocks = stocks
        asset_container.funds = funds
        asset_container.loans = loans
        asset_container.variable_expenses = expenses
        market.update_stock_prices(stocks)
        db.session.commit()
        record_snapshot()
        return redirect(url_for('show_dashboard'))

    asset_container = asset_container or UserAssets()
    saved_expenses = {e.category.name: e.amount for e in asset_container.variable_expenses}
    return render_template('form2.html', assets=asset_container, expense_categories=ExpenseCategoryEnum, saved_expenses=saved_expenses,
                           fund_classes=planning.CLASSES)

@app.route('/dashboard')
@login_required
def show_dashboard():
    user_id = g.user.id
    user_data = skills.get_user_data(user_id)
    
    if not user_data:
        return redirect(url_for('form1'))
        
    record_snapshot()
    spending_comparison = skills.compare_spending(user_data['profile'], user_data['asset_container'])
    asset_comparison = skills.compare_assets(user_id)
    financial_health = skills.analyze_financial_health(user_id)
    income_ratio_data = skills.analyze_income_spending_ratio(user_data)
    radar_data = skills.get_radar_chart_data(user_data, asset_comparison, spending_comparison)
    
    return render_template('dashboard.html',
                           user_data=skills.convert_numpy_types(user_data),
                           spending_comparison=skills.convert_numpy_types(spending_comparison),
                           asset_comparison=skills.convert_numpy_types(asset_comparison),
                           financial_health=skills.convert_numpy_types(financial_health),
                           income_ratio_data=skills.convert_numpy_types(income_ratio_data),
                           radar_data=skills.convert_numpy_types(radar_data),
                           goals=[goal_progress(goal, user_data) for goal in g.user.goals],
                           snapshots=[{'day': s.day.isoformat(), 'net': round(s.total_assets - s.total_loans)}
                                      for s in g.user.snapshots[-SNAPSHOT_LIMIT:]],
                           loan_plans=[planning.plan_loan(l.principal_amount, l.interest_rate, l.months_left) if l.months_left else None
                                       for l in user_data['asset_container'].loans],
                           prices_stale=prices_are_stale(user_data['asset_container'].stocks),
                           priced_at=latest_price_time(user_data['asset_container'].stocks))

def prices_are_stale(stocks):
    limit = datetime.now(timezone.utc).replace(tzinfo=None) - PRICE_MAX_AGE
    return any(s.ticker and (s.priced_at is None or s.priced_at < limit) for s in stocks)

def latest_price_time(stocks):
    """가장 오래된 시세 시각을 한국 시간으로 보여 준다."""
    times = [s.priced_at for s in stocks if s.priced_at]
    return (min(times) + timedelta(hours=9)).strftime('%m월 %d일 %H:%M') if times else None

# --- 목표 ---
@app.route('/goals', methods=['POST'])
@login_required
def add_goal():
    user_data = skills.get_user_data(g.user.id)
    if user_data is None:
        flash('자산 정보를 먼저 입력해주세요.')
        return redirect(url_for('form1'))
    try:
        years = parse_number(request.form.get('years'), '기간', minimum=1)
        amount = parse_number(request.form.get('amount'), '목표 금액', minimum=1)
        if years > 100:
            raise InvalidInput('기간 값을 다시 확인해주세요.')
    except InvalidInput as e:
        flash(str(e))
        return redirect(url_for('show_dashboard') + '#goals')
    name = (request.form.get('name') or '').strip()[:40] or f'{years}년 안에 {amount:,}만원 모으기'
    db.session.add(Goal(user_id=g.user.id, name=name, amount=amount, years=years, start_net_assets=round(user_data['net_assets'])))
    db.session.commit()
    return redirect(url_for('show_dashboard') + '#goals')

@app.route('/goals/<int:goal_id>/delete', methods=['POST'])
@login_required
def delete_goal(goal_id):
    Goal.query.filter_by(id=goal_id, user_id=g.user.id).delete()
    db.session.commit()
    return redirect(url_for('show_dashboard') + '#goals')

# --- 시세 ---
@app.route('/api/market')
@login_required
def market_indices():
    return jsonify(market.get_indices())

@app.route('/api/prices/refresh', methods=['POST'])
@login_required
def refresh_prices():
    if not g.user.profile or not g.user.profile.asset_container:
        return jsonify({'updated': 0})
    updated = market.update_stock_prices(g.user.profile.asset_container.stocks)
    db.session.commit()
    if updated:
        record_snapshot()
    return jsonify({'updated': updated})

# --- 은퇴, 세금, 대출 설계 ---
RETIREMENT_FIELDS = {
    'retire_age': ('은퇴 나이', 30, 100), 'end_age': ('계획 나이', 31, 120), 'monthly_cost': ('노후 생활비', 0, 10**6),
    'national_pension': ('국민연금', 0, 10**4), 'monthly_saving': ('월 저축액', 0, 10**6),
    'annual_return': ('수익률', 0, 20), 'inflation': ('물가 상승률', 0, 20),
}
TAX_FIELDS = {
    'dependents': ('기본공제 인원', 1, 20), 'children': ('20세 이하 자녀 수', 0, 15), 'older_children': ('9세 이상 자녀 수', 0, 15),
    'pension_saving': ('연금저축 납입액', 0, 10**5), 'irp': ('IRP 납입액', 0, 10**5), 'rent': ('연간 월세', 0, 10**5),
    'credit_card': ('신용카드 사용액', 0, 10**6), 'check_card': ('체크카드 사용액', 0, 10**6),
}

def save_plan(name, values):
    profile = g.user.profile
    profile.plan_inputs = {**(profile.plan_inputs or {}), name: values}
    db.session.commit()

@app.route('/planner')
@login_required
def show_planner():
    user_data = skills.get_user_data(g.user.id)
    if user_data is None:
        flash('자산 정보를 먼저 입력해주세요.')
        return redirect(url_for('form1'))
    profile = user_data['profile']
    saved = profile.plan_inputs or {}
    retirement = {
        'retire_age': max(65, profile.age), 'end_age': max(90, profile.age + 5), 'monthly_cost': round(user_data['total_monthly_spending']),
        'national_pension': planning.estimate_national_pension(profile.age, profile.annual_earn or 0, profile.career_years or 0),
        'monthly_saving': round(user_data['monthly_investment']), 'annual_return': 4, 'inflation': 2, **saved.get('retirement', {}),
    }
    tax = {**dict.fromkeys(TAX_FIELDS, 0), 'dependents': 1, **saved.get('tax', {})}
    loans = [{'name': l.loan_name, 'principal': l.principal_amount, 'rate': l.interest_rate, 'months': l.months_left}
             for l in user_data['asset_container'].loans]
    return render_template('planner.html', profile=profile, user_data=user_data, retirement=retirement, tax=tax, loans=loans)

def plan_api(view):
    """자산을 입력한 사용자만 쓰게 하고, 입력 오류를 400으로 돌려준다."""
    @functools.wraps(view)
    def wrapped(**kwargs):
        user_data = skills.get_user_data(g.user.id) if g.user else None
        if user_data is None:
            return jsonify({'error': '로그인하고 자산 정보를 먼저 입력해주세요.'}), 403
        try:
            return jsonify(view(user_data, request.get_json(silent=True) or {}))
        except InvalidInput as e:
            return jsonify({'error': str(e)}), 400
    return wrapped

@app.route('/api/plan/retirement', methods=['POST'])
@plan_api
def retirement_api(user_data, data):
    values = parse_fields(data, RETIREMENT_FIELDS)
    for name in ('retire_age', 'end_age'):
        values[name] = int(values[name])
    age = user_data['profile'].age
    if values['end_age'] <= max(values['retire_age'], age):
        raise InvalidInput('계획 나이는 지금 나이와 은퇴 나이보다 많아야 합니다.')
    result = planning.plan_retirement(age=age, financial_assets=user_data['financial_assets'],
                                      pension_age=planning.pension_start_age(date.today().year - age), **values)
    save_plan('retirement', values)
    return result

@app.route('/api/plan/tax', methods=['POST'])
@plan_api
def tax_api(user_data, data):
    values = parse_fields(data, TAX_FIELDS)
    result = planning.plan_tax(user_data['profile'].annual_earn or 0, **values)
    save_plan('tax', values)
    return result

@app.route('/api/plan/loan', methods=['POST'])
@plan_api
def loan_api(user_data, data):
    values = parse_fields(data, {'principal': ('대출 원금', 1, 10**8), 'rate': ('이자율', 0, 100), 'months': ('남은 기간', 1, 600),
                                 'extra': ('추가 상환액', 0, 10**6)})
    values['months'] = int(values['months'])
    return planning.plan_loan(**values)

@app.route('/planner/net-income', methods=['POST'])
@login_required
def apply_net_income():
    try:
        g.user.profile.net_monthly_income = parse_number(request.form.get('net_monthly_income'), '월 실수령액', cast=float, minimum=1)
    except (InvalidInput, AttributeError):
        flash('월 실수령액을 반영하지 못했습니다.')
        return redirect(url_for('show_planner'))
    db.session.commit()
    return redirect(url_for('show_dashboard'))

# --- 카드, 은행 내역 불러오기 ---
@app.route('/import')
@login_required
def show_import():
    if not g.user.profile or not g.user.profile.asset_container:
        flash('자산 정보를 먼저 입력해주세요.')
        return redirect(url_for('form1'))
    current = {e.category.name: e.amount for e in g.user.profile.asset_container.variable_expenses}
    return render_template('import.html', categories=[(c.name, c.value) for c in ExpenseCategoryEnum], current=current)

@app.route('/api/import', methods=['POST'])
@login_required
def parse_import():
    file = request.files.get('file')
    if not file or not file.filename:
        return jsonify({'error': '파일을 선택해주세요.'}), 400
    try:
        return jsonify(importer.parse(file.filename, file.read()))
    except importer.ImportFailed as e:
        return jsonify({'error': str(e)}), 400

@app.route('/import/apply', methods=['POST'])
@login_required
def apply_import():
    assets = g.user.profile.asset_container if g.user.profile else None
    if assets is None:
        return redirect(url_for('form1'))
    try:
        amounts = {c: parse_number(request.form.get(f'expense_{c.name}'), c.value) for c in ExpenseCategoryEnum}
    except InvalidInput as e:
        flash(str(e))
        return redirect(url_for('show_import'))
    # 파일에 없던 항목은 직접 입력해 둔 금액을 남긴다.
    kept = [e for e in assets.variable_expenses if not amounts[e.category]]
    assets.variable_expenses = kept + [VariableExpense(category=c, amount=a) for c, a in amounts.items() if a]
    db.session.commit()
    return redirect(url_for('show_dashboard'))

@app.errorhandler(413)
def file_too_large(error):
    return jsonify({'error': '파일은 5MB까지 올릴 수 있습니다.'}), 413

# --- 투자 성향 문답, 비중 조정, 상품 찾기 ---
SURVEY_QUESTIONS = 5
SURVEY_MAX = 4

@app.route('/survey', methods=['POST'])
@login_required
def save_survey():
    try:
        answers = [parse_number(request.form.get(f'q{i}'), '답변') for i in range(1, SURVEY_QUESTIONS + 1)]
        if any(not 1 <= a <= SURVEY_MAX for a in answers) or g.user.profile is None:
            raise InvalidInput('다섯 문항에 모두 답해주세요.')
    except InvalidInput as e:
        flash(str(e))
        return redirect(url_for('show_report2'))
    g.user.profile.risk_score = round((sum(answers) - SURVEY_QUESTIONS) / (SURVEY_QUESTIONS * (SURVEY_MAX - 1)) * 100)
    db.session.commit()
    return redirect(url_for('show_report2') + '#profile')

@app.route('/api/what_if', methods=['POST'])
@plan_api
def what_if_api(user_data, data):
    limits = {c: (c, 0, 100) for c in planning.CLASSES}
    weights = parse_fields(data.get('weights') or {}, limits)
    returns = parse_fields(data.get('returns') or {}, {c: (f'{c} 수익률', 0, 30) for c in planning.CLASSES})
    amounts = skills.get_asset_classes(user_data['asset_container'])
    if sum(weights.values()) <= 0:
        raise InvalidInput('비중을 하나 이상 올려주세요.')
    history, total, saving = planning.load_history(), sum(amounts.values()), user_data['monthly_investment']
    before, after = planning.portfolio_metrics(amounts, returns, history), planning.portfolio_metrics(weights, returns, history)
    for metrics in (before, after):
        metrics['future'] = planning.grow(total, saving, metrics['return'], 10)
    return {'before': before, 'after': after}

@app.route('/api/simulation')
@login_required
def simulation_api():
    try:
        inflation = parse_number(request.args.get('inflation'), '물가 상승률', cast=float)
        shift = parse_number(request.args.get('shift'), '수익률 조정', cast=float, minimum=-10)
        if inflation > 20 or shift > 10:
            raise InvalidInput('값을 다시 확인해주세요.')
    except InvalidInput as e:
        return jsonify({'error': str(e)}), 400
    result = build_simulation(g.user.id, shift / 100, inflation / 100)
    return jsonify(result) if result else (jsonify({'error': '자산 정보를 먼저 입력해주세요.'}), 403)

def build_simulation(user_id, shift=0, inflation=None):
    """기본 가정과, 수익률을 2%p 낮추고 높인 경우를 5년 간격으로 돌려준다."""
    runs = {name: skills.simulate_future_assets_advanced(user_id, return_shift=shift + extra, inflation=inflation)
            for name, extra in (('base', 0), ('low', -0.02), ('high', 0.02))}
    base = runs['base']
    if 'error' in base:
        return None
    step = SIMULATION_STEP_YEARS
    return {'labels': base['labels'][::step], 'events': base['events'], 'step': step, 'expected_return': base['expected_return'],
            'inflation': base['inflation'], 'low': runs['low']['assets'][::step], 'high': runs['high']['assets'][::step],
            'assets': base['assets'][::step]}

@app.route('/api/products')
@login_required
def product_search():
    return jsonify(products.search(request.args.get('horizon'), request.args.get('risk'), request.args.get('keyword')))

@app.route('/api/product_prices')
@login_required
def product_prices():
    quotes = market.get_quotes([p['ticker'] for p in products.CATALOG if p['ticker']])
    return jsonify({symbol: quote for symbol, quote in quotes.items() if quote})

@app.route('/api/bank_products')
@login_required
def bank_products():
    kind, months = request.args.get('kind', 'deposit'), request.args.get('months', 12, type=int)
    if kind not in products.FINLIFE_KINDS:
        return jsonify({'error': '상품 종류를 다시 선택해주세요.'}), 400
    found = products.get_bank_products(kind, months, FINLIFE_API_KEY)
    return jsonify({'available': found is not None, 'configured': bool(FINLIFE_API_KEY), 'products': found or []})

@app.route('/chat')
@login_required
def show_chat():
    recent = ChatMessage.query.filter_by(user_id=g.user.id).order_by(ChatMessage.id.desc()).limit(CHAT_SHOW_LIMIT).all()
    return render_template('ai_chat.html', username=g.user.username, suggestions=assistant.SUGGESTIONS,
                           history=[{'role': m.role, 'content': m.content} for m in reversed(recent)])

@app.route('/chat/clear', methods=['POST'])
@login_required
def clear_chat():
    ChatMessage.query.filter_by(user_id=g.user.id).delete()
    db.session.commit()
    session.pop('goal', None)
    return redirect(url_for('show_chat'))

@app.route('/report')
@login_required
def show_report():
    if not g.user.profile or not g.user.profile.asset_container:
        flash("리포트를 생성하기 위한 상세 자산 정보가 필요합니다. 먼저 정보를 모두 입력해주세요.")
        return redirect(url_for('form1'))
        
    user_id = g.user.id
    timeline = request.args.get('timeline', type=int)
    amount = request.args.get('amount', type=int)

    if not timeline or not amount or not (0 < timeline <= 100) or amount < 0:
        flash("먼저 AI 챗봇을 통해 목표를 설정해주세요.")
        return redirect(url_for('show_chat'))

    spending_analysis = skills.analyze_spending_for_report(user_id, amount, timeline)
    asset_analysis = skills.analyze_assets_for_report(user_id, amount, timeline)
    financial_health_score = skills.analyze_financial_health_score(user_id)

    if spending_analysis.get('error') or asset_analysis.get('error') or financial_health_score.get('error'):
        flash("리포트 생성 중 오류가 발생했습니다. 데이터를 다시 확인해주세요.")
        return redirect(url_for('show_dashboard'))

    return render_template('report.html',
        goal={'timeline': timeline, 'amount': amount},
        spending=spending_analysis,
        assets=asset_analysis,
        financial_health_score=financial_health_score
    )

@app.route('/report2')
@login_required
def show_report2():
    if not g.user.profile or not g.user.profile.asset_container:
        flash("리포트를 생성하기 위한 상세 자산 정보가 필요합니다. 먼저 정보를 모두 입력해주세요.")
        return redirect(url_for('form1'))

    user_id = g.user.id
    investor_profile = skills.analyze_investor_profile(user_id)
    user_data = skills.get_user_data(user_id)
    return render_template('report2.html',
                           simulation_data=build_simulation(user_id),
                           investor_profile=investor_profile,
                           products=products.for_portfolio(investor_profile['portfolio']),
                           class_amounts=skills.get_asset_classes(user_data['asset_container']),
                           monthly_saving=user_data['monthly_investment'],
                           default_returns=assistant.default_returns(),
                           history=planning.load_history())

@app.route('/api/report_comment', methods=['POST'])
@login_required
def report_comment():
    """리포트의 AI 문장. 화면을 먼저 보여 준 뒤 따로 불러온다."""
    data = request.get_json(silent=True) or {}
    if skills.get_user_data(g.user.id) is None:
        return jsonify({'comment': '자산 정보를 먼저 입력해주세요.'}), 403
    kind = data.get('type')
    if kind == 'portfolio':
        context = skills.build_portfolio_context(g.user.id)
    elif kind in ('spending', 'assets'):
        try:
            timeline = parse_number(data.get('timeline'), '기간', minimum=1)
            amount = parse_number(data.get('amount'), '목표 금액', minimum=1)
            if timeline > 100:
                raise InvalidInput('기간 값을 다시 확인해주세요.')
        except InvalidInput as e:
            return jsonify({'comment': str(e)}), 400
        analyze = skills.analyze_spending_for_report if kind == 'spending' else skills.analyze_assets_for_report
        result = analyze(g.user.id, amount, timeline)
        if 'error' in result:
            return jsonify({'comment': '분석에 필요한 자료를 읽지 못했습니다.'}), 500
        context = result['ai_context']
    else:
        return jsonify({'comment': '분석할 항목을 찾을 수 없습니다.'}), 400
    return jsonify({'comment': skills.generate_ai_report_comment(kind, context, CLOVA_STUDIO_TEST_API_KEY, TUNING_JOB_ID)})

@app.route('/api/chat', methods=['POST'])
@login_required
def handle_chat():
    data = request.get_json(silent=True) or {}
    user_message = str(data.get('message') or '').strip()
    if not user_message:
        return jsonify({'reply': '메시지를 입력해주세요.'}), 400

    goal = session.get('goal') or {'timeline': None, 'amount': None}
    timeline, amount = parse_goal(user_message)
    if timeline:
        goal['timeline'] = timeline
    if amount:
        goal['amount'] = amount
    session['goal'] = goal

    user_data = skills.get_user_data(g.user.id)
    if user_data is None:
        return jsonify({'reply': '아직 입력된 재무 정보가 없어요. "대시보드"를 눌러 기본 정보와 자산을 먼저 입력해주세요.'})

    if "리포트" in user_message or "보고서" in user_message:
        if goal['timeline'] and goal['amount']:
            return jsonify({'reply': f"{goal['timeline']}년 만에 {goal['amount']:,}만원 목표 리포트를 준비할게요.", 'goal': goal})
        return jsonify({'reply': '리포트를 만들기 위한 목표 기간과 금액이 설정되지 않았어요. 예를 들어 "10년 안에 10억 모으기"처럼 구체적인 목표를 먼저 알려주세요.'})

    def save_chat(reply):
        db.session.add_all([
            ChatMessage(user_id=g.user.id, role='user', content=user_message),
            ChatMessage(user_id=g.user.id, role='assistant', content=reply),
        ])
        db.session.commit()

    if timeline and amount:
        months = timeline * 12
        required = max(0, (amount - user_data['net_assets']) / months)
        reply = (f"{timeline}년 안에 {amount:,}만원을 모으려면 매달 약 {required:,.0f}만원이 필요해요(이자와 수익은 뺀 금액). "
                 f"지금은 매달 {user_data['monthly_investment']:,.0f}만원을 모을 수 있어요.\n목표로 저장하면 대시보드에서 진행률을 볼 수 있어요.")
        save_chat(reply)
        return jsonify({'reply': reply, 'goal': goal})

    # 금액 계산은 코드가 맡는다. AI 키가 없으면 계산 결과를 그대로 답한다.
    calculated = assistant.answer(user_message, user_data)
    if not CLOVA_STUDIO_TEST_API_KEY or not TUNING_JOB_ID:
        if calculated is None:
            return jsonify({'reply': '지금은 자유로운 대화는 어렵지만, 계산은 해 드릴 수 있어요. 지출, 대출, 비중 조정, 은퇴, 세금, 시장 지표에 대해 물어보거나 "10년 안에 1억 모으기"처럼 목표를 알려주세요.'})
        save_chat(calculated)
        return jsonify({'reply': calculated, 'goal': None})

    SYSTEM_PROMPT = (
        "당신은 MY-Navigator, 사용자의 실제 재무 데이터를 기반으로 개인화된 조언을 제공하는 친절하고 전문적인 금융 어드바이저입니다. "
        "사용자가 '부자가 되고 싶어'처럼 추상적인 목표를 말하면, 반드시 먼저 구체적인 기간과 금액을 포함한 목표를 제안해야 합니다. "
        "예시: '좋은 목표네요! 10년 안에 10억 원을 모으는 것을 목표로 설정해보는 것은 어떨까요?' "
        "그리고 AI 제안 메시지에는 '기간: n년, 금액: x억' 형식으로 명확히 목표를 표시하세요."
    )
    financial_context = (
        f"## 참고: 현재 사용자 재무 현황\n"
        f"- 나이: {user_data['profile'].age}세\n"
        f"- 총자산: {user_data['total_assets']:,}만원 (주식 비중: {user_data['portfolio'].get('주식', 0):.1f}%)\n"
        f"- 월평균 저축/투자액: {user_data['monthly_investment']:,.0f}만원\n"
    )
    history = (ChatMessage.query.filter_by(user_id=g.user.id)
               .order_by(ChatMessage.id.desc()).limit(CHAT_HISTORY_LIMIT).all())
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages += [{"role": m.role, "content": m.content} for m in reversed(history)]
    if calculated:
        financial_context += f"\n## 서버가 계산한 결과 (숫자는 바꾸지 말고 그대로 쓰세요)\n{calculated}\n"
    messages.append({"role": "user", "content": f"{financial_context}\n\n## 질문:\n{user_message}"})
    try:
        ai_reply = call_clova(messages, g.user.id, temperature=0.7)
    except requests.exceptions.Timeout:
        return jsonify({'reply': 'AI 답변이 늦어지고 있어요. 잠시 후 다시 시도해주세요.'})
    except (requests.exceptions.RequestException, ValueError) as e:
        app.logger.error(f"HyperCLOVA X API Error: {e}")
        return jsonify({'reply': 'AI 서버와 통신 중 오류가 발생했습니다. 잠시 후 다시 시도해주세요.'}), 502
    if not ai_reply:
        return jsonify({'reply': '죄송합니다. 답변 생성 중 오류가 발생했습니다.'}), 502

    save_chat(ai_reply)
    return jsonify({'reply': ai_reply, 'goal': None})

@app.route('/api/analyze_spending_item', methods=['POST'])
@login_required
def analyze_spending_item():
    data = request.get_json(silent=True) or {}
    category = data.get('category')

    if not category:
        return jsonify({'analysis': '분석에 필요한 정보가 부족합니다.'}), 400

    analysis_result = skills.analyze_spending_item_for_report(g.user.id, category, CLOVA_STUDIO_TEST_API_KEY, TUNING_JOB_ID)

    if 'error' in analysis_result:
        return jsonify({'analysis': analysis_result['error']}), 500
        
    return jsonify({'analysis': analysis_result.get('suggestion', '분석 결과를 생성하지 못했습니다.')})

@app.route('/api/ask_clova_for_report', methods=['POST'])
@login_required
def ask_clova_for_report():
    if not CLOVA_STUDIO_TEST_API_KEY or not TUNING_JOB_ID:
        return jsonify({'reply': 'AI 설명은 서버에 HyperCLOVA X API 키를 넣으면 볼 수 있습니다. 화면의 금액과 그래프는 키 없이 계산한 값입니다.'}), 503

    data = request.get_json(silent=True) or {}
    prompt = data.get('prompt', '')
    if not prompt:
        return jsonify({'reply': '분석할 내용이 없습니다.'}), 400

    messages = [
        {"role": "system", "content": "당신은 금융 데이터와 상황을 분석하여 전문적인 조언을 제공하는 AI 금융 애널리스트입니다. 사용자가 제공한 정보를 바탕으로 질문에 대해 깊이 있고 논리적으로 답변해주세요."},
        {"role": "user", "content": prompt}
    ]

    try:
        ai_reply = call_clova(messages, g.user.id, temperature=0.5)
    except (requests.exceptions.RequestException, ValueError) as e:
        app.logger.error(f"HyperCLOVA X API Error: {e}")
        return jsonify({'reply': 'AI 서버와 통신 중 오류가 발생했습니다.'}), 502
    return jsonify({'reply': ai_reply or '죄송합니다. 분석 중 오류가 발생했습니다.'})

if __name__ == '__main__':
    app.run(debug=os.environ.get('FLASK_DEBUG') == '1')
