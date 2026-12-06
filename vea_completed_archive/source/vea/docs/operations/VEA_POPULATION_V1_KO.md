# VEA 제조업 모집단·전수 군집·300⊂600 표본 생성 V1

작성일: 2026-12-05 KST  
적용 저장소: `https://github.com/cute0prog/jeet.git`  
기본 작업 폴더: `D:\jeet_vea`  
선행 확인: 감사 v1.2 Run 완료, 전체 5,359개·제조업 C 2,839개, 공식 원본 해시 일치. 사용자 로그 기준 감사 코드 commit `cdd88533b6347040616226a80830bc17b454ced6`.

## 1. 이번 실행의 목표

이번 단계는 제조업 C 후보 전체에서 TRAIN 적격 모집단을 산출하고, 전수 W168과 세 군집 방법의 결과를 만든 뒤, 같은 사업장 ID를 공유하는 S300⊂S600 표본을 고정한다. 예측 모델의 학습·오차 계산은 다음 단계다.

실제 적격 수와 군집 크기, 대표 seed, 표본 ID는 사용자의 원본 데이터로 Run한 뒤 확인한다. 이전 연간 감사의 2,834개를 최종 적격 수로 미리 지정하지 않는다. 이번 문서에 실험 성능 결과는 없다.

| 실행 순서 | 처리 내용 |
| --- | --- |
| Preflight | Python·필수 모듈·입력 위치·선행 감사 완료표식·manifest·master 해시·샘플 헤더 확인 |
| Run | 제조업 전수 TRAIN 품질 확인, 1시간 kW, W168, 세 방법×세 seed 군집, 고정 표본, 대표성 진단 |
| Verify | 로컬 전체 결과의 manifest와 모든 산출물 크기·SHA256 대조 |
| Resume | 이전 Run의 검증된 전처리·군집 결과를 새 실행 폴더에서 재사용 |

Preflight는 주 CSV 전체의 새로운 해시를 계산하지 않는다. Run이 원본 전체를 읽으면서 공식 MD5와 선행 감사의 SHA256을 다시 확인한다. Resume는 원본 전체 해시를 먼저 계산하고 결과 재사용 조건을 확인한다.

## 2. 데이터와 기간 계약

주 입력은 `vea/inputs/load-profile-data/load_profiles_tabsep.csv`와 `master_data_tabsep.csv`다. 같은 폴더의 `part_*.csv`나 분할 ZIP은 부하 행으로 합치지 않는다. HLT는 이번 단계에서 사용하지 않는다.

공식 Readme의 단위는 **15분 kW**다. 연속한 네 값의 평균을 1시간 평균 전력(kW)으로 저장한다. 구간 에너지를 계산할 때는 15분 값에 0.25시간을 곱한다. 시간별 kW와 kWh를 동일한 열 이름으로 섞지 않는다.

시간축은 2016년 `time0`부터 `time35135`까지의 명목 구간이다. 이를 8,784개 명목 시간으로 집계한다. timezone과 DST 정의는 미확정이므로 시간대 변환·시간 중복 제거·시간 삽입을 하지 않는다.

| 구간 | 시작 포함 | 끝 제외 | 용도 |
| --- | --- | --- | --- |
| TRAIN | 2016-01-01 | 2016-07-01 | 적격성, W168, 군집·표본 진단 특성 |
| MONITOR | 2016-07-01 | 2016-08-01 | 후속 학습 모니터링 구간 |
| DEV | 2016-08-01 | 2016-10-01 | 후속 개발·비교 구간 |
| RESERVED | 2016-10-01 | 2017-01-01 | 후속 평가를 위해 보류한 구간 |

구간 경계는 기존 V3 계획을 사용한다. 이번에는 구간별 원자료 품질을 기록하지만, MONITOR·DEV·RESERVED의 값으로 적격 사업장이나 군집 입력을 정하지 않는다. RESERVED 예측오차를 계산하지 않는다.

## 3. 이번에 적용하는 TRAIN 적격성 규칙

제조업 C로 연결되는 원천 후보 2,839개 각각에 다음 기준을 적용한다.

1. master와 load의 ID가 일대일로 존재한다.
2. TRAIN의 원본 15분 값 17,472개가 모두 유한하다.
3. 같은 TRAIN 원본 15분 값에 음수가 없다.
4. TRAIN의 요일×시간 168개 슬롯을 모두 계산할 수 있다.
5. 168개 슬롯 평균의 평균이 양수이고 W168 값이 유한하다.

이것은 VEA에서 비음수 소비 부하를 주 분석 대상으로 삼기 위해 명시한 기준이다. TRAIN 음수 프로파일은 그 원인이 오류라고 확정해서 삭제하는 것이 아니라, 주 분석 대상에서 제외하고 사유를 남긴다. 원본 파일은 그대로 유지된다.

음수 검사는 **시간 평균을 내기 전에 원래 15분 값에서** 한다. 같은 시간의 음수와 양수가 상쇄되어 1시간 평균이 양수가 되어도 TRAIN 음수 기준을 통과시키지 않는다.

0은 관측값으로 유지한다. 0 비율이나 연속 0 길이에 따른 추가 자동 제외 임계값은 두지 않는다. 보간·절댓값 변환·음수의 0 치환은 하지 않는다. 미래 구간에서만 음수가 발생한 사업장은 TRAIN 적격 조건을 만족하면 모집단에 유지한다.

양의 상수 W168은 원 구현의 z-normalization 분모와 correlation 비유한 거리 처리 규칙을 유지하며 별도 검토 플래그를 남긴다. 모든 값이 0인 W168 분모 0 사례는 적격하지 않다. 실제 군집 수가 요청한 K=5보다 적은 경우에는 그대로 기록하고 `REVIEW_REQUIRED`로 표시한다.

## 4. W168과 군집 구현

W168은 TRAIN 시간값을 월요일=0부터 일요일=6까지의 요일×시간으로 묶어 평균 168개를 만든 뒤, **그 슬롯 평균 168개의 평균**으로 나누는 mean-ratio 표현이다. TRAIN 전체 시간값의 평균을 분모로 대체하지 않는다. 부하 규모, 업종 메타데이터, 품질 지표, 미래 값은 군집 입력에 추가하지 않는다.

| 방법 | 유지한 원논문 구현 |
| --- | --- |
| `spectral_nn_k05` | W168 직접 입력, K=5, nearest-neighbor affinity, 이웃 20, k-means label assignment, n_init=20 |
| `z_kmeans_k05` | W168 행별 z-normalization, K=5, n_init=50, max_iter=1000, Lloyd |
| `kmedoids_correlation_k05` | 프로젝트 custom correlation-distance K-medoids, k-medoids++ 초기화, n_init=5, max_iter=100 |

이번 VEA 군집 seed는 **42, 123, 777**이다. 원논문의 5개 seed 중 계산 예산을 고려해 3개를 사용하는 VEA 설정이다. 각 방법에서 다른 seed들과의 평균 ARI가 가장 높은 seed를 대표로 선택하고, 정확한 동률이면 작은 seed를 선택한다. 원래의 5-seed 실행을 그대로 재현했다고 쓰지 않는다.

총 군집 fit은 3방법×3seed=9개이며, 적격 모집단 전체에 적용한다. GPU나 NeuralForecast는 사용하지 않는다. 수치 계산 thread는 1로 제한하고 작업은 순차 실행한다. 소요 시간은 PC와 적격 데이터에 따라 다르며, 실행 중 진행 로그와 약 10초 주기의 heartbeat를 출력한다.

원논문 Methods §3.4와 Supplement S3를 방법 근거로 삼고, 업로드된 소스의 `k5_partition_bank.py`, `w168_cluster_profiles.py`를 직접 구현 근거로 사용했다. 함수 보존 범위·원본 해시·VEA 변경점은 `VEA_POPULATION_SOURCE_PROVENANCE_V1.json`에 기록했다.

## 5. S300⊂S600 추출 규칙

주 분할은 대표 spectral 결과다. 표본 추출 seed는 **20261205**로, 군집 seed와 후속 예측 학습 seed와 별도 항목이다.

1. 활성 주 군집에 최소 1개씩 배정한다.
2. 다음 표본 자리마다 `N_h/(n_h+1)`이 가장 큰 군집에 1개를 배정한다.
3. 군집의 전체 크기 `N_h`에 도달하면 추가 배정하지 않는다. 정확한 동률은 작은 canonical label 우선이다.
4. 총 300개와 600개 시점의 층별 표본 수를 기록한다.
5. 각 군집에서 ID를 문자열 기준으로 정렬한 뒤 고정 난수 순서를 한 번 만들고, 그 앞부분을 선택한다.

이 순차 배정은 `n300,h ≤ n600,h ≤ N_h`와 S300⊂S600을 함께 보장한다. 이 추출법은 이번 VEA 표본 설계이며 원논문의 기존 표본 추출법으로 주장하지 않는다.

층 안의 포함확률은 `pi=n_h/N_h`, 설계 가중치는 `N_h/n_h`다. `SAMPLE_MEMBERSHIP.csv`에는 모든 적격 ID의 두 표본 포함 여부, 군집, 무작위 순위, 포함확률, 가중치를 기록한다. 실제 표본 계산에는 `in_S300=1` 또는 `in_S600=1` 행만 사용한다.

모든 군집 방법·후속 예측 비교는 같은 S300/S600 ID를 사용한다. 표본은 성능을 보고 다시 추첨하지 않는다. 적격 수가 600보다 작으면 조용히 표본 크기를 줄이지 않고 실패로 기록한다.

## 6. 대표성 진단의 범위

다음 표를 함께 생성한다.

- 주 군집과 대안 군집 각각의 전수·S300·S600 크기 및 비중.
- 대안 군집 중 표본이 없는 활성 군집.
- TRAIN 평균·최대 전력·변동계수·0 비율·최장 0 구간의 분포.
- 단순 평균과 설계 가중 평균, 모집단 대비 표준화 평균 차이.
- W168 168개 좌표의 전수 평균·표본 평균·가중 표본 평균.

이는 분포를 대조하는 진단표다. 임의의 수치 기준을 추가해 자동으로 대표성이 입증됐다고 선언하지 않는다. 대안 군집에서 표본이 비면 검토 항목으로 남기며, 결과가 좋아 보이도록 다시 추첨하지 않는다.

해석 범위는 **정의된 TRAIN 적격 VEA 제조업 사업장 집단**이다. 독일 전체 기업의 대표성이나 전수 예측 성능을 뜻하지 않는다. 사업장·계량지점 ID를 독립 법인 수로 바꾸어 표현하지 않는다.

## 7. 설치와 실행

설치 ZIP을 `D:\tmp\JEET_VEA_POPULATION_V1`에 압축 해제한다. 해당 폴더 바로 아래에 `INSTALL_VEA_POPULATION_V1.ps1`, `PAYLOAD_MANIFEST.json`, `payload`가 보여야 한다.

```powershell
Set-Location 'D:\tmp\JEET_VEA_POPULATION_V1'
Test-Path -LiteralPath '.\INSTALL_VEA_POPULATION_V1.ps1'

powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\INSTALL_VEA_POPULATION_V1.ps1 -Root 'D:\jeet_vea'
if ($LASTEXITCODE -ne 0) { throw 'Population installation failed. Review the printed error.' }
```

설치기는 기존 Git root·origin과 감사 v1.2 코드의 정확한 SHA256을 확인한다. 이전 종료 코드 오류를 재발시키지 않도록 native 종료 코드 0·17 자가시험을 수행한다. 7개 새 파일을 모두 검사한 뒤 설치하고, 같은 내용이 있으면 유지한다. 내용이 다른 기존 파일을 자동으로 덮어쓰지 않는다. Python 환경 설치나 패키지 업그레이드는 수행하지 않는다.

다음 명령은 Preflight가 성공하면 Run, Run이 성공하면 Verify로 이어진다.

```powershell
Set-Location 'D:\jeet_vea'

powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_POPULATION.ps1 -Action Preflight
if ($LASTEXITCODE -ne 0) { throw 'Population Preflight failed. Preserve the printed evidence ZIP.' }

powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_POPULATION.ps1 -Action Run
if ($LASTEXITCODE -ne 0) { throw 'Population Run failed. Preserve the printed evidence ZIP.' }

powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_POPULATION.ps1 -Action Verify
if ($LASTEXITCODE -ne 0) { throw 'Population Verify failed. Preserve the printed result directory.' }
```

선택된 Python 경로가 출력된다. 현재 개인 PC에서는 기존 `C:\Users\jjunnie\JEET_VEA\.venv_paper310\Scripts\python.exe`가 사용될 것으로 예상되며, 실제 선택값을 확인한다. 다른 PC에서는 그 PC의 `.local/vea-machine.json` 또는 `-PythonExe`를 사용한다. 계정 이름이 들어간 경로를 소스에 고정하지 않는다.

## 8. 산출물과 업로드할 파일

전체 결과 위치:

```text
D:\jeet_vea\vea\results\population\VEA_POPULATION_<UTC>_<ID>
```

| 결과 | 내용 |
| --- | --- |
| `SUMMARY.json`, `README_RESULT_KO.txt` | 완료 상태, 적격 수, 검토 항목, 실행 근거 |
| `POPULATION_AUDIT.csv` | 제조업 후보 전체의 TRAIN 적격 여부와 사유 |
| `SPLIT_QUALITY.csv`, `QUALITY_EVENTS.csv` | 구간별 품질 및 원본 음수·비유한값 위치 |
| `W168_TRAIN.csv`, `ELIGIBLE_IDS.csv` | 적격 전수 W168과 정렬된 ID |
| `CLUSTER_ASSIGNMENTS.csv` | 각 방법의 대표 군집 라벨 |
| `CLUSTER_ASSIGNMENTS_ALL_SEEDS.csv`, `CLUSTER_SEED_ARI.csv` | 모든 seed 라벨과 안정성 |
| `CLUSTER_REPRESENTATIVES.json` | 방법별 대표 seed 선정 결과 |
| `S300_IDS.csv`, `S600_IDS.csv`, `SAMPLE_MEMBERSHIP.csv` | 고정 표본 ID와 포함 관계 |
| `SAMPLING_QUOTAS.csv`, `SAMPLING_DESIGN.json` | 층별 배정과 추출 확률·규칙 |
| `SAMPLE_CLUSTER_COVERAGE.csv` | 세 군집 방법에서 표본이 포괄하는 그룹 |
| `SAMPLE_TRAIN_DISTRIBUTIONS.csv`, `SAMPLE_W168_MEANS.csv` | 대표성 진단표 |
| `arrays/hourly_kw.npy` | 제조업 전체의 부호를 보존한 1시간 kW |
| `arrays/hourly_observed.npy` | 각 시간의 원래 15분 값 4개가 모두 유한한지 |
| `arrays/hourly_valid_nonnegative.npy` | 같은 4개가 모두 유한하고 비음수인지 |
| `HOURLY_SITE_IDS.csv`, `HOURLY_TIME_AXIS.csv` | 배열의 행·열 해석에 필요한 ID와 명목 시간축 |
| `checkpoints/`, `SCIENTIFIC_SIGNATURE.json` | 검증된 단계별 결과를 재사용하기 위한 근거 |
| `MANIFEST.json`, `COMPLETE.json` | 전체 결과 파일의 크기·SHA256과 완료표식 |

관측됨과 비음수 조건은 서로 다르다. 음수는 관측된 값이므로 `hourly_observed`는 참일 수 있고, 같은 시간의 `hourly_valid_nonnegative`는 거짓일 수 있다. 미래 평가 창의 허용 규칙은 후속 예측 실행기에 별도로 적용한다.

콘솔의 `UPLOAD THIS ZIP:`에 표시되는 **`VEA_POPULATION_..._EVIDENCE.zip`**을 전담 채팅에 업로드한다. 이 ZIP에는 검토용 CSV·JSON·로그가 들어가고 큰 배열은 제외된다. `EVIDENCE_MANIFEST.json`이 실제 포함 파일과 생략 배열의 해시를 구분한다.

로컬 `Verify`는 전체 결과 폴더를 검사한다. 업로드용 evidence ZIP은 전체 결과 manifest의 배열을 포함하지 않으므로, PC 이전이나 Resume의 대체물로 사용하지 않는다.

## 9. Git 저장과 다른 PC에서 이어가기

새로 설치하는 Git 관리 파일은 다음 7개다.

1. `vea/code/vea_population_v1.py`
2. `vea/code/vea_cluster_reference_v1.py`
3. `vea/code/vea_sampling_reference_v1.py`
4. `vea/configs/vea_population_v1.json`
5. `vea/scripts/RUN_VEA_POPULATION.ps1`
6. `vea/docs/operations/VEA_POPULATION_V1_KO.md`
7. `vea/docs/operations/VEA_POPULATION_SOURCE_PROVENANCE_V1.json`

실행 중에는 기존 VEA active marker가 유지되어 Git 작업과의 충돌을 방지한다. 설치 후 Preflight 또는 Run이 끝난 시점에 다음처럼 저장한다.

```powershell
Set-Location 'D:\jeet_vea'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action Save -Message 'Add VEA population clustering and nested sampling v1'
if ($LASTEXITCODE -ne 0) { throw 'JEET Save failed.' }
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action Push
if ($LASTEXITCODE -ne 0) { throw 'JEET Push failed.' }
```

입력과 결과는 기존 정책대로 Git에 넣지 않는다. PC 이전 시 기존 JEET Export/Import로 전체 결과 폴더, 배열, 체크포인트와 원자료를 전달한다. Python 가상환경은 복사해서 쓰는 대신 받는 PC에서 기존 환경 기준 파일을 이용해 별도로 준비한다.

이미 고정된 S300/S600을 다음 PC에서 새로 추첨할 필요는 없다. membership와 manifest를 그대로 전달한다. 코드·설정·원본 해시·Python 및 수치 라이브러리 버전이 같고 단계별 파일 해시가 일치하면 Resume가 전처리와 완료된 군집 작업을 재사용한다. Git commit 식별자나 PC 경로만 바뀐 사실은 별도 provenance로 남긴다.

## 10. 중단·실패·Resume

정상 중단은 PowerShell에서 Ctrl+C를 한 번 사용하고 종료 처리를 기다린다. 실패 보고서와 결과 폴더를 보존한다. 마지막 미완료 군집 fit의 내부 iteration을 이어 실행하는 기능은 없으며, **완료된 군집 작업 단위**로 재사용한다.

실행 폴더를 만든 뒤 발생한 실패에는 evidence ZIP을 생성한다. 잘못된 작업 경로나 이미 존재하는 active marker처럼 실행 시작 전에 차단된 경우에는 새 ZIP이 없을 수 있으므로 콘솔 오류를 그대로 보존한다.

```powershell
Set-Location 'D:\jeet_vea'
$VeaPreviousRun = 'D:\jeet_vea\vea\results\population\실제_이전_Run_폴더명'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_POPULATION.ps1 -Action Resume -ResumeFrom $VeaPreviousRun
```

`실제_이전_Run_폴더명`은 콘솔에 표시된 실제 폴더명으로 바꾼다. Resume는 이전 결과 폴더를 수정하지 않고 새 폴더를 만든다. 코드·설정·입력·환경이 다르거나 체크포인트가 손상되었으면 재사용을 중단한다.

강제 종료나 재부팅 뒤 active marker가 남아 있으면 자동으로 삭제하지 않는다. 관련 Python 작업이 종료됐는지와 marker의 owner·run_id를 먼저 확인하고 로그와 함께 검토한다. 다른 작업의 marker를 임의로 지우는 명령은 제공하지 않는다.

완료 후에도 `REVIEW_REQUIRED`가 있을 수 있다. 환경 차이, 상수 W168, 실제 활성 군집 수 부족, 대안 군집의 빈 표본 등의 설명을 SUMMARY에 남긴다. 이는 자동 실행 실패와 구분된다. 예측 실험으로 이어가기 전에 실제 결과를 검토한다.

## 11. 검증 범위

배포 전 합성 자료로 단위 변환, TRAIN 경계, 원래 15분 음수의 평균 상쇄, 미래 음수의 모집단 영향, 표본 중첩·확률·가중치, manifest 변조 검출, 단계 재사용을 확인한다. 최종 시험 내역은 설치 묶음의 `validation/VALIDATION_REPORT.json`에 기록한다.

검증 호스트와 사용자의 Windows/Python 환경은 구분해 기록한다. 원논문 함수 동등성 검사는 같은 시험 runtime에서 원 ZIP 함수를 직접 실행한 결과와 비교한 것이다. 사용자의 실제 2,839개 데이터 군집 결과나 Windows 실행 성공을 배포 전에 확인했다고 표현하지 않는다.

공식 참고: VEA Readme https://zenodo.org/records/13734730/files/Readme.md?download=1 ; 배포 v1.0.1 https://zenodo.org/records/13910298 . 구현 출처의 정확한 파일명과 해시는 함께 설치되는 provenance JSON을 따른다.
