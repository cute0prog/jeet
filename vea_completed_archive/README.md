# 완료된 VEA 실험 보관

이 브랜치는 완료된 데이터 감사·Population/클러스터링·S300 본실험의 고정 사본입니다.
현재 진행 중인 S600 예측 실험은 포함하지 않습니다. 기존 main과 로컬 학습 폴더를 변경하지 않고 독립 clone에서 생성했습니다.

| 폴더 | 내용 |
|---|---|
| `source/` | 완료 실험의 코드·설정·실행기·환경 파일. 실행 해시 검증과 현재 사본을 manifest에서 구분 |
| `results/s300/` | S300 동결 계약, DEV·RESERVED 상세 지표 8개 전체, 완료 receipt·전이/학습 metadata |
| `results/population/` | 전체 적격성·3개 군집법 결과·층화표본·품질·완료 증거 |
| `results/data_audit/` | 정확한 완료 감사 결과. 로컬 원 폴더가 없으면 CAPTURE_REPORT에 누락 명시 |
| `review/` | 이미 검토한 S300 표·그림·수치 검토자료 |
| `repository_metadata/` | 원 Git 규칙의 byte 사본. 규칙이 활성화되지 않도록 별도 이름으로 보관 |
| `archive_tool/` | 이 보관을 수행한 도구와 선별 기준 |

`CAPTURE_REPORT.json`은 완료 상태·누락·검증 범위를, `ARCHIVE_MANIFEST.json`은 모든 보관 파일의 크기·SHA256을 기록합니다.
별도 `.gitattributes`로 줄바꿈 변환을 막아 원본 JSON/CSV/GZ의 해시를 유지합니다.

S300은 300개 대상, 8모델, 3seed, 384 상태(360 실제 fit +24 구조적 Global 대체)입니다.
단위는 kW입니다. Population의 기존 S600_IDS.csv는 이전에 확정된 nested 표본 준비자료이며 새 S600 예측 결과가 아닙니다.
기술 smoke/scout나 실패 시도만으로 실험 성능을 주장하지 않습니다.

이 보관은 원자료·전체 Population 배열·가중치·예측 tensor·가상환경을 포함하지 않습니다.
학습 중단 지점 복원용 전체 백업이나 소프트웨어의 정리된 공개 릴리스로 간주하지 마십시오.
이 archive clone에서 기존 JEET Save/Pull을 실행하거나 main으로 병합하지 않고, 보관 자료를 읽는 용도로 사용합니다.

Data source: https://zenodo.org/records/13734730
VEA 원 데이터의 라이선스는 감사 자료의 documentation 또는 원 배포 페이지를 따릅니다.
