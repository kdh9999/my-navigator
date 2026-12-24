# -*- coding: utf-8 -*-
import requests
import json
import os
import uuid
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '.env'))

class HyperCLOVATuningClient:
    """
    HyperCLOVA X 최신 튜닝 생성 API 클라이언트입니다.
    이 클래스는 Clova Studio의 공식 API 명세를 따릅니다.
    """
    def __init__(self, host: str, uri: str, api_key: str):
        self.host = host
        self.uri = uri
        self.api_key = api_key

    def create_tuning_task(self, payload: dict):
        """
        주어진 payload로 튜닝 작업을 생성하는 API를 호출합니다.
        """
        # 학습 생성 API의 공식 인증 방식인 'Authorization' 헤더만 사용합니다.
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "X-NCP-CLOVASTUDIO-REQUEST-ID": str(uuid.uuid4()),
            "Content-Type": "application/json; charset=utf-8"
        }
        
        # API 서버에 POST 요청을 보냅니다.
        response = requests.post(
            self.host + self.uri,
            headers=headers,
            json=payload
        )
        
        # 요청이 실패하면 오류를 발생시킵니다.
        response.raise_for_status()
        return response.json()


if __name__ == "__main__":
    # --- 1. 사용자 정보 입력 ---

    # [중요] CLOVA Studio 서비스 자체의 [API 키] > [테스트] 탭에서 발급받은 키
    # 이 키는 'nv-'로 시작합니다.
    CLOVA_STUDIO_TEST_API_KEY = os.environ["CLOVA_STUDIO_TEST_API_KEY"]

    # [중요] [마이페이지] > [인증키 관리]에서 발급받은 Object Storage 접근용 키
    OBJECT_STORAGE_ACCESS_KEY = os.environ["OBJECT_STORAGE_ACCESS_KEY"]
    OBJECT_STORAGE_SECRET_KEY = os.environ["OBJECT_STORAGE_SECRET_KEY"]
    
    # 데이터셋이 저장된 Object Storage 정보
    BUCKET_NAME = os.environ["OBJECT_STORAGE_BUCKET"]
    FILE_PATH = "tuning_dataset_final.csv"  # 버킷 이름은 제외하고, 버킷 내부의 경로만 입력합니다.
    
    # --------------------------

    # 2. 튜닝 API 클라이언트 생성
    # 공식 가이드라인에 명시된 URL과 인증키를 사용합니다.
    client = HyperCLOVATuningClient(
        host="https://clovastudio.stream.ntruss.com",
        uri="/tuning/v2/tasks",
        api_key=CLOVA_STUDIO_TEST_API_KEY
    )

    # 3. API에 전송할 요청 데이터(Payload) 정의
    # 이 데이터는 튜닝 작업의 상세 설정을 담고 있습니다.
    request_data = {
        "name": "MyNavigator-DASH-001",   # 튜닝 작업의 이름
        "model": "HCX-DASH-001",                     # 튜닝의 기반이 될 모델
        "tuningType": "PEFT",                   # 튜닝 방식
        "trainEpochs": 8,                       # 학습 반복 횟수
        "learningRate": 1e-5,                   # 학습률
        "trainingDatasetBucket": BUCKET_NAME,   # 데이터셋이 저장된 버킷 이름
        "trainingDatasetFilePath": FILE_PATH,   # 버킷 내의 파일 경로
        "trainingDatasetAccessKey": OBJECT_STORAGE_ACCESS_KEY,
        "trainingDatasetSecretKey": OBJECT_STORAGE_SECRET_KEY
    }

    # 4. 튜닝 작업 생성 실행 및 결과 출력
    try:
        print("--- 하이퍼클로바X에 튜닝 작업을 요청합니다 ---")
        # 저장소 접근 키는 화면에 출력하지 않는다.
        printable = {k: v for k, v in request_data.items() if not k.endswith("Key")}
        print("요청 데이터:", json.dumps(printable, indent=2, ensure_ascii=False))
        
        result = client.create_tuning_task(request_data)
        
        print("\n✅ 튜닝 작업 생성 성공!")
        print(json.dumps(result, indent=2, ensure_ascii=False))
        print(f"\n[중요] 학습 작업 ID: {result.get('result', {}).get('id')}")
        print("위 ID를 사용하여 학습 조회 API로 진행 상태를 확인할 수 있습니다.")

    except requests.exceptions.HTTPError as err:
        print("\n❌ 튜닝 작업 생성 실패")
        print(f"HTTP 오류: {err}")
        if err.response is not None:
            print(f"서버 응답: {err.response.text}")
