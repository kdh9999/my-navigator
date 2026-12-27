import io
import os
import sys
import tempfile
import unittest
from unittest import mock

from cryptography.fernet import Fernet

_tmp = tempfile.TemporaryDirectory()
os.environ['DATABASE_URL'] = 'sqlite:///' + os.path.join(_tmp.name, 'test.db').replace('\\', '/')
os.environ['CLOVA_STUDIO_TEST_API_KEY'] = 'test'
os.environ['TUNING_JOB_ID'] = 'test'
os.environ['DATA_KEY'] = Fernet.generate_key().decode()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as web  # noqa: E402
import importer  # noqa: E402
import market  # noqa: E402
import products  # noqa: E402
from models import (ChatMessage, ExpenseCategoryEnum, Goal, Loan, Stock, UserProfile, Users,  # noqa: E402
                    VariableExpense, db)
from sqlalchemy import text  # noqa: E402


def tearDownModule():
    with web.app.app_context():
        db.session.remove()
        db.engine.dispose()
    _tmp.cleanup()


class AppTest(unittest.TestCase):
    def setUp(self):
        with web.app.app_context():
            db.drop_all()
            db.create_all()
        self.sent = []

        def fake_post(url, **kwargs):
            self.sent.append(kwargs)
            response = mock.Mock()
            response.json.return_value = {'result': {'message': {'content': '가짜 답변'}}}
            return response

        # app과 skills가 같은 requests 모듈을 쓴다.
        patcher = mock.patch('requests.post', side_effect=fake_post)
        patcher.start()
        self.addCleanup(patcher.stop)
        # 시세는 인터넷에서 받지 않고 정해 둔 값을 쓴다.
        market._cache.clear()
        prices = {'005930.KS': 100000, 'AAPL': 200, 'KRW=X': 1500}
        quotes = mock.patch.object(market, '_fetch', side_effect=lambda s: {
            'symbol': s, 'price': prices[s], 'change': 1.0, 'date': '2026-12-24'} if s in prices else None)
        quotes.start()
        self.addCleanup(quotes.stop)

    def login(self, name):
        client = web.app.test_client()
        client.post('/register', data={'username': name, 'password': 'pw'})
        client.post('/login', data={'username': name, 'password': 'pw'})
        return client

    def fill(self, client, food=50, household_size='', **extra):
        client.post('/form1', data={'age': 30, 'annual_earn': 6000, 'career_years': 3, 'household_size': household_size})
        data = {f'expense_{c.name}': 0 for c in ExpenseCategoryEnum}
        data.update(expense_FOOD=food, expense_TRAVEL=20, expense_ETC=5, savings_amount=1000, fixed_expense=50,
                    real_estate_value=0, private_pension_value=0,
                    stock_item_name=['삼성전자'], stock_quantity=[10], stock_avg_price=[7],
                    loan_name=['학자금'], loan_principal=[500], loan_rate=[2.5])
        data.update(extra)
        return client.post('/form2', data=data)

    def last_prompt(self):
        return self.sent[-1]['json']['messages'][-1]['content']

    def test_cannot_read_other_users_spending(self):
        alice, bob = self.login('alice'), self.login('bob')
        self.fill(alice, food=777)
        self.fill(bob, food=11)
        with web.app.app_context():
            alice_id = Users.query.filter_by(username='alice').first().id
        response = bob.post('/api/analyze_spending_item', json={'user_id': alice_id, 'category': '식료품'})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('777', self.last_prompt())
        self.assertIn('월 11만원', self.last_prompt())

    def test_every_chart_category_can_be_analyzed(self):
        client = self.login('user')
        self.fill(client)
        for category in ['식료품', '주거비', '교육비', '의료비', '교통비', '기타지출']:
            response = client.post('/api/analyze_spending_item', json={'category': category})
            self.assertEqual(response.status_code, 200, category)
        self.assertIn('월 25만원', self.last_prompt())  # 여행비 20 + 기타 5

    def test_comparison_uses_household_size(self):
        single, unknown = self.login('single'), self.login('unknown')
        self.fill(single, household_size=1)
        self.fill(unknown)
        self.assertIn('1인 가구 소비 비교', single.get('/dashboard').text)
        self.assertIn('가구주 30-39세 가구 소비 비교', unknown.get('/dashboard').text)

    def test_new_user_is_guided_instead_of_error(self):
        client = self.login('new')
        self.assertTrue(client.get('/form2').location.endswith('/form1'))
        response = client.post('/api/chat', json={'message': '안녕'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('먼저 입력', response.json['reply'])

    def test_invalid_number_is_rejected(self):
        client = self.login('user')
        for age in ['abc', '-1', '0']:
            self.assertTrue(client.post('/form1', data={'age': age}).location.endswith('/form1'))

    def test_saving_again_replaces_lists(self):
        client = self.login('user')
        self.fill(client)
        page = client.get('/form2').text
        self.assertIn("addItem('stock', [", page)
        self.assertIn("addItem('loan', [", page)
        self.fill(client)
        with web.app.app_context():
            self.assertEqual((Stock.query.count(), Loan.query.count()), (1, 1))

    def test_parse_goal(self):
        cases = {
            '10년 안에 10억 모으기': (10, 100000),
            '5년 동안 1억 5천만원': (5, 15000),
            '1.5억': (None, 15000),
            '2년 안에 3,000만원': (2, 3000),
            '10년 안에 3억, 지금은 5천만원 있어': (10, 30000),
            '안녕': (None, None),
        }
        for message, expected in cases.items():
            self.assertEqual(web.parse_goal(message), expected, message)

    def test_chat_history_is_saved_and_limited(self):
        client = self.login('user')
        self.fill(client)
        for i in range(8):
            client.post('/api/chat', json={'message': f'질문 {i}'})
        with web.app.app_context():
            self.assertEqual(ChatMessage.query.count(), 16)
        # 시스템 안내 1 + 지난 메시지 + 이번 질문 1
        self.assertEqual(len(self.sent[-1]['json']['messages']), web.CHAT_HISTORY_LIMIT + 2)
        self.assertEqual(self.sent[-1]['timeout'], web.AI_TIMEOUT_SECONDS)

    def test_goal_report_works_without_api_key(self):
        client = self.login('user')
        self.fill(client)
        with mock.patch.object(web, 'CLOVA_STUDIO_TEST_API_KEY', None):
            response = client.post('/api/chat', json={'message': '10년 안에 3억 리포트 만들어줘'})
        self.assertEqual(response.json['goal'], {'timeline': 10, 'amount': 30000})
        self.assertEqual(client.get('/report?timeline=10&amount=30000').status_code, 200)

    def no_key(self):
        return mock.patch.object(web, 'CLOVA_STUDIO_TEST_API_KEY', None)

    def test_amounts_are_encrypted_in_db(self):
        client = self.login('user')
        self.fill(client, food=777)
        with web.app.app_context():
            rows = db.session.execute(text('SELECT annual_earn FROM USER_PROFILES UNION ALL SELECT amount FROM VARIABLE_EXPENSES')).scalars().all()
        self.assertTrue(rows)
        self.assertTrue(all(str(r).startswith('enc:') for r in rows))
        self.assertIn('777만원', client.get('/dashboard').text)

    def test_old_plain_db_is_upgraded(self):
        client = self.login('user')
        self.fill(client)
        with web.app.app_context():
            # 암호화하기 전 버전에서는 정수 컬럼이었다.
            db.session.execute(text('ALTER TABLE USER_PROFILES DROP COLUMN annual_earn'))
            db.session.execute(text('ALTER TABLE USER_PROFILES ADD COLUMN annual_earn INTEGER'))
            db.session.execute(text('UPDATE USER_PROFILES SET annual_earn = 6000'))
            db.session.execute(text('ALTER TABLE STOCKS DROP COLUMN ticker'))
            db.session.commit()
            web.init_db()
            stored = db.session.execute(text('SELECT annual_earn FROM USER_PROFILES')).scalar()
            self.assertTrue(stored.startswith('enc:'))
            self.assertEqual(UserProfile.query.first().annual_earn, 6000)
            self.assertIsNone(Stock.query.first().ticker)

    def test_stocks_are_valued_at_market_price(self):
        client = self.login('user')
        self.fill(client, stock_item_name=['삼성전자', '애플', '모르는 종목'], stock_ticker=['005930', 'aapl', '999999'],
                  stock_quantity=[10, 2, 3], stock_avg_price=[7, 20, 5])
        with web.app.app_context():
            # 10만원 x 10주, 200달러 x 1,500원 x 2주, 시세가 없으면 매수가 그대로
            self.assertEqual([s.value for s in Stock.query.order_by(Stock.id)], [100, 60, 15])

    def test_goal_belongs_to_owner_and_shows_progress(self):
        alice, bob = self.login('alice'), self.login('bob')
        self.fill(alice)
        self.fill(bob)
        alice.post('/goals', data={'years': 5, 'amount': 10000, 'name': '전세금'})
        with web.app.app_context():
            goal_id = Goal.query.first().id
        bob.post(f'/goals/{goal_id}/delete')
        self.assertIn('전세금', alice.get('/dashboard').text)
        self.assertNotIn('전세금', bob.get('/dashboard').text)
        alice.post(f'/goals/{goal_id}/delete')
        self.assertNotIn('전세금', alice.get('/dashboard').text)

    def test_planner_saves_inputs_and_rejects_bad_values(self):
        client = self.login('user')
        self.assertEqual(client.post('/api/plan/tax', json={'dependents': 1}).status_code, 403)
        self.fill(client)
        data = {'retire_age': 60, 'end_age': 90, 'monthly_cost': 250, 'national_pension': 100, 'monthly_saving': 50,
                'annual_return': 4, 'inflation': 2}
        self.assertEqual(client.post('/api/plan/retirement', json=data).status_code, 200)
        self.assertIn('name="monthly_cost" min="0" step="any" value="250"', client.get('/planner').text)
        self.assertEqual(client.post('/api/plan/retirement', json={**data, 'end_age': 50}).status_code, 400)
        self.assertEqual(client.post('/api/plan/retirement', json={**data, 'inflation': 'nan'}).status_code, 400)

    def test_import_replaces_only_categories_in_file(self):
        client = self.login('user')
        self.fill(client, food=50)
        file = '이용일,가맹점,이용금액\n2026-11-01,KTX,50000\n2026-12-01,티머니,70000\n'.encode('cp949')
        result = client.post('/api/import', data={'file': (io.BytesIO(file), 'card.csv')}).json
        self.assertEqual({i['category'] for i in result['items']}, {'TRANSPORT'})
        client.post('/import/apply', data={'expense_TRANSPORT': 6})
        with web.app.app_context():
            saved = {e.category.name: e.amount for e in VariableExpense.query}
        self.assertEqual((saved['FOOD'], saved['TRANSPORT']), (50, 6))

    def test_chat_calculates_without_key(self):
        client = self.login('user')
        self.fill(client)
        with self.no_key():
            for message, expected in {'채권 비중을 10% 늘리면?': '변동성', '지출을 어디서 줄일까?': '평균', '연말정산 환급': '실수령액',
                                      '대출 갚을까?': '이자', '오늘 시장 어때?': '환율', '배당주 ETF 알려줘': '배당', '내 상태 진단': '순자산'}.items():
                self.assertIn(expected, client.post('/api/chat', json={'message': message}).json['reply'], message)
        self.assertEqual(self.sent, [])

    def test_calculation_is_sent_to_ai_as_evidence(self):
        client = self.login('user')
        self.fill(client)
        client.post('/api/chat', json={'message': '지출을 어디서 줄일까?'})
        self.assertIn('서버가 계산한 결과', self.last_prompt())

    def test_survey_limits_investor_profile(self):
        client = self.login('user')
        self.fill(client)
        client.post('/survey', data={f'q{i}': 1 for i in range(1, 6)})
        self.assertIn('>안정형<', client.get('/report2').text)

    def test_every_page_and_report_api_works(self):
        client = self.login('user')
        self.fill(client)
        for url in ['/dashboard', '/report2', '/planner', '/import', '/chat', '/form1', '/form2', '/about', '/api/market',
                    '/api/simulation?shift=-2&inflation=3', '/api/products?risk=저위험', '/api/bank_products']:
            self.assertEqual(client.get(url).status_code, 200, url)
        weights = {'weights': {'예금': 50, '금': 50}, 'returns': {'예금': 3}}
        self.assertEqual(client.post('/api/what_if', json=weights).status_code, 200)
        for kind in ['spending', 'assets', 'portfolio']:
            self.assertEqual(client.post('/api/report_comment', json={'type': kind, 'timeline': 5, 'amount': 10000}).status_code, 200)


class ImporterTest(unittest.TestCase):
    def test_cancelled_payment_is_subtracted(self):
        file = '카드 내역,,,\n이용일자,이용하신곳,이용금액(원),상태\n2026.11.04,쿠팡,"129,000",정상\n2026.11.05,쿠팡,"129,000",취소\n2026.11.06,이마트,"30,000",정상\n'
        result = importer.parse('a.csv', file.encode())
        self.assertEqual([(i['name'], i['total']) for i in result['items']], [('이마트', 30000)])

    def test_unreadable_files(self):
        for name, content in [('a.pdf', b''), ('a.csv', '이름,나이\n가,1'.encode()), ('a.xlsx', b'broken')]:
            with self.assertRaises(importer.ImportFailed):
                importer.parse(name, content)


class ProductsTest(unittest.TestCase):
    def test_bank_rates_are_sorted(self):
        body = {'result': {'err_cd': '000', 'baseList': [
            {'fin_co_no': '1', 'fin_prdt_cd': 'A', 'kor_co_nm': '가은행', 'fin_prdt_nm': '예금A'},
            {'fin_co_no': '2', 'fin_prdt_cd': 'A', 'kor_co_nm': '나은행', 'fin_prdt_nm': '예금B'}], 'optionList': [
            {'fin_co_no': '1', 'fin_prdt_cd': 'A', 'save_trm': '12', 'intr_rate': 2.5, 'intr_rate2': 2.9},
            {'fin_co_no': '2', 'fin_prdt_cd': 'A', 'save_trm': '12', 'intr_rate': 2.4, 'intr_rate2': 3.1},
            {'fin_co_no': '2', 'fin_prdt_cd': 'A', 'save_trm': '6', 'intr_rate': 5, 'intr_rate2': 5}]}}
        with mock.patch('requests.get') as get:
            get.return_value.json.return_value = body
            found = products.get_bank_products('deposit', 12, 'key')
        self.assertEqual([p['bank'] for p in found], ['나은행', '가은행'])


if __name__ == '__main__':
    unittest.main()
