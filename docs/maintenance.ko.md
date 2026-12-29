# 개인정보와 업그레이드

[English](maintenance.md)

## 네트워크 연결

브라우저는 로컬 편집기와 통신해요. Icebrewer에는 자체 사용 통계 수집 서비스가 없어요.
설치 후 로컬 파일과 기본 카탈로그로 주문 예제를 실행할 때는 인터넷이 필요 없어요.
다음 작업에서는 네트워크를 사용할 수 있어요.

- 데이터를 읽거나 미리 보거나 연결을 확인할 때 설정한 데이터베이스와 S3에 접속할 수 있어요.
  REST 카탈로그를 쓰면 인증 서비스와 저장소에도 접속해 메타데이터와 테이블 데이터를 읽고 써요.
- [웹훅](notify.ko.md)으로 테스트 메시지나 작업 이름, 행 수, 실패 이유 등이 담긴 실행 요약을 보내요.
- [벡터 검색](vectors.ko.md)이나 임베딩에 필요한 모델 파일이 없으면 Hugging Face에서 받아요.
  미리 보기에서도 토크나이저를 받을 수 있어요. 임베딩은 로컬에서 계산하며
  다운로드 요청에 문서 내용이나 검색어를 넣지 않아요.

외부 서비스는 IP 주소 같은 접속 정보를 볼 수 있어요.
Arrow의 `ARROW_TRACING_BACKEND`처럼 별도로 설정한 추적 기능은 진단 정보를 보낼 수 있어요.

## 벡터 라이브러리의 사용 통계

Icebrewer는 벡터 라이브러리를 불러오기 전에 현재 프로세스에
`ORT_DISABLE_TELEMETRY=1`과 `HF_HUB_DISABLE_TELEMETRY=1`을 설정해
[ONNX Runtime](https://github.com/microsoft/onnxruntime/blob/v1.32.0/docs/Privacy.md)과
[Hugging Face Hub](https://huggingface.co/docs/huggingface_hub/package_reference/environment_variables#hfhubdisabletelemetry)의
사용 통계 전송을 꺼요. 다른 Python 프로그램에서 이 라이브러리들을 먼저 불러온다면
Python을 시작하기 전에 두 변수를 설정하세요. 이미 보낸 정보는 회수할 수 없어요.

이 설정이 없으면 macOS와 Linux에서 ONNX Runtime 1.32.0을 불러올 때
시스템 정보가 전송 대기열에 들어가요. 모델이 캐시에 있어도 Microsoft로 전송될 수 있어요.
메모리에서만 ID를 사용한다는 경고는 ID를 파일에 저장하지 못했다는 뜻이에요.
사용 통계는 여전히 전송될 수 있어요.

다른 프로그램이 아래 공유 폴더에 `deviceid`, `deviceid.lock`,
`onnxruntime.db`와 SQLite 보조 파일을 남길 수 있어요. Icebrewer는 이 파일들을 삭제하지 않아요.

- macOS — `~/Library/Application Support/Microsoft/DeveloperTools/.onnxruntime/`
- Linux — `~/.cache/Microsoft/DeveloperTools/.onnxruntime/`
  (`XDG_CACHE_HOME`이 절대 경로이면 `~/.cache` 대신 그 경로를 써요.)

## 업그레이드 전

편집기와 모든 작업을 중지하세요. 숨김 폴더를 포함해 프로젝트 전체를 백업하고
외부 YAML과 입력 파일도 챙겨 주세요. 로컬 카탈로그에 파일 위치가 저장되므로
원래 절대 경로에 복원하세요. 원격 카탈로그와 저장소는 따로 백업하세요.

[uv 도구](https://docs.astral.sh/uv/concepts/tools/)로 설치했다면
`uv tool upgrade icebrewer`를 실행하세요. 소스에서 설치했다면 업데이트한 저장소에서
기존 선택 패키지를 포함해 `uv tool install --reinstall .`을 실행하세요.
Docker는 새 이미지를 받거나 다시 빌드하고 기존 경로를 그대로 마운트하세요.
`icebrewer --version`으로 버전을 확인하고 실행 전에 파이프라인을 검증하세요.

0.x에서는 버전 1 YAML과 기존 Icebrewer `jobs.db`를 계속 읽을 수 있어요.
YAML에서 버전을 생략하면 1로 처리해요. 업그레이드 중 데이터베이스 구조가 바뀔 수 있으니
이전 버전으로 돌아갈 때는 백업을 복원하세요. CLI 옵션, 출력 형식, 편집기와 실험 기능은 바뀔 수 있어요.

## 프로그램을 지우기 전에 저장한 연결 삭제하기

[연결](connections.ko.md)에서 설정한 호스트, 사용자, 버킷, 프로젝트 카탈로그 등
공개 정보는 `.icebrewer/connections.json`에 저장돼요. 프로그램을 지우거나
프로젝트를 삭제해도 비밀번호, S3 비밀 액세스 키, 카탈로그 토큰은
macOS 키체인이나 Linux Secret Service에 남아요.

인증 정보도 지우려면 저장할 때 쓴 계정으로 운영체제 보안 저장소의 잠금을 풀고
각 프로젝트를 원래 경로에서 여세요. **연결 → 삭제**를 선택하거나 프로젝트 루트에서
`icebrewer connections remove shop_db`의 `shop_db`를 해당 연결 이름으로 바꿔 실행하세요.
사용 중인 작업을 확인하고 삭제를 승인하세요. 프로젝트를 옮기거나 파일을 지우기 전에
진행하세요. 환경 변수와 외부 프로필은 따로 관리하세요.

## 삭제 후 남는 파일

`uv tool uninstall icebrewer`는 명령어와 전용 실행 환경을 삭제해요.
Docker 이미지를 삭제해도 마운트한 호스트 폴더는 남아요. 두 경우 모두 다음 항목은 그대로예요.

- [저장한 원본 테이블](elt.ko.md)은 이후 단계가 실패해도 해당 카탈로그에 남아요.
  [내보낸 파일](export.ko.md)은 저장하거나 다운로드한 경로에 남아요.
  백업과 보관 계획에 이 데이터도 포함하세요.
- YAML과 입력 파일. `init`이나 **예제로 시작**으로 만든 `shop_sales.yaml`과 `example/`도 남아요.
- 프로젝트 루트(현재 폴더 또는 `--root`)의 `.icebrewer/`에는 `jobs.db`(작업과 실행 기록),
  `locks/`, 예제 표시 파일 `example`, 저장한 메모리 설정 `memory.txt`가 있을 수 있어요.
  로컬 카탈로그를 쓰면 `catalog.db`와 데이터 및 메타데이터가 담긴 `<namespace>/<table>/`도 있어요. [테이블 관리](care.ko.md)를 쓰면 `care.db`가 생겨요.
  **이 폴더를 삭제하면 로컬 테이블과 실행 기록도 사라져요.**
- 편집기의 임시 저장 파일은 이미 Git에서 제외한 `.icebrewer/` 폴더 안의
  `.icebrewer/drafts/`에 있어요. Docker에 연결한 프로젝트도 옮기거나 백업할 때
  이 폴더를 함께 보관하면 작성 중인 내용을 유지할 수 있어요.
- 실행한 작업의 내용은 `.icebrewer/versions/`에 내용마다 YAML 파일 하나로 남아요.
  `password:`나 `token:` 같은 이름이 있는 작업은 보관하지 않아요. 폴더에 쓸 수 없어도
  실행은 계속하고 경고만 보여줘요. 여기 있는 파일을 지워도 다른 기능에는 영향이 없어요.
- 각 YAML 파일이 있는 폴더의 `.icebrewer/<파일명>.positions.json`에 저장한 편집기 배치 정보.
  예를 들어 `.icebrewer/orders.yaml.positions.json`이에요.
- `~/.cache/icebrewer/<revision>/`에 저장한 `model.onnx`와 `tokenizer.json`.
  다시 받을 수 있어요. Docker에서는 마운트한 경우에만 호스트 캐시를 써요.
- `~/.pyiceberg.yaml` 같은 개인 설정 파일과 원격 테이블.
