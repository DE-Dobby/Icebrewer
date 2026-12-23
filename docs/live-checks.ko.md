# 로컬 서버 테스트

[English](live-checks.md)

로컬 Docker Unix 소켓을 사용하고 `DOCKER_CONTEXT`를 해제하세요. pytest와
OpenSSL이 필요해요. MySQL은 `mysql` 옵션도 설치하세요. 마지막 명령은 MySQL에서
DataFusion을 거쳐 Polaris에 적재하는 과정도 검사해요. 기본 테스트는 Docker를 호출하지 않아요.

```sh
python -m pytest --polaris -m polaris
python -m pytest --mysql -m mysql
python -m pytest --mysql --polaris -m 'mysql or polaris'
```

MySQL 8.4, Apache Polaris 1.9.1, 해시로 고정한 pgsty의 MinIO 이미지를 내려받을 수 있어요.
임시 인증 정보와 임의의 로컬 포트를 사용하고 컨테이너 메모리는 총 2 GiB로 제한해요.
종료할 때 테스트 컨테이너와 익명 볼륨, 네트워크만 삭제하고 이미지는 남겨요.
MinIO는 S3 키를 직접 사용해요. 토큰 갱신 테스트는 반영 직전에 클라이언트 토큰을 무효화해요.

## 연결

연결 테스트에는 임시 프로필과 모의 보안 저장소를 사용해요.
macOS 키체인에 저장하는 기능은 모의 저장소로만 검사했어요.
실제 키체인에는 쓰지 않아요. 연결 페이지를 열거나 목록을 조회할 때는
공개 설정만 읽어요. 저장한 연결을 테스트하거나 사용할 때 인증 정보를 불러올 수 있어요.
