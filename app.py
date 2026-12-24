from flask import Flask, request, jsonify, render_template, redirect, url_for, session, flash, g
from models import db, Users, UserProfile, UserAssets, Stock, Loan, VariableExpense, ExpenseCategoryEnum, ChatMessage
import skills
import functools
import re
import requests
import os
import secrets
from sqlalchemy import inspect, text
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env'))

app = Flask(__name__)
# SECRET_KEY가 없으면 실행할 때마다 임시 키를 만든다. 이 경우 서버를 다시 켜면 로그인이 풀린다.
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY') or secrets.token_hex(32)
app.config['SQLALCHEMY_DATABASE_URI'] = os.environ.get('DATABASE_URL') or 'sqlite:///mynavigator.db'
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db.init_app(app)

def init_db():
    """테이블을 만들고, 예전 버전 DB에는 새로 생긴 컬럼을 더한다."""
    db.create_all()
    columns = [c['name'] for c in inspect(db.engine).get_columns('USER_PROFILES')]
    if 'household_size' not in columns:
        db.session.execute(text('ALTER TABLE "USER_PROFILES" ADD COLUMN household_size INTEGER'))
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
    print("안내: CLOVA_STUDIO_TEST_API_KEY 또는 TUNING_JOB_ID가 없어 AI 답변 기능은 동작하지 않습니다.")

AI_TIMEOUT_SECONDS = 30
SIMULATION_STEP_YEARS = 5
CHAT_HISTORY_LIMIT = 10  # AI에 함께 보내는 지난 메시지 수

# --- Jinja2 커스텀 필터 ---
@app.template_filter('number_format')
def number_format_filter(value):
    if isinstance(value, (int, float)):
        return f"{value:,.0f}"
    return value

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
                Stock(item_name=name, quantity=parse_number(qty, '주식 수량'), average_purchase_price=parse_number(price, '평균 매수가'))
                for name, qty, price in zip(form.getlist('stock_item_name'), form.getlist('stock_quantity'), form.getlist('stock_avg_price'))
                if name and qty and price
            ]
            loans = [
                Loan(loan_name=name, principal_amount=parse_number(principal, '대출 원금'), interest_rate=parse_number(rate, '이자율', cast=float))
                for name, principal, rate in zip(form.getlist('loan_name'), form.getlist('loan_principal'), form.getlist('loan_rate'))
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
        asset_container.loans = loans
        asset_container.variable_expenses = expenses
        db.session.commit()
        return redirect(url_for('show_dashboard'))

    asset_container = asset_container or UserAssets()
    saved_expenses = {e.category.name: e.amount for e in asset_container.variable_expenses}
    return render_template('form2.html', assets=asset_container, expense_categories=ExpenseCategoryEnum, saved_expenses=saved_expenses)

@app.route('/dashboard')
@login_required
def show_dashboard():
    user_id = g.user.id
    user_data = skills.get_user_data(user_id)
    
    if not user_data:
        return redirect(url_for('form1'))
        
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
                           radar_data=skills.convert_numpy_types(radar_data))

@app.route('/chat')
@login_required
def show_chat():
    return render_template('ai_chat.html', username=g.user.username)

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

    spending_analysis = skills.analyze_spending_for_report(user_id, amount, timeline, CLOVA_STUDIO_TEST_API_KEY, TUNING_JOB_ID)
    asset_analysis = skills.analyze_assets_for_report(user_id, amount, timeline, CLOVA_STUDIO_TEST_API_KEY, TUNING_JOB_ID)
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
    simulation_data_raw = skills.simulate_future_assets_advanced(user_id)
    
    simulation_data_5y = {'labels': [], 'assets': [], 'events': simulation_data_raw.get('events', []), 'step': SIMULATION_STEP_YEARS}
    if 'assets' in simulation_data_raw:
        for i, asset in enumerate(simulation_data_raw['assets']):
            if i % SIMULATION_STEP_YEARS == 0:
                simulation_data_5y['labels'].append(simulation_data_raw['labels'][i])
                simulation_data_5y['assets'].append(asset)
    
    investor_profile = skills.analyze_investor_profile(user_id)
    financial_products = skills.get_financial_products_advanced(investor_profile)
    portfolio_analysis = skills.analyze_portfolio_for_report(user_id, CLOVA_STUDIO_TEST_API_KEY, TUNING_JOB_ID)

    return render_template('report2.html',
                           simulation_data=simulation_data_5y,
                           investor_profile=investor_profile,
                           financial_products=financial_products,
                           portfolio_analysis=portfolio_analysis)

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
        return jsonify({'reply': '아직 입력된 재무 정보가 없어요. 화면 위 "내 자산 리포트 분석 보러가기"를 눌러 기본 정보와 자산을 먼저 입력해주세요.'})

    if "리포트" in user_message or "보고서" in user_message:
        if goal['timeline'] and goal['amount']:
            return jsonify({'reply': f"{goal['timeline']}년 만에 {goal['amount']:,}만원 목표 리포트를 준비할게요.", 'goal': goal})
        return jsonify({'reply': '리포트를 만들기 위한 목표 기간과 금액이 설정되지 않았어요. 예를 들어 "10년 안에 10억 모으기"처럼 구체적인 목표를 먼저 알려주세요.'})

    # 목표 설정은 AI 없이도 되므로, 키 확인은 AI 답변이 필요한 시점에 한다.
    if not CLOVA_STUDIO_TEST_API_KEY or not TUNING_JOB_ID:
        return jsonify({'reply': 'AI 답변을 쓰려면 서버에 API 키가 필요해요. "10년 안에 10억 모으기 리포트 만들어줘"처럼 말하면 목표 리포트는 바로 볼 수 있어요.'})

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

    db.session.add_all([
        ChatMessage(user_id=g.user.id, role='user', content=user_message),
        ChatMessage(user_id=g.user.id, role='assistant', content=ai_reply),
    ])
    db.session.commit()
    return jsonify({'reply': ai_reply, 'goal': None})

@app.route('/api/analyze_spending_item', methods=['POST'])
@login_required
def analyze_spending_item():
    data = request.get_json(silent=True) or {}
    category = data.get('category')

    if not category:
        return jsonify({'analysis': '분석에 필요한 정보가 부족합니다.'}), 400

    if not CLOVA_STUDIO_TEST_API_KEY or not TUNING_JOB_ID:
        return jsonify({'analysis': '서버 설정 오류: API 키 또는 튜닝 작업 ID가 설정되지 않았습니다.'}), 500

    analysis_result = skills.analyze_spending_item_for_report(g.user.id, category, CLOVA_STUDIO_TEST_API_KEY, TUNING_JOB_ID)

    if 'error' in analysis_result:
        return jsonify({'analysis': analysis_result['error']}), 500
        
    return jsonify({'analysis': analysis_result.get('suggestion', '분석 결과를 생성하지 못했습니다.')})

@app.route('/api/ask_clova_for_report', methods=['POST'])
@login_required
def ask_clova_for_report():
    if not CLOVA_STUDIO_TEST_API_KEY or not TUNING_JOB_ID:
        return jsonify({'reply': '서버 설정 오류: API 키 또는 튜닝 작업 ID가 설정되지 않았습니다.'}), 500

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
