# 배포 출처 및 이용 조건

이 프레임워크는 사용자가 제공한 Algae_Agent_App UI와 LLM_RAG의 ALGent 4.7.5 엔진을 복사하여 묶습니다. 원본 출처, 파일 해시, 배포 과정의 변경은 `SOURCE_MANIFEST.json`에 기록합니다. 배포용 변경에는 서비스 경로·설정, 질문 시간 예산, 도구 실행 단계 알림, 생성 실패 시 근거 표시가 포함됩니다. 배포용 엔진 변경은 scripts/engine/ 및 소스 내보내기 절차로 재현합니다. 시험용 질문 자료는 tests/fixtures에 별도로 두고 실행 자원에 포함하지 않습니다.

현재 원본 프로젝트의 공개 라이선스가 지정되지 않아 이 배포본에도 임의의 오픈소스 라이선스를 부여하지 않았습니다. GitHub 공개 전 소유자가 코드의 이용 조건과 포함 자료의 재배포 범위를 결정해야 합니다. `resources/`는 기본적으로 Git 추적에서 제외합니다.

Python, Node.js, Docker, PyTorch, Ollama 및 각 라이브러리와 EXAONE·BGE 모델에는 각각의 이용 조건이 적용됩니다. 언어·임베딩 모델 가중치는 Ollama를 통해 설치합니다. 1.1.0부터 기본 portable ZIP에는 공식 Ollama 0.40.7 amd64 이미지의 Ubuntu 기반 레이어·Ollama 실행 파일과 같은 버전의 CPU 러너를 재구성한 별도 Docker 이미지가 포함됩니다. 원본 라이선스와 고지는 해당 이미지에 포함됩니다. 제작에 사용한 버전·원본 해시와 라이선스 경로는 scripts/package_cpu_image.py에 기록합니다. 관측 CSV, TFT 체크포인트, 파싱된 문서·인덱스, 대조용 원본 PDF는 별도 자원 ZIP에 포함됩니다. 자원 ZIP은 자동으로 공개 업로드되지 않습니다.

앱 안 매뉴얼의 지도(`vendor/ui/frontend/src/components/manual/assets/map-*.svg`)는 © OpenStreetMap 기여자의 자료(ODbL)와 Natural Earth 자료로 만들었습니다. 지도를 쓰는 화면에 이 출처를 표시합니다.

모델 식별 해시는 구축 환경에서 확인한 값이며 `config/models.json`에 고정했습니다. 다운로드되는 모델이 다른 경우 시작을 중단합니다. 모델 변경, 인덱스 재생성 또는 검증 정책 변경은 배포자가 별도로 검토해야 합니다.
