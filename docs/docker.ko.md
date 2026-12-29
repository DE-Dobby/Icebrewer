# Docker에서 Icebrewer 사용하기

[English](docker.md)

릴리스마다 amd64와 arm64 이미지를 `ghcr.io/de-dobby/icebrewer`에 게시해요.
태그는 버전 번호와 `latest`예요. 아래의 `icebrewer:local` 대신 이 이름을 쓰거나,
깨끗한 소스 디렉터리에서 BuildKit으로 직접 빌드하세요. 이미지에는 PostgreSQL,
MySQL, S3, Avro, PDF, 벡터 옵션을 모두 포함한 휠이 설치돼요. 기본 설치에는 메모리 측정용
psutil과 운영체제 보안 저장소를 사용하는 keyring이 포함돼요. 모델은 따로 받아요. 다른 아키텍처용으로 빌드하려면 `--platform linux/arm64` 또는
`--platform linux/amd64`를 추가하세요.

```sh
docker build -t icebrewer:local .
mkdir my-project && cd my-project
cd -P .
ib() {
  docker run --rm -i --memory 3g --user "$(id -u):$(id -g)" \
    -v "$PWD:$PWD" -w "$PWD" icebrewer:local "$@"
}
ib init
ib verify shop_sales.yaml
ib run shop_sales.yaml
ib apply shop_sales.yaml
ib list
ib logs shop_sales
ib history demo.order_lines
ib lineage shop_sales.yaml
```

진입점은 `icebrewer`예요. 이미지 이름 앞에는 Docker 옵션을, 뒤에는 CLI
인수를 넣으세요. 한국어로 보려면 `-e ICEBREWER_LANG=ko`를 추가하거나
`ib --lang ko list`를 실행하세요. `ib run shop_sales.yaml`을 다시 실행해 보세요. 예제는 `order_id`로 `demo.order_lines`를 갱신하거나 추가하고 ID 중복을 검사해요. `ib apply shop_sales.yaml`로 등록하면 목록에
나와요. 컨테이너 종료 코드는 CLI와 같아요. 포그라운드에서는 Ctrl+C로,
다른 터미널에서는 `docker stop`에 컨테이너 이름을 붙여 종료하세요.

## 메모리

예제와 소규모 작업에는 **3 GiB 컨테이너**로 시작하세요. 이미지 이름 앞에
Docker 옵션 `--memory 3g`를 지정하면 컨테이너의 모든 작업이 2.1 GiB를 나눠 쓰고
하나씩 돌아요. Docker Desktop이나 Colima에서 컨테이너 한도를 지정하지 않으면
Linux 가상 머신 메모리의 25%로 시작해요. `ib memory`나 편집기의 **메모리 한도**에서
감지한 전체 용량을 보고 바꿀 수 있어요.

컨테이너마다 줄이 따로 있어요. 한 컴퓨터의 컨테이너들이 줄을 함께 쓰려면 같은 폴더를
마운트하고 [`ICEBREWER_SHARED`](guide.ko.md#차례-기다리기)로 지정하세요. Docker 한도는
그때도 컨테이너마다 따로예요.

한 번만 더 낮게 설정하려면 `ib run shop_sales.yaml --memory 2GiB`를 사용하세요.
CLI 옵션, `ICEBREWER_MEMORY`, 프로젝트에 저장한 값 순으로
우선해요. Docker 환경 변수는 이미지 이름 앞에 `-e ICEBREWER_MEMORY=2GiB`로
전달하세요. 감지한 전체 용량을 초과하는 값은 거부돼요.

Icebrewer는 프로세스 메모리를 주기적으로 측정해요. 네이티브 라이브러리가
한 번에 많은 메모리를 할당하면 다음 검사 전에 커널이 종료할 수 있어요.
벡터나 큰 조인 작업에는 여유를 두세요. `ib logs shop_sales`에서 최대 사용량을
확인하고 필요하면 컨테이너 크기를 늘리세요. [가이드](guide.ko.md)를 참고하세요.

## 변경 기록

이미지에 Git이 들어 있어서 어떤 `--user`로 실행해도, 이름이나 홈 폴더가 없는
사용자여도 저장하면 [변경 기록](changes.ko.md)이 남아요. 컨테이너에는 내 Git
설정이 없어서, 저장소에 작성자가 정해져 있지 않으면 Icebrewer라는 이름으로
기록해요.

마운트한 프로젝트 폴더는 컨테이너 사용자가 아닌 다른 사용자의 것일 때가 많아요.
그래서 이미지는 읽을 수 있는 모든 저장소를 믿도록 Git에 설정해 두었어요
(`safe.directory`). 믿을 수 있는 프로젝트만 마운트하세요.

이미지에는 SSH 프로그램도 내 로그인 정보도 없어서 SSH 주소로는 보내거나 받을 수
없어요. 내 컴퓨터에서 `icebrewer changes send`를 실행하거나 Git을 쓰세요.

## 프로젝트 공유

**양쪽에서 동일한 실제 절대 경로를 사용하세요.** SQLite 카탈로그에 Iceberg
파일의 절대 경로가 저장돼요. 새 셸에서는 `cd -P`로 프로젝트에 들어가 위
함수를 다시 정의하세요. Docker 가상 머신에 폴더를 공유하고 추가 입력
폴더도 원래 경로에 마운트하세요. `/work`에 마운트하거나 폴더를 옮기면
기존 테이블을 열지 못하거나 원래 파일을 계속 참조할 수 있어요. 다시
실행하기 전에 원래 마운트를 복원하고 `.icebrewer`를 포함한 프로젝트
전체를 함께 보관하세요.

Rocky Linux에서 SELinux가 강제 모드라면 한 컨테이너만 사용하는 전용 프로젝트 폴더에만 `-v "$PWD:$PWD:Z"`를 사용하세요. 여러 컨테이너가 공유하는 프로젝트 폴더에는 `:z`를 사용하세요. 두 옵션 모두 호스트의 보안 레이블을 바꾸므로 홈 디렉터리 전체나 시스템 폴더에는 사용하지 마세요.

기본 UID는 10001이에요. Linux와 macOS에서는 위처럼 사용자와 그룹의
숫자 ID를 넘기면 본인 소유로 파일이 만들어져요. 쓰지 못하면 폴더 소유자와
권한을 확인하세요. 읽기 전용 검증에는 `-v "${PWD}:${PWD}:ro"`를 사용하세요.
실행과 작업 편집에는 쓰기 권한이 필요해요.

공유 폴더가 모든 검사에서 파일 내용과 정보 모두를 이전 상태로 보여 주면 변경을 감지할 수 없으니 호스트에서 수정한 내용이 컨테이너에 반영된 뒤 적재하거나 이어서 실행하세요.

**호스트와 가상 머신에서 동시에 접근하지 마세요.** macOS의 Colima에서
두 커널이 같은 파일 잠금을 동시에 허용했어요. 이 버전에서는
`.icebrewer/locks/JOB.owner` 파일을 배타적으로 만들어 macOS와 Linux에서
같은 작업이 동시에 실행되지 않도록 막아요. 양쪽 모두 이 버전을 사용하세요.
Linux 커널이 하나이고 로컬 파일 시스템이 원자적인 하드 링크 생성을 지원해야
해요. 이전 버전, 여러 가상 머신, 네트워크 드라이브, 같은 테이블에 접근하는
서로 다른 작업은 안전하지 않아요. SQLite 잠금도 공유되지 않을 수 있어요.

강제 종료 후에는 먼저 실행했던 쪽에서 `ib logs shop_sales`를 실행하세요. 남은
표시 파일을 회수하고 실행 중인 기록을 중단 상태로 바꿀 수 있어요. 다른
운영체제의 표시 파일이 남으면 모든 접근을 멈추고 양쪽에서
작업이 종료됐는지 확인한 후 해당 작업의 오래된 `.owner` 파일만 삭제하세요.
이미 반영됐을 수 있으니 재시도 전에 테이블 이력을 확인하세요.

## 편집기

```sh
docker run --rm -it --memory 3g --user "$(id -u):$(id -g)" \
  -v "$PWD:$PWD" -w "$PWD" -p 127.0.0.1:18990:8765 \
  icebrewer:local ui shop_sales.yaml --publish-port 18990
```

[편집기 열기](http://127.0.0.1:18990/). 숫자 주소로 접속하세요.
`--publish-port`에 브라우저 포트를 지정하면 컨테이너의 모든 IPv4
인터페이스에서 수신해요. 내부 `--port` 기본값은 8765예요. 공개 옵션을
생략하면 컨테이너 내부 루프백에서만 수신해요.

파일 단계의 **찾아보기**는 컨테이너 계정이 읽을 수 있는 폴더를 보여요. 내 컴퓨터의
폴더는 마운트한 것만 보이고, 이미지에 들어 있는 파일도 함께 보여요. 데이터 폴더에서
고르려면 원래 경로 그대로 마운트하세요.

**로그인 기능이 없어요.** 포트 공개 시 `127.0.0.1`을 생략하면 네트워크의
누구나 데이터를 읽고 내 자격 증명으로 작업을 실행할 수 있어요. 직접
접속하는 클라이언트는 Host와 Origin 헤더를 맞춰 보낼 수 있어요. 신뢰하는
컴퓨터에서만 사용하고 신뢰하지 않는 컨테이너를 편집기 네트워크에 연결하지
마세요. 외부에 노출된 호스트에서 이 옵션을 직접 사용하지 마세요.

## 캐시, 자격 증명과 연결

임베딩과 검색에는 쓰기 가능한 전용 캐시를 마운트하세요. 캐시에 모델이
없으면 처음 실행할 때 지정된 버전을 받아요. 예제 테이블은
[벡터 검색](vectors.ko.md)을 참고하세요.

```sh
mkdir -p "$HOME/.cache/icebrewer"
docker run --rm --memory 3g --user "$(id -u):$(id -g)" \
  -v "$PWD:$PWD" -w "$PWD" \
  -v "$HOME/.cache/icebrewer:/home/icebrewer/.cache/icebrewer" \
  icebrewer:local search help.documents "return policy"
```

컨테이너에서는 보통 운영체제 보안 저장소를 사용할 수 없어요.
[연결](connections.ko.md)에서 환경 변수로 설정한 연결을 조회하고 테스트할 수 있어요.
호스트 키체인을 마운트하지 마세요.

비밀 값은 소스와 이미지 밖에 보관하세요. 내보낸 환경 변수는 이름만
전달하세요. 예를 들어 이미지 앞에 `-e ICEBREWER_CONNECTION_SHOP_DB`를,
뒤에 `test-connection shop_db`를 넣으세요. Docker 관리자는 환경 변수를
볼 수 있어요. [REST 카탈로그](catalog.ko.md)는
`-e ICEBREWER_CATALOG -e PYICEBERG_HOME=/home/icebrewer`를 전달하고
접근 권한을 제한한 기존 설정 파일을
`-v "$HOME/.pyiceberg.yaml:/home/icebrewer/.pyiceberg.yaml:ro"`로
마운트하세요. 필요한 PyIceberg 환경 변수도 이름만 넘기세요. 홈 전체,
Docker 소켓, 무관한 자격 증명은 마운트하지 마세요.

Colima나 Docker Desktop에서는 `host.docker.internal`로 호스트에
접속해요. Linux에서는 필요하면 `--add-host=host.docker.internal:host-gateway`를
추가하세요. 데이터베이스가 컨테이너의 접속 주소를 허용해야 해요. Linux
호스트에서 루프백에만 바인딩하면 접속이 안 될 수 있어요. 다른 컨테이너는
`--network NAME`으로 같은 사설 네트워크에 연결하고 서비스 이름과 내부
포트를 사용하세요. 클라이언트와 카탈로그 모두 객체 저장소에 접속할 수
있어야 해요. [인증서를 검증하는 TLS](database.ko.md)와 최소 권한 계정을 사용하세요.

## Compose와 외부 예약 실행

프로젝트에서 `GUIDES`를 소스의 docs 폴더로 지정하세요. [편집기만 실행](compose.editor.yaml)하거나
cron 등에서 위와 같은 환경 변수로 [일회성 작업](compose.run.yaml)을 호출하세요.
이 파일은 다시 실행해도 안전한 `shop_sales.yaml`을 실행해요. 반복 실행할 수 있는 내 작업은
`command`에 적어 주세요. 예제는 Docker 메모리를
3 GiB로 제한하고 `ICEBREWER_MEMORY`가 설정되어 있으면 전달해요.

```sh
export PROJECT="$(pwd -P)" RUN_AS="$(id -u):$(id -g)"
export GUIDES=/absolute/path/to/icebrewer/docs
docker compose -f "$GUIDES/compose.editor.yaml" up editor
# 스케줄러에서 실행
docker compose -f "$GUIDES/compose.run.yaml" run --rm -T daily
```

### Airflow DockerOperator (미검증)

동일한 로컬 이미지와 프로젝트 경로가 있는 신뢰할 수 있는 Docker 데몬에서
사용하세요. 사용자와 그룹 ID를 프로젝트 소유자의 값으로 바꾸세요.

```python
from airflow.providers.docker.operators.docker import DockerOperator
from docker.types import Mount

project = "/srv/shop"
shop_sales = DockerOperator(
    task_id="shop_sales",
    image="icebrewer:local",
    command=["run", "shop_sales.yaml"],
    user="1000:1000",
    mem_limit="3g",
    environment={
        "ICEBREWER_MEMORY": "2GiB",
        # 프로젝트에 Python 단계가 있을 때. operations.ko.md 참고
        "ICEBREWER_PYTHON": "trust",
    },
    working_dir=project,
    mount_tmp_dir=False,
    mounts=[Mount(source=project, target=project, type="bind")],
)
```
