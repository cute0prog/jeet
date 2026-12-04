# 먼저 실행할 순서

작성: 2026-12-04, 개인 PC `D:\jeet\vea` 기준.
이 문서는 관리 도구 실행 안내입니다. 과학 실험 실행기는 별도 구현 단계입니다.

## 1. 개인 PC에 관리 파일 설치

받은 ZIP을 `D:\jeet` 바깥의 폴더에 압축 해제합니다. `INSTALL.ps1`이 보이는 폴더에서 PowerShell을 엽니다.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\INSTALL.ps1 -Root 'D:\jeet'
```

설치기는 기존 파일이 같으면 보존하고, 같은 이름인데 내용이 다르면 전체 설치 전 중단합니다.
입력 데이터를 이동하거나 Python 패키지를 설치하지 않습니다. Git 연결/commit/push도 별도 명령입니다.
Python 경로를 못 찾으면 기존 환경을 직접 지정합니다.

```powershell
$VeaPython = Join-Path $env:USERPROFILE 'JEET_VEA\.venv_paper310\Scripts\python.exe'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\INSTALL.ps1 -Root 'D:\jeet' -PythonExe $VeaPython
```

## 2. 환경 확인과 설치 기준 저장

```powershell
Set-Location 'D:\jeet'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action EnvCheck
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action EnvFreeze
```

`EnvCheck`는 Python, 패키지 import, 8개 모델 클래스, CUDA의 작은 연산, pip 의존성을 확인합니다.
실제 모델 학습을 통과했다는 뜻은 아닙니다. `EnvFreeze`는 현재 패키지를 바꾸지 않고 설치 기준을 저장합니다.
오류가 나면 다음 명령을 계속 실행하지 말고 오류와 생성된 environment report를 확인합니다.

## 3. GitHub 연결

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action GitSetup
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action Status
```

기본 원격은 `https://github.com/cute0prog/jeet.git`입니다.
이미 파일이 있는 `D:\jeet`에 `git clone ... D:\jeet`를 실행하지 않습니다.
GitSetup은 실제 원격이 비어 있는 경우와 초기 README/commit이 있는 경우를 구분합니다.
접근 오류는 빈 저장소로 처리하지 않습니다. Git for Windows의 브라우저 로그인에서 계정을 선택합니다.
이 도구는 로그인 정보를 받거나 저장하지 않으며 인증은 Git Credential Manager가 처리합니다.

## 4. 첫 코드 버전 저장과 업로드

Git 이름/이메일은 commit 작성자 정보이고 GitHub 로그인 암호가 아닙니다.
이메일은 GitHub 계정에 등록한 이메일 또는 GitHub Email 설정에 표시되는 noreply 주소를 사용합니다.
처음 한 번 아래 입력을 받습니다.

```powershell
$JeetAuthorName = Read-Host 'Git commit에 표시할 이름'
$JeetAuthorEmail = Read-Host 'GitHub 등록 이메일 또는 확인한 noreply 주소'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action Save -Message 'Set up portable VEA workspace' -UserName $JeetAuthorName -UserEmail $JeetAuthorEmail
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action Push
```

Save는 허용된 소스·설정·운영 문서를 로컬 commit으로 저장합니다. Push가 GitHub에 전송하는 단계입니다.
입력·캐시·결과·ZIP·checkpoint와 기존 지시서 묶음은 초기 등록 범위에서 제외합니다.
5 MiB 이상 파일 차단은 이 도구의 가벼운 저장소 운영 기준이며 GitHub의 공식 크기 제한과는 별개입니다.

## 5. 평소 사용하는 명령

작업 시작 전에, 학습이 돌고 있지 않은 상태에서:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action Pull
```

코드 수정 후:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action Status
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action Save -Message 'Describe the completed change'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action Push
```

Pull은 fast-forward만 허용합니다. 양쪽 PC에서 서로 다른 commit을 만들었다면 자동 병합하지 않습니다.
같은 연구 코드를 동시에 두 PC에서 수정하지 않는 것이 가장 간단합니다.

## 6. 일요일 인계 파일 만들기

현재 학습 작업을 끝내고 새 작업 투입을 멈춥니다. 변경한 코드/환경을 Save와 Push로 기록합니다.
아래 `E:\JEET_TRANSFER`는 예시 외장 드라이브입니다. 실제 존재하는 드라이브/폴더로 바꿉니다.
인계 폴더는 `D:\jeet` 안에 만들지 않습니다.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action Export -Destination 'E:\JEET_TRANSFER' -IncludeInputs
```

첫 이관에서는 `-IncludeInputs`를 권고합니다. 원본은 최초 한 번 옮기고 이후 변경 없으면 옵션을 뺄 수 있습니다.
실제 생성된 `JEET_HANDOVER_...` 폴더명을 출력에서 확인합니다. 그 폴더 전체를 전달합니다.
큰 원본을 또 압축하지 않고 일반 폴더로 복사하며, manifest의 크기·SHA256으로 확인합니다.

## 7. 월요일 사무실 PC

Git과 동일한 Python 3.10 patch 버전(현재 확인값 3.10.10, 최종 contract 우선)을 준비합니다.
Python 목록은 PowerShell에서 `py -0p`로 확인합니다.
새 `D:\jeet`가 없거나 비어 있는 상태라면 코드를 먼저 복제합니다.

```powershell
git clone https://github.com/cute0prog/jeet.git D:\jeet
Set-Location 'D:\jeet'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action GitSetup
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action EnvCreate
```

`D:\jeet`에 기존 자료가 있으면 바로 clone하지 말고 첫 설치/GitSetup 경로를 사용합니다.
기존 파일과 원격 파일이 다르다는 보고가 나오면 보존된 두 파일을 비교해야 합니다. 강제 덮어쓰기를 하지 않습니다.

인계 폴더는 실제 생성된 경로를 입력받아 사용합니다.

```powershell
$JeetBundle = Read-Host '외장 드라이브의 JEET_HANDOVER_... 폴더 전체 경로'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action Verify -Bundle $JeetBundle
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action Import -Bundle $JeetBundle
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action EnvCheck
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action Status
```

Import는 같은 코드 commit인지 확인하고 다른 내용의 기존 결과를 덮어쓰지 않습니다.
환경의 절대 Python 경로는 PC별 설정이므로 개인 PC 설정을 사무실 위에 복원하지 않습니다.
완료 job 건너뛰기/중단 checkpoint 재개는 과학 실험 runner에서 구현·시험한 뒤 사용하는 기능입니다.
이번 도구의 Import 성공은 파일 이관 성공을 의미합니다.

## 원격 연결 상태에 관한 확인 범위

작성 시 공개 웹 조회로 사용자 저장소의 가시성·branch·기존 파일을 확인하지 못했습니다.
따라서 비어 있음/Private/Public을 단정하지 않았습니다. GitSetup의 사용자 PC 인증 결과로 확인합니다.
작성자가 사용자 GitHub에 commit/push하거나 사용자 D: 폴더를 직접 수정한 것은 아닙니다.

## 오류가 발생했을 때

`JEET.ps1`의 콘솔 기록은 실행 종료 후 `D:\jeet\.local\git`에 저장되며 화면에 경로가 표시됩니다.
해당 로그와 `.local/environment`의 환경 보고서를 전달하면 실제 PC 상태를 확인할 수 있습니다.
실행 중인 로그는 별도 임시 폴더에 두므로 인계 파일 복사 중 로그가 계속 변하는 문제를 피합니다.
EnvCreate에서 launcher를 찾지 못하면 `-BasePython`으로 설치된 기본 Python 3.10의 python.exe를 지정할 수 있습니다.
