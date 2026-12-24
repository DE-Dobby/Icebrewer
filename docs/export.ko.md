# 테이블 내보내기

[English](export.md) · [사용 안내](guide.ko.md)

Icebrewer는 결과를 Iceberg에 저장해요. 내보내기는 선택한 스냅샷에서
삭제 내역까지 반영한 행을 파일로 복사해요. 테이블은 그대로 유지돼요.
필요할 때 직접 실행하며 YAML이나 예약 작업에는 추가할 수 없어요.

```sh
icebrewer history sales.orders
icebrewer export sales.orders orders.parquet
icebrewer export sales.orders orders.csv --excel
icebrewer export sales.orders orders.csv.gz
icebrewer export sales.orders orders.jsonl --snapshot 123456789
```

예제의 숫자를 `history`에 표시된 스냅샷 ID로 바꿔 주세요. 생략하면 현재
스냅샷을 읽어요. `--root`로 프로젝트를 선택하면 설정한 카탈로그를 사용해요.
상대 경로는 현재 디렉터리를 기준으로 해요. 기존 파일을 교체하려면
`--overwrite`를 쓰세요. 명령줄에서는 같은 폴더에 임시 파일을 완성한 뒤
한 번에 저장해요. 파일 전체를 담을 디스크 공간이 필요해요.
새 파일은 평소 권한으로 만들고, 바꾸는 파일은 원래 권한을 유지해요.
메모리 한도 안에서 여러 묶음으로 나눠 읽어요.

편집기에서 대상의 **스냅샷** 탭을 열고 버전을 선택하세요. **CSV**, **Excel용 CSV**,
**Parquet** 중 하나를 고른 뒤
**내보내기**를 누르세요. 저장한 원본도 결과 탭에서 **원본 내보내기**로
다운로드할 수 있어요. 큰 파일은 브라우저 다운로드 한도를 피할 수 있도록
명령줄에서 내보내세요.

- Parquet는 소수의 정밀도, 타임스탬프, 중첩 열 등 원래 자료형을 유지해요.
- CSV는 제목 행이 있는 UTF-8 파일이에요. 날짜는 ISO 형식으로 써요.
  NULL은 따옴표 없는 빈 칸으로, 빈 문자열은 `""`로 써요. Icebrewer에서 다시 읽으면 텍스트 열의 두 값과 `NULL`이라는 글자가 구분돼요.
  일부 프로그램은 이 값을 구분하지 않아요. Excel에서 한글이 깨지면 **Excel용 CSV** 또는
  `--excel`을 선택해 UTF-8 BOM을 추가하세요. 바이너리, UUID, 중첩 열과
  벡터는 Parquet나 JSONL로 내보내세요.
- JSONL은 한 줄에 객체 하나를 써요. 날짜와 시간은 ISO 문자열, 바이너리는
  base64, 맵은 키와 값 쌍의 목록으로 저장해요. 고정 소수점 수, UUID,
  무한대와 NaN은 문자열로 저장해요.
- CSV와 JSONL은 소수를 지수 없이 써요. CSV에서 소수 자릿수가 여섯 자리를
  넘는 열은 따옴표로 감싸요.

**스프레드시트 주의 사항** 일부 프로그램은 `=`, `+`, `-`, `@`로 시작하는
셀을 수식으로 실행할 수 있어요. Icebrewer는 원래 값을 바꾸지 않아요.
출처가 불분명한 CSV 열은 텍스트로 가져오세요.
