# VEA Spectral K5 · 8모델 예측 실행 도구 V2

기준일: 2026-12-05 KST  
작업 루트: `D:\jeet_vea`  
명령 진입점: `vea\scripts\RUN_VEA_FORECAST_V2.ps1`

## 1. 승인 범위와 단계

메인 회신은 기존 데이터·Population·표본을 수용하고 Spectral K5 예측 단계 착수를 승인했다. 이번 도구는 이 범위를 실행 명세로 구현한다. 기존의 메인 회신 대기는 해소되었으며, EWELD standalone B5를 선행조건으로 요구하지 않는다.

| 단계 | 목적 | 고정 범위 |
|---|---|---|
| Preflight | 입력·manifest·환경·계약 정합 확인 | 수용 Population과 설치 소스 |
| SelfTest | 설치된 backend의 작은 합성자료 계산·저장·복원 점검 | 실제 VEA 성능 자료와 분리 |
| Shape | 생성자·n_series·파라미터 이름/shape·전이 범위 확인 | 8모델, S300 Global과 K5 모든 군집 |
| Smoke | 저장·복원·예측·수축 연결의 짧은 실행 점검 | S300, seed 42, Global 및 군집 1의 세 local 방식, 32상태 |
| Scout | 다섯 군집 전체의 실행·비용·개발 경향 확인 | DLinear, S300, seed 42, 16상태 |
| Budget | 실제 실행시간·메모리로 본 표본 비용 산정 | Smoke·Scout 결과의 비용 근거 |
| Freeze | 하나의 본 표본과 모델별 예산을 manifest로 고정 | S600 우선, 자원 제약 시 S300; 8모델·3seed |
| Train | 남은 학습과 DEV 예측 수행 | 해당 run에 고정된 job register |
| Calibrate | 방식별 DEV 수축 계수·지표 취합 | FullFT와 L2-SP를 별도 보정 |
| Final | 고정된 본 범위로 RESERVED 평가 | 본 run 및 완결된 계수에 한정 |
| Collect | 작은 검토용 ZIP 생성 | 완료·실패·부분 완료를 모두 포함 |
| Status / Verify | 상태 표시 / 파일 무결성 확인 | 지정한 run |
| Unlock | 종료된 자기 실행의 잔여 lock을 확인·보관 후 해소 | 실행 중인 프로세스의 lock은 해제하지 않음 |

각 명령은 독립적인 단계다. 기본 점검 명령에서 Final이 자동 실행되지 않는다. 이 문서의 예시는 PowerShell 5.1에서 `powershell.exe`로 실행한다.

## 2. 폴더·Python·Git 관리

기존 원 입력은 `vea\inputs\load-profile-data`, 수용 Population은 `vea\results\population\VEA_POPULATION_20261204T230705Z_05836b73`이다. 설치되는 새 파일은 `vea\code`, `vea\configs`, `vea\scripts`, `vea\docs\operations`에 둔다. 실행 결과는 `vea\results\forecast_v2\VEA_FORECAST_<단계>_<시각>_<식별자>`에 만든다. 콘솔 로그는 `.local\forecast_console`에 남는다.

현재 개인 PC의 Python은 `C:\Users\jjunnie\JEET_VEA\.venv_paper310\Scripts\python.exe`이다. 실행기는 기존 `tools\PYTHON_LOCATOR.ps1`을 사용한다. 다른 PC에서는 같은 환경을 별도로 만들고 그 PC의 실행 파일을 `-PythonExe`로 지정한다. 기존 개인 PC의 경로를 다른 사용자 경로로 강제 치환하지 않는다.

```powershell
Set-Location 'D:\jeet_vea'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action EnvCheck
if ($LASTEXITCODE -ne 0) { throw 'EnvCheck failed. Review the printed report.' }
```

설치 프로그램은 Python 패키지를 추가·변경하지 않는다. 새 payload 파일만 추가하거나, 바이트가 동일한 기존 파일을 유지한다. 같은 경로에 다른 내용이 있으면 덮어쓰지 않고 중단한다. 기존 Population의 과거 HEAD/dirty/sklearn 검토 기록을 새 상태로 고치지 않는다.

기본 점검 후 소스를 저장할 때는 기존 Git 도구를 사용한다. 실행 중에는 Save/Push하지 않는다.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action Save -Message 'Add VEA K5 eight-model forecast tools v2'
if ($LASTEXITCODE -ne 0) { throw 'JEET Save failed.' }
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action Push
if ($LASTEXITCODE -ne 0) { throw 'JEET Push failed.' }
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action Status
```

## 3. 설치와 최초 확인

압축해제 폴더가 다음 예시와 다르면 첫 경로만 바꾼다.

```powershell
Set-Location 'D:\tmp\JEET_R1_VEA_K5_8MODEL_FORECAST_TOOLS_V2'
Test-Path -LiteralPath '.\INSTALL_VEA_FORECAST_V2.ps1'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\INSTALL_VEA_FORECAST_V2.ps1 -Root 'D:\jeet_vea'
if ($LASTEXITCODE -ne 0) { throw 'Install failed. Keep the printed receipt/log.' }

Set-Location 'D:\jeet_vea'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_FORECAST_V2.ps1 -Action Preflight
if ($LASTEXITCODE -ne 0) { throw 'Preflight failed. Keep the printed result directory.' }
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_FORECAST_V2.ps1 -Action SelfTest
if ($LASTEXITCODE -ne 0) { throw 'Synthetic backend self-test failed. Preserve its report.' }
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_FORECAST_V2.ps1 -Action Shape
if ($LASTEXITCODE -ne 0) { throw 'Shape check did not pass. Review the compatibility report.' }
```

설치 시 native process의 종료 코드 0/17, payload SHA256, 설치 대상 충돌, Windows PowerShell parser, Python 3.10 문법을 확인한다. 과거 null `$LASTEXITCODE` 문제를 피하기 위해 새 실행기는 `Process.ExitCode`를 직접 읽는다. PowerShell 외부에서 만든 테스트를 실제 Windows parser 통과로 표현하지 않는다.

Preflight는 기존 full manifest의 57개 파일을 로컬에서 확인할 수 있다. 큰 원자료나 배열을 채팅에 재업로드할 필요는 없다. scikit-learn 1.7.2로 생성된 기존 분할을 사용하며, 선호 버전과 달랐다는 이유로 재군집하지 않는다.

SelfTest는 설치된 실제 backend로 작은 합성자료를 처리하는 테스트다. 사용자 PC에서 코드·라이브러리의 실행 경로를 확인하되, 합성자료의 결과를 VEA 성능이나 본 학습 시간으로 사용하지 않는다. 결과에 테스트 데이터의 종류를 표시한다.

Shape는 8모델의 Global 및 다섯 local 크기를 모두 검사한다. 작은 군집 수는 진단 정보다. 군집당 20개 또는 임의로 만든 새 공통 하한을 자동 탈락 기준으로 사용하지 않는다. TSMixer/iTransformer 등의 실제 n_series와 전이 가능한 이름·shape·요소 수를 기록한다. 원 논문의 특정 fallback 셀을 이번 데이터에 그대로 복사하지 않는다.

## 4. 8모델 짧은 실행 점검

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_FORECAST_V2.ps1 -Action Smoke
if ($LASTEXITCODE -ne 0) { throw 'Smoke stopped. Preserve its run directory and collect partial evidence.' }
$VeaSmokeRun = Read-Host 'Smoke가 출력한 RESULT DIRECTORY 전체 경로'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_FORECAST_V2.ps1 -Action Calibrate -RunDirectory $VeaSmokeRun
if ($LASTEXITCODE -ne 0) { throw 'Smoke calibration is incomplete. Collect the available evidence.' }
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_FORECAST_V2.ps1 -Action Status -RunDirectory $VeaSmokeRun
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_FORECAST_V2.ps1 -Action Collect -RunDirectory $VeaSmokeRun
```

Smoke는 다음 조건을 사용한다.

- S300, 예측 seed 42, Global 및 Spectral 군집 1의 88개 사업장.
- 8모델 각각 Global·Scratch·FullFT·L2-SP로 명목 32개 학습 상태.
- H168 / D24 / stride24, Global 50·local 20 step 상한, DEV 첫 7일.
- 저장·복원, 유한 예측, 공통 키 정합, kW 단위, 0 분모 처리, 수축 연결과 실행시간 확인.

짧은 학습과 1개 seed 결과는 기술 점검이다. 충분한 본 학습이나 seed 안정성 검증으로 보고하지 않는다. 모든 모델이 반드시 동일한 시간 안에 끝난다는 보장은 없다. `-MaxJobs`를 지정하면 한 명령에서 처리할 job 수를 제한할 수 있다. 이후 같은 RunDirectory에 Train을 사용한다.

## 5. DLinear의 다섯 군집 전체 Scout

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_FORECAST_V2.ps1 -Action Scout
if ($LASTEXITCODE -ne 0) { throw 'Scout stopped. Preserve its run directory and collect partial evidence.' }
$VeaScoutRun = Read-Host 'Scout가 출력한 RESULT DIRECTORY 전체 경로'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_FORECAST_V2.ps1 -Action Calibrate -RunDirectory $VeaScoutRun
if ($LASTEXITCODE -ne 0) { throw 'Scout calibration is incomplete. Collect the available evidence.' }
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_FORECAST_V2.ps1 -Action Status -RunDirectory $VeaScoutRun
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_FORECAST_V2.ps1 -Action Collect -RunDirectory $VeaScoutRun
```

Scout는 DLinear/S300/seed42에서 Global 1개와 다섯 군집의 Scratch·FullFT·L2-SP를 실행한다. 명목 16상태이며 Global 1000/local 300 step 상한, DEV 전체 8~9월을 사용한다. 비용·개발 경향 자료로 보존하며 본 비교로 자동 승격하지 않는다.

## 6. 본 표본과 실행 예산 고정

Smoke·Scout의 실제 비용으로 본 표본을 정한다. S600이 우선 후보이며 자원·시간 제약 시 S300에서 8모델·3seed 비교를 완결한다. 표본 선택은 예측 정확도의 유불리를 근거로 하지 않는다. S300 본 행렬 전체를 완료한 뒤 S600에서 같은 행렬을 다시 하는 것을 기본 절차로 만들지 않는다.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_FORECAST_V2.ps1 -Action Budget -SmokeDirectory $VeaSmokeRun -ScoutDirectory $VeaScoutRun -BudgetHours 72
if ($LASTEXITCODE -ne 0) { throw 'Budget evidence is incomplete. Review the printed report.' }

powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_FORECAST_V2.ps1 -Action Freeze -SmokeDirectory $VeaSmokeRun -ScoutDirectory $VeaScoutRun -Sample Auto -BudgetHours 72
if ($LASTEXITCODE -ne 0) { throw 'Main manifest freeze failed. Keep the printed report.' }
$VeaMainRun = Read-Host 'Freeze가 출력한 본 실험 RESULT DIRECTORY 전체 경로'
```

`72`는 남은 계산 예산의 초기 입력값이다. 실제 사용할 수 있는 시간이 다르면 Freeze 전에 `-BudgetHours`를 바꾼다. 비용 추정은 짧은 점검에서 상한까지 외삽한 값이므로 실제 완료 시간을 보장하지 않는다. 명시적으로 S300 또는 S600을 정할 때도 실측 비용 근거와 선택 사유를 `-Reason`에 기록한다. 허용된 범위를 구체화하는 절차이므로 별도의 사용자 승인 단계를 추가하지 않는다.

본 비교는 8모델, 예측 seed 42/123/777, 다섯 군집 전체다. 군집 대표 seed 42와 예측 학습 seed는 서로 다른 개념이다. 학습 seed마다 군집을 다시 생성하지 않는다.

| 모델 | Global 최대 step 초기값 | 공통 local 최대 step 초기값 | L2-SP alpha 초기값 |
|---|---:|---:|---:|
| dlinear | 5000 | 2000 | 0.0001 |
| nlinear | 5000 | 2000 | 0.0001 |
| tide | 9000 | 3000 | 0.0001 |
| tsmixer | 7000 | 3000 | 0.0001 |
| itransformer | 5000 | 3000 | 0.0001 |
| patchtst | 10000 | 4500 | 0.01 |
| nbeats | 9000 | 4000 | 0.0001 |
| nhits | 9000 | 4000 | 0.1 |

상한은 최대 허용 학습량이며 강제 완주 목표가 아니다. 같은 모델의 Scratch/FullFT/L2-SP는 같은 local 상한·모니터 정책을 사용한다. 실제 best step·종료 step·상한 도달·후반 validation 추세·학습률과 scheduler를 기록한다. Scratch의 학습률 배수 1.0, FullFT/L2-SP의 0.2가 출발 정책이다. alpha·상한의 광범위 동시 탐색은 이번 기본 범위에 없다.

개발 중 구체적인 OOM·불안정·상한 근처 개선 근거로 정책을 바꿔야 하면 이전 run과 근거를 보존하고 새 명세를 고정한다. 이미 시작한 frozen manifest의 내용을 직접 수정하지 않는다. 한 방법에만 유리하게 상한·batch·평가 조건을 바꾸지 않는다. S300과 S600의 Global·anchor·local·계수는 별도 계보다.

## 7. 본 학습, 중단 뒤 재개, 실패 처리

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_FORECAST_V2.ps1 -Action Train -RunDirectory $VeaMainRun
if ($LASTEXITCODE -ne 0) { throw 'Training stopped or has failed cells. Use Status/Collect for this run.' }
```

한 번에 처리할 셀 수를 제한하려면 다음과 같이 실행한다.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_FORECAST_V2.ps1 -Action Train -RunDirectory $VeaMainRun -MaxJobs 8
```

명령이 정상 종료되어도 아직 남은 job이 있을 수 있다. `-MaxJobs` 제한으로 끝났는지 전체 범위를 끝냈는지는 Status의 상태와 job register로 판단한다. 동일 RunDirectory로 다시 Train을 실행하면 해시가 맞는 완료 셀은 재사용하고 남은 셀을 진행한다. Smoke·Scout도 이 재개 진입점을 사용할 수 있다.

실패·중단 셀을 다시 시도할 때는 원인·환경을 확인하고 다음 명령을 사용한다.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_FORECAST_V2.ps1 -Action Train -RunDirectory $VeaMainRun -RetryFailed
```

재시도는 이전 attempt를 보존한 새 attempt다. optimizer·scheduler·RNG·step·sampler·early-stop·best 선택 상태를 완전하게 이어 가지 않은 실행을 연속 학습이라고 쓰지 않는다. 완료된 best weights를 불러온 뒤 새 optimizer로 시작하는 것과 중단 지점 continuation을 구분한다.

학습 실패를 성능이 나쁜 셀의 삭제 근거로 사용하지 않는다. 실제 전이 불가능 셀은 명시적 실패 또는 계약에 정의된 Global fallback으로 기록한다. fallback을 성공한 local fit 수에 포함하지 않는다. 공통 품질 mask와 모델 실패 mask를 분리한다.

강제 종료 후 active marker가 남으면 상태를 먼저 확인한다.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_FORECAST_V2.ps1 -Action Status -RunDirectory $VeaMainRun
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_FORECAST_V2.ps1 -Action Unlock -RunDirectory $VeaMainRun
```

Unlock은 자기 작업의 종료된 프로세스임이 확인되는 경우에만 표시를 보관하고 해소한다. 다른 컴퓨터에서 복사해 온 marker나 아직 살아 있는 프로세스를 임의로 지우지 않는다. 같은 VEA root에서 두 실행기를 동시에 학습시키지 않는다.

## 8. DEV 계수와 RESERVED 최종 평가

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_FORECAST_V2.ps1 -Action Calibrate -RunDirectory $VeaMainRun
if ($LASTEXITCODE -ne 0) { throw 'Calibration is incomplete. Preserve missing/failed cell evidence.' }
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_FORECAST_V2.ps1 -Action Verify -RunDirectory $VeaMainRun
if ($LASTEXITCODE -ne 0) { throw 'Run verification failed.' }

powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_FORECAST_V2.ps1 -Action Final -RunDirectory $VeaMainRun
if ($LASTEXITCODE -ne 0) { throw 'Final evaluation did not complete. Collect the available evidence.' }
```

Final은 본 run의 frozen manifest와 동일 모델·seed·표본·학습·계수 범위가 갖추어졌는지 기계적으로 확인한다. 기술 점검의 짧은 학습을 본 결과로 승격하지 않는다. 새 확인 창이나 형식적인 사용자 승인 절차를 추가하지 않는다.

FullFT와 L2-SP의 lambda는 각각 자기 DEV 예측으로 산출한다. Grid는 0:0.05:1이며, 최저 MAE×1.001 이내의 가장 작은 lambda를 선택한다. 최저 MAE가 0이면 정확히 0인 후보만 묶어 작은 lambda를 선택한다. hierarchy는 원식의 n0=75, 안정화 floor 0.10 gain percentage point, Python round 후 0.05 간격을 유지한다. n은 실제 local 학습 사업장 수이다. 전수 군집 수·윈도 수·가중치 합으로 대체하지 않는다.

학습 seed의 gain 분모 Global MAE가 0이면 undefined로 기록하고 finite seed 수를 따로 보존한다. 1seed 기술 점검 결과로 3seed 안정성을 주장하지 않는다. 5seed 확대는 현재의 3seed 계수를 그대로 재사용하지 않는 별도 개발 범위다.

## 9. 데이터·시간·품질·지표 계약

| 구간 | 시작 포함 | 끝 제외 | 사용 |
|---|---|---|---|
| TRAIN | 2016-01-01 | 2016-07-01 | 모델·정규화 fit |
| MONITOR | 2016-07-01 | 2016-08-01 | 조기 종료·best 선택 |
| DEV | 2016-08-01 | 2016-10-01 | 개발 점검·수축 보정 |
| RESERVED | 2016-10-01 | 2017-01-01 | 설정 고정 후 최종 평가 |

원 15분값의 단위는 kW이고 네 개의 평균이 시간 kW다. MAE/RMSE/절대차도 kW다. 명목 2016 시간 인덱스를 사용하며 미확인 timezone/DST를 추정해 교정하지 않는다. 각 타깃 24시간은 해당 역할 구간 안에 들어간다. origin 이전 관측 이력은 앞 구간에서 이어서 사용할 수 있으며, 이를 최종 평가 중 재학습으로 해석하지 않는다.

기본 유효 시간은 원 15분 4개가 모두 유한·비음수인 시간이다. 이력 168시간과 타깃 24시간 모두 유효해야 한다. 0은 관측값이며 보간·음수 클리핑·절댓값 변환은 하지 않는다. 부호 있는 원값과 mask를 보존한다. 미래 음수 때문에 기존 TRAIN 적격 사업장이나 표본 ID를 삭제하지 않는다.

다변량 모델은 같은 origin의 전체 입력 패널을 필요로 한다. 따라서 전체 모델에 공통인 평가 범위를 유지하려면 해당 표본 중 하나라도 입력 이력이 유효하지 않은 origin은 패널 이력 기준으로 제외한다. 이때 사업장별 기본 mask의 제외와 패널 이력으로 추가 제외된 수를 각각 기록한다. 타깃의 무효 여부는 해당 사업장에 적용한다. S300은 이 음수 문제의 영향을 받지 않으며, S600의 ID401 관련 RESERVED 이력에는 별도 영향이 생길 수 있다. 실제 제외 수는 로컬 결과로 보고한다.

ID4875의 미래 전 구간 0도 그대로 유지한다. MAE를 주지표, RMSE/sMAPE를 보조지표로 사용한다. sMAPE의 abs(y)+abs(yhat)=0인 항은 0으로 처리한다. Global MAE=0의 상대 gain은 NA 및 건수로 보고하고 절대차는 남긴다. 임의 epsilon을 숨겨 추가하지 않는다.

사업장별 metric → 같은 사업장의 동일 seed 집합 평균 → 사업장 동일 가중 요약 순서를 유지한다. 회사×seed를 독립 사업장 수로 늘리지 않는다. 군집·seed·월별 결과, coverage, negative gain<0, severe gain≤−5%를 보존한다. 설계 가중 요약은 보조이며, 표본으로 학습한 모델의 가중 오차가 전수 학습 성능의 불편추정이라고 주장하지 않는다. 이번 도구 검증에서 새로운 p값·CI를 만들어 채우지 않는다.

RESERVED는 원자료 감사에서 품질 요약을 이미 확인했다. 따라서 원값을 완전히 미열람했다고 쓰지 않는다. 현재 단계의 구분은 예측·오차·튜닝에 사용하지 않았다는 의미다. 최종 오차를 본 뒤 표본·군집·H·seed·alpha를 다시 고르지 않는다.

## 10. 결과 취합과 반환

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_FORECAST_V2.ps1 -Action Status -RunDirectory $VeaMainRun
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_FORECAST_V2.ps1 -Action Collect -RunDirectory $VeaMainRun
if ($LASTEXITCODE -ne 0) { throw 'Evidence collection failed. Preserve the console log.' }
```

Collect는 부분 완료에서도 실행한다. 콘솔의 `UPLOAD THIS ZIP` 경로에 생성된 검토용 ZIP을 전달한다. 완료 상태, job별 실제 시간/best/end/cap, 전이 호환성, 공통 키·품질 mask, 지표·계수·coverage, 실패/fallback, 표본·군집·단위·소스·원 Population manifest 연결을 검토한다. 큰 prediction/tensor/checkpoint를 채팅에 올리는 것을 자동 필수 조건으로 만들지 않는다.

해당 run이 직접 참조한 콘솔 로그만 `console_logs`에 보관하여 Collect에 포함한다. 다른 run의 무관한 로그를 모으지 않는다. Collect 명령 자체의 로그는 수집 중이므로, 그 사본은 수집 시점의 진행 중 스냅샷임을 표시한다. 명령 종료까지의 최종 콘솔 로그는 `.local\forecast_console`에 남는다.

주요 검토 파일은 `RUN_CONTRACT.json`, `JOB_REGISTER.csv`, `STATE.json`, `BUDGET_REPORT.json`, `CALIBRATION.json`, `DEV_SUMMARY.json`, `RESERVED_SUMMARY.json`, `QUALITY_SUPPORT.csv`, `DATA_PROVENANCE.json`이다. 단계상 아직 생성되지 않은 파일은 미실행 상태와 구분한다. 부분 완료 ZIP을 전체 완료로 해석하지 않는다.

다른 PC에서 이어서 실행하려면 Git으로 소스를 맞추고 기존 JEET Export/Import 절차로 결과 파일을 별도 이전한다. compact 검토 ZIP만으로 큰 checkpoint와 예측 배열이 복원된다고 가정하지 않는다. 새 PC의 Python/CUDA 환경을 확인한 뒤 같은 RunDirectory의 무결성을 확인한다. 실행 중인 폴더를 복사하거나 Git Pull로 소스를 바꾸지 않는다.

이번 패키지 제작 중 수행한 검증 범위는 패키지의 `validation` 기록에서 확인한다. 제작 환경에는 torch/neuralforecast가 없어 실제 8모델 학습을 실행하지 못했다. 순수 수치·합성 제어 흐름 검증과 사용자 PC의 실제 backend SelfTest를 구분한다. Linux의 작은 검증은 사용자 GTX1080에서의 본 학습 완료를 뜻하지 않는다. 실제 데이터의 성능 및 자원 문제는 첫 Preflight/Shape/Smoke 결과에 기록한다.

## 11. 명시적 실행 옵션

| PowerShell 옵션 | 의미 |
|---|---|
| `-Action` | 수행할 단계. 필수 |
| `-Root` | 작업 루트. 생략하면 설치된 runner 위치에서 계산 |
| `-PythonExe` | 이 PC의 Python 실행 파일. 생략하면 기존 locator 사용 |
| `-Config` | 실행 설정 파일. 기본 `vea\configs\vea_forecast_v2.json` |
| `-PopulationDirectory` | 수용 Population 경로. 기본값은 설정에 기록 |
| `-RunDirectory` | 진행·검토할 기존 실행 폴더 |
| `-SmokeDirectory`, `-ScoutDirectory` | Budget/Freeze가 사용할 비용 점검 run |
| `-Sample 'S300'/'S600'/'Auto'` | 허용된 고정 표본의 선택 |
| `-Models 'dlinear,nlinear'` | 단계가 허용하는 명시적 모델 범위. 본 비교의 전체 범위는 manifest에 고정 |
| `-Seeds '42,123,777'` | 단계가 허용하는 예측 seed 범위 |
| `-MaxJobs 8` | 한 명령에서 처리할 최대 job 수. 생략하면 engine의 단계 기본값 사용 |
| `-Device 'auto'/'cpu'/'cuda'` | 계산 장치. 실제 선택값을 결과에 기록 |
| `-BudgetHours 72` | 본 실행에 사용할 수 있는 계산 시간 |
| `-Reason '사유'` | 허용된 개발 결정·변경의 근거 |
| `-RetryFailed` | Train에서 실패·중단 셀을 새 attempt로 재시도 |

쉼표가 있는 Models/Seeds는 작은따옴표로 감싼다. 본 비교를 일부 모델·seed만 완료한 상태에서 8모델·3seed 완료로 보고하지 않는다. 새 PowerShell 창에서는 이전 창의 `$VeaSmokeRun`, `$VeaScoutRun`, `$VeaMainRun` 변수가 사라지므로 기록해 둔 전체 경로를 다시 대입한다. 실행기는 명시하지 않은 Sample/Device/예산 등의 PowerShell 기본값으로 frozen run의 설정을 덮어쓰지 않는다.
