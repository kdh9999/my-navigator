import enum
from datetime import date

from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash

from crypto import Encrypted

db = SQLAlchemy()

# --- 사용자 및 프로필 모델 ---
class Users(db.Model):
    __tablename__ = 'USERS'
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    profile = db.relationship('UserProfile', backref='user', uselist=False, cascade="all, delete-orphan")
    chat_messages = db.relationship('ChatMessage', backref='user', cascade="all, delete-orphan")
    goals = db.relationship('Goal', backref='user', cascade="all, delete-orphan", order_by='Goal.id')
    snapshots = db.relationship('AssetSnapshot', backref='user', cascade="all, delete-orphan", order_by='AssetSnapshot.day')

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

class UserProfile(db.Model):
    __tablename__ = 'USER_PROFILES'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('USERS.id'), nullable=False)
    age = db.Column(db.Integer, nullable=True)
    annual_earn = db.Column(Encrypted, nullable=True)
    career_years = db.Column(db.Integer, nullable=True)
    job_average = db.Column(Encrypted, nullable=True)
    # 월 실수령액. 비어 있으면 세전 연수익을 12로 나눠 쓴다.
    net_monthly_income = db.Column(Encrypted, nullable=True)
    # 통계 비교 기준. 비어 있으면 연령대 평균과 비교한다.
    household_size = db.Column(db.Integer, nullable=True)
    # 투자 성향 문답 점수(0~100). 비어 있으면 재무 상태로만 판단한다.
    risk_score = db.Column(db.Integer, nullable=True)
    # 은퇴, 세금 설계에서 마지막으로 입력한 값
    plan_inputs = db.Column(Encrypted, nullable=True)
    asset_container = db.relationship('UserAssets', backref='profile', uselist=False, cascade="all, delete-orphan")

class ChatMessage(db.Model):
    """챗봇 대화. 세션 쿠키는 약 4KB까지만 저장되므로 DB에 둔다."""
    __tablename__ = 'CHAT_MESSAGES'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('USERS.id'), nullable=False, index=True)
    role = db.Column(db.String(20), nullable=False)
    content = db.Column(Encrypted, nullable=False)

class Goal(db.Model):
    """목표 금액과 기간. 진행률은 시작할 때의 순자산을 기준으로 계산한다."""
    __tablename__ = 'GOALS'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('USERS.id'), nullable=False, index=True)
    name = db.Column(Encrypted, nullable=False)
    amount = db.Column(Encrypted, nullable=False)
    years = db.Column(db.Integer, nullable=False)
    start_net_assets = db.Column(Encrypted, nullable=False)
    created_on = db.Column(db.Date, nullable=False, default=date.today)

class AssetSnapshot(db.Model):
    """하루에 한 번 남기는 자산 기록. 순자산 변화 그래프에 쓴다."""
    __tablename__ = 'ASSET_SNAPSHOTS'
    __table_args__ = (db.UniqueConstraint('user_id', 'day'),)
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('USERS.id'), nullable=False)
    day = db.Column(db.Date, nullable=False, default=date.today)
    total_assets = db.Column(Encrypted, nullable=False)
    total_loans = db.Column(Encrypted, nullable=False)

# --- 자산 및 지출 모델 ---
class UserAssets(db.Model):
    __tablename__ = 'USER_ASSETS'
    id = db.Column(db.Integer, primary_key=True)
    profile_id = db.Column(db.Integer, db.ForeignKey('USER_PROFILES.id'), nullable=False)
    savings_amount = db.Column(Encrypted, default=0)
    fixed_expense = db.Column(Encrypted, default=0)
    real_estate_value = db.Column(Encrypted, default=0)
    private_pension_value = db.Column(Encrypted, default=0)

    stocks = db.relationship('Stock', backref='asset', cascade="all, delete-orphan")
    funds = db.relationship('Fund', backref='asset', cascade="all, delete-orphan")
    loans = db.relationship('Loan', backref='asset', cascade="all, delete-orphan")
    variable_expenses = db.relationship('VariableExpense', backref='asset', cascade="all, delete-orphan")

class Stock(db.Model):
    __tablename__ = 'STOCKS'
    id = db.Column(db.Integer, primary_key=True)
    asset_id = db.Column(db.Integer, db.ForeignKey('USER_ASSETS.id'), nullable=False)
    item_name = db.Column(Encrypted, nullable=False)
    quantity = db.Column(Encrypted, nullable=False)
    average_purchase_price = db.Column(Encrypted, nullable=False)  # 만원
    # 야후 파이낸스 종목 코드(005930.KS, AAPL). 없으면 매수가로 평가한다.
    ticker = db.Column(Encrypted, nullable=True)
    market_price = db.Column(Encrypted, nullable=True)  # 원화로 바꾼 현재가, 만원
    priced_at = db.Column(db.DateTime, nullable=True)  # 시세를 받아 온 시각(UTC)

    @property
    def total_purchase_amount(self):
        return self.quantity * self.average_purchase_price

    @property
    def value(self):
        """평가액. 시세를 받지 못한 종목은 매수 금액을 쓴다."""
        price = self.market_price if self.market_price is not None else self.average_purchase_price
        return self.quantity * price

    @property
    def is_overseas(self):
        return bool(self.ticker) and not self.ticker.endswith(('.KS', '.KQ'))

class Fund(db.Model):
    __tablename__ = 'FUNDS'
    id = db.Column(db.Integer, primary_key=True)
    asset_id = db.Column(db.Integer, db.ForeignKey('USER_ASSETS.id'), nullable=False)
    fund_name = db.Column(Encrypted, nullable=False)
    asset_class = db.Column(db.String(20), nullable=False)
    principal = db.Column(Encrypted, nullable=False)
    value = db.Column(Encrypted, nullable=False)

class Loan(db.Model):
    __tablename__ = 'LOANS'
    id = db.Column(db.Integer, primary_key=True)
    asset_id = db.Column(db.Integer, db.ForeignKey('USER_ASSETS.id'), nullable=False)
    loan_name = db.Column(Encrypted, nullable=False)
    principal_amount = db.Column(Encrypted, nullable=False)
    interest_rate = db.Column(Encrypted, nullable=False)
    months_left = db.Column(db.Integer, nullable=True)  # 남은 상환 기간

class ExpenseCategoryEnum(enum.Enum):
    FOOD = '식비'; MEDICAL = '의료비'; HOUSING = '주거비'; EDUCATION = '교육비'
    CULTURE = '문화여가비'; SOCIAL = '경조사비'; BEAUTY = '의류미용비'; UTILITIES = '공과금'
    TRANSPORT = '교통비'; PARENTING = '육아비'; PET = '반려동물비'; TRAVEL = '여행비'
    HOBBY = '취미여가비'; ETC = '기타'; FINANCE = '금융비용'

class VariableExpense(db.Model):
    __tablename__ = 'VARIABLE_EXPENSES'
    id = db.Column(db.Integer, primary_key=True)
    asset_id = db.Column(db.Integer, db.ForeignKey('USER_ASSETS.id'), nullable=False)
    category = db.Column(db.Enum(ExpenseCategoryEnum), nullable=False)
    amount = db.Column(Encrypted, nullable=False)
