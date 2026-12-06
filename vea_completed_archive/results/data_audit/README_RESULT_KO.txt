VEA 원본 데이터 확인 결과

실행 ID: VEA_AUDIT_20261204T145604Z_c5ebd235
작업: run
실행 상태: COMPLETE
자료 검토 상태: REVIEW_REQUIRED
주 CSV: D:\jeet_vea\vea\inputs\load-profile-data\load_profiles_tabsep.csv

메타데이터 행/고유 ID: 5359 / 5359
주 CSV 전체 행/고유 ID: 5359 / 5359
주 CSV 중복 ID 수: 0
제조업 섹션 C 메타데이터 고유 ID: 2839
섹션 C의 주 CSV 고유 ID(메타데이터 단일 연결): 2839
원자료 단위: kW
값 유형별 수: {"finite": 188293824, "missing": 0, "invalid": 0, "infinite": 0, "negative": 2494, "zero": 3254052}

PROFILE_AUDIT.csv: 프로파일별 결측·비숫자·무한값·음수·0·연속 결측·기초 통계.
missing_values는 실제 결측 토큰 수이며, 짧은 행에서 아예 없는 칸은 absent_values로 별도 기록합니다.
MONTHLY_AUDIT.csv: 명목 월별 관측 통계. 결측을 보간하지 않았습니다.
SECTOR_COUNTS.csv: 전체 및 섹션 C를 구분하기 위한 업종 집계.
ID_ALIGNMENT.csv: 메타데이터/주 CSV/선택한 HLT의 ID 연결 상태.
FILE_INVENTORY.csv: 실제 파일 해시와 공개 MD5 대조. v1.0 개별 파일과 v1.0.1 ZIP을 구분합니다.

전체 원본 품질 통계이며, 훈련기간만으로 정한 표본선정 결과가 아닙니다.
사이트/접속점 ID 수를 독립 법인기업 수로 해석하지 않습니다.
시간축은 time열의 명목 15분 구간입니다. 시간대·DST를 임의 지정하지 않았습니다.
id와 모든 time열 뒤의 이름 없는 빈 헤더 칸만 형식상 끝열로 허용합니다.
그 끝열의 실제 값도 정확히 빈 문자열일 때만 계산에서 제외하며, 마지막 time열의 결측은 보존합니다.
물리/논리 열 수와 행별 처리 건수는 COLUMN_AUDIT.json의 row_normalization을 확인하십시오.
kW가 확인된 경우 관측 구간 에너지는 sum(kW)*0.25h로 계산합니다.
observed_energy_kwh는 유효 관측값만의 합이며 결측이 있는 연간 총량으로 해석하지 않습니다.
complete_period_energy_kwh는 열 수와 모든 유한값이 완전한 행에만 기록합니다.
단위 미확정 시 kWh 통계는 비워 둡니다. 원본 값 변환·보간·제거·군집화·학습은 수행하지 않습니다.

HLT 확인 범위: header_and_sample
기본 Run은 HLT 헤더/일부 행과 전체 파일 해시를 확인합니다. 전체 0/1·ID 검사는 -IncludeHlt에서 수행합니다.
검토 항목별 수: {"MASTER_MISSING_SECTOR": 68, "TRAILING_EMPTY_HEADER_COLUMNS": 2, "LOAD_NEGATIVE": 6, "LOAD_ALL_ZERO": 1}
REVIEW_REQUIRED는 감사가 찾아낸 검토 사항이 있다는 뜻입니다. 자동 자료 삭제나 자동 보정을 하지 않습니다.
Preflight에서는 주 CSV 전체 행수와 전체 품질을 확정하지 않습니다.
