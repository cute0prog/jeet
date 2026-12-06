# JEET 연구 작업공간

기본 위치는 `D:\jeet`, VEA 프로젝트는 `vea`입니다.
이 저장소의 초기 관리 범위는 공통 `tools`와 VEA의 소스·설정·운영 문서입니다.
기존 EWELD 폴더는 보존하며, 해당 전담의 활성 소스 경로를 확인한 뒤 추적 범위를 별도로 추가합니다.

## 시작 문서

- `vea/docs/operations/PORTABLE_WORKFLOW_V3.md`: 폴더·Git·주말 점검·월요일 이관 상세 계획
- `vea/docs/operations/QUICK_START_KO.md`: 처음 실행할 PowerShell 명령
- `vea/environment/README.md`: 개인 PC 환경 기록과 사무실 재설치
- `vea/configs/weekend_work_plan.json`: 실행기와 구분된 주말 실험 계획

## 관리 명령

PowerShell에서 `D:\jeet`로 이동한 뒤 아래 공통 형식을 사용합니다.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\JEET.ps1 -Action Status
```

주요 작업은 `GitSetup`, `Status`, `Save`, `Pull`, `Push`, `EnvCheck`, `EnvFreeze`,
`EnvCreate`, `Export`, `Verify`, `Import`입니다. 첫 실행 순서는 QUICK_START에 있습니다.

이 도구는 Git·환경·파일 이관을 지원합니다. VEA 전처리·군집화·8개 모델 학습 실행기는
이번 관리 패키지에 들어 있지 않습니다. 기존 승인 소스 ZIP도 이 저장소의 공개 배포본으로 복제하지 않습니다.

입력/캐시/모델/결과는 Git에서 제외합니다. 인계할 때는 코드 commit과 데이터 폴더를 함께 맞춥니다.
학습 중에는 소스 업데이트를 하지 않고 한 번에 한 PC에서 한 학습 작업을 실행합니다.
