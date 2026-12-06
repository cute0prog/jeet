# VEA 원본 데이터 확인 실행 안내 — V1.2

작성 기준: 2026-12-04, 한국 시간. 실행 ID와 로그 시각은 여러 PC의 결과를 구분하기 위해 UTC로 기록합니다.

## V1.2 실제 헤더 형식 보정

업로드된 실패 결과 `VEA_AUDIT_20261204T144207Z_1f2b4ac8.zip`의 CRC 및 manifest 파일 해시를 확인했습니다. 실제 주 CSV 헤더는 `id` + 정상적인 `time0`부터 `time35135`까지의 35,136개 시간열 + 이름 없는 끝 열 1개로, 물리 열 수가 35,138개입니다. 시간열의 누락·중복·순서 문제는 없었습니다. V1의 검사기가 끝의 빈 헤더까지 시간열로 판정한 것이 중단 원인입니다.

V1.2는 완전하고 순서가 올바른 시간축 뒤의 정확히 빈 헤더 열만 표시 형식으로 허용합니다. 각 데이터 행에서 해당 추가 칸이 실제로 빈 문자열인지 검사한 뒤 분석에서 제외합니다. 헤더 끝 빈 열만 있고 데이터 행에는 그 칸이 없는 경우도 기록하면서 허용합니다. 추가 칸에 값이 있거나 허용한 범위를 넘는 추가 열이 있으면 중단합니다. 마지막 실제 시간열의 결측과 내부 빈칸은 그대로 검사합니다. 원본 파일과 파일 해시는 원본 바이트를 기준으로 보존합니다.

`COLUMN_AUDIT.json`은 물리 열 수, 실제 시간열 수, 허용한 끝의 빈 열 수, 행별 처리 건수를 구분합니다. V1.1의 Git/Python 종료 코드 보정도 유지합니다. Python 엔진 버전은 1.2.0입니다.

이미 설치된 V1/V1.1의 배포 해시와 일치하는 4개 파일은 설치 시 자동 백업 후 갱신합니다. 백업은 `.local/audit_upgrades/` 아래에 실행별로 저장되며 경로를 화면에 표시합니다. 알려진 이전 버전과 다른 사용자 수정 파일은 덮어쓰지 않고 중단합니다.

## 1. 이번 작업의 목적

`D:\jeet_vea`로 이전한 VEA 원본의 실제 구조, 사업장 프로파일 수, 업종, 단위 근거, 결측과 ID 연결을 확인합니다. 결과는 이후 실험 모집단 정의와 300개·600개 표본 설계를 위한 근거입니다.

이번 단계는 전체 원본에 대한 기술 통계입니다. 학습·검증·시험 기간 분할, 학습기간에 근거한 대상 선정, 군집화, 모델 학습은 후속 단계에서 정합니다. 전체 기간의 품질 지표를 그대로 학습 대상 선정 규칙으로 사용하면 안 됩니다. `SUMMARY.json`의 `cohort_eligibility`는 `NOT_EVALUATED`입니다.

## 2. 사용하는 경로와 환경

| 구분 | 경로 또는 기준 |
| --- | --- |
| VEA Git 작업폴더 | `D:\jeet_vea` |
| 저장소 | `https://github.com/cute0prog/jeet.git` |
| 원본 입력 | `D:\jeet_vea\vea\inputs\load-profile-data` |
| Python 검사 코드 | `vea/code/vea_data_audit_v1.py` |
| 고정 검사 설정 | `vea/configs/vea_data_audit_v1.json` |
| PowerShell 실행 파일 | `vea/scripts/RUN_VEA_DATA_AUDIT.ps1` |
| 이 문서 | `vea/docs/operations/VEA_DATA_AUDIT_V1_KO.md` |
| 결과 | `vea/results/data_audit/VEA_AUDIT_<UTC시각>_<식별자>/` 및 같은 이름의 ZIP |

이전 완료 시 확인한 Python은 `C:\Users\jjunnie\JEET_VEA\.venv_paper310\Scripts\python.exe`입니다. 기존 `tools/PYTHON_LOCATOR.ps1`을 사용해 실행할 Python을 찾습니다. 기존 Python 3.10 환경과 NumPy를 사용하며, 이 감사 작업에는 GPU가 필요하지 않습니다. Python이나 라이브러리를 다시 설치하는 단계는 없습니다.

다른 PC에서도 동일한 저장소와 입력 상대경로를 사용합니다. Python 실행 파일은 해당 PC에 설치한 환경을 선택합니다. 가상환경 폴더를 단순 복사해 옮기는 방식으로 운영하지 않습니다.

## 3. 확인하는 원본 파일

다음 6개 파일이 필요합니다.

| 파일 | 검사 용도 |
| --- | --- |
| `load_profiles_tabsep.csv` | 주 전력 프로파일. `Run`에서 모든 행과 값을 검사 |
| `master_data_tabsep.csv` | 사업장 ID, 업종, 지역·계통·요금 관련 메타데이터 |
| `hlt_profiles_tabsep.csv` | 고부하 시간 표시. 기본 실행은 헤더·일부 행과 전체 파일 해시 확인 |
| `Readme.md` | 주 데이터 단위와 구조의 현지 사본 근거 |
| `master_data.metadata.json` | 메타데이터 정의와 공간 해상도 근거 |
| `License.txt` | 원본 설명 파일의 보존 및 해시 확인 |

동일 폴더의 `part_001.csv` 등 분할본과 `load_profiles_tabsep_split.zip`은 파일 목록에만 기록합니다. 주 전력 프로파일 집계에는 포함하지 않습니다. 삭제하거나 이동할 필요가 없습니다.

공식 통합 압축파일 `load-profile-data.zip`이 `vea/inputs/` 또는 `vea/inputs/load-profile-data/`에 있으면, `Run`에서 공식 v1.0.1 ZIP의 MD5와 추가 대조합니다. 이 ZIP은 선택 사항입니다. 이름이 다른 분할 압축파일로 대체해 판정하지 않습니다.

## 4. 공개 설명에 근거한 기준

공식 Readme는 산업·상업 부문의 5,359개 사이트 프로파일, 2016년 15분 구간, kW 값을 설명합니다. 프로파일 한 개가 한 행이며 `id`와 `time0`부터 `time35135`까지의 열로 구성됩니다. 이는 명목상 35,136개 구간입니다.

- `kW`는 각 15분 구간의 전력값입니다. 구간 에너지를 유도할 때 `kW × 0.25 h = kWh`를 적용합니다.
- 메타데이터의 `EUR_per_kWh`는 요금 단위이므로 주 CSV 자체의 단위로 해석하지 않습니다.
- HLT의 0/1 값은 고부하 시간 표시입니다. 전력 또는 에너지 값으로 집계하지 않습니다.
- 공식 설명에서 시간대와 일광절약시간 처리 방식은 확정되지 않습니다. `timeN`을 명목 구간 순서로 다루고 임의의 UTC 또는 Europe/Berlin 시각으로 바꾸지 않습니다.
- 사이트/접속점 프로파일 ID 수와 독립 법인기업 수는 구분합니다. 제조업 섹션 C의 건수는 실제 파일에서 별도로 집계합니다. 기존에 언급한 약 2,800개를 전체 파일의 확정 행수로 사용하지 않습니다.

공식 출처:

1. [Zenodo v1.0 개별 파일](https://zenodo.org/records/13734730)
2. [공식 Readme](https://zenodo.org/records/13734730/files/Readme.md?download=1)
3. [메타데이터 정의](https://zenodo.org/records/13734730/files/master_data.metadata.json?download=1)
4. [Zenodo v1.0.1 통합 ZIP](https://zenodo.org/records/13910298)

v1.0.1의 공개 변경 설명은 통합 ZIP 제공입니다. 설정 파일에는 v1.0 개별 파일의 MD5와 v1.0.1 통합 ZIP의 MD5를 구분해 기록했습니다. 검사 중 인터넷 접속은 필요하지 않습니다. MD5가 다르면 바이트 단위 동일성이 확인되지 않았다는 검토 항목으로 남기며 자동 수정하지 않습니다. 원자료의 과학적 타당성 전체가 해시 일치만으로 보장되는 것은 아닙니다.

## 5. 최초 설치

받은 ZIP은 저장소 밖의 `D:\tmp\JEET_VEA_DATA_AUDIT_V1_2`에 압축을 해제합니다. 해당 폴더 바로 아래에 `INSTALL_VEA_DATA_AUDIT_V1_2.ps1`, `PAYLOAD_MANIFEST.json`, `payload`가 있어야 합니다.

PowerShell에서 다음을 실행합니다.

```powershell
Set-Location 'D:\tmp\JEET_VEA_DATA_AUDIT_V1_2'

Test-Path -LiteralPath '.\INSTALL_VEA_DATA_AUDIT_V1_2.ps1'

powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\INSTALL_VEA_DATA_AUDIT_V1_2.ps1 -Root 'D:\jeet_vea'
$LASTEXITCODE
```

`Test-Path`가 `True`, 설치가 `INSTALL PASS`, 종료 코드가 `0`이면 설치 완료입니다. 다른 폴더에 해제했다면 `Set-Location`만 실제 위치로 바꿉니다. 명령 앞의 `PS ...>` 또는 `>>` 프롬프트 문자는 복사하지 않습니다.

설치 파일은 기존 VEA Git 루트와 origin, 실행 중 표식, 4개 파일의 크기·SHA256을 검사합니다. 설치할 PowerShell 실행 파일은 Windows의 기본 파서로 문법을 확인합니다. 동일한 파일이 이미 있으면 유지합니다. 알려진 V1/V1.1 배포 해시와 일치하면 자동 백업 후 갱신하며, 그 외 내용의 파일은 보존하고 중단합니다. 기존 `tools`, 입력, 결과, Python 환경, Git 설정은 설치 대상이 아닙니다.

## 6. 사전 점검

```powershell
Set-Location 'D:\jeet_vea'

powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_DATA_AUDIT.ps1 -Action Preflight
$LASTEXITCODE
```

`Preflight`는 6개 필수 파일, 작은 문서와 메타데이터 전체, 주 CSV 및 HLT의 헤더·처음 3개 행을 읽습니다. 35,136개 시간열의 순서와 자료 구조를 먼저 확인합니다. 주 CSV 전체 행수와 고유 ID 수는 이 단계에서 확정하지 않고 `null`로 기록합니다.

종료 코드가 `0`이면 다음의 전체 검사로 진행합니다. `REVIEW_REQUIRED`는 보고서에 검토 항목이 있다는 뜻이며, 자체가 실행 실패는 아닙니다. 종료 코드가 `1` 또는 `2`이면 다음 단계로 진행하지 말고 콘솔 마지막 부분과 생성된 실패 결과를 전달합니다.

## 7. 주 CSV 전체 검사

```powershell
Set-Location 'D:\jeet_vea'

powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_DATA_AUDIT.ps1 -Action Run
$LASTEXITCODE
```

이번 요청에는 위 기본 `Run`을 사용하면 됩니다. 모든 사업장 프로파일을 순차적으로 검사하며 원본 전체를 하나의 메모리 행렬로 올리지 않습니다. 실행 중 `load: rows=...; read=... MiB/... MiB`가 출력됩니다. 처리 시간은 PC와 저장장치에 따라 달라집니다. 완료 전에 다른 데이터 수정·이동 작업이나 같은 VEA 감사 작업을 함께 시작하지 않습니다.

검사가 끝나면 다음 세 종류의 줄이 출력됩니다. 실제 경로와 식별자는 실행마다 다릅니다.

```text
RESULT DIRECTORY: D:\jeet_vea\vea\results\data_audit\VEA_AUDIT_...
UPLOAD THIS ZIP: D:\jeet_vea\vea\results\data_audit\VEA_AUDIT_....zip
AUDIT COMPLETE | action=run | data_review=PASS 또는 REVIEW_REQUIRED
```

`UPLOAD THIS ZIP`에 표시된 **Run 결과 ZIP 하나**를 전담 채팅에 업로드합니다. 원본 970 MB CSV나 분할본을 다시 업로드할 필요는 없습니다. ZIP에는 감사 보고서, 일부 메타데이터 미리보기, 작은 설명 파일이 들어갑니다. 주 CSV·HLT·전체 master CSV·원본 압축파일은 넣지 않습니다.

### HLT 전체 검사가 필요한 경우

기본 Run은 HLT 헤더·일부 행과 전체 바이트 해시를 확인합니다. HLT의 모든 0/1 값과 전체 ID 정합성까지 확인하려면 별도 새 실행으로 다음을 사용합니다.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_DATA_AUDIT.ps1 -Action Run -IncludeHlt
$LASTEXITCODE
```

이는 이전 실행 뒤에 HLT만 추가하는 명령이 아니라 주 CSV부터 다시 검사하는 새 실행입니다. 초기 전력 프로파일 확인에는 필수 단계가 아닙니다.

### Python 자동 선택에 문제가 있을 경우

현재 개인 PC에서 이미 검증한 환경을 직접 지정할 수 있습니다.

```powershell
$VeaAuditPython = Join-Path $env:USERPROFILE 'JEET_VEA\.venv_paper310\Scripts\python.exe'

powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vea\scripts\RUN_VEA_DATA_AUDIT.ps1 -Action Preflight -PythonExe $VeaAuditPython
$LASTEXITCODE
```

성공하면 `-Action Run`에도 같은 `-PythonExe $VeaAuditPython`을 지정합니다. 사무실 PC에서는 그 PC의 환경 경로를 사용합니다.

## 8. 결과 파일의 의미

| 결과 파일 | 내용 |
| --- | --- |
| `README_RESULT_KO.txt` | 실행 상태, 데이터 수, 단위, 검토 사항을 설명하는 한글 요약 |
| `SUMMARY.json` | 실제 행수·고유 ID 수, 품질 집계, 업종 C 수, Python·NumPy·Git commit·코드/설정 해시 |
| `PROFILE_AUDIT.csv` | Run에서 생성. 각 프로파일의 누락·비숫자·무한값·음수·0, 연속 구간, 기초 통계, 연결 상태 |
| `MONTHLY_AUDIT.csv` | Run에서 생성. 명목 월별 유효 구간 수, 평균·최대 전력, 관측 에너지 |
| `SECTOR_COUNTS.csv` | 메타데이터 업종별 행수·고유 ID 수 및 주 CSV와 단일 연결된 수 |
| `ID_ALIGNMENT.csv` | master·주 CSV·선택한 HLT의 ID별 존재·중복·연결 여부 |
| `COLUMN_AUDIT.json` | 물리 열 수·논리 시간열 수·순서·중복·누락, 끝의 빈 열 처리 건수 및 작은 미리보기 |
| `UNIT_EVIDENCE.json` | 로컬 Readme의 Load profiles 부분, kW 판단 및 에너지 계산 근거 |
| `FILE_INVENTORY.csv` | 입력 파일별 역할·크기·MD5·SHA256·공식 MD5 일치 여부 |
| `DUPLICATE_PROFILES.csv` | Run에서 생성. 모든 값이 유한하고 시간열 수가 완전한 프로파일의 수치 중복 |
| `ISSUES.csv` | 검토 항목 사례. 최대 2,000건이며 전체 항목별 건수는 SUMMARY에 기록 |
| `METADATA_PREVIEW.csv` | 메타데이터 처음 10개 행. ID와 우편번호는 코드에서 문자열로 유지 |
| `HLT_AUDIT.csv` | `-IncludeHlt` 실행에서만 생성. 모든 HLT 행의 0/1 및 비이진 값 검사 |
| `RUN_LOG.txt` | 진행·실패·완료 로그 |
| `documentation/` | 로컬 Readme·메타데이터 정의·라이선스의 작은 원본 사본 |
| `MANIFEST.json` | 보고서 파일별 크기·SHA256 |
| `COMPLETE.json` | 성공한 감사의 완료 표식, action과 data_review 및 manifest SHA256 |
| `FAILED.json`, `ERROR_TRACEBACK.txt` | 실패 결과를 작성할 수 있었을 때 생성되는 오류 근거 |

`Preflight`에는 전체 주 CSV 검사가 필요한 결과 파일이 없습니다. Preflight의 `COMPLETE.json`은 사전 점검 완료만 뜻합니다. ZIP의 `SUMMARY.json`에서 `action=run`인지 확인하면 전체 검사 결과와 구분할 수 있습니다.

### 품질 통계 해석

- `missing_values`는 실제로 존재하는 빈칸/NaN 등의 결측 토큰 수입니다. 짧은 행에서 열 자체가 부족한 경우는 `absent_values`, 초과한 경우는 `extra_values`로 분리합니다.
- `invalid_values`는 숫자로 변환할 수 없는 값, `infinite_values`는 무한값입니다. 음수와 0은 유한값에 포함되므로 이 개수들을 서로 배타적인 범주처럼 더하지 않습니다.
- `nonfinite_ratio`와 연속 결측 구간은 실제 제공된 값 기준입니다. 짧은 행에서 사라진 열을 임의의 날짜로 배치하지 않습니다.
- `observed_energy_kwh`는 유효 관측값만으로 합산한 값입니다. 결측이 있는 경우 완전한 연간 전력량으로 사용하지 않습니다. 열 수가 다르거나 단위가 확정되지 않으면 에너지 값은 비워 둡니다.
- `complete_period_energy_kwh`는 기대 열 수와 모든 유한값이 완전한 행에만 기록합니다. 음수나 상수 프로파일 등의 적합성 판정은 별도 플래그를 함께 봅니다.
- 값이 모두 0인 행, 유한값이 상수인 행, 같은 ID가 반복된 행, 다른 ID이지만 수치 배열이 같은 행을 기록하고 그대로 남깁니다. 같은 수치 배열이라는 이유만으로 동일 기업이라고 확정하지 않습니다.
- `nonnegative_nonconstant_full_grid` 등의 필드는 기술 통계입니다. 300개·600개 최종 후보 여부를 뜻하지 않습니다.
- CSV 파일을 Excel에서 열면 ID의 선행 0을 Excel이 표시 단계에서 바꿀 수 있습니다. 원본 결과 CSV는 편집 없이 보존하고 분석 시 ID를 문자열로 읽습니다.

## 9. 실행 성공과 데이터 검토 판정

| 상태 | 의미와 조치 |
| --- | --- |
| 종료 `0`, `AUDIT COMPLETE`, `data_review=PASS` | 요청 범위의 감사 완료. 검토 플래그 없음 |
| 종료 `0`, `AUDIT COMPLETE`, `data_review=REVIEW_REQUIRED` | 감사 완료. 발견한 문제를 보고서로 전달해 판단 |
| 종료 `2`, `AUDIT FAILED` 또는 `AUDIT COULD NOT START` | Python 감사가 실패. 결과 ZIP이 있으면 ZIP과 콘솔 마지막 부분 전달 |
| 종료 `1` | 설치 또는 PowerShell 실행 준비 실패. 콘솔 오류 전달 |

숫자 이상·중복 ID·공식 MD5 불일치·예상과 다른 행수 등은 보고서에 남깁니다. 시간열 순서·구조가 예상과 다르거나 검사 중 원본 파일이 바뀌면 성공 결과로 확정하지 않습니다. 파일 크기만 같다는 이유로 동일성을 판정하지 않습니다.

감사 작업이 중단되면 새 실행으로 처음부터 다시 읽습니다. 이전 결과 폴더는 보존되며 CSV 중간부터 재개하는 기능은 없습니다. 강제 종료 후 실행 중 표식이 남았다는 메시지가 나오면, 다른 프로세스가 실행 중인지 먼저 확인하고 콘솔 메시지를 전달합니다. 실행 중 표식을 자동 삭제하지 않습니다.

## 10. 소스·결과 관리와 다른 컴퓨터 인계

설치한 4개 소스·설정·문서는 기존 VEA 저장소의 관리 범위에 있습니다. 원본과 검사 결과는 기존 제외 정책을 유지합니다. 실행 중에는 Git Pull이나 소스 변경을 하지 않고, 종료 후 기존 도구로 저장합니다.

```powershell
Set-Location 'D:\jeet_vea'

powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action Status
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action Save -Message 'Add VEA raw data audit v1'
```

Save가 성공한 뒤 다음을 실행합니다. Git 작성자 정보가 없다는 메시지가 나오면 기존 Git 설정 안내의 이름·이메일 설정을 적용합니다. 저장 실패를 데이터 감사 실패로 해석하지 않습니다.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action Push
```

Git에는 코드와 설정을 전달하고, 원본·결과는 기존 `JEET.ps1`의 Export/Import 인계 절차 또는 별도의 데이터 전달 매체로 옮깁니다. 결과 JSON에는 사용한 코드·설정 해시와 Git commit이 있으므로 어떤 코드로 확인했는지 추적할 수 있습니다. EWELD 저장소나 환경에는 이 설치 파일을 실행하지 않습니다.

## 11. 패키지 검증 범위

V1.2는 기존 합성 시험에 실제로 발견한 끝의 빈 열 형식에 대한 회귀 시험을 추가합니다. 정확한 시험 수와 결과, 최종 엔진·설정 SHA256은 `validation/VALIDATION_REPORT.json`에 기록합니다. 끝의 추가 빈칸 처리, 마지막 실제 시간열의 결측 보존, 값이 있는 추가 열의 실패 처리, HLT의 동일 형식을 확인합니다.

초기 V1의 Python 엔진에는 합성 데이터 통합시험 13개가 있었으며, V1.2에서도 기존 시험을 유지합니다. 정상 파일, 결측·비숫자·무한값·음수·0, 짧고 긴 행, 중복·미연결 ID, 잘못된 시간열, 분할본 제외, 실행 표식 충돌, 중복 수치 배열, HLT 검사, 검사 중 파일 변경, 원본 보존 및 결과 ZIP·manifest를 확인했습니다.

실제와 동일한 35,136열 합성 프로파일도 검사했습니다. 2016년 전체 구간이 1 kW일 때 연간 8,784 kWh, 2월 696 kWh, 12월 744 kWh라는 독립 기대값과 대조했습니다. Python 3.10 문법 호환성은 구문 분석으로 확인합니다.

시험 실행 환경은 Linux의 Python 3.12입니다. 이 배포 전 검증은 사용자 Windows에서의 PowerShell 실행 또는 실제 VEA 원본 전체 검사를 대체하지 않습니다. Windows 실행 파일의 기본 문법 확인은 설치 단계에 포함되어 있습니다. 상세 시험 결과는 배포 ZIP의 `validation/VALIDATION_REPORT.json`과 `VALIDATION_OUTPUT.txt`에 있습니다.

## 12. 결과를 받은 뒤 이어갈 결정

1. 전체 자료의 실제 프로파일 수와 제조업 등 목표 업종의 범위를 확정합니다.
2. 단위·파일 동일성·ID 연결·시간축의 미확정 사항을 정리합니다.
3. 훈련기간만으로 적용할 대상 적합성 규칙과 시간 분할을 정합니다.
4. 그 모집단에 대한 군집 비교와 중첩 표본 300개·600개 추출 계획을 고정합니다.
5. 동일 표본에서 모델별 최소 시험과 사무실 PC 장시간 실험을 이어갑니다.

이번 결과만으로 전체 독일 기업의 대표성이나 최종 실험 성능을 주장하지 않습니다. 표본의 대표성은 명시한 VEA 모집단과 포함·제외 규칙을 기준으로 평가합니다.
