# GitHub 배포 안내

## 1. 저장소 경계

`Agent_배포/` 자체를 독립 저장소의 루트로 사용합니다. 상위 `LLM_RAG/` 전체나 원본 UI 저장소 전체를 올리지 않습니다. 배포본에는 필요한 코드만 `vendor/`에 복사되어 있습니다.

원본 `.env`, 기존 가상환경, `node_modules`, 실행 로그, 평가 출력, 개발 저장소의 Git 이력과 내부 서버 운영 문서는 복사 대상이 아닙니다. 실행 자료는 `resources/`, 압축 결과는 `dist/`에 두고 기본 Git 제외 규칙을 적용합니다.

네트워크별 인증서는 `certificates/generated/`와 `certificates/custom/`에만 둡니다. Git과 배포 ZIP에는 이 파일들을 포함하지 않으며, 소스 ZIP에는 디렉터리 유지를 위한 `certificates/.gitkeep`만 들어갑니다. 시작 실행기가 대상 PC에서 필요한 공개 CA를 준비하거나 사용자가 해당 PC의 승인된 CA를 별도로 제공합니다. CA가 포함된 앱 Docker 이미지는 해당 네트워크의 신뢰 설정을 담으므로 공용 레지스트리에 배포하지 않습니다.

GitHub에 실제로 업로드하기 전에 선택한 자료와 문서의 배포 권한을 확인하고 프로젝트 라이선스를 결정하세요. 이 프레임워크는 사용자의 코드에 임의로 MIT 같은 라이선스를 부여하지 않습니다. 데이터·원문 PDF·모델의 권리는 소스 코드 라이선스와 별도로 확인해야 합니다.

## 2. 최신 소스 다시 가져오기

개발 PC 또는 서버에서 다음을 실행합니다. 소스 내보내기에는 Python과 Git이 필요합니다. 최종 사용자에게는 내보낸 결과가 포함된 ZIP을 제공합니다.

```bash
cd "/path/to/Agent_배포"
python3 scripts/export_sources.py \
  --ui-root "/path/to/Algae_Agent_App" \
  --agent-root "/path/to/LLM_RAG" \
  --engine-root "/path/to/ALGent" \
  --replace
```

위 경로는 실제 개발 폴더로 바꿉니다. `Agent_배포`가 `LLM_RAG` 바로 아래에 있고 `Algae_Agent_App`과 `LLM_RAG`가 같은 부모 폴더에 있으면, 배포 폴더 안에서 `python3 scripts/export_sources.py --replace`로 기본 경로를 사용할 수 있습니다. 엔진의 기본 경로는 `LLM_RAG/최종에이전트/ALGent`입니다. 다른 판을 묶을 때는 `release_manifest.json`이 있는 엔진 폴더를 `--engine-root`로 지정합니다. 1.3.0은 4.7.5 폴더를 지정해 만들었습니다.

내보내기는 UI와 엔진의 필요한 소스, 등록된 실행 자료를 복사하고 출처·해시 목록을 갱신합니다. `--replace`는 기존에 생성한 `vendor/`, `resources/`와 manifest를 갱신하는 옵션이므로, 이 폴더를 직접 수정했다면 먼저 별도로 보관하세요. 원본 폴더의 `.env`를 복사하지 않습니다. 배포 환경용 경로·Ollama 연결 설정은 복사본에만 적용합니다.

1.1.0부터 배포 전용 단계 알림, 모델 호출 시간 예산과 CPU 옵션은 `scripts/engine/`의 변경을 반영해 재현합니다. 원본 엔진이 달라져 패치가 맞지 않으면 내보내기는 중단됩니다. 엔진 회귀 시험과 `tests/test_engine_runtime.py`를 배포용 에이전트 Python으로 함께 검증하세요.

갱신 뒤에는 `SOURCE_MANIFEST.json`, 자료 manifest, 변경된 `vendor/` 차이를 검토하세요. 실행 결과나 임시 파일을 수동으로 `vendor/` 안에 넣지 않습니다. 원본 소스의 의미나 의존성이 달라졌다면 단순히 새 파일을 복사했다고 호환성이 검증된 것은 아닙니다.

## 3. 실행 자료를 따로 패키징

```bash
python3 scripts/package_release.py
```

생성 결과:

- `dist/ALGENT-source.zip`: 코드·실행기·매뉴얼. 실행 자료는 제외
- `dist/ALGENT-resources.zip`: 같은 버전의 관측·TFT·문서·검색 인덱스 자료
- `dist/ALGENT-portable.zip`: 실행기·코드·설정 예시·매뉴얼·자료와 CPU Ollama 이미지를 포함한 전체 배포본
- `dist/ALGENT-portable-online.zip`: CPU Ollama 이미지를 뺀 전체 배포본
- 각 ZIP의 `.sha256` 기록 파일

소스만 패키징하려면 `python3 scripts/package_release.py --source-only`를 실행합니다. 소스·전체 ZIP은 최상위 `ALGENT/` 폴더를 포함하고, 자료 ZIP은 자료 폴더들이 ZIP 루트에 있습니다. 자료 ZIP을 임의로 다른 디렉터리 구조로 다시 압축하지 마세요.

`portable`은 호스트에 기존 개발 폴더가 없어도 실행 가능한 폴더형 배포라는 뜻입니다. Docker 이미지와 Ollama 모델은 최초 실행 시 다운로드하므로 완전한 오프라인 패키지는 아닙니다.

전체 ZIP에는 개인 `.env`, Git 이력, 실행 로그와 기존 가상환경을 포함하지 않습니다. 압축 안의 내용과 공개할 자료를 검토한 뒤 전달하세요. 소스 ZIP만 전달한다면 다음 절차가 필수입니다.

### GitHub Release에 올릴 파일

Release는 push나 태그로 자동 생성되지 않습니다. 버전 태그를 올린 뒤 GitHub의 **Releases → Draft a new release**에서 그 태그를 고르고 `dist/`의 다음 10개 파일을 첨부합니다.

- `ALGENT-portable.zip`, `ALGENT-portable-online.zip`, `ALGENT-ollama-cpu-linux-amd64.tar.gz`, `ALGENT-source.zip`, `ALGENT-resources.zip`
- 위 5개 파일 각각의 `.sha256`

같은 폴더에 남은 이전 버전 파일(1.0.0의 `algae-agent-*` 등)과 릴리스 노트 파일은 첨부하지 않습니다. 게시한 뒤 Release 주소에서 파일을 다시 받아 `.sha256`과 대조합니다.

## 4. GitHub 소스에서도 원클릭 자료 준비하기

> 2026-12-08 결정: 배포 저장소는 비공개(`Dovcl/algae-agent`)로 운영하고 `config/assets.json`은 비워 둡니다. 비공개 Release 파일은 인증이 필요해 실행기의 토큰 없는 자동 다운로드가 동작하지 않습니다. 배포자가 새 전체 배포본을 게시하면 사용자는 해당 Release에서 `ALGENT-portable.zip`을 받을 수 있습니다. 아래 절차는 저장소를 공개로 바꾸고 자료 재배포 권한을 확인한 경우에만 적용합니다.
>
> 2026-12-13 갱신: 저장소는 현재 공개 상태이며 v1.1.0 Release에 `ALGENT-*` 파일을 게시했습니다. 사용자는 자료가 들어 있는 `ALGENT-portable.zip`을 받으므로 `config/assets.json`은 계속 비워 둡니다.

1. 같은 버전의 `ALGENT-resources.zip`을 GitHub Release 또는 사용자가 접근할 수 있는 저장소에 올립니다.
2. `config/assets.json`에 실제 HTTPS 다운로드 URL과 자료 ZIP의 SHA-256을 적습니다. 키 이름은 `url`, `sha256`입니다.
3. 자료 manifest와 설정 변경을 소스 저장소에 반영합니다.
4. `resources/`가 없는 별도 테스트 폴더에서 시작하여 자료 다운로드·검증·실행 흐름을 확인합니다.

```json
{
  "url": "https://github.com/OWNER/REPOSITORY/releases/download/v1.0.0/ALGENT-resources.zip",
  "sha256": "자료 ZIP의 실제 64자리 SHA-256"
}
```

위 주소와 해시는 형식 예시입니다. 그대로 배포하면 안 됩니다. 자동 다운로드 주소에는 인증 토큰을 넣지 않습니다. 비공개 자료를 공개 URL에 올리지 말고, 접근 권한이 필요한 자료는 별도로 전달하여 로컬 `resources/`를 준비하세요.

자료를 갱신하면 ZIP 해시와 자료 manifest를 함께 갱신해야 합니다. 코드와 다른 버전의 자료를 섞으면 검증 단계에서 실패할 수 있습니다.

### 1.1.0 CPU 이미지와 ZIP 생성

배포용 컴퓨터에서 `python3 scripts/package_cpu_image.py`로 고정된 공식 Ollama 아티팩트에서 linux/amd64 CPU 이미지 아카이브를 생성합니다. 이 작업에는 인터넷과 `zstd`가 필요합니다. `config/cpu-image.sha256`에는 검토된 아카이브 해시와 Docker 이미지 ID가 있습니다. 이 값과 일치하는 파일이 `dist/`에 있는 상태에서 `python3 scripts/package_release.py`를 실행하면 CPU 이미지를 포함한 기본 portable ZIP과, 이미지를 생략한 online ZIP을 함께 생성합니다. Source ZIP만 만들 때는 `--source-only`, online ZIP과 자료 ZIP만 만들 때는 `--online-only`를 사용할 수 있습니다. 새 버전으로 교체할 때는 해시와 라이선스, 실제 두 모델의 실행 결과를 검증한 뒤 배포합니다.

## 5. 로컬 검증과 CI

```bash
python3 -m unittest discover -s tests -v
docker compose config --quiet
```

실제 실행 검증은 배포본을 별도 경로로 복사하거나 ZIP을 풀어 `start.sh`/`START.bat`로 수행합니다. 기존 개발 소스 경로에 의존하지 않는지, 준비 상태 API가 성공하는지, 실제 질문이 반환되는지를 각각 구분해 기록합니다. 모델 다운로드나 GPU 환경을 사용할 수 없는 CI 결과만으로 실제 LLM 응답까지 검증했다고 표현하지 않습니다.

배포 환경 도구의 시험과 에이전트 자체 단위 시험은 별도입니다. 초기 배포 준비 과정에서는 복사한 V4의 411개 단위 시험도 실행했으며, 실행 환경·실패 보존·최종 결과는 [검증 결과](검증결과.md)에 기록했습니다.

`.github/workflows/ci.yml`은 프레임워크 시험과 Compose 구성 확인, UI 빌드, Docker 이미지 빌드를 수행하도록 구성합니다. 자료·LLM 모델을 공개 CI에 자동 업로드하지 않습니다. CI의 Docker 빌드는 실행 의존성 설치와 이미지 생성 검증이며, 실제 모델 추론 시험은 별도입니다.

## 6. Windows 실행 파일

`START.bat`는 Windows에서 추가 빌드 없이 더블클릭할 수 있는 실행기입니다. 단일 `.exe` 형태의 진입점이 필요한 경우, `.github/workflows/windows-launcher.yml`을 사용합니다.

1. 소스를 GitHub에 올린 뒤 Actions의 **Build optional Windows executables**를 선택합니다.
2. **Run workflow**로 수동 실행합니다.
3. 완료된 실행의 **ALGENT-windows** 아티팩트를 내려받습니다. `ALGENT.exe`, `STOP.exe`, 실행 파일을 포함한 소스 ZIP과 해시 파일이 들어 있습니다.
4. 자료를 포함한 전체 배포가 필요하면 실행 파일들을 배포 폴더 루트에 넣고 `package_release.py`를 다시 실행합니다.

워크플로는 `scripts/WindowsLauncher.cs`를 Windows .NET Framework의 C# 컴파일러로 빌드합니다. 생성된 `.exe`는 같은 폴더의 PowerShell 런처를 호출하므로 Docker와 자료 파일이 모두 실행 파일 안에 들어가는 것은 아닙니다. GitHub Release 생성이나 파일 공개 업로드는 이 워크플로에서 수행하지 않습니다.

Windows 시작 런처에는 WSL 자동 준비 단계가 포함됩니다. WSL이 없으면 설치하고 Docker 요구 버전보다 낮으면 업데이트하며, 필요한 권한은 UAC 창으로 요청합니다. 별도의 관리자 PowerShell 설치 명령을 사용자에게 요구할 필요는 없습니다. Windows가 재부팅을 요구하면 설치가 일시 중단되고, 사용자가 재시작한 뒤 같은 시작 파일을 다시 실행합니다. 기존 WSL 배포판을 제거하거나 변환하지 않습니다.

WSL 준비 코드가 들어 있는 `scripts/` 전체를 실행 파일과 함께 배포하세요. Windows 최초 설치 시험에서는 WSL 미설치, 이미 사용 중인 WSL, 버전 업데이트, UAC 취소, 재부팅 대기 후 재실행을 각각 확인합니다. 모의 시험 통과를 실제 Windows 설치 통과로 표시하지 않습니다.

Windows 시작 런처의 CA 준비 기본값은 `WINDOWS_CA_MODE=auto`입니다. PyTorch 다운로드 호스트에 대한 정상 TLS 검증 결과와 기존 Windows 루트 신뢰 저장소를 사용하며, 개인키를 복사하지 않습니다. 수동으로 CA를 제공하는 환경에서는 `WINDOWS_CA_MODE=manual`과 `certificates/custom/*.crt`를 사용합니다. 인증서 검증 실패를 무시하는 옵션을 배포 설정에 추가하지 않습니다. 구체적인 사용자 절차는 [사용자 매뉴얼](사용자_매뉴얼.md)에 있습니다.

배포 전에는 압축을 푼 폴더에서 실제 Windows 시작과 종료를 확인하세요. 코드 서명을 하지 않은 실행 파일에는 Windows 보안 경고가 나타날 수 있습니다.

## 7. 저장소 생성 예시

아래는 배포자가 저장소 이름과 공개 범위를 정한 뒤 실행하는 명령 예시입니다. 이 프레임워크를 만드는 작업에서 원격 저장소를 생성하거나 업로드하지는 않습니다.

```bash
git init
git add .
git status --short
git diff --cached --stat
git commit -m "Add ALGENT deployment framework"
git branch -M main
git remote add origin https://github.com/OWNER/REPOSITORY.git
git push -u origin main
```

`git status`와 staged 파일 목록에서 `.env`, `resources/`, `dist/`, 개인 경로·서버 주소·비밀키가 포함되지 않았는지 실제 목록을 확인합니다. `.gitignore`는 이미 추적 중인 파일을 자동으로 제거하지 않습니다.

## 참고 문서

- [Docker Compose 설치](https://docs.docker.com/compose/install/)
- [Ubuntu Docker Engine 설치](https://docs.docker.com/engine/install/ubuntu/)
- [Windows Docker Desktop 설치](https://docs.docker.com/desktop/setup/install/windows-install/)
- [Microsoft WSL 설치](https://learn.microsoft.com/en-us/windows/wsl/install)
- [Microsoft WSL 기본 명령](https://learn.microsoft.com/en-us/windows/wsl/basic-commands)
- [Docker CA 인증서](https://docs.docker.com/engine/network/ca-certs/)
- [pip HTTPS 인증서](https://pip.pypa.io/en/stable/topics/https-certificates/)
- [Ollama Docker 실행](https://docs.ollama.com/docker)

이 안내와 실행기는 2026-12-03에 구성했고 Windows WSL 자동 준비 안내는 2026-12-04에 갱신했습니다. [실제 검증 결과](검증결과.md)를 함께 확인하세요. 플랫폼 설치 요구 사항이 바뀌면 해당 공식 문서와 실행기를 함께 확인하세요.
