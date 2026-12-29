# <img src="icebrewer/icebrewer.svg" width="40" alt=""> Icebrewer

**데이터를 내려서, 맛보고, Apache Iceberg에 담으세요**<br>
YAML 파일 하나로 데이터를 수집하고 변환해 Apache Iceberg에 적재해요. 클러스터는 필요 없어요.

[![CI](https://github.com/DE-Dobby/Icebrewer/actions/workflows/ci.yml/badge.svg)](https://github.com/DE-Dobby/Icebrewer/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/icebrewer?label=PyPI)](https://pypi.org/project/icebrewer/)
[![Python](https://img.shields.io/pypi/pyversions/icebrewer?label=Python)](https://pypi.org/project/icebrewer/)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

![일별 매출 작업이 주문과 고객을 조인하고, 기준일자를 미리 본 뒤 적재하고 열의 출처를 파일까지 추적하는 과정](docs/media/orders-ko.webp)

[English](README.md) · [사용 안내](docs/guide.ko.md) · [실행 옵션](docs/reference.ko.md) · [명령어와 YAML 참고 자료](docs/reference.md)

<details>
<summary>화면 더 보기</summary>

![완료한 작업과 기준일자, 실행 중인 주간 내보내기, 실패한 재고 검사가 있는 작업 목록](docs/media/jobs-ko.png)
![기준일자, 조인, 검사와 테이블 두 개가 있는 일별 매출 그래프](docs/media/editor-ko.png)
![넓은 Python 화면: 입력 열, 코드, 옆에 보이는 결과](docs/media/code-ko.png)
![작업의 변경 기록: 위는 바꾸기 전, 아래는 바꾼 뒤의 그래프](docs/media/changes-ko.png)
![그림 + YAML: 그래프 옆의 작업 파일과 선택한 단계의 줄 표시](docs/media/flow-ko.png)
![실행 기록: 7일의 실행 수와 오늘의 실행 목록](docs/media/runs-ko.png)
![테이블: 만드는 과정, 스냅샷, 정리, 앞쪽 행](docs/media/tables-ko.png)

</details>

Icebrewer는 클러스터를 운영하지 않고 파일이나 데이터베이스의 데이터를 Apache Iceberg
테이블로 만들고 싶은 사람을 위한 로컬 편집기와 명령줄 도구예요. 컴퓨터 한 대의 메모리에
들어가는 데이터를 혼자 다루는 분석가와 엔지니어에게 잘 맞아요. 작업은 편집기나 YAML에서
단계를 이어 만들고, 단계만으로 모자라면 SQL이나 Python을 써요. 기본 변환과 SQL은
DataFusion이, 테이블 쓰기는 PyIceberg가 맡아요.

0.4.0은 알파 버전이에요. 0.x 버전 사이에는 명령줄 옵션, 출력 형식, 편집기와 동작이 바뀔 수 있지만
버전 1 YAML은 계속 읽어요([호환성](docs/maintenance.ko.md)).
[GitHub 이슈](https://github.com/DE-Dobby/Icebrewer/issues/new/choose)로 의견을 보내 주세요.

- 작업 전체를 YAML 파일 하나에 담아요. 브라우저에서 그래프로 고치거나 텍스트로 고쳐요.
- 로컬 파일, PostgreSQL, MySQL, S3, Iceberg 스냅샷을 읽어요. 열을 정리하고, 거르고,
  중복을 없애고, 조인하고, 합치고, 집계하거나 SQL을 쓰고,
  [직접 만든 Python 함수](docs/python.ko.md)를 불러요.
- 작업에 [기준일자](docs/guide.ko.md#기준일자)를 두면 하루치 파일을 읽고 테이블에서 그날만
  교체해요. [여러 날을 한 번에 실행](docs/guide.ko.md#여러-날-실행하기)할 수도 있어요.
- 게시하기 전에 검사해요. 검사를 통과하지 못한 테이블은 바뀌지 않아요.
- 적재 전에 바뀔 행을 미리 보고 열이 어느 원본에서 왔는지 추적해요.
- 실패한 실행을 이어서 실행하고, 자동으로 다시 시도하고, 명령 하나로 모든 작업을 실행해요.
- 날짜별 실행 기록과 테이블의 스냅샷을 살펴보고 이전 시점으로 되돌려요. 커진 테이블은
  [정리](docs/care.ko.md)해요.
- 작업의 [변경 기록](docs/changes.ko.md)을 Git에 남기고, 원하면 GitHub로 공유해요.
- 내 컴퓨터의 모델로 [문서를 검색](docs/vectors.ko.md)해요. AI 도구에서도 검색해요(실험 단계).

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

`my-pipeline` 폴더를 만들고 주문 예제를 실행해 봐요. 카탈로그와 데이터는
`my-pipeline/.icebrewer/`에 저장돼요.
데이터베이스 서버를 띄우거나 클라우드 계정을 연결할 필요가 없어요.
편집을 마치지 않아도 Git에서 제외된 `.icebrewer/` 안의 `.icebrewer/drafts/`에 자동으로 임시 저장돼요.
작업 목록에서 **작성 중**인 작업을 열면 이어서 편집할 수 있어요. 목록에서 실행하면 등록된 버전을 사용해요.

```sh
export ICEBREWER_CATALOG=local
icebrewer init my-pipeline
cd my-pipeline
icebrewer verify shop_sales.yaml
icebrewer run shop_sales.yaml
icebrewer history demo.order_lines
```

`init`은 [작은 샘플 파일 세 개](examples/start/)를 `example/` 폴더에 두고 작업 파일
`shop_sales.yaml`을 만들어요. 마지막 줄을 실행하면 42행이 담긴 스냅샷 하나가 보여요.
편집기에서도 같은 파일을 열어요. 작업 목록이 비어 있으면 **예제로 시작**을 눌러 같은 파일을 만들 수도 있어요.

```sh
icebrewer ui --port 0
```

터미널에 나온 주소를 브라우저에서 열어 보세요. **demo.order_lines**를 누르면 스냅샷이 보여요.
같은 입력으로 다시 **Run**(실행)을 눌러도 행은 그대로예요. 파일을 고치기 전에 터미널에서 Ctrl+C로 서버를 꺼 주세요.

기본 언어는 영어예요. 명령에 `--lang ko`를 붙이거나 `export ICEBREWER_LANG=ko`를 실행하면 한국어로 볼 수 있어요.
`init`에 `--lang ko`를 붙이면 작업과 단계 이름도 한국어로 만들어요.
처음부터 한국어로 열려면 `icebrewer ui --lang ko`를 실행하세요. 편집기에서는 왼쪽 아래 톱니바퀴의 **Language**를 누르고, 다른 화면에서는 왼쪽의 **Connections**에서 **English → Korean**을 누르세요. 브라우저가 선택을 기억해요.

## 내리기 · 주문을 읽고 걸러 내요

왜 42행일까요? `example/orders.csv`에는 주문이 48건 있고, 작업은 결제된 주문만 남겨요.
그다음 주문마다 회원과 상품 정보를 붙여요.

```yaml
collect:
  orders: example/orders.csv
  members: example/members.json
  products: example/products.csv
transform:
  paid:
    from: orders
    filter: status = 'paid'
  with_members:
    join: [paid, members]
    by: member_id
    how: left
  order_lines:
    join: [with_members, products]
    by: product_id
    how: left
  category_totals:
    from: order_lines
    group_by: category
    metrics:
      quantity: CAST(sum(quantity) AS BIGINT)
      amount: CAST(sum(quantity * unit_price) AS BIGINT)
```

같은 행으로 분류별 합계 테이블 `demo.sales`도 만들어요.
[SQL을 직접 쓰거나](docs/combine.ko.md) Iceberg 스냅샷을 읽을 수도 있어요.

## 맛보기 · 바뀔 내용을 미리 봐요

적재하기 전에 바뀔 내용을 봐요. `example/orders.csv`에서 1001번 주문의 수량을 3에서 5로 고치고
맨 아래에 `1049,2026-12-01,M01,P01,2,paid`를 한 줄 추가해요.
`shop_sales.yaml`의 `serve` 설정은 번호가 같은 주문을 갱신하고 새 주문을 추가해요.

```yaml
serve:
  demo.order_lines:
    from: order_lines
    mode: upsert
    key: order_id
    check:
      title: Check order IDs
      unique: order_id
      min_rows: 1
  demo.sales:
    from: category_totals
    mode: overwrite
```

```sh
icebrewer verify shop_sales.yaml
icebrewer lineage shop_sales.yaml demo.sales.amount
```

한 건은 바뀌고 한 건은 새로 들어와요. 나머지 41건은 그대로예요.
주문 번호가 겹치지 않는지, 행이 하나 이상인지도 확인해요.
아직 테이블에는 아무것도 쓰지 않았어요.

`icebrewer ui --port 0`을 다시 실행하고 터미널에 나온 주소를 여세요.
**Jobs**(작업 목록)가 보이면 **Shop sales**를 누르세요. 편집기에서 실행한 적이 있으면 목록부터 열려요.
**Preview**(미리 보기)를 누르면 바뀐 주문과 새 주문이 보이고, 바뀐 값은 전 값과 나란히 나와요.
창을 닫고 **demo.sales**를 누르세요. **Column lineage**(열의 출처)에서
`amount`를 고르면 금액이 어느 파일에서 왔는지 알 수 있어요. Ctrl+C로 서버를 꺼 주세요.

## 담기 · 적재하고 이전 상태로 되돌려요

```sh
icebrewer run shop_sales.yaml
icebrewer history demo.order_lines
icebrewer ui --port 0
```

새 스냅샷에는 43행이 있어요. 터미널에 나온 주소를 열고, 작업 목록이 보이면 **Shop sales**를 누르세요. 왼쪽의 **History**(실행 기록)에는 날짜별 실행이 보여요. 다시 42행으로 돌아가려면 **demo.order_lines**의
**Snapshot**(스냅샷) 탭에서 이전 시점을 고르고 **Restore snapshot**(이 시점으로 되돌리기) 버튼을 눌러요.
다 봤으면 Ctrl+C로 서버를 꺼 주세요. 나중에 복원하려면 스냅샷 기록을 남겨 두세요.

## 실패한 실행 이어서 실행하기

각 테이블은 검사를 통과하면 바로 게시돼요. 실패한 단계의 하위 단계만 차단되고,
일부 테이블만 적재한 실행은 `partial`로 끝나요. 실패한 단계를 고친 뒤
`icebrewer run shop_sales.yaml --resume`을 실행하면 같은 실행 ID로 남은 테이블을 마저 처리해요.
처음부터 실행하기 전에 게시된 테이블을 확인하세요. 추가 모드에서는 같은 행이 두 번 들어갈 수 있어요.
[이전 결과를 다시 쓰는 조건, 입력 변경, 동시 실행](docs/guide.ko.md#실패한-실행-이어서-실행하기)은 사용 안내에 있어요.

## 어떤 작업에 잘 맞을까요?

한 사람이 컴퓨터 한 대에서 작업하고 원본, 중간 결과, 적재 직전의 테이블이 메모리에
한꺼번에 들어갈 때 쓰기 좋아요. 컴퓨터의 모든 작업이 기본으로 메모리의 25%를 나눠 쓰고,
모자라면 차례를 기다려요. 편집기의 **Memory limit**(메모리 한도)이나 `icebrewer memory`에서
바꿀 수 있어요.
한도를 넘을 수 있는 경우는 [메모리 한도](docs/guide.ko.md#메모리-한도)를 참고하세요.

다음이 필요하다면 맞지 않거나 따로 대비해야 해요.

- 여러 테이블을 한 번에 반영하기. 테이블별로 저장하기 때문에 도중에 멈추면 일부만 반영될 수 있어요.
- 예약 실행. 예약 실행 기능은 없어요. [작업을 등록](docs/guide.ko.md#작업-등록)한 뒤 외부에서 실행해 주세요.
  기준일자가 있는 작업은 `--date`로 날짜를 정해요. [서버에서 실행하기](docs/operations.ko.md)를 보세요.
- 여러 사람이 함께 쓰기. 편집기에는 로그인이 없고 내 컴퓨터에서만 접속을 받아요. 서버의 편집기는
  [SSH로 연결](docs/operations.ko.md#서버의-편집기)해서 써요.
- Windows. 작업 잠금에 POSIX `fcntl`을 써요.
- 신뢰할 수 없는 프로젝트 실행하기. 다른 사람이 만든 프로젝트를 열기 전에는 [보안 안내](SECURITY.md)를 읽어 주세요.
- [REST 카탈로그](docs/catalog.ko.md)에 게시하는 동안 다른 도구로 되돌리기. 마지막 반영 사이에
  다른 작업이 데이터를 썼다가 되돌리면 변경을 감지하지 못할 수 있어요.

[문서 검색](docs/vectors.ko.md), [S3](docs/formats.ko.md),
[실행 알림](docs/notify.ko.md)은 실험 단계예요. CLI와 편집기는 ONNX Runtime과
Hugging Face Hub의 사용 통계 전송을 꺼요. [네트워크 연결, 업그레이드, 삭제와 0.x 호환성](docs/maintenance.ko.md)도 확인해 주세요.

## 도움받기와 기여하기

질문, 버그 신고, 기능 제안은
[GitHub 이슈](https://github.com/DE-Dobby/Icebrewer/issues/new/choose)에 남겨 주세요.
보안 취약점은 [SECURITY.md](SECURITY.md)에 안내한 방법으로 비공개로 알려 주세요.
코드를 보내기 전에는 [기여 방법](CONTRIBUTING.md)을 읽어 주세요. 이 프로젝트는
[행동 강령](CODE_OF_CONDUCT.md)을 따라요. 앞으로의 계획은 [로드맵](ROADMAP.md)에 있어요.

더 읽을 안내: [ETL과 ELT](docs/elt.ko.md) · [테이블 내보내기](docs/export.ko.md) ·
[연결](docs/connections.ko.md) · [Docker](docs/docker.ko.md) ·
[서버에서 실행하기](docs/operations.ko.md) · [Python 단계](docs/python.ko.md) ·
[변경 기록](docs/changes.ko.md) · [테이블 관리](docs/care.ko.md) ·
[키로 갱신·추가하기](docs/upsert.ko.md) · [열의 출처](docs/lineage.ko.md) ·
[PostgreSQL과 MySQL](docs/database.ko.md) · [문서 검색](docs/vectors.ko.md)

## 라이선스와 상표

Icebrewer는 [Apache 2.0](LICENSE) 라이선스를 따라요. 편집기에 함께 담은 Pretendard와
IBM Plex Mono 글꼴은 [SIL Open Font License 1.1](icebrewer/fonts/LICENSE.txt)을 따라요.

[Apache Iceberg®](https://iceberg.apache.org/)와 [Apache DataFusion™](https://datafusion.apache.org/)은 [Apache Software Foundation](https://www.apache.org/)의 [상표](https://www.apache.org/foundation/marks/)예요.
Icebrewer는 재단과 제휴 관계가 없으며 재단의 공식 추천을 받지 않은 독립 프로젝트예요.
