import os
import sys
import tempfile
import unittest
from unittest import mock

_tmp = tempfile.TemporaryDirectory()
os.environ['DATABASE_URL'] = 'sqlite:///' + os.path.join(_tmp.name, 'test.db').replace('\\', '/')
os.environ['CLOVA_STUDIO_TEST_API_KEY'] = 'test'
os.environ['TUNING_JOB_ID'] = 'test'
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as web  # noqa: E402
from models import ChatMessage, ExpenseCategoryEnum, Loan, Stock, Users, db  # noqa: E402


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

    def login(self, name):
        client = web.app.test_client()
        client.post('/register', data={'username': name, 'password': 'pw'})
        client.post('/login', data={'username': name, 'password': 'pw'})
        return client

    def fill(self, client, food=50, household_size=''):
        client.post('/form1', data={'age': 30, 'annual_earn': 6000, 'career_years': 3, 'household_size': household_size})
        data = {f'expense_{c.name}': 0 for c in ExpenseCategoryEnum}
        data.update(expense_FOOD=food, expense_TRAVEL=20, expense_ETC=5, savings_amount=1000, fixed_expense=50,
                    real_estate_value=0, private_pension_value=0,
                    stock_item_name=['삼성전자'], stock_quantity=[10], stock_avg_price=[7],
                    loan_name=['학자금'], loan_principal=[500], loan_rate=[2.5])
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
            response = client.post('/api/chat', json={'message': f'질문 {i}'})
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


if __name__ == '__main__':
    unittest.main()
