# VEA 고정 S600 확대 실행 안내 — V1

기준일: 2026-12-06, Asia/Seoul. 대상 원고: EETE-D-26-03518.

## 1. 현재 결정과 이 도구의 역할

메인 채팅은 S300 결과를 기본 외부 사례로 수용하고, 성능을 보기 전에 저장되어 있던 nested S600으로 한 번 확대하도록 지시했다. S600은 표본 확대 민감도이며 새 독립 시간 holdout이 아니다. S300 결과가 완료된 뒤 확대를 결정했다는 사실을 새 PLAN_CONTRACT와 S600 RUN_CONTRACT의 계보에 기록한다. S900/S1200, 다른 군집법, 추가 seed, 하이퍼파라미터 탐색은 실행하지 않는다.

원 V2 학습·데이터·과학 계산 코드 네 파일은 그대로 사용한다. 기존 CLI Freeze는 S300 RESERVED 이후 새 Main 생성을 막으므로, 별도 S600 진입점이 승인된 정확한 S300을 부모로 확인하고 새 S600 main 계약을 만든다. V2 보호 규칙 자체를 수정하지 않는다. S300 가중치·예측·계수·92일 원 결과를 새 S600 학습으로 표시하거나 덮어쓰지 않는다.

이 ZIP에는 설치기, 새 controller와 공통 키 재평가 모듈, PowerShell 진입점, 설정·참조 계약·검증 자료가 들어 있다. 사용자 PC의 학습을 이미 실행한 결과 파일은 아니다.

## 2. 사용하는 기존 위치

| 항목 | 위치 |
|---|---|
| 저장소/작업 root | `D:\jeet_vea` |
| Git origin | `https://github.com/cute0prog/jeet.git` |
| 기존 Python | `C:\Users\jjunnie\JEET_VEA\.venv_paper310\Scripts\python.exe` |
| Population | `D:\jeet_vea\vea\results\population\VEA_POPULATION_20261204T230705Z_05836b73` |
| 수용된 S300 Main | `D:\jeet_vea\vea\results\forecast_v2\VEA_FORECAST_MAIN_20261205T045711Z_59a4e73f` |
| 새 설치 진입점 | `D:\jeet_vea\vea\scripts\RUN_VEA_S600_V1.ps1` |
| 계획/실측/공통 비교 | `D:\jeet_vea\vea\results\s600_expansion_v1\VEA_S600_PLAN_<시각>_<ID>` |
| 새 S600 학습 결과 | `D:\jeet_vea\vea\results\forecast_v2\VEA_FORECAST_S600_MAIN_<시각>_<ID>` |
| 검토용 결과 ZIP | `D:\jeet_vea\vea\results\s600_expansion_v1\evidence` |

Python 경로는 기존 PYTHON_LOCATOR로 찾는다. 위 경로는 이전 실제 로그에서 확인된 경로이며, runner에 문자열로 하드코딩하지 않았다. 기존 환경 Python 3.10.10, torch 2.5.1+cu121, NeuralForecast 3.1.9, Lightning 2.5.6 및 S300의 나머지 실제 package/source 계약과 일치해야 한다. 설치기는 패키지를 설치하거나 갱신하지 않는다.

Root 내부의 경로는 상대경로로 기록한다. 같은 PC의 기본 실행에서는 계획 pointer가 검증된 정확한 run을 가리키므로 별도 경로 입력 질문이 없다. 다른 PC에서 pointer가 없을 때는 아래 이동 절차의 `-PlanDirectory`를 사용한다. 날짜순 최신 폴더를 임의 선택하지 않는다.

## 3. 설치

다운로드한 `JEET_R1_VEA_S600_FIXED_EXPANSION_TOOLS_V1.zip`을 `D:\tmp\JEET_R1_VEA_S600_FIXED_EXPANSION_TOOLS_V1`에 압축 해제한다. 그 폴더에서 `INSTALL_VEA_S600_V1.ps1`이 바로 보여야 한다.

```powershell
Set-Location 'D:\tmp\JEET_R1_VEA_S600_FIXED_EXPANSION_TOOLS_V1'

if (-not (Test-Path -LiteralPath '.\INSTALL_VEA_S600_V1.ps1' -PathType Leaf)) {
    throw 'Installer not found. Open the folder that directly contains INSTALL_VEA_S600_V1.ps1.'
}

powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\INSTALL_VEA_S600_V1.ps1 -Root 'D:\jeet_vea'
if ($LASTEXITCODE -ne 0) { throw 'S600 installation failed. Preserve the printed message and installation receipt.' }
```

정상 종료는 `INSTALL PASS`와 exit 0이다. 기존 네 V2 파일의 원 크기·SHA-256, Git root/origin, 새 payload 해시, PowerShell 문법, Python 3.10 문법을 검사한다. 동일 파일은 유지하며 다른 내용의 동명 파일은 복사 전 중단한다. 원 V2, S300 결과, EWELD 경로는 설치 대상이 아니다. 실제 native 종료 코드 0/17 검사도 설치기가 수행한다.

설치된 새 파일은 기존 Git 허용 경로 아래에 있다. 표본·비용 참조는 JSON 메타데이터로 저장하고, 원 CSV의 파일 해시는 그 안에 보존했다. CSV/대형 결과를 source-only Git 정책에 몰래 추가하거나 기존 정책을 완화하지 않는다.

## 4. 처음 실행: 검사부터 S600 DEV 완료까지

다음 블록은 **새 S600을 처음 시작할 때 한 번** 실행한다. 중간에 `Freeze`가 성공한 뒤에는 7절의 재개 명령을 사용한다.

```powershell
& {
    Set-Location 'D:\jeet_vea'
    $VeaS600Runner = '.\vea\scripts\RUN_VEA_S600_V1.ps1'
    foreach ($VeaS600Action in @('Prepare', 'Probe', 'Budget', 'Freeze', 'AllDev')) {
        powershell.exe -NoProfile -ExecutionPolicy Bypass -File $VeaS600Runner -Action $VeaS600Action
        if ($LASTEXITCODE -ne 0) {
            throw "S600 stopped at $VeaS600Action. Preserve the printed log; use the matching resume instructions."
        }
    }
}
```

각 단계는 다음을 수행한다.

| Action | 실제 작업 | 완료 의미 |
|---|---|---|
| Prepare | 원 Population 57파일, 고정 ID·rank·quota·weight, S300 cache 존재, 환경, 실제 mask 지원, 실제 S600 shape 검사 | `PREPARE PASS`; 학습 0회 |
| Probe | 8모델 × seed42 × Global/Scratch/FullFT/L2SP의 기술 상태 32개. Global 200step, 최대 군집1의 local 100step. 실제 TRAIN/MONITOR, DEV 입력 이력 3원점으로 실행 가능성·시간 측정 | `PROBE_STATUS` PASS; production 완료 수는 0 |
| Budget | S300 실제 비용과 S600 Probe의 step/추론/호출 시간으로 새 예산 산정 | 72시간 및 12월9일 종료 계획 범위 검사 |
| Freeze | 기존 승인 설정의 새 S600 main, 384 논리 상태, 실제 key/support 및 별도 signature 고정 | 새 `VEA_FORECAST_S600_MAIN_...` 생성; 학습 전 |
| AllDev | 같은 S600 run의 미완료 학습·DEV 예측 → 384 상태 완료 후 DEV 보정 → 상태 확인·수집 | `DEV_COMPLETE`; RESERVED는 시작하지 않음 |

Probe에서 모델별 cap을 줄이는 것은 기술 측정용으로만 명시된다. 본학습 설정에는 반영되지 않으며 Probe 가중치나 완료 표시는 본실험에 재사용하지 않는다. Probe는 DEV target·DEV 오차·수축계수 선택을 사용하지 않는다. MONITOR는 원 정책대로 기술 fit 중 best-checkpoint 검증에 사용된다.

Prepare의 지원 또는 shape가 기대와 다르면 실제 관측값을 저장한 후 중단한다. ID401 교체, 음수의 0 치환, 표본 재추첨, 전이 비율 하한 변경은 하지 않는다. 새 환경 패키지나 가중치도 자동 수정하지 않는다.

Budget의 `planning_hours_with_buffer`는 측정된 짧은 S600 step 시간을 본 cap까지 연장하고 추론·호출 부하와 25% 여유를 더한 **계획값**이다. 최대 군집175개의 local rate를 다른 군집에도 쓰며 S600 실측 rate를 다시 2배 하지 않는다. S300 15.0996시간의 2배인 30.1992시간은 별도의 단순 참고 산술이다. 어느 값도 완료시간 보장이나 신뢰상한이 아니다.

예산 또는 일정 기준을 넘으면 `HOLD_BUDGET_OR_SCHEDULE`를 남기고 본학습 생성 전에 멈춘다. 이는 메인 지시의 기존 72시간·12월9일 실험 종료 목표를 적용한 것이다. 모델·seed·batch·cap을 임의 축소하거나 추가 승인을 묻는 창을 띄우지 않는다. 그 경우 생성된 검토 ZIP과 로그를 전달하면 실제 측정값을 바탕으로 이어서 판단할 수 있다.

## 5. DEV 완료 뒤: 고정 RESERVED → 동일 키 비교 → 결과 수집

위 블록이 exit 0이고 `DEV_COMPLETE`가 표시되면 아래 블록을 실행한다. 별도의 신규 실험이나 별도 사용자 승인을 생성하는 단계가 아니다. DEV 계수 80개와 완료 seal을 검증한 뒤 최종 평가를 실행한다.

```powershell
& {
    Set-Location 'D:\jeet_vea'
    $VeaS600Runner = '.\vea\scripts\RUN_VEA_S600_V1.ps1'
    foreach ($VeaS600Action in @('Final', 'Compare', 'Collect', 'Status')) {
        powershell.exe -NoProfile -ExecutionPolicy Bypass -File $VeaS600Runner -Action $VeaS600Action
        if ($LASTEXITCODE -ne 0) {
            throw "S600 stopped at $VeaS600Action. Preserve the printed log and exact saved plan."
        }
    }
}
```

Final은 학습을 다시 하지 않으며 이미 완료된 RESERVED receipt는 검증하여 재사용한다. RESERVED가 시작되면 해당 run의 Train/Calibrate는 닫힌다. Compare는 **기존 S300/S600의 캐시 예측만 읽는 계산**이다. S300 새 학습·추론·계수 선택은 없다.

예상대로 TSMixer가 5군집 전부 fallback이고 다른 모델이 정상 학습하면 종료 상태는 `COMPLETE:354`, `FALLBACK_GLOBAL:30`, `expected_states:384`, `reserved_complete:true`이다. 이 숫자는 PC shape와 실제 결과에서 최종 확인한다. fallback을 local fit 성공으로 세지 않는다.

## 6. 고정 과학 계약과 비교 정의

- TRAIN 적격 2,835 부하 프로파일, 기존 Spectral K5/군집 seed42 유지.
- S300 군집 수 39/88/77/74/22, S600 79/175/153/148/45. 저장 sampling seed20261205, minimum-one capped highest-averages, PCG64 군집별 순열 prefix 유지.
- 모델 8개와 학습 seed42/123/777 유지. 600×3을 독립 사업장1,800개로 세지 않는다.
- TRAIN 2016년1–6월, MONITOR7월, DEV8–9월, RESERVED10–12월. 입력168시간, 예측24시간, 원점간격24시간.
- 단위는 시간 평균 전력 **kW**. 네15분 원값 평균, 원값·0관측 유지, finite/nonnegative 시간 mask와 전체 패널168h history gate 유지. kWh와 섞어 절대 MAE를 합산하지 않는다.
- 원 architecture/lr/alpha/batch/windows_batch_size/scheduler/early-stop/best-checkpoint/cap, 전이 원소 비율 하한0.5, reliability n0=75 유지.
- Global은 S600에서 새로 학습하고 local FullFT/L2SP 초기값·anchor로 사용한다. DEV 계수80개도 새로 계산한다. 실제 학습 대상수 n을 사용하며 구조적 fallback은 실제 local n=0이다.
- 동일 step 상한은 동일 epoch나 대상당 같은 노출을 뜻하지 않는다.
- 새 p-value/CI는 만들지 않는다. 기존 내부/EWELD 통계를 옮겨 붙이지 않는다.

TSMixer 전이 가능 비율의 메타데이터 기반 예상은 32.48/17.84/19.90/20.43/45.79%로 모두0.5 미만이다. Prepare는 실제 모델을 생성해 분자·분모·shape를 검사한다. 결과가 fallback이면 Global/Scratch 및 fallback 출력을 모두 표에 남기고 적용 범위를 구분한다. S300의22개 실제 전이 근거는 보존한다.

ID401의10월22일 음수15분값7개로 원래 규칙에서 세 시간이 무효가 될 것으로 예상된다. 원 mask를 사용할 때 S600은 50,999 site-origins/1,223,976 target-hours, 공통 S300은85원점/대상·612,000 target-hours가 예상된다. 10월23–29일은 전체 패널 이력이 불완전해 빠진다. 이는 배포 전에는 **메타데이터 기반 예상**이며, Prepare가 사용자 PC의 실제 배열로 검사한다.

| 보고 집합 | 학습 집합 | 평가 지원 |
|---|---|---|
| 수용된 S300 원 결과 | S300 | 기존92일; 수정하지 않음 |
| A_S600_ALL | S600 | 600개 실제 유효 key |
| B_S600_ORIGINAL300_COMMON | S600 | 기존300개에서 S300과 정확히 같은 key |
| C_S600_ADDITIONAL300 | S600 | 새로 추가된300개 실제 유효 key |
| D_S300_COMMON | S300 | 원 캐시를 B의 정확한 key로 무학습 재평가 |

B와 D의 site/origin/horizon뿐 아니라 평가 target의 float64 bytes 해시도 대조한다. 각 run의 relative gain은 각자 Global을 기준으로 계산하고, 공통 키의 절대 MAE 차이와 평균 대상별 gain 차이, 전체 MAE 비율 감소를 구분한다. 개별 seed 지표→동일 대상3seed 지표 평균→대상 동일 가중 평균이며 예측 앙상블이 아니다. 설계 가중 요약은 보조표다.

월별 요약 CSV에서는 임의7일을 정확히 제거할 수 없으므로 원 S300 캐시가 필요하다. 없으면 필요한 prediction 경로를 명시하고 학습 전에 중단한다. 월별/seed별 심한 손해와 tie, fallback, 실제 적용 대상을 별도로 반환한다. A/B/C는 중첩되어 독립 표본처럼 합치지 않는다.

## 7. 중단·실패·부분 결과 회수

### 상태만 확인

```powershell
Set-Location 'D:\jeet_vea'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_S600_V1.ps1 -Action Status
```

Status는 계획 pointer에 연결된 정확한 S600 run만 보여준다. 학습 중에는 별도 PowerShell 창에서 Status를 볼 수 있다. 같은 VEA 작업공간에 다른 쓰기 실행을 동시에 시작하지 않는다. EWELD는 별도 root에서 GPU를 공유할 수 있다. GPU 사용 프로세스 조회·점유 검사·VEA/EWELD 공통 GPU mutex는 추가하지 않았다. 자체 CUDA 연산과 VEA 자기 marker 보호는 유지한다.

### native crash 이후 자기 marker가 남은 경우

```powershell
Set-Location 'D:\jeet_vea'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_S600_V1.ps1 -Action Unlock
if ($LASTEXITCODE -ne 0) { throw 'Own marker could not be safely unlocked. Preserve the message; do not delete it manually.' }
```

Unlock은 기록된 자기 VEA PID가 같은 PC에서 죽었음을 확인한 경우에만 marker를 보관·해제한다. 다른 Python/GPU 프로세스 목록을 조사하거나 종료하지 않는다. runner가 Ctrl+C 정리에서 종료하는 대상은 직접 시작한 자기 자식 프로세스 객체에 한정된다.

### 기술 Probe가 실패/중단된 경우

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_S600_V1.ps1 -Action Probe -RetryFailed
if ($LASTEXITCODE -ne 0) { throw 'Probe is still incomplete. Collect the partial evidence.' }
```

완료 Probe는 해시 검증 후 재사용하고 중단된 fit은 새 attempt로 다시 시작한다. Probe만 끝난 상태에서 Budget→Freeze→AllDev를 이어간다. Freeze 이후 Probe는 다시 돌리지 않는다.

### 본학습·DEV 보정 재개

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_S600_V1.ps1 -Action AllDev -RetryFailed
if ($LASTEXITCODE -ne 0) { throw 'S600 training/development is incomplete. Preserve the evidence.' }
```

384개 중 완료된 job은 원 가중치·DEV 예측·해시를 검증하여 재사용한다. 실패/중단 fit은 원 초기화에서 새 attempt로 재시작하며 optimizer 상태를 이어가는 연속 재개가 아니다. 원 Global 의존성을 유지한다. `-MaxJobs 1`을 명시하면 이번 호출의 새로운 job 한 개까지만 처리한다. 이를 생략하면 전체 미완료 job을 실행한다. PowerShell의 기본값1은 Python으로 자동 전달하지 않는다.

### RESERVED 또는 Compare 재개

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_S600_V1.ps1 -Action Final
if ($LASTEXITCODE -ne 0) { throw 'S600 final evaluation is incomplete.' }
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_S600_V1.ps1 -Action Compare
if ($LASTEXITCODE -ne 0) { throw 'Common-key comparison is incomplete.' }
```

Final은 완료 receipt를 재사용한다. Compare는 완료 산출물·입력·캐시를 검증해 재사용하며 미완료 비교는 별도 새 comparison attempt에 생성한다. 어느 경우에도 S300을 재학습하지 않는다.

### 언제든 부분 검토 자료 회수

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_S600_V1.ps1 -Action Collect
```

`PackTransfer`도 같은 검토 자료 수집 action이다. 자기 VEA 쓰기가 진행 중이거나 crash marker가 미확정이면 안전한 시점에 회수한다. fit·metric 검증이 실패한 부분은 실패 사실을 기록하면서 남아 있는 자료를 수집한다. 미생성 파일을 완료로 표시하지 않는다.

## 8. 결과 ZIP에 담는 자료

Collect는 **필수 지표를 파일 크기로 제외하지 않는다.** S300의20MiB 누락 문제를 반복하지 않도록 새 수집기를 사용한다. 원 V2 Collect를 바꾼 것은 아니다.

- 계획·고정 계약·소스 계보·실제 support/shape·기술 비용·예산·진행 기록.
- S600의 전체 job 완료/실패/attempt 메타데이터, 실제 step·best checkpoint·전이 범위, DEV 계수80개와 DEV/RESERVED seals.
- DEV/RESERVED 상세 metric8개. 완료 seal이 있는데 필수 metric이 없으면 명시적인 누락 상태를 기록한다.
- 공통 비교 A/B/C/D의 모든 상세 metric과320행 주요 표, 같은 키 paired 표, 실제 key/target identity, 월·군집·seed 예외, TSMixer fallback/실제 적용 표.
- 해당 도구의 소스와 현재 자기 실행 로그 snapshot.
- 전체 파일 크기·SHA-256 manifest, ZIP CRC·내부 파일 hash 검증, 외부 `.zip.sha256`.

출력은 `vea\results\s600_expansion_v1\evidence`에 호출별 고유 ZIP으로 저장한다. 마지막 화면의 `UPLOAD THIS ZIP:`과 `UPLOAD SHA256:` 두 경로가 전달 대상이다. 최종 보고는 Final+Compare가 모두 완료된 뒤 생성된 ZIP을 사용한다. 준비 단계/부분 실패 ZIP도 그대로 전달할 수 있으나 완료 결과로 해석하지 않는다.

압축 결과에는 학습 가중치·전체 prediction tensor·원 관측 배열을 넣지 않는다. 따라서 이 ZIP은 **검토 자료**이며 다른 PC의 전체 실행 복원을 위한 백업을 대체하지 않는다. 필수 지표가 포함되므로 S300 compact ZIP보다 클 수 있다. 업로드 크기 문제가 발생하면 현재 ZIP과 SHA를 보존한 채 실제 크기를 전달한다. 지표 파일을 임의로 빼거나 원 데이터를 다시 분할해 학습할 필요는 없다.

## 9. Git 저장과 다른 PC로 이동

첫 설치 후 학습을 시작하기 전 또는 작업이 끝나 자기 marker가 없는 시점에 새 소스만 기존 방식으로 저장한다.

```powershell
Set-Location 'D:\jeet_vea'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action Save -Message 'Add fixed VEA S600 expansion and exact common-key comparison'
if ($LASTEXITCODE -ne 0) { throw 'Git Save failed. Preserve the printed log.' }
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action Push
if ($LASTEXITCODE -ne 0) { throw 'Git Push failed. Preserve the printed log.' }
```

새 JSON 참조와 코드·스크립트·문서는 Git에 저장된다. Population, Main, plan·probe·comparison·결과 ZIP은 `results` 아래라 Git에 올라가지 않는다.

다른 PC에 이어서 작업할 때는 저장소 소스를 같은 상태로 가져오고, **Population 전체, 기존 S300 전체(RESERVED prediction caches 포함), 새 S600 전체, S600 plan 전체**를 같은 상대경로에 복사한다. 가상환경 폴더를 그대로 옮겨 쓰지 않고 기존 환경 기준으로 새 PC 환경을 맞춘다. 이전 PC의 학습이 실행 중일 때 같은 결과 폴더를 동시에 쓰거나 덮어쓰지 않는다.

`.local`의 자동 pointer가 없는 새 PC에서는 탐색기에서 확인한 **실제 plan 폴더명**을 명시한다. 아래 `<실제...>`는 설명용이므로 그대로 실행하지 않는다.

```powershell
# 실제 폴더 이름으로 바꾼 후 실행
$VeaS600Plan = 'D:\jeet_vea\vea\results\s600_expansion_v1\VEA_S600_PLAN_<실제_시각과_ID>'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_S600_V1.ps1 -Action Status -PlanDirectory $VeaS600Plan
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_S600_V1.ps1 -Action AllDev -PlanDirectory $VeaS600Plan -RetryFailed
```

이미 DEV_COMPLETE이면 Final부터, RESERVED_COMPLETE이면 Compare부터 이어간다. 새 PC가 더 빠르더라도 같은 기존 frozen settings를 유지한다. 더 빠른 GPU에서의 시간은 새 호스트 실제 로그로 기록하며 개인 PC의 계획값을 실측으로 바꾸어 부르지 않는다.

## 10. 제공 전 검증과 한계

제작 환경에서는 원 네 V2 소스 해시, 신규 지시 manifest, 저장된 표본 설계·RNG rank, 비용 산술, 실제 mask 규칙을 적용한 합성 ID401 사례,768개 합성 캐시를 이용한 공통 키 평가, target/mask/ID 변조 거부, 동일 대상 seed 평균, 원 입력 bytes 보존, 완료/부분 수집 및20MiB 초과 파일 포함을 검사했다. Git 허용 경로와 줄바꿈 이동도 별도 점검한다. 최종 수행 항목·실행 환경·해시는 ZIP의 `validation` 기록을 기준으로 한다.

이 제작 환경은 Linux/Python3.12이며 Windows PowerShell·GTX1080·사용자 PC 원 Population 배열을 실제 실행한 환경이 아니다. S600 실제 shape, 32상태 기술 Probe, GPU 학습시간,354fit 예상의 실현은 사용자 PC에서 확인한다. 합성 검증 수를 실제 S600 학습이나 성능 검증으로 표현하지 않는다.

S300 기본 결과를 유지하고 S600이 좋아도 나빠도 같이 보고한다. 국가 제조업·독립 법인600개 대표성, 모든 사업장의 무손해 보장, TSMixer 전체600개의 성공적 local 전이, 다른 군집 기법의 예측 검증으로 확대하지 않는다. 메인 이슈 상태·원고·EWELD B5는 이 도구 제작에서 변경하지 않았다.
