# <img src="icebrewer/icebrewer.svg" width="40" alt=""> Icebrewer

**데이터를 내려서, 맛보고, Apache Iceberg에 담으세요**<br>
YAML 파일 하나로 데이터를 수집하고 변환해 Apache Iceberg에 적재해요. 클러스터는 필요 없어요.

[![CI](https://github.com/DE-Dobby/Icebrewer/actions/workflows/ci.yml/badge.svg)](https://github.com/DE-Dobby/Icebrewer/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/icebrewer?label=PyPI)](https://pypi.org/project/icebrewer/)
[![Python](https://img.shields.io/pypi/pyversions/icebrewer?label=Python)](https://pypi.org/project/icebrewer/)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

![일별 매출 작업이 주문과 고객을 조인하고, 기준일자를 미리 본 뒤 적재하고 열의 출처를 파일까지 추적하는 과정](docs/media/orders-ko.webp)

[소개 사이트](https://de-dobby.github.io/Icebrewer/ko/) · [시작하기](#설치하기) · [사용 안내](docs/guide.ko.md) · [명령어와 YAML](docs/reference.ko.md) · [English](README.md)

Icebrewer는 클러스터를 운영하지 않고 파일이나 데이터베이스의 데이터를 Apache Iceberg
테이블로 만들고 싶은 사람을 위한 로컬 편집기와 명령줄 도구예요. 컴퓨터 한 대의 메모리에
들어가는 데이터를 혼자 다루는 분석가와 엔지니어에게 잘 맞아요. 작업은 편집기나 YAML에서
단계를 이어 만들고, 단계만으로 모자라면 SQL이나 Python을 써요. 기본 변환과 SQL은
DataFusion이, 테이블 쓰기는 PyIceberg가 맡아요.

0.5.0은 알파 버전이에요. 0.x 버전 사이에는 명령줄 옵션, 출력 형식, 편집기와 동작이 바뀔 수 있지만
버전 1 YAML은 계속 읽어요([호환성](docs/maintenance.ko.md)).
[GitHub 이슈](https://github.com/DE-Dobby/Icebrewer/issues/new/choose)로 의견을 보내 주세요.

- 작업 전체를 YAML 파일 하나에 담고, 브라우저의 그래프나 텍스트로 고쳐요.
- 로컬 파일, PostgreSQL, MySQL, S3, Iceberg 스냅샷을 읽고, [Python으로 행을 수집](https://de-dobby.github.io/Icebrewer/ko/docs/collect/)해요.
- 기본 단계, SQL, [직접 만든 Python 함수](docs/python.ko.md)로 변환해요.
- [기준일자](docs/guide.ko.md#기준일자)를 두면 하루치만 읽고 그날만 교체해요.
- 작업을 [예약 실행](https://de-dobby.github.io/Icebrewer/ko/docs/schedule/)하거나 [Airflow](https://de-dobby.github.io/Icebrewer/ko/docs/airflow/)에서 돌려요.
- 게시하기 전에 검사해요. 통과하지 못한 테이블은 바뀌지 않아요.
- 바뀔 행을 미리 보고 열이 어느 원본에서 왔는지 추적해요.
- [실패한 실행을 이어서 실행](https://de-dobby.github.io/Icebrewer/ko/docs/guide/#실패한-실행-이어서-실행하기)하고, 자동으로 다시 시도하고, 명령 하나로 모든 작업을 실행해요.
- 실행 기록과 테이블 스냅샷을 보고 되돌려요. 커진 테이블은 [정리](docs/care.ko.md)해요.
- 작업의 [변경 기록](docs/changes.ko.md)을 Git에 남겨요.
- 내 컴퓨터의 모델로 [문서를 검색](docs/vectors.ko.md)해요(실험 단계).

## 설치하기

macOS나 Linux에서 Python 3.11~3.14를 사용해요. [uv 설치 방법](https://docs.astral.sh/uv/getting-started/installation/)을 먼저 확인해 주세요.
Linux에서는 glibc 2.28 이상이 필요해요. Debian 기반 이미지와 Rocky Linux 9에서 테스트했어요.

```sh
uv tool install icebrewer
```

또는 GitHub에서 바로 설치해요(Git이 필요해요).

```sh
uv tool install git+https://github.com/DE-Dobby/Icebrewer
```

PostgreSQL, MySQL, S3가 필요하면 필요한 추가 기능을 함께 설치해요: `uv tool install "icebrewer[postgres,mysql,s3]"`
GitHub에서 설치할 때는 `uv tool install "icebrewer[postgres,mysql,s3] @ git+https://github.com/DE-Dobby/Icebrewer"`를 실행해요.

## 첫 테이블 만들기

예제 파일이 함께 만들어져요. 데이터베이스 서버나 클라우드 계정은 필요 없어요.

```sh
export ICEBREWER_CATALOG=local
icebrewer init my-pipeline
cd my-pipeline
icebrewer run shop_sales.yaml
icebrewer ui --port 0
```

터미널에 나온 주소를 열어 보고, Ctrl+C로 서버를 꺼요.
기본 언어는 영어예요. `init`과 `ui`에 `--lang ko`를 붙이거나 `export ICEBREWER_LANG=ko`를 실행하면 한국어로 볼 수 있어요.
[10분 만에 첫 테이블 만들기](https://de-dobby.github.io/Icebrewer/ko/docs/first-table/)에서 바뀔 내용을 미리 보고, 적재하고, 이전 상태로 되돌려 봐요.

## 어떤 작업에 잘 맞을까요?

한 사람이나 몇 사람이 컴퓨터 한 대에서, 메모리에 들어가는 데이터를 다룰 때 쓰기 좋아요.
모든 작업이 기본으로 메모리의 25%를 나눠 써요([메모리 한도](https://de-dobby.github.io/Icebrewer/ko/docs/guide/#메모리-한도)).

다음이 필요하다면 맞지 않거나 따로 대비해야 해요.

- 여러 테이블을 한 번에 반영하기. 테이블별로 저장해서 도중에 멈추면 일부만 반영될 수 있어요.
  수집 단계 하나의 테이블들만 함께 저장해요.
- 예약 서비스. [예약 실행](https://de-dobby.github.io/Icebrewer/ko/docs/schedule/)은 컴퓨터가 켜져 있을 때만 동작해요.
- 여러 사람의 작업 공간 나누기. [로그인을 켜고 사람마다 역할](docs/sign-in.ko.md)을 줄 수 있지만, 모두 한
  프로젝트에서 일하고 테이블을 볼 수 있으면 모든 테이블을 봐요.
- Windows. 작업 잠금에 POSIX `fcntl`을 써요.
- 신뢰할 수 없는 프로젝트 실행하기. 먼저 [보안 안내](SECURITY.md)를 읽어 주세요.
- [REST 카탈로그](docs/catalog.ko.md)에 게시하는 동안 다른 도구로 되돌리기. 마지막 반영 사이에 썼다가 되돌리면 감지하지 못할 수 있어요.

[문서 검색](docs/vectors.ko.md), [S3](docs/formats.ko.md), [실행 알림](docs/notify.ko.md)은 실험 단계예요.
CLI와 편집기는 ONNX Runtime과 Hugging Face Hub의 사용 통계 전송을 꺼요.
[네트워크 연결, 업그레이드, 삭제와 0.x 호환성](docs/maintenance.ko.md)도 확인해 주세요.

## 도움받기와 기여하기

질문, 버그 신고, 기능 제안은
[GitHub 이슈](https://github.com/DE-Dobby/Icebrewer/issues/new/choose)에 남겨 주세요.
보안 취약점은 [SECURITY.md](SECURITY.md)에 안내한 방법으로 비공개로 알려 주세요.
코드를 보내기 전에는 [기여 방법](CONTRIBUTING.md)을 읽어 주세요. 이 프로젝트는
[행동 강령](CODE_OF_CONDUCT.md)을 따라요. 앞으로의 계획은 [로드맵](ROADMAP.md)에 있어요.
[모든 안내는 소개 사이트에 있어요](https://de-dobby.github.io/Icebrewer/ko/docs/).

## 라이선스와 상표

Icebrewer는 [Apache 2.0](LICENSE) 라이선스를 따라요. 편집기에 함께 담은 Pretendard와
IBM Plex Mono 글꼴은 [SIL Open Font License 1.1](icebrewer/fonts/LICENSE.txt)을 따라요.

[Apache Iceberg®](https://iceberg.apache.org/)와 [Apache DataFusion™](https://datafusion.apache.org/)은 [Apache Software Foundation](https://www.apache.org/)의 [상표](https://www.apache.org/foundation/marks/)예요.
Icebrewer는 재단과 제휴 관계가 없으며 재단의 공식 추천을 받지 않은 독립 프로젝트예요.
