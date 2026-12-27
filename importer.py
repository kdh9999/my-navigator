"""은행, 카드사에서 받은 거래 내역 파일을 읽어 월 지출로 정리한다. 파일과 거래 내역은 저장하지 않는다."""
import csv
import io
import re
import zipfile

import pandas as pd

HEADERS = {
    'date': ('이용일', '거래일', '승인일', '매출일', '사용일', '날짜', '일자'),
    'name': ('가맹점', '이용하신곳', '이용처', '사용처', '거래처', '적요', '내용', '기재'),
    'amount': ('출금', '찾으신금액', '이용금액', '승인금액', '사용금액', '결제금액', '매출금액', '거래금액', '금액'),
}
CANCEL_WORDS = ('취소', '환불')
MAX_ROWS = 20000

# 위에 있는 규칙을 먼저 본다.
RULES = [
    ('FOOD', ('이자카야',)),
    ('FINANCE', ('이자', '보험', '생명', '화재', '수수료')),
    ('HOUSING', ('월세', '임대료', '관리비', '부동산')),
    ('TRANSPORT', ('택시', '버스', '지하철', '철도', '코레일', 'KTX', 'SRT', '티머니', '교통', '주유', '오일뱅크', '칼텍스', 'S-OIL', '주차', '하이패스', '쏘카')),
    ('UTILITIES', ('한국전력', '한전', '도시가스', '수도', 'SKT', 'SK텔레콤', 'KT', 'LG유플러스', 'LGU', '통신')),
    ('PET', ('동물', '펫', '애견')),
    ('MEDICAL', ('병원', '의원', '약국', '치과', '한의원', '안과', '피부과', '내과', '메디')),
    ('EDUCATION', ('학원', '교육', '대학교', '클래스', '인프런', '서점', '교보문고', '예스24', '알라딘')),
    ('PARENTING', ('어린이집', '유치원', '키즈', '베이비', '유아')),
    ('TRAVEL', ('항공', '호텔', '여행', '야놀자', '여기어때', '에어비앤비', '리조트', '펜션', '면세점')),
    ('CULTURE', ('CGV', '메가박스', '롯데시네마', '넷플릭스', 'NETFLIX', '유튜브', 'YOUTUBE', '티빙', '웨이브', '멜론', '스포티파이', '공연', '영화')),
    ('HOBBY', ('헬스', '피트니스', '필라테스', '골프', '당구', '볼링', 'PC방', '피씨방', '노래', '게임', 'STEAM')),
    ('BEAUTY', ('미용', '헤어', '올리브영', '무신사', '유니클로', 'ZARA', '자라', '네일', '화장품', '의류', '지그재그')),
    ('SOCIAL', ('축의', '부의', '경조', '화환', '꽃')),
    ('FOOD', ('마트', '편의점', 'GS25', 'CU', '씨유', '세븐일레븐', '이마트', '홈플러스', '식당', '카페', '커피', '스타벅스', '이디야', '투썸',
              '배달의민족', '우아한형제들', '요기요', '쿠팡이츠', '치킨', '피자', '버거', '맥도날드', '롯데리아', '김밥', '분식', '베이커리',
              '파리바게뜨', '뚜레쥬르', '컬리', '정육', '반찬', '국밥', '푸드')),
]


class ImportFailed(ValueError):
    """사용자에게 그대로 보여 줄 수 있는 파일 오류"""


def _read_table(filename, content):
    name = filename.lower()
    try:
        if name.endswith('.xlsx'):
            return pd.read_excel(io.BytesIO(content), header=None, dtype=str, nrows=MAX_ROWS, engine='openpyxl')
        if name.endswith('.csv'):
            for encoding in ('utf-8-sig', 'cp949'):
                try:
                    text = content.decode(encoding)
                except UnicodeDecodeError:
                    continue
                return pd.DataFrame(list(csv.reader(io.StringIO(text)))[:MAX_ROWS])
            raise ImportFailed('파일의 글자 형식을 읽을 수 없습니다. UTF-8이나 CP949로 저장한 CSV를 올려주세요.')
    except (ValueError, KeyError, OSError, zipfile.BadZipFile, csv.Error) as e:
        if isinstance(e, ImportFailed):
            raise
        raise ImportFailed('파일을 읽을 수 없습니다. 내려받은 원본 파일인지 확인해주세요.') from e
    raise ImportFailed('CSV 또는 XLSX 파일만 올릴 수 있습니다. XLS 파일은 엑셀에서 XLSX로 다시 저장해주세요.')


def _find_columns(table):
    """제목 줄과 날짜, 내용, 금액 열의 위치를 찾는다."""
    for i, row in table.head(40).iterrows():
        cells = [re.sub(r'\s', '', str(c)) if c is not None else '' for c in row]
        found = {}
        for field, words in HEADERS.items():
            for word in words:
                column = next((j for j, c in enumerate(cells) if word in c and j not in found.values()), None)
                if column is not None:
                    found[field] = column
                    break
        if len(found) == len(HEADERS):
            return i, found
    raise ImportFailed('날짜, 내용(가맹점), 금액 열을 찾지 못했습니다. 제목 줄이 있는 거래 내역인지 확인해주세요.')


def _to_won(text):
    digits = re.sub(r'[^\d.\-]', '', str(text or ''))
    try:
        return float(digits)
    except ValueError:
        return 0


def _to_month(text):
    match = re.search(r'(\d{4})\D{0,2}(\d{1,2})', str(text or ''))
    if match and 1 <= int(match.group(2)) <= 12:
        return f'{match.group(1)}-{int(match.group(2)):02d}'
    return None


def categorize(name):
    text = name.upper().replace(' ', '')
    for category, words in RULES:
        if any(w in text for w in words):
            return category
    return 'ETC'


def parse(filename, content):
    """가맹점별 합계와 분류를 돌려준다. 금액은 원 단위다."""
    table = _read_table(filename, content)
    header, columns = _find_columns(table)
    merchants, months, count = {}, set(), 0
    for _, row in table.loc[header + 1:].iterrows():
        month, amount = _to_month(row[columns['date']]), _to_won(row[columns['amount']])
        if not month or amount == 0:
            continue
        name = str(row[columns['name']] or '').strip()[:60] or '내용 없음'
        # 취소 건은 금액이 음수이거나, 양수로 적고 상태 칸에 '취소'라고 쓴다.
        if amount > 0 and any(w in str(c) for c in row for w in CANCEL_WORDS):
            amount = -amount
        item = merchants.setdefault(name, {'name': name, 'count': 0, 'total': 0, 'category': categorize(name)})
        item['count'] += 1
        item['total'] += round(amount)
        months.add(month)
        count += 1
    if not merchants:
        raise ImportFailed('읽을 수 있는 거래가 없습니다. 출금이나 이용 금액이 있는 내역인지 확인해주세요.')
    items = sorted((m for m in merchants.values() if m['total'] > 0), key=lambda m: -m['total'])
    return {'months': sorted(months), 'count': count, 'items': items}
