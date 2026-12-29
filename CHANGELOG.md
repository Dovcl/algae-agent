# 변경 기록

## 2026-12-30 — README 실행 화면

README에 관측값 조회·7일 후 예측·관리지침·조건 변경 예측의 실행 화면(GIF)을 넣었다. 1.3.0의 실제 답변을 다시 재생해 만들었고, 대기 구간은 빨리 감아 배속을 표시했다. 파일은 `demo/`에 있으며 설치용 ZIP에는 들어가지 않는다. 프로그램은 1.3.0과 같다.

## 2026-12-29 — 1.3.0: 답변 엔진 4.7.5, 관리지침 답변 화면

답변 엔진을 MODEL_C4_V4에서 ALGent 4.7.5로 바꿨다. 논문 평가에 쓴 판은 4.6.2이고, 4.7.5는 그 뒤에 개선한 판이다. 실행 자료·모델·CPU Ollama 이미지는 1.2.0과 같다.

- `vendor/agent/MODEL_C4_V4/`: 4.7.5 소스로 바꿨다(폴더 이름 유지). 질문이 요구한 항목마다 조회·계산 결과를 연결해 문장을 만들고(`result_contract.py`, `bound_response.py`, `fact_plan.py`), 경보 판단과 기관별 조치는 매뉴얼의 표와 쪽수에 묶는다(`manual_actions.py`). 검증하지 못한 초안은 공개하지 않는다.
- `scripts/engine/feedback.patch`: 단계 알림, 시간 예산, CPU 혼합 질문 보완을 4.7.5에 맞춰 다시 만들었다.
- `scripts/export_sources.py`
  - `--engine-root`로 엔진 폴더를 지정한다. `release_manifest.json`의 버전·파일 해시와 다르면 멈춘다.
  - 4.7.5가 찾는 매뉴얼 PDF 이름이 배포 자료의 이름과 달라 경보 판정이 모두 보류됐다. 해시가 같은 파일임을 확인하고 배포본의 이름으로 연결한다.
  - 같은 폴더의 파일을 가리키는 별칭 링크를 허용한다.
- `vendor/ui/`: 관리지침 답변에 측정값·경보 기준 그래프와 판정을 표시한다. 새 엔진의 답변 상태 이름표를 추가하고, 매뉴얼의 버전과 상태 설명을 고쳤다.
- `tests/test_engine_runtime.py`: 시간 초과 시 기대 상태를 `verified_structured`로 바꾸고 조회값 표시를 확인한다. 배포 자료의 매뉴얼로 경보 판정이 나오는지 확인하는 시험을 추가했다.
- `README.md`, `NOTICE.md`, `docs/`, `VERSION`, `compose.yaml`, `ALGENT.app/Contents/Info.plist`: 1.3.0과 새 엔진에 맞게 고쳤다.

## 2026-12-25 — 1.2.0: 앱 안 사용 매뉴얼

기본·인앱 대화 화면에서 사용 매뉴얼을 열 수 있다. 질문·답변·지점·날짜·변수·안내 6쪽이며, 지점 38곳 지도와 자료 표, 고를 수 있는 날짜를 보여 주는 달력이 있다. 예시 질문과 지점은 입력창에 넣기만 하고 보내지 않는다.

- `vendor/ui/frontend/src/components/manual/`에 화면·지도·지점 자료를 추가했다. 지점 자료에는 좌표가 들어 있다.
- `vendor/ui/frontend/index.html`에서 500 굵기 글꼴도 불러온다.
- `NOTICE.md`에 지도 자료 출처를, `docs/사용자_매뉴얼.md`에 여는 방법을 적었다.

## 2026-12-22 — 웹 화면 제품명 표기

기본·인앱 대화 화면, 탭 제목, 로고 대체 텍스트, 연결 안내, 설치 도움말과 API 문서에 제품명을 ALGent로 표시한다.

## 2026-12-13 — CI: macOS 실행기, Apple Silicon 이미지, Windows PowerShell 5.1 시험

제품 파일(실행기·앱·자료)은 바꾸지 않았다. 시험과 GitHub Actions만 바꿨다.

- `.github/workflows/ci.yml`
  - `macos-shell` 작업을 추가했다. GitHub macOS(Apple Silicon) 러너에서 macOS 기본 bash 3.2와 BSD 도구로 셸 문법 검사와 배포 Python 시험 전체를 돌린다. 실행기·요구 사항·유휴 감시·삭제 시험의 통과 수는 공개 요약(notice)으로 남긴다.
  - `image` 작업은 linux/amd64(Ubuntu)와 linux/arm64(Ubuntu ARM) 러너에서 각각 이미지를 빌드한다. v1.1.1 Release의 자료 ZIP을 받아 해시를 확인하고, 네트워크를 끈 컨테이너 안에서 자료 검사와 관측 자료·RAG 인덱스·TFT 체크포인트 로딩(`runtime/validate_agent.py`)을 실행한다. LLM 답변 생성은 포함하지 않는다.
- `.github/workflows/windows-wsl-tests.yml`, `.github/scripts/run-windows-tests.ps1`, `.github/scripts/annotate_failure.py`
  - Windows 시험 출력을 파일로 받는다. 실패하면 마지막 부분을 GitHub 주석(annotation)으로 남긴다. 작업 로그는 로그인해야 보이지만 주석은 공개 API로 읽을 수 있다.
  - Windows PowerShell 5.1과 PowerShell 7에서 같은 시험을 각각 돌린다.
- `tests/test_windows_wsl.ps1`
  - 실행기 순서 시험은 `launch.ps1`의 본문을 임시 스크립트로 복사해 실행한다. 이 임시 스크립트를 이제 BOM 있는 UTF-8로 쓴다.
  - 원인: BOM이 없으면 Windows PowerShell 5.1이 한글이 든 파일을 ANSI(cp1252)로 읽는다. 이때 한글 일부 바이트가 따옴표(‘ ’ “ ”)로 바뀌어 구문 오류가 났다. `launch.ps1` 42줄이 해당한다.
  - 실제 `scripts/launch.ps1`과 한글이 든 다른 PowerShell 스크립트에는 BOM이 있고, 나머지는 ASCII라 사용자 실행에는 영향이 없다. 1.1.1 portable ZIP 안의 파일도 같다.
- `tests/test_windows_certificates.ps1`
  - 시험용 인증서 키를 `RSACng(2048)`로 만든다. 5.1에서 `RSA.Create()`는 CSP 키라 `KeySize`를 바꿀 수 없고, 키가 디스크의 키 컨테이너에 생긴다.
  - 확인한 TLS 호스트 이름 목록을 기대값과 같은 방식으로 정렬해 비교한다. 5.1은 문자열을 정렬할 때 `-`를 무시해 순서가 7과 달랐다.
- `tests/test_idle.py`, `tests/test_install_ca.py`, `tests/test_remove.py`
  - macOS 임시 폴더(`/var` → `/private/var`)를 실제 경로로 바꿔 비교한다.
  - macOS pip의 인증서 오류 문구("certificate is not trusted")도 받아들인다.

## 2026-12-13 — 1.1.1: 예상 시간 기준, 처리 중 표시, 도움말 페이지

- `vendor/ui/backend/app/service.py`, `vendor/ui/backend/app/timing.py`: 예상 시간 기록에 미검증 초안·부분 응답을 넣고, 같은 장치·작업 조합에서 3건부터 범위를 표시한다. 근거만 보인 빠른 종료와 생성 실패는 기록하지 않는다. 이전에는 검증된 답변 10건이 필요해 사실상 표시되지 않았다.
- `vendor/ui/frontend/src/components/Composer.tsx`, `vendor/ui/frontend/src/index.css`: 처리 중 보내기 자리의 정지(■) 모양을 회전하는 진행 표시로 바꿨다. 엔진에 취소 기능이 없으므로 누를 수 있는 버튼처럼 보이지 않게 했다.
- `SOURCE_MANIFEST.json`: 네 파일의 해시·크기와 `ui_git_revision`을 원본 앱 커밋으로 갱신했다.
- `runtime/help_page.py`, `runtime/serve.py`: 화면의 "설치·업데이트·삭제 안내"가 매뉴얼 Markdown 원문 대신 HTML 페이지를 보여 준다. 새 패키지 없이 매뉴얼이 쓰는 제목·목록·표·코드·인용·링크만 변환한다. 다른 저장소 문서로 가는 링크는 배포 폴더의 파일 이름으로 표시한다. `tests/test_help_page.py`를 추가하고 `tests/test_idle_api.py`에서 실제 경로의 HTML 응답을 확인한다.
- `docs/사용자_매뉴얼.md`: 예상 시간 표시 조건을 바꾸고, 처리 중인 질문은 취소할 수 없다고 적었다.
- `README.md`, `docs/GitHub_배포.md`: 저장소 공개 상태에 맞게 "초대받은 계정으로 로그인" 등 비공개 전제 설명을 고쳤다. 생성 결과에 online ZIP을 넣고 GitHub Release에 올릴 10개 파일을 적었다.
- `VERSION`, `compose.yaml`(앱 이미지 태그), `README.md`, `docs/사용자_매뉴얼.md`, `ALGENT.app/Contents/Info.plist`: 버전을 1.1.1로 올렸다. `NOTICE.md`의 CPU 이미지 설명은 "1.1.0부터"로 고쳤다.
- `dist/ALGENT-*` ZIP을 1.1.1로 다시 만들었다. 자료 ZIP과 CPU Ollama 이미지는 1.1.0과 같다.

## 2026-12-12 — 1.1.0 화면 수정: 새로고침 이어받기, 인앱 안내, 다시 시도

- `vendor/ui/frontend/src/chat.ts`, `vendor/ui/frontend/src/useChat.ts`: 처리 중에 새로고침하면 저장해 둔 엔진 세션·요청 번호로 같은 작업을 다시 조회하고 그 대화를 연다. 대화를 시작한 질문의 "다시 시도"는 새 엔진 세션에서 실행한다.
- `vendor/ui/frontend/src/inapp.css`: 인앱 화면의 연결·모델 안내를 상단 바 아래에 두어 서버 종료 안내와 다시 연결 버튼이 가려지지 않게 했다.
- `SOURCE_MANIFEST.json`: 세 파일의 해시·크기와 `ui_git_revision`을 원본 앱 커밋으로 갱신했다. 자료 목록은 바꾸지 않았다.
- `docs/검증결과.md`: 사용자 입장 시험의 질문별 시간·결과와 수정 확인을 기록했다. `dist/ALGENT-*` ZIP을 다시 만들었다.

## 2026-12-11 — ALGENT 1.1.0 사용자 피드백 반영

- 일반·인앱 채팅에 실제 엔진 단계, 경과 시간, 조건부 예상 시간, 답변 검증 상태와 재연결을 적용했다. 배포 설정은 질문 시간 예산과 16K 문맥을 지원하며, C4는 호출 실패 후 남은 근거를 보존한다.
- 실행 전에 Docker와 GPU 자원을 검사한다. 신규 자동 모드는 NVIDIA 선택 후 모델이 실제 GPU를 사용하는지 확인하고 CPU 복구 시에도 자원을 재검사한다. 공통 CPU 추론 스레드 수에 할당 제한을 반영한다.
- 모델 미리 로딩과 유휴 종료를 연동하고, 한글 실행 안내, Docker Desktop 설치 선택, 업데이트·복구 설명, 컨테이너·볼륨 선택 제거를 추가했다. 전체 배포본과 자료·소스 ZIP은 `dist/`에 둔다.
- 모델 로딩 및 질문의 CPU 실측, 테스트 경로와 대상 운영체제에서 남은 확인 사항은 [검증 결과](docs/검증결과.md)에 기록했다.

## 2026-12-11 — 인앱 그래프 글자 크기, 배포 ZIP 다시 만들기

- `vendor/ui/frontend/src/components/Chart.tsx`, `vendor/ui/frontend/src/components/inapp/Bubbles.tsx`, `vendor/ui/frontend/src/inapp.css`, `SOURCE_MANIFEST.json`: 원본 앱의 인앱 그래프 수정(말풍선 실제 폭을 그림 좌표로 사용, 축 13px·수치 14px)을 같은 내용으로 옮기고 세 파일의 해시·크기와 `ui_git_revision`을 갱신했다. 자료 파일과 자료 목록(`config/resources-manifest.json`)은 바꾸지 않았다.
- `dist/ALGENT-*.zip`: 투명 아이콘, 첫 실행 보안 경고 안내와 위 화면 수정을 넣어 다시 만들었다. 자료 ZIP은 이전과 해시가 같다. `ALGENT.exe`·`STOP.exe`는 12-09 빌드 그대로라 실행 파일 안에 든 아이콘은 이전(흰 배경) 것이다. 바탕화면 바로가기는 `assets/ALGENT.ico`를 쓰므로 투명 아이콘으로 보인다.

## 2026-12-11 — 바탕화면 아이콘 투명 배경·첫 실행 보안 경고 안내

- `assets/ALGENT.ico`, `scripts/build_icon.py`: Windows 바탕화면 바로가기 아이콘의 흰 배경과 바닥 그림자를 투명하게 바꾸고, 여백을 그림 기준 2%로 줄였다. 테두리와 이어진 밝은·회색 픽셀만 흰색에서 분리(color to alpha)하므로 어두운 바탕화면에서도 가장자리에 흰 테두리가 남지 않고, 물결 안쪽의 흰 하이라이트는 그대로 둔다. macOS `ALGENT.icns`와 웹 아이콘은 바꾸지 않았다(재생성 후 바이트 동일 확인).
- `tests/test_desktop_icon.py`: 32px 아이콘의 네 모서리가 투명한지 확인하는 시험을 추가했다.
- `docs/사용자_매뉴얼.md`, `README.md`: 서명하지 않은 `ALGENT.exe`·`STOP.exe`·`ALGENT.app`을 처음 실행할 때 나오는 Windows SmartScreen("Windows의 PC 보호")과 macOS Gatekeeper 경고의 허용 방법(macOS 15 이상·14 이하 구분), ZIP 차단 해제 방법을 추가했다.

## 2026-12-09 — ALGENT 이름과 아이콘 적용

웹 UI와 배포 프로그램에 ALGENT 이름과 제공된 아이콘을 적용했다. Windows `ALGENT.exe`와 바탕화면 바로가기, macOS `ALGENT.app`에서 같은 아이콘을 사용한다. 웹 화면 색상을 아이콘에 맞춰 조정했으며 전체 배포 파일은 `dist/ALGENT-portable.zip`에 생성된다.

## 2026-12-08 — GitHub Actions 첫 실행 결과·Windows PowerShell 5.1 시험 수정

- 첫 GitHub Actions 실행(v1.0.0, 커밋 `66922e1`): "Validate deployment framework"의 validate·frontend·image가 모두 통과했다. image 작업에서 Docker 이미지가 처음으로 실제 빌드되었다(push 없이 빌드만).
- "Validate Windows setup and certificates"는 Windows PowerShell 5.1 단계에서 실패했다. Windows PowerShell 5.1은 외부 프로그램에 넘기는 빈 문자열 인자를 버리므로, 실행기 순서 시험이 자식 PowerShell에 넘기던 `-CaMode ''` 등이 빠지면서 뒤의 매개변수가 밀려 자식 스크립트가 시작되지 않았다. 2026-12-04 판에도 있던 시험 코드의 문제이며, 실제 실행기는 빈 인자를 넘기지 않는다.
- `tests/test_windows_wsl.ps1`: 선택 인자(`-CaMode`, `-IdleMinutes`, `-Shortcut`)는 값이 있을 때만 넘긴다. PowerShell 7.4의 Legacy 인자 전달(5.1 방식)과 Standard 모두에서 24/24 통과.

## 2026-12-08 — v1.0.0 비공개 GitHub Release 준비

- 배포 저장소를 비공개 `Dovcl/algae-agent`로 정하고 `config/assets.json`은 비워 두었다. 비공개 Release 파일은 인증이 필요해 실행기의 자동 자료 다운로드가 동작하지 않으므로, 사용자는 Release의 `algae-agent-portable.zip`을 받는다.
- `README.md`: Release에서 portable ZIP을 받는 방법, "Source code" 압축에는 실행 자료가 없다는 점, 소스로 받은 경우 자료 ZIP을 `resources/`에 푸는 방법을 추가했다.
- `docs/GitHub_배포.md`: 비공개 운영 결정과 `assets.json` 절차의 적용 조건을 적었다.

## 2026-12-08 — START 시간 단축·Docker 오류 출력 보존

- `scripts/launch.ps1`: Docker 명령 실패 시 진단용으로 남기는 출력을 일반 출력 150줄과 오류 출력 50줄로 나누어 보관한다. PowerShell이 두 출력을 동시에 읽으면서 마지막 오류 줄이 남은 일반 출력보다 먼저 합쳐지면, 기존 200줄 버퍼에서 그 오류가 밀려나 실패 원인 분류가 근거를 잃을 수 있었다. `tests/test_windows_requirements.ps1`에 오류를 먼저 쓰는 경우를 추가해 이 경합을 매번 재현한다(이전 코드 5/5 실패, 수정 후 15/15 통과).
- `requirements-agent.txt`: 에이전트가 import하지 않는 fastapi·uvicorn·pydantic을 에이전트 환경에서 제외했다. 웹 API 패키지는 앱 환경(`vendor/ui/backend/requirements.txt`)에만 설치한다. 나머지 고정 버전은 그대로이며, 2026-12-04에 V4 시험 411/411을 통과한 에이전트 환경과 같은 구성이다.
- `runtime/serve.py`: 전체 에이전트 로딩 검사(`validate_agent.py`)의 입력(자료 manifest, 엔진 코드·명세, 검사 스크립트, 에이전트 패키지·Python)의 지문이 마지막 통과 때와 같으면 결과를 재사용한다. 자료 해시 검사는 매번 수행한다. 실측: 첫 시작 3.38초, 이후 0.01초, 지문 계산 8ms. 통과 기록은 `agent-logs` 볼륨의 `.deployment-validation.json`이며 준비 API에 `agent_validation`으로 표시한다.
- `compose.yaml`, `runtime/serve.py`, `runtime/bootstrap.py`: 앱이 Ollama의 첫 상태 확인(시작 10초 후)을 기다리지 않고 Ollama 시작 후 바로 시작하며, `serve.py`가 Ollama 응답을 직접 기다린다(`wait_for_ollama`, 모델 준비와 공용).
- `scripts/launch.sh`, `scripts/launch.ps1`, `runtime/bootstrap.py`: 컨테이너 자원 측정과 자료 준비를 한 번의 `compose run`(`prepare-assets --measure-resources`)으로 합쳤다. 측정 실패는 컨테이너 안에서 경고하고 자료 준비를 계속한다. 더 이상 쓰지 않는 `Show-ResourceMeasurementUnavailable`을 제거했다. 준비 완료 확인 간격은 3초에서 1초로 줄였다.
- `tests/`: 검증 재사용(입력별 재검사, 캐시 무시, 실패 미기록, 손상 기록, 기록 불가), Ollama 대기, 측정·자료 준비 병합 시험을 추가하고 실행기 순서 시험을 갱신했다.
- `docs/구조와_제한.md`, `docs/검증결과.md`: 시작 순서와 검증 재사용, 검증 범위를 갱신했다.

## 2026-12-08 — Windows 바탕화면 바로가기 아이콘

- `assets/algae-agent.svg`, `assets/algae-agent.ico`: UI favicon과 같은 물결 디자인(색 `#141413`·`#faf9f5`·`#cfc6ba`)으로 바로가기 아이콘을 추가했다. ICO에는 16~256px 10개 크기가 들어 있으며, 20px 이하는 물결이 뭉개지지 않도록 선을 굵게 그렸다. `scripts/build_icon.py`(개발용, Pillow 필요)로 같은 파일을 다시 만들 수 있다.
- `scripts/windows-shortcut.ps1`, `scripts/launch.ps1`: Windows START가 WSL 확인 전에 바탕화면에 `조류 관리 Agent` 바로가기(대상 `START.bat`, 이 아이콘)를 만들거나 갱신한다. 재부팅 후에도 바로가기로 다시 시작할 수 있다. 사용자가 지운 바로가기는 다시 만들지 않으며, 실패해도 경고만 표시하고 시작을 계속한다. 한국어 이름 때문에 UTF-8 BOM으로 저장했다.
- `.env.example`: `DESKTOP_SHORTCUT=1`을 추가했다. `0`이면 바로가기를 만들지 않고, `0`/`1` 외의 값은 시작 전에 거부한다. 기존 `.env`에 값이 없으면 `1`을 적용한다.
- `scripts/package_release.py`, `.gitattributes`: 소스·전체 ZIP에 `assets/`를 포함하고 `*.ico`, `*.png`를 바이너리로 지정했다.
- `tests/test_windows_shortcut.ps1`, `tests/test_desktop_icon.py`, `tests/test_windows_wsl.ps1`, `.github/workflows/windows-wsl-tests.yml`: 바로가기 생성·갱신·삭제 존중·비활성화·실패 처리, ICO 구조, 패키지 포함, 한국어 PowerShell 파일의 BOM, START에서만 WSL 전에 실행되는 순서를 시험한다.
- `README.md`, `docs/사용자_매뉴얼.md`, `docs/구조와_제한.md`, `docs/검증결과.md`: 바로가기 동작과 설정을 추가했다.
- macOS·Linux 실행기와 `START.exe` 아이콘은 바꾸지 않았다. 검증 범위는 [검증 결과](docs/검증결과.md)에 기록한다.

## 2026-12-04 — 현재 PC 사양·시작 실패 안내

- 시작 실행기에 호스트 RAM 전체·사용 가능량, CPU, 배포 위치의 디스크 공간과 Docker/WSL 자원을 구분한 안내를 추가했다. RAM 32GB·CPU 6코어·SSD 여유 50GB, 선택적인 NVIDIA VRAM 16GB를 계획용 권장값으로 표시한다. 권장값 미만이라는 이유만으로 설치를 차단하지 않는다.
- 이미지 빌드 후 자료·모델 준비 전에 컨테이너가 실제로 보는 메모리 제한·가용 상태와 파일시스템 여유 공간을 읽기 전용으로 확인하도록 구성했다.
- 명시적인 OOM·메모리 할당 실패·공간 부족·GPU·가상화 오류를 근거로 원인과 조치를 안내한다. TLS/네트워크 및 inotify 한도 오류를 구분하고, 제한 시간 초과나 종료 코드 137만으로 RAM 부족을 확정하지 않는다. 현재 실패 명령의 증거를 우선하고 과거·실행 중 컨테이너의 OOM 잔존 상태는 제외한다.
- Windows의 자원 관련 시작 실패에는 한국어 알림 창을 제공하고 콘솔 안내로 대체할 수 있도록 했다. `ALGAE_NO_DIALOG=1`로 팝업을 비활성화한다. `.runtime/`의 requirements 보고서에는 자원·판정 이유·조치를 저장하며 전체 환경 변수·원본 로그·비밀정보를 포함하지 않는다.
- `README.md`, `docs/사용자_매뉴얼.md`, `docs/구조와_제한.md`, `docs/검증결과.md`: 사양 표시 의미, 실패 안내 해석, 종료 후 소스 ZIP을 덮어쓰고 다시 시작하는 적용 절차를 갱신했다.
- 검증: 컨테이너 자원 수집 19/19, Bash 안내 26/26, 전체 Python 시험 137/137, Linux PowerShell 모의 시험 66/66을 통과했다. 설치·시작 안내의 검증이며 모델 사전 추론이나 실행 중 모든 질문 오류의 감시는 포함하지 않는다. 실제 Windows 알림 창·Windows PowerShell 5.1·macOS·Docker 전체 실행은 미검증이며 [검증 결과](docs/검증결과.md)에 구분해 기록한다.

## 2026-12-04 — 30분 유휴 자동 종료

- `.env.example`, `compose.yaml`, 시작 실행기와 런타임: `IDLE_SHUTDOWN_MINUTES`를 추가했다. 기본 30분, `0`은 비활성화, 허용 범위는 0~10080분이다. 기존 `.env`에 값이 없을 때도 30분을 적용한다.
- 실제 UI/API 요청과 대기·실행 중인 작업을 추적하고, 상태·준비 상태·작업 결과 반복 조회는 유휴 시간을 갱신하지 않도록 구성했다. 작업이 남아 있으면 종료를 보류하고 마지막 작업 완료부터 새 대기 시간을 적용한다.
- Windows·macOS·Linux 시작 실행기에서 분리된 호스트 감시기를 실행하여 약 15초 주기로 확인한다. 시작 창을 닫아도 감시를 유지하고, 앱의 종료 선점과 실행 제어 잠금으로 새 요청·시작·종료의 충돌을 조정한다.
- 자동 종료는 이 배포의 앱·Ollama 컨테이너 ID만 중지한다. PC 전원·Docker Desktop·자료·모델은 유지하며 앱 컨테이너에 Docker 소켓을 연결하지 않는다. 유휴 감시 기록은 `.runtime/`에 보존한다.
- `README.md`, `docs/사용자_매뉴얼.md`, `docs/구조와_제한.md`, `docs/검증결과.md`: 종료 기준, 재시작과 세션 소멸, 설정 변경, 종료 후 소스 ZIP을 덮어쓰고 다시 시작해야 감시가 활성화되는 갱신 절차를 추가했다.
- 검증은 [검증 결과](docs/검증결과.md)에 기록한다. 실제 Docker·Windows에서 끝까지 실행한 것으로 표시하지 않는다.

## 2026-12-04 — PyTorch TLS 오류 원인 확인·CA 준비

- 사용자가 추가 제공한 빌드 로그에서 API 패키지 설치 성공 후 PyTorch CPU 인덱스 연결의 `CERTIFICATE_VERIFY_FAILED: self-signed certificate in certificate chain`을 확인했다. 이후 `No matching distribution`은 인덱스 연결 실패에 따른 결과였다. 앞선 진단 단계에서 보류했던 직접 실패 원인을 인증서 검증 실패로 확인했다.
- Windows 시작 런처에 `WINDOWS_CA_MODE=auto`를 추가했다. PyTorch 다운로드 호스트에 정상 TLS 검증을 거쳐 연결하고, Windows가 이미 신뢰하며 사용 금지되지 않은 CA만 `certificates/generated/`에 공개 인증서로 내보낸다. 개인키는 추출하지 않는다.
- 수동 모드는 이전 자동 인증서를 정리하고 네트워크 관리자가 제공한 `certificates/custom/*.crt`를 사용한다. 자동 모드에서 Windows 자체 TLS 검증이 실패하면 중단하고 승인된 CA 설정을 안내한다.
- `Dockerfile`, `compose.yaml`: 앱 이미지의 기본 OS CA에 추가 CA를 합치고 pip가 이 저장소를 사용하도록 설정한다. Ollama는 공개 CA 폴더를 읽기 전용으로 연결하고 기존 OS 루트와 함께 사용한다. TLS 검증은 유지한다.
- Git·패키징 제외 규칙과 한국어 문서를 갱신하여 로컬 인증서를 소스/전체 ZIP에서 제외하고, 환경별 CA가 포함된 이미지의 공용 배포를 피하도록 안내했다.
- 검증 범위는 [검증 결과](docs/검증결과.md)에 기록한다. 사용자 Windows에서 CA 추출부터 실제 Docker 설치까지 성공한 것으로 표시하지 않는다.

## 2026-12-04 — Docker 빌드 오류 진단 개선

- `Dockerfile`: API 패키지, CPU PyTorch, 에이전트 패키지의 pip 설치를 각각의 `RUN` 단계로 나누었다. 두 Python 환경에 `pip check`를 추가하고 pip 연결 대기 시간 120초·재시도 5회를 설정했다. 패키지 고정 버전은 변경하지 않았다.
- `scripts/launch.ps1`, `scripts/launch.sh`: Compose 빌드에 `--progress plain`을 사용하고 표준 출력·오류를 날짜별 `.runtime/build-YYYYMMDD-HHMMSS.log`에 저장한다. 기존 로그를 보존하고 Docker의 실패 종료 코드를 유지한다.
- `README.md`, `docs/사용자_매뉴얼.md`, `docs/검증결과.md`: 업데이트 ZIP 적용 시 `.env` 보존, 전체 빌드 로그 경로, 첫 오류와 앞뒤 출력의 전달 방법을 추가했다.
- 검증: Linux amd64의 새 Python 3.12.16 가상환경 두 개에서 기존 API 패키지·공식 CPU PyTorch 2.5.1·기존 에이전트 패키지 설치와 `pip check`가 성공했다. 기존 서버 패키지를 상속하지 않은 pip 26.3 환경이다. 새 에이전트 환경의 관측·TFT·RAG 자료 로딩과 V4 단위 시험 411/411, 배포 도구 시험 35/35, Linux PowerShell 모의 시험 24/24, CPU/NVIDIA Compose 구성 검사를 통과했다. 세부 결과와 보존 로그는 [검증 결과](docs/검증결과.md)에 기록한다.
- 이 단계에서는 첫 pip 오류 내용이 없어 원인을 확정하지 못했다. 이후 추가 로그에서 인증서 검증 실패를 확인했으며, 후속 CA 준비 항목에 기록했다. 별도 환경의 설치 성공만으로 사용자 PC의 오류 해결을 표시하지 않는다.

## 2026-12-04 — Windows WSL 자동 설치·업데이트

- `scripts/launch.ps1`, `scripts/windows-wsl.ps1`: Windows 시작 런처에 Docker 실행 전 WSL 설치 상태와 최소 버전 확인을 추가했다. WSL이 없으면 `wsl --install --no-distribution`으로 설치하고, 오래된 버전은 업데이트한다.
- `scripts/install-wsl.ps1`: 설치 단계에서 필요한 관리자 권한은 UAC로 요청한다. 사용자가 관리자 PowerShell을 직접 열어 설치 명령을 입력할 필요가 없도록 했다.
- 재부팅이 필요한 경우 안내와 종료 코드 `3010`을 반환하고, 같은 부팅 세션에서 반복 설치를 막는다. 재시작 후 시작 파일을 다시 실행하여 이어서 준비한다. 강제 재부팅이나 기존 WSL 배포판 삭제·변환은 수행하지 않는다.
- `scripts/WindowsLauncher.cs`: 재부팅 필요 상태를 일반 실행 실패와 구분하여 표시하도록 수정했다.
- `tests/test_windows_wsl.ps1`, `.github/workflows/windows-wsl-tests.yml`: WSL 설치·업데이트·UAC·재부팅 및 실제 런처 분기를 모의 시험하고 Windows PowerShell 5.1/7 CI를 추가했다.
- `README.md`, `docs/사용자_매뉴얼.md`, `docs/GitHub_배포.md`, `docs/구조와_제한.md`, `docs/검증결과.md`: 자동 준비 과정, UAC·재부팅 단계, 배포 시 포함할 파일과 실제 검증 범위를 갱신했다.
- 검증: Linux의 PowerShell 7.4.13에서 WSL 모의 시험 23/23, 기존 배포 도구 시험 33/33을 통과했다. 결과는 [검증 결과](docs/검증결과.md)에 기록한다. Linux 작업 환경에서 실제 Windows WSL 설치·재부팅을 검증한 것으로 표시하지 않는다.

## 2026-12-03 — 최초 배포 프레임워크

- `vendor/`, `resources/`, `SOURCE_MANIFEST.json`, `scripts/export_sources.py`: 현재 UI와 C4 V4 소스 및 등록 실행 자료를 독립 스냅샷으로 내보내고 원본·배포 파일 해시를 기록했다. 기존 UI의 V2 연결과 구분하여 배포본은 V4를 선택했다. 원본 개발 폴더는 수정하지 않았다.
- `Dockerfile`, `compose.yaml`, `compose.gpu.yaml`, `requirements-agent.txt`: UI 빌드와 API/에이전트 Python 환경을 분리하고 Ollama와 함께 시작하도록 구성했다. 로컬 8100 포트를 기본으로 사용하며 NVIDIA GPU 0을 선택적으로 연결한다.
- `START.bat`, `STOP.bat`, `START.command`, `STOP.command`, `start.sh`, `stop.sh`, `scripts/launch.*`, `scripts/install-docker.sh`: Windows·macOS·Linux의 환경 준비, 시작·종료·상태·로그·진단 실행기를 추가했다.
- `runtime/`, `config/`: 자료 다운로드 및 해시 확인, 지정 모델 digest 확인, 실제 관측·RAG·TFT 자료 검증, 에이전트 worker 준비 상태 확인을 추가했다. 모델이나 자료의 검증 실패를 자동으로 무시하지 않는다.
- `scripts/package_release.py`, Git 제외 규칙, `NOTICE.md`: 코드·자료·전체 ZIP과 SHA-256을 생성하고 개인 환경 파일·로그·기존 가상환경을 배포에서 제외하도록 구성했다.
- `.github/workflows/`, `scripts/WindowsLauncher.cs`: 프레임워크·프론트엔드·Docker 이미지 CI와 선택적인 Windows `.exe` 빌드 워크플로를 추가했다. 원격 저장소 생성·공개 배포는 수행하지 않았다.
- `README.md`, `docs/`: 한국어 시작 안내, 사용자 매뉴얼, GitHub 배포 절차, 구조·제한·검증 결과 문서를 추가했다.
- 검증: 배포 도구 시험 33/33, 복사한 V4 단위 시험 411/411, UI 프로덕션 빌드, CPU/NVIDIA Compose 구성 검사, 실제 배포 자료 로딩과 ASGI UI/API/worker 통합 검사를 통과했다. 최초 V4 시험에서 발생한 과거 fixture 경로 오류는 복사본의 시험 자료 구성으로 수정했고 최초 실패 로그도 보존했다. 기존 Python/Ollama를 사용했으며 실제 Docker 전체 구동이나 새 LLM 질문 추론을 검증한 결과는 아니다.

검증의 종류와 실제 실행 여부는 [검증 결과](docs/검증결과.md)에 기록한다. Docker 전체 구동, Windows/macOS 실기 실행, 모든 실제 LLM 질문의 정확도 검증을 문서·문법 검사와 동일하게 취급하지 않는다.
