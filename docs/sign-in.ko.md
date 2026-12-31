# 로그인과 권한

[English](sign-in.md) · [Docker](docker.ko.md) · [서버에서 실행하기](operations.ko.md)

편집기가 누구인지 묻고, 역할이 허용하는 일만 하게 할 수 있어요. 켜는 방법, 역할의
뜻, 역할이 막아 주지 않는 것을 정리했어요.

## 로그인이 켜지는 때

| 실행 방법 | 로그인 | 첫 비밀번호 |
| --- | --- | --- |
| `icebrewer ui` | 꺼짐. 내 컴퓨터에서만 접속하고 모든 일이 가능해요. | 없음 |
| `icebrewer ui --publish-port 18990` | 켜짐. `--no-sign-in`으로 끌 수 있어요. | 따로 정하지 않으면 문서에 적힌 것 |
| `icebrewer ui --url https://ice.example.com` | 켜짐 | 반드시 설정으로 지정 |

로그인은 브라우저 편집기만 지켜요. 명령줄, `mcp`, 예약 실행, Airflow는 아무것도
묻지 않아요. 프로젝트 폴더를 쓸 수 있으면 모든 일을 할 수 있어요.

내려받을 수 있지만 작업은 바꿀 수 없는 사람은 **테이블**에서 그 테이블의
**데이터** 탭에서 파일로 받아요.

![로그인 카드: 회사 계정 또는 아이디와 비밀번호](media/sign-in-login-ko.png)

## 내 컴퓨터의 첫 비밀번호

포트를 `127.0.0.1`에 공개한 [Docker](docker.ko.md#편집기)에서 쓰는 방법이에요.
아이디 `admin`, 비밀번호 `icebrewer-admin`으로 로그인해요. 12자 이상의 새
비밀번호를 정하기 전에는 다른 일을 할 수 없어요.

`--publish-port`는 모든 IPv4 인터페이스에서 접속을 받아요. 문서에 적힌
비밀번호는 누구나 아니까 포트는 `127.0.0.1`에만 공개하세요. Docker를 쓰지
않는다면 대신 `--url`과 파일에 담은 비밀번호를 쓰세요.

```sh
printf '%s\n' "$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')" > first-password
chmod 600 first-password
ICEBREWER_ADMIN_PASSWORD_FILE="$PWD/first-password" icebrewer ui --url http://127.0.0.1:8765
cat first-password
```

마지막 줄은 다른 터미널에서 실행해 비밀번호를 확인해요.

## 서버의 첫 비밀번호

`--url`은 사람들이 브라우저에 입력하는 주소예요. 서버는 암호화 없는 HTTP로
응답하므로 앞에 HTTPS 프록시를 두세요. `admin`의 첫 비밀번호는
`ICEBREWER_ADMIN_PASSWORD_FILE`(비밀번호가 든 파일의 경로)이나
`ICEBREWER_ADMIN_PASSWORD`로 지정해요. 12자 이상이어야 해요. 계정을 처음 만들
때만 쓰고 그 뒤에는 무시해요.

```sh
ICEBREWER_ADMIN_PASSWORD_FILE=/etc/icebrewer/first-password \
  icebrewer --root /data/shop ui --url https://ice.example.com
```

| 옵션 | 뜻 |
| --- | --- |
| `--url URL` | 브라우저의 주소. 경로는 붙일 수 없어요. `http://`는 내 컴퓨터이거나 `--insecure-http`일 때만 받아요. |
| `--port PORT` | 서버가 접속을 받는 포트(8765). |
| `--host HOST` | 접속을 받는 주소. 기본은 `127.0.0.1`이에요. 컨테이너에서는 `0.0.0.0`을 쓰세요. |
| `--trusted-proxy CIDR` | 이 주소에서 온 `X-Forwarded-For`를 믿어요. 그래야 기록과 로그인 제한이 프록시가 아닌 사람의 주소를 봐요. |
| `--insecure-http` | 다른 호스트에서도 `http://`를 허용해요. 비밀번호와 세션 쿠키가 보호 없이 네트워크를 지나가요. |
| `--auth-config FILE` | [파일로 정하는 회사 로그인](#회사-계정). |

`Host`가 `--url`과 다른 요청은 거절해요. 프록시가 `Host`를 그대로 넘겨야 해요.
`/healthz`는 어떤 호스트에도 `ok`로 답해요.

Kubernetes는 [Docker 문서](docker.ko.md#kubernetes)를 보세요.

## 사람

**관리** 메뉴는 관리자에게 보여요. **사람**에서 아이디와 역할을 정해 추가하면
링크가 나와요. 24시간 안에 한 번 쓸 수 있고, 받은 사람이 비밀번호를 정해요.
링크는 직접 전달하세요. Icebrewer는 메일을 보내지 않아요. **사용 중지**, 새 링크
발급, 로그아웃시키기도 여기서 해요.

![관리의 사람 화면: 역할을 기다리는 사람이 맨 위, 그 아래 계정·역할·마지막 접속](media/sign-in-people-ko.png)

비밀번호 세션은 12시간 동안 쓰지 않으면 끝나고, 길어도 14일이면 끝나요.

한 주소에서 한 아이디의 비밀번호를 다섯 번, 또는 한 주소에서 모두 스무 번 틀리면
다음 시도까지 기다려야 해요. 그 시간은 점점 길어지고 길어야 1분이에요. 그
아이디로 로그인한 적 있는 브라우저는 따로 세므로 남이 틀린 것 때문에 막히지
않아요. `--trusted-proxy`로 지정하지 않은 프록시 뒤에서는 아이디별로만 세요.
`users reset-password`는 언제나 쓸 수 있어요.

`admin`은 비상 계정이에요. 사용 중지하거나 역할을 바꿀 수 없어요.

## 역할

| 권한 | 뷰어 | 편집자 | 관리자 |
| --- | :-: | :-: | :-: |
| 작업 보기 | ✓ | ✓ | ✓ |
| 작업 실행 | | ✓ | ✓ |
| 작업 고치기 | | ✓ | ✓ |
| 파이썬 쓰기 | | | ✓ |
| 테이블 보기 | ✓ | ✓ | ✓ |
| 테이블 내려받기 | ✓ | ✓ | ✓ |
| 테이블 되돌리기·정리 | | ✓ | ✓ |
| 연결 바꾸기 | | | ✓ |
| 기록 보기 | | | ✓ |

![관리의 역할 화면: 편집자의 체크를 바꾸는 중. 적용되는 사람 수와 기본값으로 되돌리기](media/sign-in-roles-ko.png)

시각을 정한 작업은 스스로 실행돼요. 그래서 시각을 정하거나 바꾸거나 지우려면(글로
고치거나 이전 버전을 되돌리는 것도 같아요) **작업 고치기**와 **작업 실행**이 모두
필요하고, 일시정지와 다시 시작에는 **작업 실행**이 필요해요. 테이블 정리 항목에는
**작업 고치기**와 **테이블 되돌리기·정리**가 필요해요. 파일에 처음 넣는 시간대는 이때
함께 넣을 수 있지만, 시간대를 바꾸면 작업의 시각이 옮겨지므로 **작업 실행**이 필요해요. 이미 시각이 있는 작업은
**작업 고치기**만으로도 고칠 수 있고, 그 시각에는 고친 작업이 실행돼요.

사람, 역할, 로그인 설정은 관리자만 바꿔요. 관리자는 **역할**에서 뷰어와 편집자의
체크도 바꿀 수 있어요. 위 표는 처음 값이고, **기본값으로 되돌리기**를 누르면 그
값으로 돌아가요. 이름은 그대로이고 지울 수 없어요. 관리자 역할은 언제나 모든 일을
할 수 있어요. 저장한 변경은 그 역할을 가진 모두에게 다음 요청부터 적용되고, 화면이
몇 명인지 알려 줘요. 나중 버전에서 새로 생긴 권한은 내가 바꾼 역할에 저절로 켜지지
않아요. **역할**에서는 같은 아홉 가지 권한으로 직접 역할을 만들 수도 있어요. 다른 권한이 필요한 권한은 그것도 함께 켜져요.
작업을 실행하거나 고치려면 작업 보기가 필요해요.

그사이 다른 관리자가 같은 것(역할, 사람의 역할, 로그인 설정, 그룹 규칙)을 저장했으면
내 저장은 거절돼요. 화면은 그 사람이 저장한 것을 보여 주고, 내가 골랐던 것을 곁에
남겨요.

한 사람의 역할은 하나예요. 역할이 없는 사람은 로그인할 수는 있지만 기다리는
중이라는 화면만 봐요.

### 역할이 막아 주지 않는 것

- 권한은 프로젝트 전체에 적용돼요. 작업이나 테이블별로 나뉘지 않아요. 테이블을
  볼 수 있으면 모든 테이블을 봐요.
- **편집자는 서버가 닿는 모든 데이터를 읽어요.** 작업은 서버 계정이 읽을 수 있는
  모든 파일을 읽고, 저장된 모든 연결을 쓰고, 그 계정과 연결이 쓸 수 있는 곳에
  써요.
- **파이썬 쓰기는 서버 전체예요.** 코드가 서버 계정으로 실행돼요. 계정 정보,
  비밀값, 모든 파일을 읽고 바꿀 수 있어요.
- 서버 계정의 셸이나 프로젝트 폴더를 가진 사람은 비밀번호가 필요 없어요.

그 역할이 닿는 것을 맡길 수 있는 사람에게 주고, 서버는 꼭 필요한 것에만 닿는
계정으로 실행하세요. [보안 안내](../SECURITY.md)도 보세요.

## 기록

**관리 → 기록**에서 사람별 또는 시간순으로 봐요. 로그인과 실패한 로그인,
로그아웃, 편집기나 예약으로 시작한 실행, 변경, 내려받기, 검색의 답을 쓰는
AI에 보낸 데이터(종류 **AI**, 저장한 AI 연결 이름과 함께), 거절한 요청, 아래의 계정 명령이 남아요. **기록 보기** 권한이 필요해요.

![관리의 기록 화면, 사람별: 실행·바꿈·내려받기·AI·로그인·실패 수와 한 사람의 펼친 기록](media/sign-in-record-ko.png)

보기만 한 일은 남지 않아요. `icebrewer run`으로 직접 한 실행은 여기 없고 실행
기록에 있어요.

계정이 없는 이름으로 실패한 로그인은 한 시간 동안 한 줄에 모여요. 항목은 365일이
지나면 지워져요. 더 오래 또는 더 짧게 두려면 편집기를 시작할 때
`ICEBREWER_RECORD_DAYS`에 날짜 수를 지정하세요. 누구의 예약인지 알 수 있도록
작업마다 가장 최근 변경은 오래되어도 남아요.

```sh
icebrewer --root /data/shop audit list
icebrewer --root /data/shop audit list --since 2026-01-01 --json
```

## 사람이 떠날 때

1. **사람**에서 **사용 중지**를 눌러요. 세션이 바로 끝나고 쓰지 않은 링크도 못
   쓰게 돼요.
2. 같은 창에서 그 사람이 마지막으로 바꾼 예약 가운데 멈출 것을 골라요. 나머지는
   계속 돌고, 이미 시작한 실행은 끝까지 가요.
3. 회사 계정이면 공급자에서도 중지하세요. 그것만으로는 여기에 이미 열린 세션이
   끝나지 않아요.
4. 파이썬을 쓸 수 있었거나 셸이 있었다면 서버에 둔 비밀번호와 키를 바꾸세요.

계정은 남아서 기록에 이름이 계속 보여요.

## 서버에서 쓰는 명령

파일을 가진 사람을 위한 명령이라 비밀번호를 묻지 않아요. 로그인을 켠 편집기를
한 번이라도 실행한 뒤에 쓸 수 있어요. `--root`에 프로젝트 폴더를 지정하세요.

```sh
icebrewer --root /data/shop users list
icebrewer --root /data/shop users reset-password admin
icebrewer --root /data/shop users sign-out admin
icebrewer --root /data/shop auth show
icebrewer --root /data/shop auth password all
icebrewer --root /data/shop auth off
```

`users reset-password`는 새 비밀번호를 두 번 묻거나 `--password-stdin`으로
읽어요. `auth password emergency`는 비밀번호 로그인을 `admin`에게만 남겨요. 회사
계정으로 로그인한 적 있는 관리자가 있어야 해요. `auth off`는 화면에서 설정한
회사 로그인을 꺼요. 로그인 자체는 계속 켜져 있어요.
[`--auth-config` 파일](#파일로-정하기)의 회사 로그인은 꺼지지 않아요. 그 옵션 없이
편집기를 시작하세요. 명령도 마지막으로 편집기를 시작할 때 쓴 파일을 알려 주며 그렇게
말하고, `auth show`도 마찬가지예요.

계정, 역할, 세션, 기록은 프로젝트 폴더의 `.icebrewer/access.db`에 있어요.
프로젝트와 함께 백업하고 남이 읽지 못하게 두세요.

## 회사 계정

회사에서 이미 쓰는 계정으로 OpenID Connect 로그인을 할 수 있어요. **Keycloak
26으로 시험했어요. Google, Okta, Microsoft Entra ID는 직접 시험하지 않았어요.**
각 공급자용 규칙은 모의 공급자로만 시험했어요.

### Keycloak

1. **Manage realms → Create realm**, 또는 쓰던 realm을 써요.
2. **Clients → Create client**. Client ID: `icebrewer`.
3. **Capability config**: **Client authentication** 켬. Authentication flow는
   **Standard flow**만. **Require PKCE** 켬, **PKCE Method** `S256`.
4. **Login settings**: **Valid redirect URIs**
   `https://ice.example.com/oidc/callback`, **Valid post logout redirect URIs**
   `https://ice.example.com/login`.
5. **Credentials**에서 **Client Secret**을 복사해요.
6. **Client scopes → `icebrewer-dedicated` → Configure a new mapper →
   Group Membership**. Name `groups`, **Token Claim Name** `groups`,
   **Full group path** 켬, **Add to ID token** 켬.
7. **Groups → Create group**(예: `editors`)에서 그룹을 만들고 사람을 넣어요.

그다음 **관리 → 로그인**에 제공자 `keycloak`, 발급자
`https://<keycloak>/realms/<realm>`(그 주소의
`/.well-known/openid-configuration`에 적힌 그대로), 클라이언트 ID와 비밀을
넣어요. 어떤 그룹에 어떤 역할을 줄지 `/editors`처럼 전체 경로로 정해요.
**시험 로그인**은 공급자가 보내는 값을 보여 줘요. 시험에 성공해야 **켜기**를
누를 수 있어요.

비밀은 시스템 키링에 저장해요. 컨테이너에는 보통 키링이 없으니
`ICEBREWER_OIDC_CLIENT_SECRET`으로 주고 입력란은 비워 두거나, 아래처럼 파일을
쓰세요.

### 파일로 정하기

`--auth-config`는 파일에서 설정을 읽어요. 이때 화면에서는 그 설정과, `admin` 말고도
비밀번호로 로그인할 수 있는지를 보기만 해요. 시험 로그인도 없어요.

```toml
provider = "keycloak"
issuer = "https://sso.example.com/realms/data"
client_id = "icebrewer"
client_secret_file = "/etc/icebrewer/client-secret"
admin_group = "/data-admins"
```

```sh
icebrewer --root /data/shop ui --url https://ice.example.com --auth-config /etc/icebrewer/auth.toml
```

파일의 그룹 규칙은 `admin_group` 하나예요. 그 그룹 사람은 관리자가 돼요. 나머지는
관리자가 역할을 줄 때까지 기다려요. 그 밖의 키: `scopes`, `groups_claim`,
`ca_file`, `hosted_domain`, `session_hours`(최대 12),
`sign_out_at_provider`, `password_sign_in`(`all` 또는 `emergency`).
`password_sign_in`은 시작할 때마다 적용해요. 적지 않으면 마지막에 정한 값이 남고,
`auth password`로 바꿔요.

### 이렇게 동작해요

- 역할에 연결된 그룹이 없는 사람은 역할을 기다려요. 이때 Keycloak은 groups를
  아예 보내지 않아서, 매퍼가 빠진 경우와 똑같이 보여요.
- 그룹 변경은 다음 로그인부터 반영돼요.
- 회사 계정 세션은 길어도 12시간이에요.
- 클라이언트 비밀을 다시 만들면 여기에도 새 값을 넣으세요.
- 여기서 로그아웃해도 Keycloak 세션은 남아서, 다음 회사 로그인은 비밀번호를 묻지
  않을 수 있어요. `sign_out_at_provider`를 켜면 Keycloak에서도 로그아웃할지
  물어요.
- 사설 인증 기관의 인증서를 쓰면 `ca_file`에 그 기관의 인증서를 지정하세요. 인증서
  확인을 끄는 설정은 없어요.
- ID 토큰의 서명은 확인하지 않아요. 토큰은 인증서를 확인한 TLS 연결로
  공급자에게서만 받아요. 이 서버가 믿는 검사용 프록시처럼 그 연결 안을 볼 수 있는
  쪽은 로그인을 위조할 수 있어요.

### 로그인이 안 될 때

로그인 화면이 무엇이 잘못됐는지 알려 줘요. **시계가 다르다**고 하면 서버의 시계를
맞추세요. **설정이 잘못되어 있다**고 하면 시험 로그인을 해 보세요. 어디가 문제인지
알려 줘요. 파일로 정했다면 파일을 고치세요. 비상 계정 `admin`은 그동안에도 비밀번호로 로그인할 수 있어요.
