# 연결

[English](connections.md)

**작업 목록**에서 **설정**을 열거나 편집기 톱니바퀴에서 **연결**을 누르세요. 데이터베이스 단계에서는 **연결 추가…**를
선택하세요. `postgresql://reader@localhost/shop`, `mysql://reader@localhost/shop`,
`s3://orders`, `https://catalog.example/api` 같은 주소를 붙여넣으세요.
추천 이름을 확인하고 빈칸을 채운 뒤 **테스트하고 저장**을 누르세요.
**직접 입력**에서 포트, 웨어하우스와 S3 엔드포인트를 지정할 수 있어요.
테스트에 실패해도 **그래도 저장**으로 설정을 보관할 수 있어요. 데이터베이스 단계에서 추가하면 편집 화면을 떠나지 않고 새 연결이 선택돼요.

데이터베이스는 읽기 전용 `SELECT 1`을 실행해요. S3는 버킷 접근을 확인하고
기존 AWS 프로필은 버킷 목록을 조회해요. REST 카탈로그는 네임스페이스 목록을
조회해요. 개별 파일이나 테이블을 읽을 수 있어도 목록 조회 권한이 없으면
테스트가 실패할 수 있어요. 마지막 테스트 결과는 현재 페이지에서만 보여요.

- 환경 변수로 설정한 연결과 AWS, PyIceberg 프로필은 이름만 표시하며 읽기 전용이에요.
  이름이 같으면 `ICEBREWER_CONNECTION_NAME`이 저장한 데이터베이스 연결보다 우선해요.
- REST 카탈로그나 **로컬**에서 **이 프로젝트에 사용**을 선택하세요.
  `ICEBREWER_CATALOG`가 우선하며 기본값은 로컬이에요.
- 예약 실행에도 같은 `--root`와 운영체제 계정을 사용하세요. 프로젝트를 옮기거나
  대상을 바꾸면 인증 정보를 다시 입력하세요. 연결을 삭제할 때는 사용하는 등록 작업이 표시돼요.
- 운영체제 보안 저장소의 잠금을 해제하세요. 컨테이너에서는 환경 변수나 프로필을 쓰세요.
  인증 정보와 선택 드라이버는 [데이터베이스](database.ko.md), [S3](formats.ko.md),
  [카탈로그](catalog.ko.md) 문서를 참고하세요.

## Linux

PostgreSQL을 쓰려면
`uv tool install "icebrewer[postgres]"`로 드라이버를 설치하세요. Icebrewer와
함께 Python keyring 클라이언트가 설치돼요. 비밀번호를 저장하려면 로그인
세션의 D-Bus에서 Secret Service가 실행 중이고 기본 키 모음이 잠금 해제된
상태여야 해요.

데스크톱에 Secret Service가 이미 있으면 그대로 사용하세요. Debian 13에서는
`sudo apt install dbus-daemon gnome-keyring`으로 GNOME 키 모음을 설치할 수
있어요. 로그아웃한 뒤 다시 로그인하고 기본 키 모음의 잠금을 풀어 같은
계정의 데스크톱 세션에서 Icebrewer를 실행하세요. 패키지만 설치하면 잠금이
자동으로 풀리지 않아요. Icebrewer는 잠금 해제 창을 띄우지 않아요. 잠긴
상태에서도 연결 이름은 조회할 수 있어요.

cron, 데스크톱 세션이 없는 서버, Docker에서는 실행 환경에
[데이터베이스 URL](database.ko.md)을 안전하게 전달하세요. 예를 들어
`shop_db`의 환경 변수는 `ICEBREWER_CONNECTION_SHOP_DB`예요.
`connections add`는 건너뛰고 같은 환경에서 `icebrewer connections test shop_db`로
확인하세요. 같은 이름의 저장된 연결이 잠겨 있어도 환경 변수로 실행할 수
있어요. crontab, YAML, 명령 인자에 비밀번호를 넣지 마세요.

## 터미널

```sh
icebrewer connections list
icebrewer connections add shop_db
icebrewer connections test shop_db
icebrewer connections remove shop_db
```

추가할 때는 종류와 설정을 입력한 뒤 표시되지 않는 비밀번호 입력란을 사용하세요.
`--stdin`은 공개 설정 JSON 한 줄과 인증 정보 한 줄을 차례로 읽어요.
보호된 입력 스트림을 사용하세요. 첫 줄의 예는
`{"kind":"postgres","host":"localhost","port":5432,"database":"shop","user":"reader","tls":true}`예요.
비밀번호를 명령 인자로 넘기지 마세요. 자동화에서는 `--yes`로 삭제를 확인할 수 있어요.
`icebrewer test-connection shop_db`도 계속 사용할 수 있어요.
