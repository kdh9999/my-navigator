"""소득, 자산, 대화처럼 민감한 값을 암호화해서 DB에 저장한다.

Fernet(AES-128-CBC + HMAC-SHA256)을 쓴다. 키는 DATA_KEY 환경 변수에서 읽고,
없으면 instance/data.key를 한 번만 만들어 계속 쓴다. 키를 잃으면 값을 되살릴 수 없다.
"""
import json
import os

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import Text
from sqlalchemy.types import TypeDecorator

PREFIX = 'enc:'
_fernet = None


def init_key(key_path, env_key=None):
    """암호화 키를 준비한다. 앱을 시작할 때 한 번 부른다."""
    global _fernet
    if env_key:
        key = env_key.encode()
    elif os.path.exists(key_path):
        with open(key_path, 'rb') as f:
            key = f.read().strip()
    else:
        key = Fernet.generate_key()
        os.makedirs(os.path.dirname(key_path), exist_ok=True)
        # 처음부터 소유자만 읽을 수 있는 파일로 만든다.
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'wb') as f:
            f.write(key)
    _fernet = Fernet(key)


def encrypt(value):
    return PREFIX + _fernet.encrypt(json.dumps(value, ensure_ascii=False).encode()).decode()


def decrypt(stored):
    try:
        return json.loads(_fernet.decrypt(stored[len(PREFIX):].encode()))
    except InvalidToken as e:
        raise RuntimeError('저장된 값을 풀 수 없습니다. DATA_KEY 또는 instance/data.key가 저장할 때와 같은지 확인하세요.') from e


class Encrypted(TypeDecorator):
    """숫자, 글, 사전을 암호화해 저장하는 컬럼. 암호화 전에 저장된 값은 그대로 읽는다."""
    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else encrypt(value)

    def process_result_value(self, value, dialect):
        if isinstance(value, str) and value.startswith(PREFIX):
            return decrypt(value)
        return value
