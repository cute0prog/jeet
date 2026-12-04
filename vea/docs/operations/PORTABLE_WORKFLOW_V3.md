# VEA D: 작업공간·Git·주말 최소 점검·월요일 이관 계획 V3

작성일: 2026-12-04, Asia/Seoul.
적용: 현재 개인 PC `D:\jeet\vea`, 원격 `https://github.com/cute0prog/jeet.git`.
선행: VEA 전수 군집화·300⊂600 표본 설계 V2.
상태: 관리 도구와 실행 순서를 준비한 단계. VEA 원시 분석·8개 모델 학습 완료 결과가 아님.

## 1. 이번에 정하는 운영 방식

저장소는 `D:\jeet` 하나로 두고 VEA의 `code/docs/inputs/results` 기존 구조를 유지한다.
GitHub는 소스·설정·정리된 문서를 동기화한다. 원본·캐시·checkpoint·예측·결과는 별도 인계 폴더로 옮긴다.
Python 가상환경은 각 PC에서 다시 만든다. 한 번에 한 PC에서 코드를 수정하고 한 학습 작업만 실행한다.
초기에는 `main` 또는 원격의 실제 기본 branch 하나로 충분하다. 복잡한 branch/서버/Docker/DVC/MLflow/LFS를 필수로 도입하지 않는다.

이번 도구에는 `Run` 명령이나 VEA 학습 실행기가 없다. Git/환경/파일 이관 지원은 실제 도구로 제공하고,
과학 runner의 기능·완료 기준·주말 범위는 아래와 같이 구체화한다.
기존 Stage13 승인 자료와 원논문 결과를 새로운 탐색 결과로 덮어쓰지 않는다.

## 2. 폴더와 관리 경계

| 경로 | 용도 | Git |
|---|---|---|
| `D:\jeet\tools` | 공통 PowerShell 진입점과 관리 모듈 | 포함 |
| `vea\code` | 단일 활성 VEA 과학 소스 | 포함 |
| `vea\scripts` | 향후 VEA 분석/학습 실행 진입점 | 포함 |
| `vea\configs` | PC 경로를 제외한 공통 설정 | 포함 |
| `vea\environment` | 실제 환경의 버전 기준·설치 출처 | 포함 |
| `vea\docs\operations` | 정리된 운영·실험 계획 | 포함 |
| `vea\docs\directives` | 받은 지시서·reference_source·evidence | 제외, 필요시 인계 |
| `vea\inputs` | 공개 원본 및 metadata | 제외, 최초 한 번 복사 |
| `vea\cache` | 시간 자료·마스크·W168·전수 라벨·고정 표본 | 제외, 복사해 재처리 절약 |
| `vea\results\<run_id>` | 설정·job 상태·모델·예측·지표·보고 | 제외, run 단위 보존 |
| `vea\.venv_paper310` | PC별 가상환경 | 제외, PC에서 재생성 |
| `.local` | PC의 Python 경로·환경 점검·실행 표식 | 제외 |
| `eweld` | 기존 EWELD 작업 | 이번 초기 자동 등록 대상 제외 |

화면의 docs/directives 아래에는 원본 참고 소스·입력·증거가 있다. docs 전체를 Git에 추가하지 않는다.
EWELD 활성 소스 경로는 그 전담과 확인 후 같은 저장소의 명시적 허용 경로로 추가할 수 있다.
현재 VEA 도구가 EWELD 폴더를 정리·이동하거나 일괄 stage하지 않는다.

과학 코드에서는 `D:`와 사용자명을 상수로 넣지 않는다. repo root에서 `vea`를 찾고 나머지는 상대 경로로 계산한다.
작업폴더의 실제 경로가 다른 PC에서 달라져도 데이터·실험 identity는 유지한다.
공통 경로 계약은 `vea/configs/portable_paths.json`에 기록했다.

## 3. Git을 처음 사용하는 경우의 의미

Git은 소스의 버전 기록이고 GitHub는 그 기록을 공유하는 원격 보관소이다.
`commit`은 코드·설정의 버전을 저장하는 행위이고, 학습의 `.ckpt` 파일과는 다른 개념이다.

| 동작 | 의미 | 사용 시점 |
|---|---|---|
| GitSetup | 기존 D: 작업폴더와 원격 저장소 연결 | 첫 한 번 |
| Status | branch·변경 파일·등록 경계 확인 | 작업 전후 |
| Save | 허용 파일을 stage하고 로컬 commit 생성 | 수정 단위 완료 후 |
| Push | 로컬 commit을 GitHub로 전송 | 다른 PC에서 이어가기 전 |
| Pull | 원격 변경을 현재 PC에 반영 | 새 작업 시작 전 |

`Save`만 하면 다른 컴퓨터에는 전달되지 않는다. `Push`까지 해야 한다.
학습 결과 폴더는 의도적으로 Git에서 제외하므로 Push가 결과 파일을 운반하지 않는다.
큰 파일을 Git 이력에 넣지 않는 정책이다. GitHub의 공식 파일 제한과 별도로 도구는 5 MiB 이상 파일도 검토 대상으로 막는다.

초기 연결은 실제 원격 상태에 따라 처리한다.

- 원격이 비어 있으면 기존 폴더에서 `git init`하고 연결한다.
- 원격에 README/초기 commit이 있으면 그 이력을 먼저 가져오고 기존 파일과 충돌하는지 확인한다.
- 인증/접근 실패는 빈 저장소로 처리하지 않는다.
- 기존 Git 저장소가 있으면 root/origin을 확인한다. 다른 원격을 자동 변경하지 않는다.
- 이미 Git에 들어간 금지 파일은 `.gitignore`를 써도 자동 제거되지 않으므로 별도 보고한다.

GitSetup은 초기 README가 있다는 이유로 force push나 무관한 이력 강제 병합을 하지 않는다.
Pull은 fast-forward만 허용하고, 기존 변경이나 갈라진 이력은 확인하도록 보고한다.
자동 stash/reset-hard/clean/force-push는 제공하지 않는다.

작성 시 공개 웹 조회에서는 사용자 저장소 내용을 확인하지 못했다. 공개/비공개 또는 빈 저장소라고 단정하지 않는다.
Git for Windows의 Credential Manager 브라우저 로그인은 사용자 PC에서 진행한다.
이 도구는 GitHub 계정의 암호·토큰을 받거나 코드에 저장하지 않는다.

## 4. 환경 이동

개인 PC에서 사용자 로그로 확인한 것은 Python 3.10.10 64-bit, torch 2.5.1+cu121,
NeuralForecast 3.1.9, PyTorch Lightning 2.5.6, CUDA available=True, GTX1080이다.
사무실 GPU/드라이버/메모리는 이번 대화에서 확인하지 않았다. 다른 프로젝트 PC 사양을 대신 적지 않는다.

기존 C: 가상환경 경로가 유효하면 D: 자료를 처리할 때 계속 사용할 수 있다.
가상환경 폴더를 통째로 이동하면 내부 절대 경로가 맞지 않을 수 있으므로 같은 PC의 C:→D: 이동도 재생성이 원칙이다.
당장 정상 환경을 바꾸는 대신 EnvCheck/EnvFreeze로 실제 상태를 기록하고, 사무실에서 EnvCreate로 재설치한다.

환경 도구의 역할:

1. EnvCheck: 실제 Python/bitness, 핵심 import, 8개 모델 클래스, 작은 CUDA 연산, pip check, 환경 차이 기록.
2. EnvFreeze: 현재 패키지 고정 버전과 PyTorch wheel 출처 저장. 패키지 설치/업그레이드 없음.
3. EnvCreate: 같은 Python patch 버전과 고정 패키지로 새 PC의 `vea/.venv_paper310` 구성.

일부 패키지는 원논문 환경과 다를 수 있다. 원 ZIP은 scikit-learn 1.7.2를 기록하지만 개인 PC의 실제 버전은 EnvCheck가 권위이다.
원 requirements로 정상 개인 PC를 무조건 덮어 설치하지 않는다. 검증된 개인 PC 기준을 사무실에서 우선 재현하고 차이를 기록한다.
Torch CUDA wheel은 공식 cu121 index에서 먼저 설치한다. 나머지는 실제 pin 목록으로 설치하며 전체 최신화를 하지 않는다.
환경 기준 파일은 Git의 줄바꿈 정규화 후에도 해시가 유지되도록 UTF-8 LF로 생성한다.

freeze는 설치 패키지 버전 목록이다. 모든 wheel의 오프라인 보관, OS/GPU bitwise 재현, 과학 결과 PASS를 의미하지 않는다.
EnvCheck에서 모델 클래스를 import한 것은 해당 모델 학습·전이·메모리 사용의 실제 검증과 다르다.

## 5. 주말과 월요일의 구체적인 목표

현재 날짜 기준 주말은 2026-12-05~06, 다음 월요일은 2026-12-07이다.
아래 날짜는 작업 순서를 제안한 것이며 실행 시간 보장이 아니다.

### 금요일/주말 시작: 관리와 데이터 정의 고정

- 관리 파일 설치, GitSetup, EnvCheck/Freeze, 첫 Save/Push.
- 기존 V2의 단위 판정을 원본 README/metadata와 대조하고, 15분→시간 집계 규칙 및 ID/시간축을 검증.
- V2의 TRAIN 적격 모집단과 전체 W168 작성.
- 원논문의 세 K5 방법을 전수에 적용하고 주 spectral 고정.
- 동일한 300⊂600 ID·층별 배정·포함확률·라벨을 생성하고 대표성 보고서 작성.
- 캐시·라벨·표본 identity를 고정하여 이후 모델 테스트가 같은 입력을 사용하게 한다.

TRAIN: 2016-01-01~07-01, MONITOR: 07-01~08-01, DEV: 08-01~10-01, RESERVED: 10-01~2017-01-01.
시작 포함/끝 제외. 주말에 RESERVED 예측·오차·튜닝을 수행하지 않는다.
기존 V2의 표본·누수·가중 성능 해석은 유지한다. 경로만 바뀌었다고 군집/표본을 새로 추첨하지 않는다.

### 토요일: 8개 모델을 seed 하나로 끝까지 연결

원논문의 8개 backbone:
DLinear, NLinear, TiDE, TSMixer, iTransformer, PatchTST, N-BEATS, N-HiTS.

먼저 모든 모델의 Global/전체 주 군집 생성자와 전이 가능한 파라미터 shape를 확인한다.
그다음 실제 S300을 사용해, 각 모델에서 Global + 대표 군집 FullFT + 대표 군집 L2-SP를 짧게 실행한다.
대표 군집은 S300에서 업체 수가 가장 큰 주 군집, 동률은 고정 label 순서로 정한다.
오차가 좋은 군집을 보고 선택하지 않는다.

운영 제안:

- seed=42 하나.
- H168/h24, 실제 train window step=24의 적용 확인.
- Global 50 steps, 적응 20 steps 정도로 시작; validation 간격은 10 등으로 줄여 적어도 한 번 수행.
- DEV의 고정된 7일(8월 1~7일) 예측, 데이터로 정의한 공통 유효 키 사용.
- 학습→best/last 저장→재로딩→예측→MAE/gain→fixed shrinkage→결과 파일까지 연결.
- 기술 점검 alpha=1e-4는 함수 경로 확인 목적. 원논문 전체 최종 계수 전이로 표시하지 않는다.
- GPU 메모리와 시간을 측정하고 batch 조정 이력 기록.

명목 학습 상태 수는 8×3=24개다. 구조적 전이 불가/fallback은 실제 학습 완료와 구분한다.
이 단계는 '모델별 대표 군집 실행 경로 점검'이며 전체 5군집 성능 검증이 아니다.
정적 5군집 호환성 확인도 모든 군집의 GPU forward/OOM을 실측한 것과 다르다.

### 일요일: DLinear 전체 군집 scout와 이관 시험

V2의 DLinear, S300, spectral 전체 주 군집, seed42 구성으로 Global+FullFT+L2-SP를 실행한다.
활성 군집 5개라면 11개 학습 상태이고 Global 1,000/적응 300 steps 상한을 기본으로 한다.
DEV 전체 8~9월을 사용한다. 이 scout는 50/20-step 기술 점검과 다른 실험이다.

여유가 있으면 DLinear에 seed123·777을 추가한다.
Global+L2-SP만 추가하면 2×6=12개, FullFT까지 똑같이 추가하면 2×11=22개다.
FullFT가 seed42만 있으면 3-seed 방법과 동일한 반복 비교처럼 합치지 않는다.
1-seed에서는 계층적 shrinkage의 seed 안정성 항을 완전히 검증했다고 쓰지 않는다.

주말의 우선순위는 모든 모델의 한 번의 실행 경로가 동작하는지 확인하는 것이다.
모든 모델×3 seeds를 먼저 돌려 오류 수정 후 전체를 다시 수행하는 비용을 만들지 않는다.
검증된 code/config/environment를 저장하고 작은 작업의 중단·재실행/이관 동작을 시험한다.

### 월요일: 같은 입력·코드로 장시간 실행

사무실에서 clone/Pull→EnvCreate→인계 Verify/Import→EnvCheck를 수행한다.
긴 프로필의 모델별 seed42를 우선 진행하고, 실패를 해결한 뒤 seed123·777로 확대한다.
300/600 중 선택, 전체 군집 비교, FullFT/Scratch/대안 partition의 범위는 실측 시간표에서 고정한다.
V2에서 정한 600 후보를 재사용한다. 600 Global을 새로 학습하면 새 anchor와 적응 계보를 만든다.
주말 smoke 완료 marker를 장시간 학습의 완료 결과로 인정하지 않는다.

## 6. 원 소스에서 확인한 모델별 주의점

원 ZIP의 `src/jeet_final/stage07_adaptive_global.py::build_model`은 TSMixer와 iTransformer에 `n_series`를 전달한다.
따라서 300→군집 크기, 300→600, 300→전체 N 추론에서 모델 형상이 그대로라고 가정하지 않는다.
전이 parameter 이름/shape/비율을 실제 계산하며, 원논문의 특정 TSMixer fallback 셀을 VEA에 그대로 복사하지 않는다.

TiDE에는 temporal decoder LayerNorm 관련 원 builder 호환 처리 계보가 있다.
Global과 적응에 서로 다른 builder를 쓰지 않는다. 사용·탈락 생성자 인자 목록을 저장한다.
특히 원 builder의 공통 설정에 step_size가 명시되지 않은 부분이 있으므로 VEA stride24 적용을 별도 확인해야 한다.

원논문의 PatchTST α=0.01, N-HiTS α=0.1은 DLinear α=1e-4와 다르다.
기술 smoke에서 공통 값을 쓰는 것과 과학 실험의 계수 선택은 구분한다.
월요일 계수는 원계수 전이 또는 VEA 사전 개발 규칙 중 무엇을 쓰는지 명시한다.

## 7. 여러 PC에서 이어 실행하는 방식

### A. 완료 job 재사용 — 기본 지원 목표

원하는 동작은 '완료된 작업의 파일을 확인해 건너뛰고 예정/미완료 작업부터 진행'이다.
완료 marker만 존재한다고 건너뛰지 않고 필요한 모델·예측·지표와 해시를 확인해야 한다.

과학 job identity에 포함할 항목:

- 관련 과학 소스의 콘텐츠 hash, 데이터/변환 identity.
- 정렬된 사업장 ID, 전수 partition, 고정 cohort, 평가 키 identity.
- backbone, family, seed, H/h, α, scaler, window/batch/validation/step 예산.
- 대응 Global anchor hash와 핵심 라이브러리 기준.

Git commit은 이관 버전과 provenance로 기록한다. 문서만 수정한 commit 때문에 같은 과학 코드의 완료 job을 무조건 버리지 않도록,
후속 runner는 실제 과학 소스·설정 hash도 별도로 사용한다.
PC 이름·절대 경로는 job identity에 넣지 않고 attempt metadata로 기록한다.
GPU/드라이버/환경 차이는 provenance로 남기며, 호환성 확인 없이 학습 상태 복원을 강행하지 않는다.

권장 상태: planned/running/completed/failed/interrupted. 구조적 Global fallback은 별도 reason/type을 가진다.
각 재시도는 attempt 기록을 남기고 이전 실패 파일을 같은 이름으로 지우지 않는다.
결과는 `results/<run_id>/jobs/<job_id>`처럼 run/job 단위로 저장한다.

### B. 중단 checkpoint 복원 — 원 구현 계보는 있으나 VEA 이식 시험 필요

원 Stage07/08 worker에는 `Trainer.fit(..., ckpt_path=last.ckpt)` 및 save_last checkpoint 구현이 있다.
L2-SP anchor는 검증된 Global state에서 재구성한다. 따라서 last.ckpt만 단독 복사해서는 충분하지 않다.

이관해야 할 학습 상태:

- best state: 평가/선택된 Global 기준용.
- last checkpoint: optimizer/scheduler/step 등 훈련 재개용.
- Global anchor 파일/hash, 생성자·scaler·window·ID 순서·설정.
- job 상태 및 이전 attempt 기록.

명시적인 모든 RNG 상태의 복원은 확인하지 못했고 원 worker에는 seed 재설정도 있다.
다른 PC에서 중단 없는 실행과 같은 minibatch 순서·bitwise 결과를 보장한다고 쓰지 않는다.
VEA 새 runner에서 짧은 중단→재개 시험을 한 뒤 지원 상태를 기록해야 한다.

현재 제공하는 Git/환경/인계 도구가 과학 runner의 job 재사용이나 Trainer resume를 대신 구현한 것은 아니다.
주말 인계는 현재 job을 끝낸 뒤 다음 job부터 이어가는 방식이 가장 단순하다.

## 8. 실제 파일 인계

GitHub에 Push한 코드와 같은 commit을 다른 PC에서 받는다.
비추적 데이터는 외장 SSD 등의 인계 폴더로 복사한다.
첫 이관은 inputs를 포함하고, 이후 원본이 동일하면 cache/results 중심으로 전달한다.

Export는 다음을 기록한다.

- 코드 commit/branch 및 작업폴더의 변경 상태.
- 선택한 원본·캐시·결과·기존 지시서 파일의 상대 경로·크기·SHA256.
- 환경 보고 등 PC metadata(다른 PC의 활성 설정으로 자동 복원하지 않음).
- 최종 manifest와 완료 표식.

대형 원시 데이터의 반복 ZIP 압축을 기본으로 하지 않는다. 일반 폴더로 복사한 뒤 해시를 확인한다.
복사 중 바뀐 파일, 다른 내용의 대상 파일, workspace 안으로 재귀 복사하는 경로는 오류로 보고한다.
Import는 사전 검증 후 누락된 파일만 추가하며, 같은 파일은 건너뛴다. 다른 내용의 기존 결과는 덮어쓰지 않는다.
인계 후 변경된 bundle이나 다른 commit의 작업폴더에는 같은 결과라고 표시하지 않는다.

과학 runner는 실행 중 `.local/vea-active-run.json`을 유지하고 정상 종료 시 정리하는 계약을 사용하도록 한다.
관리 도구는 이 표식이 있으면 코드 변경/인계 등 관련 작업을 중단한다.
이 표식은 아직 없는 과학 runner가 이미 만들어 주고 있다는 뜻이 아니며 모든 Windows 프로세스를 자동 탐지하는 기능도 아니다.
현재 실행 프로세스가 파일을 쓰지 않는지 사용자가 확인하고 인계한다.
갑작스러운 종료 뒤 남은 표식을 자동 삭제하지 않는다. 실행 종료와 last checkpoint 상태를 확인한 뒤 복구한다.

## 9. 간단한 운영 규칙

1. 작업 시작: Status/Pull, 환경 확인.
2. 코드 수정: 작은 수정 단위로 Save, 다른 PC 이동 전 Push.
3. 학습: 코드 고정, 한 PC/한 작업, run별 상태·로그·checkpoint 저장.
4. 이관: 현재 job 종료→코드/환경 저장→Push→Export.
5. 새 PC: 코드 받기→환경 재생성→Verify/Import→입력 identity 확인→예정 job.

데이터 identity가 같으면 이미 만든 전체 군집·표본·캐시를 재사용한다.
같은 이름의 'latest' 결과를 계속 덮어쓰지 않는다. 수정된 설정은 새 run ID를 가진다.
smoke/scout/office-long은 별도 프로필로 표시한다.

## 10. 주말 완료 조건

- 전수 데이터 수·적격성·단위·시간축·제외 사유가 기록돼 있다.
- 세 군집 라벨과 고정 300/600 명단, 대표성 진단이 있다.
- 8개 모델의 대표 군집 경로가 PASS/구조적 fallback/구현 실패로 명확히 분류돼 있다.
- 최소 DLinear 전체 주 군집 scout가 동일 키로 집계된다.
- 저장한 모델을 다시 불러 예측할 수 있다.
- 완료 job 재실행이 불필요한 재학습을 만들지 않는다(과학 runner 시험).
- 중단 job은 restart 또는 verified resume 중 어떤 경로인지 표시된다.
- 코드 commit, 환경 기준, 원본/캐시/결과 manifest가 연결된다.
- 다른 경로에서 인계 검증이 통과한다. 실제 Windows/사무실 CUDA 확인은 별도 기록한다.
- 월요일 실행 job 목록과 예산이 성능을 보기 전에 기록돼 있다.

## 11. 근거와 확인 범위

사용자 제공 근거:

- 2026-12-04 화면: `D:\jeet\vea\code/docs/inputs/results`, 형제 폴더 `eweld`.
- GPU 확인 로그: Python 3.10.10, torch 2.5.1+cu121, CUDA 12.1, GTX1080.
- Methods §3.5, Supplement S4.2: 원논문 8개 backbone와 환경/모델 설정.
- `jeet_final_20260903_v2.zip`: builder 및 Stage07/08 worker의 구현 근거.
  이 ZIP은 최종 공개 배포본이 아니며 승인 원고보다 낮은 구현/provenance 자료로만 사용한다.

공식 문서(2026-12-04 확인):

- Git clone, 기존 폴더의 empty 조건: https://git-scm.com/docs/git-clone
- Git 초기 연결: https://docs.github.com/en/migrations/importing-source-code/using-the-command-line-to-import-source-code/adding-locally-hosted-code-to-github
- Git pull --ff-only: https://git-scm.com/docs/git-pull
- gitignore의 추적 파일 예외: https://git-scm.com/docs/gitignore
- Git Credential Manager: https://docs.github.com/en/get-started/git-basics/caching-your-github-credentials-in-git?platform=windows
- venv의 비이동성: https://docs.python.org/3.10/library/venv.html
- Python 3.10.10 설치 파일: https://www.python.org/downloads/release/python-31010/
- 기존 PyTorch 버전/wheel 출처: https://pytorch.org/get-started/previous-versions/
- Lightning checkpoint 개요: https://lightning.ai/docs/pytorch/stable/common/checkpointing_basic.html

관리 코드의 실제 검증 항목과 제한은 패키지의 VALIDATION_REPORT에 별도 기록한다.
사용자 D: 폴더에서의 설치, GitHub 인증/Push, Windows 가상환경 재설치, VEA 학습은 이 작성 환경에서 수행하지 않았다.
