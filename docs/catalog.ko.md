# 카탈로그 선택

[English](catalog.md)

[연결](connections.ko.md)에서 프로젝트 카탈로그를 선택하세요.
`ICEBREWER_CATALOG`가 우선해요. 기본값인 `local`은 프로젝트 폴더 아래
`.icebrewer/`에 SQLite와 데이터를 저장해요. 기본 위치는 현재 폴더예요.
다른 곳에서 되돌릴 때는 `--root`로 같은 프로젝트 폴더를 지정하세요.

그 밖의 값은 PyIceberg REST 프로필이나 저장한 REST 카탈로그 이름이에요. 같은 프로세스에서 읽기,
적재, 되돌리기에 모두 적용해요. 등록하지 않은 이름은 오류가 나요.
인증 정보는 작업 YAML에 넣지 마세요. 테이블은 `sales.orders`처럼 표기하고
파일은 계속 작업 YAML이 있는 폴더를 기준으로 읽어요.

로컬 Polaris에 `orders` 카탈로그가 있다면 `~/.pyiceberg.yaml`에 다음처럼 `demo`를 설정해요.

```yaml
catalog:
  demo:
    type: rest
    uri: http://127.0.0.1:8181/api/catalog
    warehouse: orders
    oauth2-server-uri: http://127.0.0.1:8181/api/catalog/v1/oauth/tokens
    scope: PRINCIPAL_ROLE:ALL
    s3.endpoint: http://127.0.0.1:9000
    s3.region: us-east-1
    s3.force-virtual-addressing: "false"
```

환경 변수 `PYICEBERG_CATALOG__DEMO__CREDENTIAL`에 `client_id:client_secret`을 넣거나
`PYICEBERG_CATALOG__DEMO__TOKEN`에 토큰을 넣어요.
S3에 직접 접근하려면 `PYICEBERG_CATALOG__DEMO__S3__ACCESS_KEY_ID`와
`PYICEBERG_CATALOG__DEMO__S3__SECRET_ACCESS_KEY`를 지정하고
`PYICEBERG_CATALOG__DEMO__HEADER__X_ICEBERG_ACCESS_DELEGATION`은 빈 문자열로 설정해요.
카탈로그가 임시 인증 정보를 발급한다면 이 세 변수는 지정하지 않아요.
주소와 리전은 환경에 맞추고 Polaris와 클라이언트 모두 저장소에 접근할 수 있어야 해요.

```sh
export ICEBREWER_CATALOG=demo
icebrewer verify examples/orders.yaml
icebrewer run examples/orders.yaml
# 되돌릴 때도 같은 프로필을 사용하세요.
unset ICEBREWER_CATALOG
```

## 동시 쓰기

태그 변경 권한을 허용하고 `icebrewer_guard`와 `icebrewer_guard_*`는 Icebrewer 전용으로
남겨 두세요. 반영할 때 두 태그를 대상 스냅샷으로 옮기고 한 태그의 이름을 바꿔요.
롤백했거나 파일 처리 기록만 바뀌어도 REST 서버가 이전 상태를 기준으로 한 쓰기를 거부해요.
첫 upsert가 비어 있으면 태그와 실행 기록을 위해 빈 스냅샷을 만들어요. 충돌하면 최신 상태에서 다시 실행하세요.

**다른 도구나 이전 버전으로 롤백하거나 파일 기록을 바꾸는 작업은 동시에 실행하지 마세요.**
REST는 반영 시점에 속성이나 이력을 함께 비교할 수 없어요. 마지막 조회와 반영 사이에 외부에서
커밋하고 롤백하면 감지하지 못할 수 있어요. 외부에서 쓰면 다음 Icebrewer 반영까지 태그가
이전 스냅샷을 보존할 수 있어요.

## 다른 엔진이 쓴 테이블

Icebrewer는 형식 버전 1, 2, 3 테이블을 읽고 버전 1과 2를 써요.
버전 3 테이블에 적재하면 미리보기와 실행이 거부해요. 대신 새 테이블에 적재하세요.
삭제 파일이 있는 테이블은 테이블 찾기에 행 수를 표시하지 않아요.

[로컬 Polaris와 MySQL 테스트](live-checks.ko.md)
