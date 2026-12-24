from flask_sqlalchemy import SQLAlchemy
from datetime import datetime
from werkzeug.security import generate_password_hash, check_password_hash
import enum

db = SQLAlchemy()

# --- 사용자 및 프로필 모델 ---
class Users(db.Model):
    __tablename__ = 'USERS'
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    profile = db.relationship('UserProfile', backref='user', uselist=False, cascade="all, delete-orphan")
    chat_messages = db.relationship('ChatMessage', backref='user', cascade="all, delete-orphan")

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

class UserProfile(db.Model):
    __tablename__ = 'USER_PROFILES'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('USERS.id'), nullable=False)
    age = db.Column(db.Integer, nullable=True) 
    annual_earn = db.Column(db.Integer, nullable=True)
    career_years = db.Column(db.Integer, nullable=True)
    job_average = db.Column(db.Integer, nullable=True)
    # 통계 비교 기준. 비어 있으면 연령대 평균과 비교한다.
    household_size = db.Column(db.Integer, nullable=True)
    asset_container = db.relationship('UserAssets', backref='profile', uselist=False, cascade="all, delete-orphan")

class ChatMessage(db.Model):
    """챗봇 대화. 세션 쿠키는 약 4KB까지만 저장되므로 DB에 둔다."""
    __tablename__ = 'CHAT_MESSAGES'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('USERS.id'), nullable=False, index=True)
    role = db.Column(db.String(20), nullable=False)
    content = db.Column(db.Text, nullable=False)

# --- 자산 및 지출 모델 ---
class UserAssets(db.Model):
    __tablename__ = 'USER_ASSETS'
    id = db.Column(db.Integer, primary_key=True)
    profile_id = db.Column(db.Integer, db.ForeignKey('USER_PROFILES.id'), nullable=False)
    savings_amount = db.Column(db.Integer, default=0)
    fixed_expense = db.Column(db.Integer, default=0)
    
    # ✅ (업그레이드) 부동산 및 개인연금 자산 컬럼 추가
    real_estate_value = db.Column(db.Integer, default=0)
    private_pension_value = db.Column(db.Integer, default=0)

    stocks = db.relationship('Stock', backref='asset', cascade="all, delete-orphan")
    loans = db.relationship('Loan', backref='asset', cascade="all, delete-orphan")
    variable_expenses = db.relationship('VariableExpense', backref='asset', cascade="all, delete-orphan")

class Stock(db.Model):
    __tablename__ = 'STOCKS'
    id = db.Column(db.Integer, primary_key=True)
    asset_id = db.Column(db.Integer, db.ForeignKey('USER_ASSETS.id'), nullable=False)
    item_name = db.Column(db.String(100), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    average_purchase_price = db.Column(db.Integer, nullable=False)
    
    @property
    def total_purchase_amount(self):
        return self.quantity * self.average_purchase_price

class Loan(db.Model):
    __tablename__ = 'LOANS'
    id = db.Column(db.Integer, primary_key=True)
    asset_id = db.Column(db.Integer, db.ForeignKey('USER_ASSETS.id'), nullable=False)
    loan_name = db.Column(db.String(100), nullable=False)
    principal_amount = db.Column(db.Integer, nullable=False)
    interest_rate = db.Column(db.Float, nullable=False)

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
    amount = db.Column(db.Integer, nullable=False)
