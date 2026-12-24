# -*- coding: utf-8 -*-
import requests
import json
import os
import uuid
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '.env'))

class HyperCLOVATuningChecker:
    """
    HyperCLOVA X 튜닝 작업의 상태를 조회하는 API 클라이언트입니다.
    """
    def __init__(self, host: str, api_key: str):
        self.host = host
        self.api_key = api_key

    def get_task_status(self, job_id: str):
        """
        주어진 job_id에 해당하는 튜닝 작업의 상태를 조회합니다.
        """
        uri = f"/tuning/v2/tasks/{job_id}"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json; charset=utf-8"
        }
        
        response = requests.get(self.host + uri, headers=headers)
        response.raise_for_status()
        return response.json()


if __name__ == "__main__":
    # --- 1. 사용자 정보 입력 ---

    # [중요] CLOVA Studio 서비스 자체의 [API 키] > [테스트] 탭에서 발급받은 키
    CLOVA_STUDIO_TEST_API_KEY = os.environ["CLOVA_STUDIO_TEST_API_KEY"]

    # [중요] 'start_tuning.py' 실행 성공 후 터미널에 출력된 학습 작업 ID
    TUNING_JOB_ID = os.environ["TUNING_JOB_ID"]
    
    # --------------------------

    # 2. 튜닝 조회 클라이언트 생성
    checker = HyperCLOVATuningChecker(
        host="https://clovastudio.stream.ntruss.com",
        api_key=CLOVA_STUDIO_TEST_API_KEY
    )

    # 3. 학습 상태 조회 실행 및 결과 출력
    try:
        print(f"--- 튜닝 작업 '{TUNING_JOB_ID}'의 상태를 조회합니다 ---")
        result = checker.get_task_status(TUNING_JOB_ID)
        
        print("\n✅ 상태 조회 성공!")
        print(json.dumps(result, indent=2, ensure_ascii=False))

        # 4. 최종 결과 분석 및 안내
        status = result.get('result', {}).get('status')
        if status == 'SUCCEEDED':
            # 튜닝이 성공적으로 완료되었을 때, 가장 중요한 'tuningModelId'를 추출
            fine_tuned_model_id = result.get('result', {}).get('tuningModelId')
            print("\n" + "="*50)
            print("🎉 튜닝이 성공적으로 완료되었습니다! 🎉")
            print(f"[중요] 완성된 모델 ID: {fine_tuned_model_id}")
            print("app.py는 .env의 TUNING_JOB_ID로 튜닝된 모델을 호출합니다.")
            print("="*50)
        elif status in ['RUNNING', 'WAIT']:
            print(f"\n>> 현재 상태: {status} (학습 진행 중...)")
            print(">> 잠시 후 다시 실행하여 완료 여부를 확인해주세요.")
        elif status == 'FAILED':
             failure_reason = result.get('result', {}).get('statusInfo', {}).get('failureReason', '알 수 없는 오류')
             print(f"\n❌ 튜닝에 실패했습니다. (실패 사유: {failure_reason})")


    except requests.exceptions.HTTPError as err:
        print("\n❌ 상태 조회 실패")
        print(f"HTTP 오류: {err}")
        if err.response is not None:
            print(f"서버 응답: {err.response.text}")
