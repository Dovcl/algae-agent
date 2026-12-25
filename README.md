# ALGENT 1.2.0 배포 프레임워크

ALGENT UI와 C4 V4 에이전트를 한 폴더에서 설치·실행하는 배포본입니다. 실행기는 Docker를 준비하고, UI·Python 환경을 빌드하고, Ollama 모델을 내려받은 뒤 브라우저를 엽니다. Python, Node.js, Ollama를 호스트에 각각 설치할 필요가 없습니다.

이 폴더를 독립 GitHub 저장소의 루트로 사용할 수 있습니다. 원본 개발 폴더와 연결된 심볼릭 링크나 기존 가상환경에 의존하지 않습니다.

화면에는 질문 처리 단계, 경과 시간, 근거 검증 상태와 연결이 끊겼을 때의 재시작 방법이 표시됩니다. **설치·업데이트·제거** 방법과 선택 가능한 16K 문맥, 시간 제한은 배포 폴더에서 오프라인으로도 열 수 있습니다. [사용자 매뉴얼](docs/사용자_매뉴얼.md)

## 배포 파일

처음 설치할 때는 **`dist/ALGENT-portable.zip` 한 개**를 받아 전체를 풉니다. UI·엔진·실행 자료와 Intel/AMD 64비트 PC용 Linux CPU 이미지가 포함되어 있습니다. Windows WSL 2와 Linux의 지원 CPU 모드에서는 동봉된 이미지의 해시를 확인해 등록합니다. EXAONE·BGE 모델은 첫 설치 시 받습니다.

GPU PC에서 초기 ZIP 용량을 줄이려면 `dist/ALGENT-portable-online.zip`을 선택할 수 있습니다. UI·엔진·자료는 같고 Ollama 이미지를 필요할 때 받습니다. 별도 배포된 `ALGENT-ollama-cpu-linux-amd64.tar.gz`를 `compose.yaml` 옆에 두면 온라인판도 같은 CPU 이미지를 사용할 수 있습니다. 운영체제 이름과 별개로 **Docker 엔진의 아키텍처**가 linux/amd64여야 합니다. 각 파일은 같은 이름의 `.sha256`으로 확인합니다.

배포자가 GitHub Release에 게시한 버전은 [Release 페이지](https://github.com/Dovcl/algae-agent/releases)에서 `ALGENT-portable.zip`을 받을 수 있습니다. GitHub가 자동 생성하는 “Source code” 압축을 사용할 경우 같은 버전의 `ALGENT-resources.zip`도 받아 배포 폴더의 `resources/` 안에 풉니다.

## 바로 실행

압축 파일은 먼저 모두 풀어 주세요. 최초 실행에는 인터넷 연결과 충분한 디스크 공간이 필요합니다.

| 운영체제 | 실행 | 종료 |
|---|---|---|
| Windows | `ALGENT.exe` 또는 `START.bat` 더블클릭 | `STOP.bat` 더블클릭 |
| macOS | `ALGENT.app` 또는 `START.command` 더블클릭 | `STOP.command` 더블클릭 |
| Ubuntu / Debian | 터미널에서 `bash start.sh` | `bash stop.sh` |

Windows에서는 처음 시작할 때 바탕화면에 `ALGENT` 바로가기를 만들며, 다음부터는 이 바로가기로 시작할 수 있습니다(`.env`의 `DESKTOP_SHORTCUT=0`으로 끔).

실행 파일에 코드 서명이 없어 처음 실행할 때 Windows의 **"Windows의 PC 보호"** 창(추가 정보 → 실행)이나 macOS의 **"확인되지 않은 개발자"** 창이 나올 수 있습니다. PC마다 처음 한 번만 허용하면 되며, 자세한 방법은 [사용자 매뉴얼의 보안 경고 안내](docs/사용자_매뉴얼.md#처음-실행할-때-나오는-보안-경고)에 있습니다.

실행 후 접속 주소는 **http://127.0.0.1:8100** 입니다. 설치·모델 다운로드가 끝날 때까지 실행 창을 열어 두세요. 다음 실행부터는 내려받은 모델과 Docker 빌드 캐시를 재사용합니다.

시작 창에서는 현재 PC의 전체·사용 가능 RAM, CPU, 설치 위치의 디스크 여유 공간을 보여 주고 Docker/WSL의 자원은 별도로 확인합니다. 준비용 권장값은 **RAM 32GB, CPU 6코어, SSD 여유 50GB**이며 NVIDIA GPU 사용 시 VRAM 16GB를 권장합니다. 이 값은 호스트 권장 사양입니다. 실행기는 대용량 다운로드 전에 Docker 메모리(운영 기준 CPU 12GiB·NVIDIA 8GiB), 저장 공간과 선택한 GPU 접근성을 확인합니다. 기준을 만족하지 못하면 다음 조치를 표시합니다. 실제 자원 부족으로 시작이 실패하면 확인된 원인과 조치를 안내하며, Windows에서는 한국어 알림 창도 표시합니다.

기본 설정에서는 **사용자 요청 없이 30분이 지나면 앱과 Ollama를 자동 종료**합니다. 처리 중이거나 대기 중인 작업은 끝까지 기다린 뒤 다시 30분을 셉니다. 브라우저를 열어 둔 것만으로는 사용 중으로 간주하지 않습니다. PC와 Docker Desktop은 계속 켜져 있고 자료·모델은 보존됩니다. 다시 사용할 때는 같은 시작 파일을 실행하세요. `.env`의 `IDLE_SHUTDOWN_MINUTES=0`으로 자동 종료를 끌 수 있습니다.

이전 배포본에 사양·실패 안내와 자동 종료 기능을 적용하려면 **기존 종료 실행기 → 최신 소스 ZIP의 내용을 같은 폴더에 덮어쓰기 → 시작 실행기** 순서로 갱신해야 합니다. 기존 `.env`와 자료는 유지하며, 새 시작 실행기가 환경 안내와 백그라운드 감시를 시작합니다. 기존 `.env`에 새 설정이 없어도 기본 30분이 적용됩니다.

Windows에서는 시작 파일을 실행하면 **WSL 설치 여부와 버전을 먼저 확인하고, 없으면 설치하고 오래된 버전이면 업데이트**합니다. 필요한 관리자 권한은 Windows UAC 창으로 요청하므로 관리자 PowerShell을 직접 열어 설치 명령을 입력할 필요가 없습니다. 재부팅 안내가 나오면 작업을 저장하고 Windows를 재시작한 뒤 같은 `START.bat` 또는 빌드한 `ALGENT.exe`를 다시 실행하세요. 실행기가 PC를 강제로 재부팅하지는 않습니다.

Docker가 없는 Windows에서는 winget, Ubuntu/Debian에서는 공식 Docker 패키지 저장소, Homebrew가 있는 macOS에서는 Homebrew로 설치를 진행합니다. 운영체제의 관리자 승인과 Docker Desktop 초기 설정은 화면 안내에 따라 완료해야 합니다. Homebrew가 없는 macOS에서는 공식 Docker Desktop 설치가 필요합니다. Windows WSL 자동 준비와 지원 조건은 [사용자 매뉴얼](docs/사용자_매뉴얼.md)을 참고하세요.

소스에서 `ALGENT.exe`를 빌드할 때는 [GitHub 배포 안내](docs/GitHub_배포.md)의 Windows 실행 파일 빌드 절차를 사용합니다. `START.bat`는 별도 빌드 없이 바로 사용할 수 있습니다.

설치 중 Docker 빌드가 실패하면 배포 폴더의 `.runtime/build-날짜-시간.log`에 전체 출력이 남습니다. 마지막 `exit code: 1` 줄만으로는 원인을 알 수 없으므로, 로그의 **첫 `ERROR`와 그 앞뒤 내용**을 확인하세요. 업데이트 ZIP 적용과 로그 확인 방법은 [사용자 매뉴얼의 문제 해결](docs/사용자_매뉴얼.md)을 참고하세요.

PyTorch 다운로드에서 `CERTIFICATE_VERIFY_FAILED`가 발생하는 환경을 위해, Windows 실행기는 정상적으로 TLS 검증된 연결에서 **Windows가 이미 신뢰하는 루트 CA**를 골라 Docker의 인증서 저장소에 반영합니다. 기본값은 `WINDOWS_CA_MODE=auto`이며, TLS 검증을 유지합니다. Windows에서도 해당 연결을 신뢰하지 못하면 설치를 멈추므로 기관의 승인된 CA 설정을 확인해야 합니다. 수동 CA 설정과 적용 범위는 [사용자 매뉴얼](docs/사용자_매뉴얼.md)을 참고하세요. 사용자 Windows PC에서 전체 설치가 성공하는지는 별도 확인이 필요합니다.

## 포함한 구성

- 현재 UI 소스의 별도 사본과 V4 에이전트 소스, 출처·해시 기록
- UI와 API를 한 포트로 제공하는 Docker 이미지 및 Ollama 서비스
- Windows·macOS·Linux 설치/실행/종료 스크립트
- 작업 상태를 확인하는 30분 유휴 자동 종료와 백그라운드 감시
- 현재 PC·Docker 자원 확인, 권장 환경 안내와 자원 관련 시작 실패 설명
- 자료 무결성 확인, 모델 준비, 실제 에이전트 연결 점검
- GitHub 업로드용 제외 규칙, CI, 소스 갱신·배포 압축 도구

배포 기준 엔진은 `run_proposed_model.sh`가 선택하는 **MODEL_C4_V4**입니다. 배포본은 V4를 사용하며 개발용 UI의 엔진 설정은 별도로 관리합니다. 배포용 엔진 변경은 `scripts/engine/`에서 관리하고, 내보내기 도구가 이를 연구용 엔진의 사본에 적용합니다.

## 자료가 포함된 배포와 GitHub 소스의 차이

현재 작업 폴더와 `ALGENT-portable.zip`에는 실행용 `resources/`가 들어갑니다. GitHub 소스에는 이 폴더를 커밋하지 않습니다. 자료에는 관측 CSV, TFT 체크포인트, 파싱된 문서, 검증에 필요한 원본 PDF, 검색 인덱스가 포함됩니다.

`config/assets.json`은 비워 둡니다. 일반 사용자는 실행 자료가 들어 있는 `ALGENT-portable.zip`을 받으므로 자동 다운로드가 필요하지 않습니다. GitHub 소스만 내려받는 사용자도 원클릭으로 시작하게 하려면 배포자가 자료 ZIP을 배포하고 `config/assets.json`에 **실제 다운로드 URL과 SHA-256**을 설정해야 합니다. 빈 설정을 둔 채 소스만 배포하면 자료 준비 단계에서 명확한 오류와 함께 멈춥니다. [배포 절차](docs/GitHub_배포.md)를 먼저 확인하세요.

## 문서

- [사용자 매뉴얼](docs/사용자_매뉴얼.md): 최초 설치, 설정, 종료, 문제 해결
- [GitHub 배포 안내](docs/GitHub_배포.md): 소스 갱신, 자료 분리, 압축 배포, CI
- [구조와 제한](docs/구조와_제한.md): 구성, 버전 선택, 보존 범위, 검증 범위
- [검증 결과](docs/검증결과.md): 실제 수행한 검사와 이 환경에서 확인하지 못한 항목

신규 설치의 기본값은 자동 선택입니다. NVIDIA 장치 접근과 실제 EXAONE 오프로딩을 확인하며 기존 `cpu`·`nvidia` 설정도 사용할 수 있습니다. EXAONE 7.8B와 긴 문맥을 사용하는 기존 에이전트이므로 CPU 응답은 오래 걸릴 수 있습니다. 기본 주소는 로컬 전용입니다. 현재 UI에는 사용자 인증이 없으므로 인터넷 공개 서비스로 전환하는 절차는 이 배포본에 포함하지 않았습니다.
