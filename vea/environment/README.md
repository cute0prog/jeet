# VEA 환경 기준

이 폴더에는 `EnvFreeze`로 **실제 개인 PC의 검증된 환경**을 기록합니다.
이 패키지는 현재 설치를 추정한 requirements를 제공하지 않습니다.

생성 파일:

- `requirements.lock.txt`: 실제 설치 패키지의 고정 버전 목록
- `requirements.torch.txt`: PyTorch 계열 CUDA/CPU wheel의 버전 목록
- `environment_contract.json`: Python 버전, 핵심 버전, wheel 출처, 두 requirements 해시

사용자 로그에서 확인한 기준은 Python 3.10.10 64-bit, torch 2.5.1+cu121,
NeuralForecast 3.1.9, PyTorch Lightning 2.5.6입니다. 실제 실행 시 재확인합니다.
개인 PC의 실제 scikit-learn 등은 원논문 환경과 다를 수 있으므로 자동 업그레이드하지 않습니다.

기존 C: 환경은 경로가 유효하면 계속 사용할 수 있습니다. `.venv` 폴더를 D:나 다른 PC로
단순 이동해서 재사용하지 않습니다. `EnvCreate`는 각 PC의 `vea/.venv_paper310`에 다시 설치합니다.
설치는 고정된 PyTorch wheel을 먼저 설치하고 나머지 고정 패키지를 설치합니다.
`pip install -U` 전체 최신화는 수행하지 않습니다.

공개 가능한 기준 파일과 별도로, 절대 경로와 GPU 정보 및 원시 freeze는 `.local/environment`에 기록됩니다.
직접 URL/로컬 편집 설치가 포함된 freeze는 자동 portable lock 생성에서 중단합니다.
이 requirements는 설치 버전 목록이며 wheel 저장소나 플랫폼 독립적인 완전 lock은 아닙니다.
사용자 Windows에서 실제 설치와 CUDA 연산 검증이 필요합니다.
