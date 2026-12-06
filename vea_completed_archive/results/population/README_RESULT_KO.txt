VEA TRAIN 모집단·전수 군집·중첩 표본 결과

실행 ID: VEA_POPULATION_20261204T230705Z_05836b73
작업: run
실행 상태: COMPLETE
검토 상태: REVIEW_REQUIRED
소요 시간: 64.344초

제조업 원천 후보 수: 2839
TRAIN 적격 수: 2835
TRAIN 기준 제외 수: 4
학습기간: 2016-01-01 이상, 2016-07-01 미만. 미래 품질 통계는 선정에 사용하지 않습니다.
원자료 15분 kW 네 개를 평균하여 1시간 kW를 만듭니다. 0과 부호는 보존하며 보간하지 않습니다.
음수는 시간 평균 전 원래 15분값에서 검사합니다. 서로 상쇄되어도 TRAIN 적격으로 처리하지 않습니다.
W168은 TRAIN의 요일×시간 평균 168개를 그 평균으로 나눈 mean-ratio 표현입니다.
양의 상수 W168은 원논문 구현의 처리 규칙을 유지하고 검토 플래그를 남깁니다.
군집화: 세 방법, K=5; 기본 seed 42/123/777. 원논문 5개 seed에서 비용을 줄인 VEA 설정입니다.
대표 seed는 평균 pairwise ARI 최대, 동률이면 작은 seed입니다.
고정 표본은 주 spectral 군집의 확률 추출이며 작은 표본이 큰 표본에 포함됩니다.
대표성 진단은 정의된 TRAIN 적격 VEA 집단과의 비교이며 독일 전체 기업 대표성을 보장하지 않습니다.
모델 예측 학습·튜닝·RESERVED 오차 계산은 수행하지 않았습니다.

주요 파일:
POPULATION_AUDIT.csv: 모든 제조업 ID의 TRAIN 적격 여부·사유.
SPLIT_QUALITY.csv / QUALITY_EVENTS.csv: 구간별 품질 및 음수/비유한 원값 시점.
W168_TRAIN.csv / CLUSTER_ASSIGNMENTS.csv: 적격 전수 표현과 대표 군집 라벨.
SAMPLE_MEMBERSHIP.csv / SAMPLING_QUOTAS.csv: 같은 ID의 중첩 표본·확률·가중치.
SAMPLE_CLUSTER_COVERAGE.csv / SAMPLE_TRAIN_DISTRIBUTIONS.csv / SAMPLE_W168_MEANS.csv: 표본 진단.
arrays/hourly_kw.npy: C 전체의 원 부호 보존 1시간 kW. HOURLY_SITE_IDS/TIME_AXIS와 함께 사용.
arrays/hourly_observed.npy: 네 원값이 모두 유한한 시간의 관측 마스크; 음수 관측도 포함합니다.
arrays/hourly_valid_nonnegative.npy: 네 원값 모두 유한·비음수인 시간의 마스크.
배열 파일은 전체 MANIFEST에는 포함되며, 업로드용 evidence ZIP에는 제외됩니다.
다른 PC로 이어갈 때는 결과 폴더 전체를 정상 Export/Import 해야 배열과 체크포인트가 보존됩니다.
Resume는 코드·설정·입력·환경 일치 및 stage 해시 검증 뒤 새 결과 폴더에서 재사용합니다.
이 기능은 전처리·군집 작업의 재사용이며 향후 예측 학습 checkpoint 재개의 검증이 아닙니다.

검토 항목: [{"code": "ENVIRONMENT_DIFFERS_FROM_PERSONAL_PC_BASELINE", "detail": {"scikit-learn": {"preferred": "1.5.2", "actual": "1.7.2"}}}]
