"""Localize presentation only. Machine reports and pipeline data stay untouched."""

import ast
import json
import os
import re
import unicodedata
from datetime import datetime
from decimal import Decimal
from functools import lru_cache
from pathlib import Path


@lru_cache
def strings(lang):
    """Every text by its key, the labels and the raised sentences together."""
    texts = json.loads(
        Path(__file__).with_name(lang + ".json").read_text(encoding="utf-8")
    )
    texts.update(texts.pop("raised"))
    return texts


def raised(lang):
    """The sentences which the product raises, the only texts a message is
    compared with. A label must not go here: "{n} changed" would be taken for
    "main history changed"."""
    path = Path(__file__).with_name(lang + ".json")
    return json.loads(path.read_text(encoding="utf-8"))["raised"]


def language(explicit=None):
    value = explicit or os.getenv("ICEBREWER_LANG") or "en"
    return "ko" if value.lower().split("_")[0].split("-")[0] == "ko" else "en"


# Arrow puts its own words around an OS error and repeats it after "Detail:".
# Neither part may reach into the next of several errors.
_ARROW = r"\[Errno \d+\] (?:(?!\. Detail: |\[Errno )[^'\n])*"
_ARROW_PATH = _ARROW + r"'(?P<path>(?:(?!\. Detail: ).)+)'\. Detail: \[errno \d+\] "
_ARROW_ANY = r"\[Errno \d+\] (?:(?!\. Detail: |\[Errno ).)*\. Detail: \[errno \d+\] "
_FULL = r"(?:No space left on device|Disk quota exceeded|Disc quota exceeded)"
_DENIED = r"(?:Permission denied|Read-only file system)"


# Match known diagnostics at the presentation boundary. Keep original details
# in JSON reports and fall back to the original message for unknown versions.
_DIAGNOSTICS = (
    (r"Every column is skipped\. Keep at least one column", "everyColumnSkipped"),
    (r"Table name is too long$", "tableNameTooLong"),
    (
        r"Unknown column (?P<column>.+?) in the step columns, available (?P<columns>[\s\S]+)",
        "stepUnknown",
    ),
    (
        r"Duplicate column name (?P<column>[\s\S]+) in the step columns",
        "stepDuplicate",
    ),
    (
        r"Column (?P<column>.+?) must be calculated row by row\. Aggregates, windows, subqueries and unnest are not allowed",
        "stepRowByRow",
    ),
    (
        r"Column (?P<column>.+?) cannot use (?P<function>\w+)\(\) because it changes between runs",
        "stepVolatile",
    ),
    (
        r"Unknown column (?P<column>.+?) in take, available (?P<columns>[\s\S]+)",
        "stepTake",
    ),
    (
        r"Unknown column (?P<column>.+?) in the table columns, available (?P<columns>.+)",
        "unknownTableColumn",
    ),
    (
        r"Unknown column (?P<column>.+?) in keep, available (?P<columns>[\s\S]+)",
        "keepUnknown",
    ),
    (r"CSV line (?P<line>[\d,]+)", "csvLineOnly"),
    (
        r"Unknown (?:column|key) (?P<column>.+?), available (?P<columns>[\s\S]+)",
        "stepColumn",
    ),
    (
        r"Dedupe column (?P<column>.+) must hold single values",
        "stepNested",
    ),
    (
        r"Column (?P<column>.+) cannot be ordered",
        "stepOrder",
    ),
    (
        r"Cannot calculate with (?P<value>.+?)\. This operation only reaches "
        r"(?P<first>\S+) to (?P<last>\S+)",
        "stepRange",
    ),
    (
        r"Column (?P<column>.+?) is a join key, do not list it",
        "stepTakeKey",
    ),
    (
        r"Column (?P<column>.+?) cannot have both from and sql",
        "stepFromSql",
    ),
    (
        r"Expected columns or skip",
        "stepNothing",
    ),
    (
        r"Expected keep as \{latest: column\} or \{oldest: column\}",
        "stepKeep",
    ),
    (
        r"Unknown column (?P<column>.+) in (?P<option>partition|sort)",
        "unknownOptionColumn",
    ),
    (
        r"Duplicate column name (?P<column>.+) in the table columns",
        "duplicateTableColumn",
    ),
    (
        r"Cannot partition column (?P<column>.+) of type (?P<type>\S+) by (?P<kind>\w+)",
        "cannotPartition",
    ),
    (
        r"Cannot convert value in column (?P<column>.+?) to (?P<type>\S+), for example (?P<example>[\s\S]+?)\. An existing column keeps its type, so change the value in a SQL step or load into a new table with columns: (?P<advice>.+)",
        "cannotConvertFixed",
    ),
    (
        r"Cannot convert value in column (?P<column>.+?) to (?P<type>decimal\(\d+,\d+\)|[a-z]+), for example (?P<example>[\s\S]+)",
        "cannotConvert",
    ),
    (
        r"Cannot convert value in column (?P<column>.+?) to (?P<type>decimal\(\d+,\d+\)|[a-z]+)",
        "cannotConvertType",
    ),
    (r"Required column (?P<column>.+) has a NULL value", "requiredNull"),
    (
        r"Column (?P<column>.+?) is (?P<actual>\S+) in the table, not (?P<wanted>\S+)",
        "tableTypeDiffers",
    ),
    (
        r"(?:Upsert|Source) columns differ: missing \[\], new (?P<columns>.+)",
        "extraColumns",
    ),
    (
        r"(?:Upsert|Source) columns differ: missing (?P<columns>.+), new \[\]",
        "restoreColumns",
    ),
    (r"Missing value for (?P<field>.+)", "emptyField"),
    (r"Required column (?P<column>.+) is nullable", "nullableColumn"),
    (
        r"Unknown key (?P<key>.+?) in (?P<source>.+?) available (?P<columns>.+)",
        "availableKey",
    ),
    (
        r"Type mismatch for (?P<column>.+?) expected (?P<expected>.+?) incoming (?P<actual>[^;]+)",
        "typeRepair",
    ),
    (
        r"Column (?P<column>.+?) is (?P<expected>.+?) in the raw table and (?P<actual>[^;]+) in the source",
        "rawType",
    ),
    (
        r"(?:Upsert|Source) columns differ: missing (?P<missing>.*), new (?P<extra>.*)",
        "sourceDiff",
    ),
    (r"Tab in YAML on line (?P<line>\d+), column (?P<col>\d+)", "yamlTab"),
    (r"Invalid YAML on line (?P<line>\d+), column (?P<col>\d+)", "yamlProblem"),
    (r"Duplicate key: incoming (?P<keys>\[.*\])", "upsertBatch"),
    (
        r"Union input (?P<name>\w+) column (?P<column>.+?) has type .+, expected .+",
        "unionCast",
    ),
    (
        r"PyArrow table contains more columns: (?P<columns>.+)\. Update the schema first.*",
        "extraColumns",
    ),
    (_ARROW_PATH + _DENIED, "deniedPath"),
    (_ARROW_ANY + _DENIED, "deniedAnywhere"),
    (_ARROW_PATH + _FULL, "diskFull"),
    (_ARROW_ANY + _FULL, "diskFullAnywhere"),
    (
        r"\[Errno \d+\] (?:Permission denied|Read-only file system): (?P<path>.+)",
        "deniedPath",
    ),
    (
        r"\[Errno \d+\] (?:No space left on device|Disk quota exceeded|Disc quota exceeded)"
        r": (?P<quote>['\"])(?P<path>.+?)(?P=quote)",
        "diskFull",
    ),
    (
        r"\[Errno \d+\] (?:No space left on device|Disk quota exceeded|Disc quota exceeded)",
        "diskFullAnywhere",
    ),
    (
        r"\[Errno \d+\] Is a directory: (?P<quote>['\"])(?P<path>.+?)(?P=quote)",
        "isFolder",
    ),
    (
        r"Cannot read the folder (?P<path>.+)\. Check its permissions",
        "unreadableFolder",
    ),
    (r"Empty CSV file", "emptyCsv"),
    (r"Invalid step ID", "stepFormat"),
    (r"Table already exists", "existsHint"),
)


# The sentence for each reason why a run cannot be resumed. The editor has the
# same list in web/src/core/kinds.ts.
RESUME_REASONS = dict(
    different_file="resumeDifferent",
    newer_run="resumeNewer",
    source_changed="resumeSource",
    timezone_changed="resumeTimezone",
    upstream_changed="resumeUpstream",
    kept_data_missing="resumeMissing",
    expired="resumeExpired",
    not_kept="resumeSize",
)


def cannot_resume(words, reason):
    """Why a run cannot be resumed, saying once that it cannot."""
    said = words[RESUME_REASONS[reason]]
    # The sentence about a changed source says so itself.
    return said if reason == "source_changed" else f"{words['cannotResume']} {said}"


_SAFETY_KO = (
    (
        r"Held, nothing was loaded: (\S+) would get 0 rows, and usually gets ([\d,]+)",
        "보류했어요. {0}에 들어갈 행이 0행이라 적재하지 않았어요. 평소에는 {1}행이에요",
    ),
    (
        r"Held, nothing was loaded: (\S+) would get ([\d,]+) rows, and usually gets "
        r"([\d,]+)",
        "보류했어요. {0}에 들어갈 행이 {1}행뿐이라 적재하지 않았어요. 평소에는 {2}행이에요",
    ),
    (
        r"The rows of this held run were not kept\. Run again",
        "보류한 실행의 행을 보관하지 못했어요. 다시 실행해 주세요",
    ),
    (
        r"(\S+) was loaded since this run was held\. Run again",
        "보류한 뒤에 {0}이(가) 적재됐어요. 다시 실행해 주세요",
    ),
    (
        r"The job changed since this run was held\. Run again",
        "보류한 뒤에 작업이 바뀌었어요. 다시 실행해 주세요",
    ),
    (
        r"The data of this held run was too large to keep\. Run again",
        "보류한 실행의 데이터가 보관 한도보다 커서 보관하지 못했어요. 다시 실행해 주세요",
    ),
    (
        r"A source of this held run changed\. Run again",
        "보류한 뒤에 원본이 바뀌었어요. 다시 실행해 주세요",
    ),
    (r"No held run to load", "적재할 보류 실행이 없어요"),
    (
        r"((?:.+?: )?)expected true, false, or below: a number between 0 and 1 "
        r"and adding: true or false",
        "{0}true, false, 또는 0과 1 사이의 below와 true/false인 adding을 적어 주세요",
    ),
    (r"((?:.+?: )?)expected true or false", "{0}true나 false를 적어 주세요"),
    (
        r"--accept loads the held run as it was read\. It cannot be used with "
        r"--resume, --from-start, --date or --transform-only",
        "--accept는 보류한 실행을 읽은 그대로 적재해요. --resume, --from-start, "
        "--date, --transform-only와 함께 쓸 수 없어요",
    ),
    (r"warn_only must be true or false", "warn_only는 true나 false여야 해요"),
    (
        r"((?:.+?: )?)The file is one object which holds a list in (.+), written over "
        r"several lines, which is not read\. Write it on one line, or save the list "
        r"itself as the file",
        "{0}파일이 {1}에 목록을 담은 객체 하나인데 여러 줄로 쓰여 있어 읽지 않아요. "
        "한 줄로 쓰거나 목록만 파일로 저장해 주세요",
    ),
    (
        r"((?:.+?: )?)exists_in takes one column for each reference, not several together",
        "{0}exists_in에는 참조 하나에 열 하나만 적을 수 있어요. 여러 열을 함께 적을 수 없어요",
    ),
    (
        r"Table does not exist: (.+)",
        "{0} 테이블이 없어요. 이름을 확인하거나 먼저 작업을 실행하세요",
    ),
    (r"Refusing to overwrite (.+)", "이미 있는 {0}은(는) 덮어쓰지 않아요."),
    (r"Example already initialized", "이 폴더에는 이미 예제를 만들었어요."),
    (
        r"\$run_date cannot be given the time zone of column (.+) with certainty in "
        r"this step\. Write .+",
        "이 단계에서는 $run_date에 {0} 열의 시간대를 확실하게 적용할 수 없어요. "
        "{0} >= $run_date AND {0} < $run_date + INTERVAL '1 day' 또는 "
        "CAST({0} AS DATE) = $run_date로 쓰세요.",
    ),
    (
        r"(.+) needs run_date in the job\. Add run_date: \{days_ago: 1\} to use it",
        "{}을(를) 쓰려면 작업에 run_date가 필요해요. run_date: {{days_ago: 1}}을 추가하세요.",
    ),
    (
        r"Unknown time zone (.+)\. Use an IANA name such as Asia/Seoul",
        "알 수 없는 시간대예요: {}. Asia/Seoul 같은 IANA 이름을 사용하세요.",
    ),
    (
        r"retry accepts times and wait, such as \{times: 3, wait: 5m\}",
        "retry에는 times와 wait만 쓸 수 있어요. 예: {{times: 3, wait: 5m}}",
    ),
    (
        r"retry: times must be a whole number from 1 to 10",
        "retry의 times는 1부터 10까지의 정수여야 해요.",
    ),
    (
        r"retry: wait must be from 10s to 1h, such as 30s or 5m",
        "retry의 wait는 30s, 5m처럼 10초에서 1시간까지예요.",
    ),
    (
        r"Several days cannot be run with an append load\. Rows could be added twice",
        "여러 날 실행은 추가(append) 적재를 할 수 없어요. 두 번 쌓일 수 있어요.",
    ),
    (
        r"This job uses no run date, so it cannot be run over several days",
        "이 작업은 기준일자를 쓰지 않아서 여러 날로 실행할 수 없어요.",
    ),
    (
        r"The first day (.+) is after the last day (.+)",
        "첫 날 {0}이(가) 마지막 날 {1}보다 뒤예요.",
    ),
    (
        r"The last day (.+) is in the future\. Today is (.+)",
        "마지막 날 {0}은(는) 아직 오지 않은 날이에요. 오늘은 {1}이에요.",
    ),
    (
        r"A range takes at most 92 days, not (\d+)",
        "여러 날 실행은 한 번에 92일까지예요. {0}일을 골랐어요.",
    ),
    (
        r"(?:.+: )?several days are already being run",
        "이 작업은 여러 날 실행이 이미 진행 중이에요.",
    ),
    (
        r"The job changed while the range was running\. Run the range again",
        "여러 날을 실행하는 동안 작업이 바뀌었어요. 다시 실행해 주세요.",
    ),
    (
        r"Several days cannot be run: (.+) reads only changed rows, not the rows "
        r"of a day\. Run the job once, or remove incremental",
        "여러 날을 실행할 수 없어요. {0}은(는) 날짜의 행이 아니라 바뀐 행만 읽어요. "
        "작업을 한 번만 실행하거나 incremental을 지워 주세요.",
    ),
    (
        r"--from-start cannot be used with --resume\. A resumed run reads as it "
        r"first did\. Run without --resume",
        "--from-start는 --resume과 함께 쓸 수 없어요. 이어서 하는 실행은 처음 읽던 대로 "
        "읽어요. --resume을 빼고 실행해 주세요.",
    ),
    (r"--from and --to are written together", "--from과 --to는 함께 써요."),
    (r"--from cannot be used with (.+)", "--from은 {0}와 함께 쓸 수 없어요."),
    (
        r"run_date accepts days_ago and timezone",
        "run_date에는 days_ago와 timezone만 쓸 수 있어요.",
    ),
    (
        r"days_ago must be a whole number from 0 to 366",
        "days_ago는 0부터 366까지의 정수여야 해요.",
    ),
    (
        r"Bad run date (.+)\. Write it as YYYY-MM-DD",
        "기준일자 {}이(가) 올바르지 않아요. YYYY-MM-DD 형식으로 쓰세요.",
    ),
    (
        r"Bad date format in (.+)\. Use one like %Y%m%d",
        "{}의 날짜 형식이 올바르지 않아요. %Y%m%d처럼 쓰세요.",
    ),
    (
        r"The job has no run_date, so a date cannot be chosen(?:\. Add run_date: \{days_ago: 1\})?",
        "작업에 run_date가 없어 날짜를 고를 수 없어요. run_date: {{days_ago: 1}}을 추가하세요.",
    ),
    (
        r"mode: replace_from needs column",
        "mode: replace_from에는 column이 필요해요.",
    ),
    (
        r"column and max_back require replace_from",
        "column과 max_back은 mode: replace_from에서만 쓸 수 있어요.",
    ),
    (
        r"max_back must be a whole number, or a time such as 7d or 12h",
        "max_back은 정수이거나 7d, 12h 같은 기간이어야 해요.",
    ),
    (
        r"max_back must be a time such as 7d for this column",
        "이 열의 max_back은 7d 같은 기간이어야 해요.",
    ),
    (
        r"max_back must be a whole number for this column",
        "이 열의 max_back은 정수여야 해요.",
    ),
    (
        r"replace_from needs a Python collect step\. Use upsert",
        "replace_from은 Python 수집 단계 뒤에서만 쓸 수 있어요. upsert를 써 주세요.",
    ),
    (
        r"(.+): yield ReplaceFrom\(value\) before the rows, as the table uses replace_from",
        "{}: replace_from을 쓰는 테이블이라 행을 보내기 전에 ReplaceFrom(값)을 보내야 해요.",
    ),
    (
        r"(\d+) rows of (.+) are below ReplaceFrom\((.+)\) or have no (.+)\. Nothing was saved",
        "{1}의 행 {0}개가 ReplaceFrom({2})보다 앞이거나 {3} 값이 없어요. 아무것도 저장하지 않았어요.",
    ),
    (
        r"ReplaceFrom\((.+)\) lies further below the newest (.+) of (.+) \((.+)\) than max_back allows\. Nothing was saved\. If this is right, raise max_back",
        "ReplaceFrom({0})가 {2}의 가장 새 {1}({3})보다 max_back 한도 넘게 앞이에요. 아무것도 저장하지 않았어요. 맞다면 max_back을 늘려 주세요.",
    ),
    (
        r"ReplaceFrom\((.+)\) does not fit column (.+), which is (.+)\. Nothing was saved",
        "ReplaceFrom({})는 {} 열의 형식({})에 맞지 않아요. 아무것도 저장하지 않았어요.",
    ),
    (
        r"replace_from column (.+) does not reach the table",
        "replace_from의 column {}이(가) 테이블까지 오지 않아요.",
    ),
    (
        r"replace_from column (.+) is (.+), not a whole number, date or timestamp\. Nothing was saved",
        "replace_from의 column {}은(는) {}이에요. 정수, 날짜, 시각 열이어야 해요. 아무것도 저장하지 않았어요.",
    ),
    (
        r"The table has no replace_from column (.+)\. Nothing was saved",
        "테이블에 replace_from의 column {} 열이 없어요. 아무것도 저장하지 않았어요.",
    ),
    (
        r"A collect step gives a part of the data, so upsert cannot use replace_by or remove_missing here",
        "수집 단계는 데이터의 일부만 주므로 upsert에 replace_by나 remove_missing을 쓸 수 없어요.",
    ),
    (
        r"This catalog cannot save (\d+) tables together, so a stop between them would lose or double rows\. Use the local catalog or one which offers transactions/commit, or give each table a collect step of its own",
        "이 카탈로그는 테이블 {}개를 한 번에 저장할 수 없어요. 중간에 멈추면 행이 빠지거나 겹칠 수 있어 실행하지 않아요. 로컬 카탈로그나 transactions/commit을 지원하는 카탈로그를 쓰거나, 테이블마다 수집 단계를 나눠 주세요.",
    ),
    (
        r"The catalog refused to save (\d+) tables together \(403\)\. It asks for more rights than for one table: Polaris also needs TABLE_CREATE",
        "카탈로그가 테이블 {}개를 한 번에 저장하는 것을 거부했어요(403). 테이블 하나를 저장할 때보다 많은 권한이 필요해요. Polaris는 TABLE_CREATE 권한도 필요해요.",
    ),
    (
        r"The catalog saved only some of the tables which were to be saved together: (.+)\. Roll them back to the same run",
        "함께 저장해야 할 테이블 중 일부만 저장됐어요({}). 같은 실행으로 되돌려 주세요.",
    ),
    (
        r"The answer of the catalog was lost, and the tables do not show the run\. Nothing was seen to be saved\. Run again",
        "카탈로그의 응답을 받지 못했고 테이블에도 이번 실행이 없어요. 저장된 것이 보이지 않아요. 다시 실행해 주세요.",
    ),
    (
        r"Staged load has (\d+) rows, expected (\d+)",
        "저장 준비한 결과의 행 수가 {}개로, 예상한 {}개와 달라요. 아무것도 저장하지 않았어요.",
    ),
    (
        r"Table has been updated by another process: (.+)",
        "다른 작업이 {} 테이블을 먼저 바꿨어요. 다시 실행해 주세요.",
    ),
    (
        r"The catalog refused the commit \((\d+)\): (.*)",
        "카탈로그가 저장을 거부했어요({}): {}",
    ),
    (
        r"This run is already saved in some tables of the collect step and not in (.+)\. Nothing was saved\. Run again with a new run ID",
        "이 실행은 수집 단계의 일부 테이블에만 저장돼 있고 {}에는 없어요. 아무것도 저장하지 않았어요. 새 실행 ID로 다시 실행해 주세요.",
    ),
    (
        r"Since the last run of (.+) these changed: (.+)\. Run once with --new-tables from-start to build its tables anew from the source, or with --new-tables from-now to read on, which leaves rows out for good: each table gets none of those between the position it was read to and now \(table: position, - for a table without rows: (.+)\)\. For a renamed step also write --was NEW=OLD, and it reads on without a gap",
        "{0}의 지난 실행 이후 바뀐 것: {1}. 테이블을 원본에서 새로 만들려면 --new-tables from-start로, 이어서 읽으려면 --new-tables from-now로 한 번 실행해 주세요. from-now는 행이 영영 빠져요. 각 테이블은 읽어 둔 위치 뒤부터 지금까지의 행을 받지 않아요(테이블: 읽은 위치, 행이 없는 테이블은 -: {2}). 이름을 바꾼 단계라면 --was 새이름=옛이름도 적어 주세요. 그러면 빠지는 행 없이 이어 읽어요.",
    ),
    (
        r"(.+) was written by something else since the last collect\. Roll it back, collect into a new table, or run once with --new-tables from-start",
        "{}은(는) 마지막 수집 뒤에 다른 쪽에서 썼어요. 되돌리거나, 새 테이블에 수집하거나, --new-tables from-start로 한 번 실행해 주세요.",
    ),
    (
        r"(.+): from-start cannot build it, because the source gives several rows for one key and which is the newest is not known here\. Run with --new-tables from-now, or give one row for each key in collect\(\)",
        "{}: 원본이 한 키에 여러 행을 주고 여기서는 어느 것이 최신인지 알 수 없어서 from-start로 만들 수 없어요. --new-tables from-now로 실행하거나 collect()에서 키마다 한 행만 주세요.",
    ),
    (
        r"(.+): no position of (.+) is saved in its tables",
        "{}: 테이블에 {}의 위치가 없어요.",
    ),
    (
        r"(.+): nothing was read from the start, so no table was replaced",
        "{}: 처음부터 읽은 행이 없어서 어떤 테이블도 바꾸지 않았어요.",
    ),
    (
        r"(.+): replace_from replaces what one collect step read again, so no other rows can be united into it\. Use upsert, or remove the union",
        "{}: replace_from은 수집 단계 하나가 다시 읽은 범위를 바꿔요. 다른 행을 union으로 합칠 수 없어요. upsert를 쓰거나 union을 지워 주세요.",
    ),
    (
        r"date_column needs a table\. In a query, use \$run_date",
        "date_column은 table과 함께 써요. query에서는 $run_date를 사용하세요.",
    ),
    (
        r"Expected a moment with a time zone",
        "시각에는 시간대가 있어야 해요.",
    ),
    (
        r"Expected the beginnings of seven days",
        "7일의 시작 시각이 필요해요.",
    ),
    (
        r"Expected a day of the week",
        "그 주 안의 날짜를 골라 주세요.",
    ),
    (
        r"Expected a column name for date_column",
        "date_column에 열 이름을 입력하세요.",
    ),
    (
        r"date_column requires replace_date",
        "date_column은 mode: replace_date에서만 쓸 수 있어요.",
    ),
    (
        r"No incoming rows for ([0-9-]+)\. Nothing was replaced",
        "{} 날짜로 들어오는 행이 없어요. 아무것도 바꾸지 않았어요.",
    ),
    (
        r"([0-9,]+) incoming rows have no (.+)\. Nothing was replaced",
        "들어오는 행 중 {}개에 {} 값이 없어요. 아무것도 바꾸지 않았어요.",
    ),
    (
        r"([0-9,]+) incoming rows are not on ([0-9-]+), for example (.+)\. Nothing was replaced",
        "들어오는 행 중 {}개가 {} 날짜가 아니에요. 예: {}. 아무것도 바꾸지 않았어요.",
    ),
    (
        r"([0-9,]+) incoming rows are not on ([0-9-]+)\. Nothing was replaced",
        "들어오는 행 중 {}개가 {} 날짜가 아니에요. 아무것도 바꾸지 않았어요.",
    ),
    (
        r"Unknown date_column (.+), available (.+)",
        "date_column {} 열이 없어요. 사용할 수 있는 열: {}",
    ),
    (
        r"date_column (.+) is (.+) in the table, not a date or timestamp\. Nothing was replaced",
        "테이블의 date_column {} 열은 {}이고 날짜나 시각이 아니에요. 아무것도 바꾸지 않았어요.",
    ),
    (
        r"date_column (.+) is (.+), not a date or timestamp\. Nothing was replaced",
        "date_column {} 열은 {}이고 날짜나 시각이 아니에요. 아무것도 바꾸지 않았어요.",
    ),
    (
        r"date_column (.+) is not a date or timestamp column",
        "date_column {} 열은 날짜나 시각 열이 아니에요.",
    ),
    (
        r"The table has no date_column (.+)\. Nothing was replaced",
        "테이블에 date_column {} 열이 없어요. 아무것도 바꾸지 않았어요.",
    ),
    (
        r"The table has no date_column (.+)",
        "테이블에 date_column {} 열이 없어요.",
    ),
    (
        r"only_new cannot feed a replace_date target",
        "only_new 입력은 replace_date 대상에 연결할 수 없어요.",
    ),
    (
        r"This run used run date (.+)\. Resume it without another date",
        "이 실행의 기준일자: {}. 다른 날짜 없이 이어서 실행하세요.",
    ),
    (
        r"The job gained run_date after this run\. Start a new run",
        "이 실행 뒤에 작업에 run_date가 추가됐어요. 새로 실행하세요.",
    ),
    (
        r"Run ID (.+) used run date (.+), not (.+)\. Use a new run ID for another date",
        "실행 ID {}의 기준일자는 {}이고 {}이(가) 아니에요. 다른 날짜는 새 실행 ID로 실행하세요.",
    ),
    (
        r"(.+) holds run date (.+), not (.+)\. Run the full job\.",
        "{}에는 기준일자 {}의 데이터가 있고 {}이(가) 아니에요. 전체 작업을 실행하세요.",
    ),
    (
        r"(.+) belongs to another source\. Choose a different save_raw table for this source\.",
        "{}은 다른 입력에서 사용하는 테이블이에요. 이 입력의 save_raw에 다른 테이블 이름을 지정하세요.",
    ),
    (
        r"(.*)JSON input has no columns\. Add a named field to at least one object",
        "{}JSON 입력에 열이 없어요. 객체 하나 이상에 이름이 있는 필드를 추가하세요.",
    ),
    (
        r"(.*)Input has no columns\. Include at least one named field",
        "{}입력에 열이 없어요. 이름이 있는 필드를 하나 이상 추가하세요.",
    ),
    (
        r"Table (.+) has no columns\. Include at least one named field",
        "{} 테이블에 열이 없어요. 이름이 있는 필드를 하나 이상 추가하세요.",
    ),
    (
        r"Table (.+) is stored outside the project\. Run export and reload into a new table",
        "{} 테이블이 프로젝트 밖에 저장되어 있어요. export로 내보낸 뒤 새 테이블에 다시 적재하세요.",
    ),
    (
        r"Invalid CSV quote on line ([\d,]+)\. Close the field and double embedded quotes",
        "{}행의 CSV 따옴표가 잘못됐어요. 필드를 닫고 내용에 있는 따옴표는 두 번 쓰세요.",
    ),
    (
        r"Empty CSV header at column ([\d,]+)\. Give the column a name",
        "CSV의 {}번째 열 이름이 비어 있어요. 열 이름을 입력하세요.",
    ),
    (
        r"CSV header only\. Add rows or set types: for (.+)",
        "CSV에 헤더만 있어요. 데이터 행을 추가하거나 {} 열의 형식을 types에 지정하세요.",
    ),
    (
        r"Table name (.+) is too long\. Use a shorter namespace and table name \(255 UTF-8 bytes each\)",
        "{} 이름이 너무 길어요. 네임스페이스와 테이블 이름의 길이를 각각 UTF-8 255바이트 이하로 줄이세요.",
    ),
    (
        r"Null key in (?:incoming|existing) column (.+?)(?: \(None\))?\. Supply a value for every key",
        "{} 열의 키가 비어 있어요. 모든 키에 값을 입력하세요.",
    ),
    (
        r"Column (.+) mixes text and numbers\. Quote text such as '1' or use an explicit CAST",
        "{} 열에 텍스트와 숫자가 섞였어요. 텍스트는 '1'처럼 따옴표로 감싸거나 CAST로 형식을 지정하세요.",
    ),
    (
        r"Numeric overflow risk in a join condition on column (.+)\. Put this condition in WHERE instead of ON, where each row is checked",
        "{} 열을 쓰는 조인 조건이 정수 범위를 벗어날 수 있어요. 이 조건을 ON에서 WHERE로 옮기면 행마다 확인해요.",
    ),
    (
        r"Numeric overflow risk in column (.+)\. Use CAST\((.+) AS DECIMAL\(38,0\)\) before integer arithmetic or reduce the range",
        "{} 열의 값이 너무 커질 수 있어요. CAST({} AS DECIMAL(38,0))로 바꿔 계산해 보세요.",
    ),
    (
        r"Integer overflow in column (.+?): (.+) does not fit a (\d+)-bit integer\. Try CAST\((.+) AS DECIMAL\(38,0\)\)",
        "{} 열의 값이 너무 커서 멈췄어요. {} 계산 결과는 {}비트 정수에 담을 수 없어요. CAST({} AS DECIMAL(38,0))로 바꿔 계산해 보세요.",
    ),
    (
        r"Column (.+) has timestamps finer than a microsecond\. Set types: text or reduce the precision",
        "{} 열에 마이크로초보다 정밀한 시각이 있어요. types에 text를 지정하거나 정밀도를 낮추세요.",
    ),
    (
        r"Column (.+) exceeds decimal range\. Use types: text or reduce the precision to 38 digits",
        "{} 열이 소수 범위를 벗어나요. types에 text를 지정하거나 38자리 이내로 줄이세요.",
    ),
    (
        r"Column (.+) loses precision as float\. Set types: decimal or text",
        "{} 열을 실수로 읽으면 정밀도가 손실돼요. types에 decimal 또는 text를 지정하세요.",
    ),
    (
        r"No type for column (.+): it has no value in any row, so a new table cannot know its type\. Set types: \{.+: text\} for a CSV file or a type under columns:, or skip the column",
        "{0} 열에는 값이 하나도 없어서 새 테이블의 타입을 알 수 없어요. CSV 파일은 types: {{{0}: text}}를, 아니면 columns: 아래에 타입을 지정하거나 그 열을 빼 주세요.",
    ),
    (
        r"Column (.+) contains identifiers\. Set types: .+",
        "{} 열에 식별자가 있어요. types에 text를 지정하세요.",
    ),
    (
        r"Column (.+) mixes numbers and other JSON types\. Use one type",
        "{} 열에 숫자와 다른 JSON 형식이 섞였어요. 한 가지 형식을 사용하세요.",
    ),
    (
        r"Type mismatch for (.+): the target is an integer\. To preserve text or leading zeros, use a new table with .+ as text",
        "{} 열의 대상 형식은 정수예요. 텍스트나 앞자리 0을 보존하려면 이 열이 텍스트인 새 테이블을 사용하세요.",
    ),
)


# Counts and positions inside diagnostics. Errors are raised and stored with
# plain digits; separators are added only where a person reads them.
_COUNTS = re.compile(
    r"(?<=CSV line )\d+|(?<=CSV quote on line )\d+|(?<=CSV row )\d+"
    r"|(?<= has )\d+(?= fields instead of )|(?<= fields instead of )\d+"
    r"|(?<=CSV header at column )\d+|(?<= at row )\d+|(?<= at byte )\d+"
    r"|(?<=Expected at least )\d+(?= rows)|(?<= rows, found )\d+"
    r"|(?<=Expected at least one row, found )\d+"
    r"|(?<= has )\d+(?= rows, expected )|(?<= rows, expected )\d+"
    r"|(?<=expected )\d+(?= staged rows)|(?<= staged rows, got )\d+"
)


# Why a job which follows another did not run.
SKIPPED = dict(
    removed="skippedRemoved",
    cancelled="skippedCancelled",
    not_reached="skippedAfter",
)


def number(value):
    """Thousands separators for a computed number; every digit is kept."""
    if isinstance(value, str) and (
        match := re.fullmatch(r"(-?\d+)(\.\d+)?", value)
    ):
        return f"{int(match[1]):,}{match[2] or ''}"
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        return format(value, ",f" if isinstance(value, Decimal) else ",")
    return cell(value)


def _new_columns(message, sentences, said):
    """The refusals of ``new_columns: add``, which may follow a file's name."""
    for key in ("newRenamed", "newAlike", "newText", "newRenamedKept",
                "newAlikeKept", "newTextKept",
                "newPartition", "newPartitionKept"):
        pattern = re.escape(sentences[key])
        pattern = re.sub(r"\\\{(\w+)\\\}", r"(?P<\1>.*?)", pattern)
        found = re.fullmatch(r"(?P<_file>.+?: )??" + pattern, message, re.S)
        if not found:
            continue
        names = found.groupdict()
        file = names.pop("_file") or ""
        for kind in ("Whole", "Decimal", "Bool", "Date", "Time", "Stamp"):
            if names.get("kind") == sentences["newKind" + kind]:
                names["kind"] = said["newKind" + kind]
        if example := names.get("example"):
            value = example.removeprefix(sentences["newExample"].format(value=""))
            names["example"] = said["newExample"].format(value=value)
        return file + said[key].format(**names)


def _python_error(message, lang):
    """An error in the user's own code. Its words stay as Python said them."""
    # Said already, and then translated once more on its way to the screen.
    if lang == "ko" and re.search(
        r"\.py(?: \d+번째 줄)?에서 Python 오류: |\.py \d+번째 줄 문법 오류: ", message
    ):
        return message
    found = re.fullmatch(
        r"(?:(?:transform\.)?([\w-]+)(?: \(line \d+\))?: )?"
        r"Python error in (.+?)(?: line (\d+))?: (.*)\. Inputs: (.*)",
        message,
        re.S,
    )
    if not found:
        return None
    step, file, line, what, inputs = found.groups()
    t = strings(lang)
    if what == "the code called exit()":
        what = t["pyExit"]
    given = re.sub(
        r"(\S+) \((\d+) rows, (\d+) columns\)",
        lambda m: t["pyInput"].format(name=m[1], rows=m[2], columns=m[3]),
        inputs,
    )
    if lang == "ko":
        place = f"{file} {line}번째 줄" if line else file
    else:
        place = f"{file} line {line}" if line else file
    said = t["pyError"].format(place=place, what=what, inputs=given)
    return f"{step}: {said}" if step else said


def _names(value):
    """A list of names as Python writes it, as the names alone."""
    try:
        found = ast.literal_eval(value)
    except (SyntaxError, ValueError):
        return value
    return ", ".join(map(str, found)) if isinstance(found, list) else value


# What stops the start of a server with sign-in comes as an English sentence.
# These are labels too, so a message is one of them only as a whole.
_AT_START = (
    "urlAndPublish",
    "noSignInNeedsPublish",
    "hostNeedsUrl",
    "needsSignIn",
    "badUrl",
    "urlNotHttps",
    "firstPasswordFile",
    "firstPasswordNeeded",
    "passwordShort",
    "passwordLong",
    "passwordDocumented",
    "recordDays",
)


def translate_error(message, lang, names=None):
    from .database import localized_failure
    from .run_date import ZONE_CHANGED
    from .privacy import diagnostic

    message = diagnostic(message)
    # A step which was stopped is said already: no advice about the data goes before it.
    if not message or message == strings(lang)["runStoppedStep"]:
        return message
    for key in _AT_START:
        if message == strings("en")[key]:
            return strings(lang)[key]
    message = _COUNTS.sub(lambda m: f"{int(m[0]):,}", message)
    if lang == "ko":
        for pattern, translation in _SAFETY_KO:
            if match := re.fullmatch(pattern, message):
                return translation.format(*match.groups())
        job, sep, detail = message.partition(": ")
        if sep and re.fullmatch(r"[\w-]+", job):
            for pattern, translation in _SAFETY_KO:
                if match := re.fullmatch(pattern, detail):
                    return f"{job}: {translation.format(*match.groups())}"
    if localized := localized_failure(message, lang):
        return localized
    if said := _python_error(message, lang):
        return said
    from .calculation import errors

    engine = errors()
    en = strings("en")
    sentences = raised("en")
    t = strings(lang)
    if match := re.fullmatch(
        rf"(Column|Group) (.+?): ((?:{engine.wrapped})[\s\S]*)",
        message,
    ):
        where = t["stepAt" + match[1]].format(name=match[2])
        return f"{where}: {translate_error(match[3], lang)}"
    if found := re.fullmatch(
        re.escape(sentences["noneReadable"])
        .replace(r"\{name\}", "(.+?)")
        .replace(r"\{reason\}", "(.+)"),
        message,
    ):
        return raised(lang)["noneReadable"].format(
            name=found[1],
            # A value without a word in it is nothing to translate.
            reason=translate_error(found[2], lang)
            if re.search("[A-Za-z]{2}", found[2])
            else found[2],
        )
    if message == "Interrupted":
        return t["interruptedReason"]
    if message == en["careTaken"]:
        return t["careTaken"]
    gone = re.escape(en["careRawGone"]).replace(r"\{table\}", "(.+?)")
    if match := re.fullmatch(r"([\w.-]+: )??" + gone, message):
        return (match[1] or "") + t["careRawGone"].format(table=match[2])
    if said := _new_columns(message, en, t):
        return said
    # A sentence added to another one.
    for added in ("rawAsItIs", "rawKeepsColumns"):
        if message.endswith(en[added]):
            first = message.removesuffix(en[added])
            return translate_error(first, lang, names) + t[added]
    # What a send which failed had put into the folder already.
    left = re.escape(sentences["changesJoinLeft"]).replace(r"\{files\}", "(.+)")
    if match := re.fullmatch(r"([\s\S]+?) " + left, message):
        first = translate_error(match[1], lang, names)
        return f"{first} {t['changesJoinLeft'].format(files=match[2])}"
    if message in RESUME_REASONS:
        return t[RESUME_REASONS[message]]
    if message == ZONE_CHANGED:
        return t["resumeTimezone"]
    if match := re.fullmatch(
        r"File changed while reading: (.+)\. Run again\.", message, re.S
    ):
        return f"{t['readChanged']} · {match[1]} · {t['readRetry']}"
    for key, pattern in sentences.items():
        if key.startswith("conn"):
            if pattern == message:
                return t[key]
            for field in ("variable", "extra", "type"):
                marker = "{" + field + "}"
                if marker in pattern:
                    prefix, _, suffix = pattern.partition(marker)
                    if message.startswith(prefix) and message.endswith(suffix):
                        return t[key].replace(
                            marker, message[len(prefix) : len(message) - len(suffix)]
                        )
    if match := re.fullmatch(r"(.+) \(Raw tables saved: (.+)\)", message, re.S):
        return (
            translate_error(match[1], lang)
            + " ("
            + t["rawKept"].format(tables=match[2])
            + ")"
        )
    if message == en["memParse"]:
        return t["memParse"]
    if match := re.fullmatch(
        r"Memory limit must be positive and at most (\d+) bytes", message
    ):
        return t["memTotal"].format(total=f"{int(match[1]) / 1e9:,.2f} GB")
    pattern = r"Memory limit (\d+) bytes reached (outside a job )?at (.+)"
    if match := re.fullmatch(pattern, message):
        rest, advice = match[3], ""
        for key in ("memBusy", "memRaiseRun", "memRaiseJob", "memRaiseShared"):
            sentence = r"(.*)\. " + re.escape(en[key]).replace(r"\{size\}", r"(\d+GB)")
            if found := re.fullmatch(sentence, rest):
                rest = found[1]
                advice = " " + t[key].format(size=found[2] if found.lastindex > 1 else "")
        step, _, tables = rest.partition(". Already published ")
        said = t["memLimit"].format(
            limit=f"{int(match[1]) / 1e9:,.9f}".rstrip("0").rstrip(".") + " GB",
            step=step,
        )
        if match[2]:  # A search or an eval publishes nothing to speak of.
            return said + advice
        detail = (
            t["memPublished"].format(tables=tables) if tables else t["memUnpublished"]
        )
        return said + " " + detail + advice
    for key in ("csvWidth", "csvQuotes"):
        pattern = re.sub(r"{(\w+)}", r"(?P<\1>[0-9,]+)", en[key].replace(".", r"\."))
        if match := re.fullmatch(pattern, message):
            return t[key].format(**match.groupdict())
    for pattern, key in (*engine.diagnostics, *_DIAGNOSTICS):
        if match := re.fullmatch(pattern, message):
            values = match.groupdict()
            if key in ("extraColumns", "restoreColumns", "sourceDiff"):
                values = {name: _names(value) for name, value in values.items()}
            if key == "availableKey" and values["source"] in ("incoming", "existing"):
                values["source"] = t[
                    "table" if values["source"] == "existing" else "incoming"
                ]
            return t[key].format(**values)
    if "; " in message:
        return "; ".join(
            translate_error(part, lang, names) for part in message.split("; ")
        )
    if match := re.fullmatch(
        r"(?:(.+?): )?(unique|not_null|values|range|exists_in) failed: (.+)", message
    ):
        place, rule, column = match.groups()
        text = t["badRule"].format(rule=t[rule], column=column)
        if not place:
            return text
        if step := re.fullmatch(
            r"(?:serve\.)?(.+?)(?: \(line \d+\))?(?:\.check)?", place
        ):
            place = (names or {}).get(step[1], step[1])
        return f"{place}: {text}"
    prefix, sep, detail = message.partition(": ")
    place = re.fullmatch(
        r"(collect|transform|serve)\.(.+?)(?: \(line \d+\))?(?:\.check)?", prefix
    )
    if sep and place:
        band, key = place.groups()
        if band == "serve":
            detail = re.sub(
                r"^(?:publish(?:_\d+)?: )?(?:verify(?:_\d+)?: )?", "", detail
            )
        detail = detail.removeprefix(key + ": ")
        return f"{(names or {}).get(key, key)}: " + translate_error(detail, lang)
    # A sentence which begins with a value would take the step in front into it.
    if sep and re.fullmatch(r"\w+", prefix) and detail in sentences.values():
        return f"{(names or {}).get(prefix, prefix)}: " + translate_error(detail, lang)
    # Of two sentences which match, the one with more words of its own wins,
    # wherever the two stand.
    found = []
    for key, sentence in sentences.items():
        hint = t.get(key + "Hint")
        if lang == "en" and not hint:
            continue
        parts = re.split(r"(\{\w+\})", sentence)
        # A value said twice refers back to the first place.
        pattern = "".join(
            (f"(?P={v[1:-1]})" if v in parts[:i] else f"(?P<{v[1:-1]}>.+?)")
            if v.startswith("{")
            else re.escape(v)
            for i, v in enumerate(parts)
        )
        # Excel puts line breaks into the names of columns.
        flags = re.S if key in ("headerMissing", "headerNone") else 0
        if match := re.fullmatch(pattern, message, flags):
            found.append((len("".join(parts[::2])), key, match, hint))
    if found:
        _, key, match, hint = max(found, key=lambda item: item[0])
        values = match.groupdict()
        if key == "searchFailed" and values["top"] == "1" and lang == "ko":
            key = "searchFailedFirst"
        text = t[key].format(**values)
        return f"{text} · {hint}" if hint else text
    if sep and ("/" in prefix or "\\" in prefix):
        text = translate_error(detail, lang)
        # The sentence may name the file itself.
        return text if prefix in text else prefix + ": " + text
    # A step, a job, a table or a file name. Words with spaces are a sentence.
    if sep and re.fullmatch(
        r"(?:[\w.-]+(?:, [\w.-]+)*|.+\.\w+)(?: ?\(line \d+\)(?:\.check)?)?", prefix
    ):
        return prefix + ": " + translate_error(detail, lang)
    if lang == "en":
        return message
    # History keeps only a category, so a reopened job has nothing longer to say.
    name = message.title().replace(" ", "")
    if reason := t.get("listReason" + name) or t.get("notifyReason" + name):
        return reason.rstrip(".") + "."
    # A text which is Korean already, such as one another part has formatted.
    if re.search(r"[가-힣][.?]?( |$)", message) and re.search(r"(요|다)\.", message):
        return message
    if "No such file" in message or "FileNotFound" in message:
        return t["badFile"] + " · " + message
    if "SQL" in message or engine.name in message:
        return t["badSQL"] + " · " + message
    return t["badData"] + " · " + message


def size_text(value):
    for scale, unit in ((10**12, "TB"), (10**9, "GB"), (10**6, "MB"), (10**3, "KB")):
        if value >= scale:
            return f"{value / scale:,.1f} {unit}"
    return f"{value:,} B"


def scheduled_marks(run, t):
    """What a line of history says of a scheduled run."""
    found = []
    if due := run.get("scheduled"):
        clock = datetime.fromisoformat(due).astimezone().strftime("%H:%M")
        found.append(t["historyScheduled"].format(time=clock))
    if run.get("late"):
        found.append(t["historyLate"])
    if run.get("filled"):
        found.append(t["historyFilled"])
    if (quiet := run.get("quiet")) and quiet["runs"] > 1:
        first, last = (
            datetime.fromisoformat(quiet[k]).astimezone().strftime("%H:%M")
            for k in ("first", "last")
        )
        found.append(
            t["historyQuiet"].format(count=quiet["runs"], first=first, last=last)
        )
    return found


def format_time(value, lang):
    if not value:
        return "—"
    dt = datetime.fromisoformat(value).astimezone()
    return dt.strftime("%Y. %m. %d. %H:%M:%S" if lang == "ko" else "%b %d, %Y %H:%M:%S")


def sample_value(row, key):
    if key == "vector" and "vector_dimension" in row:
        return f"[{row['vector_dimension']}]"
    return compact(row.get(key, "—"))


def compact(value):
    return int(value) if isinstance(value, float) and value.is_integer() else value


def written_out(value):
    """A decimal with its zeros, never as 1.00E-8."""
    return format(value, "f") if isinstance(value, Decimal) else str(value)


def cell(value):
    if isinstance(value, (list, tuple, dict)):
        return json.dumps(value, ensure_ascii=False, default=written_out)
    if value is None:
        return "null"
    return " ".join(written_out(value).splitlines()).expandtabs()


def width(text):
    """How many terminal cells a text takes, two for a Korean syllable."""
    return sum(
        0
        if unicodedata.combining(ch)
        else 2
        if unicodedata.east_asian_width(ch) in "WF"
        else 1
        for ch in text
    )


def wrapped(text, indent, columns=80):
    """Lines of a text which fit a terminal, broken at spaces where there are any."""
    room = columns - len(indent)
    for paragraph in text.splitlines():
        line = ""
        # A control character of a document must not drive the terminal.
        paragraph = "".join(
            " " if unicodedata.category(ch) == "Cc" else ch
            for ch in paragraph.expandtabs()
        )
        for word in re.split("( +)", paragraph.rstrip()):
            if width(line + word) <= room:
                line += word
                continue
            if line.strip():
                yield indent + line.rstrip()
                line, word = "", word.lstrip()
            for ch in word:
                if width(line + ch) > room:
                    yield indent + line
                    line = ""
                line += ch
        yield (indent + line).rstrip()


def show_answer(data, t):
    from .answers import plain
    from .retrieval import source

    read = data.get("read", len(data["pieces"]))
    short = read < len(data["pieces"])
    if short:
        print(t["answerRead"].format(read=read, n=len(data["pieces"])))
    if not data["found"]:
        print(t["answerNone" if data["pieces"] else "answerNoPieces"])
        return
    for line in wrapped(plain(data["answer"]), ""):
        print(line)
    if not data["used"]:
        print(t["answerUnsourced"])
    print()
    print(t["answerSources"])
    for number in data["used"] or range(1, read + 1):
        head = f"[{number}] "
        place = source(data["pieces"][number - 1], t) or "—"
        for i, line in enumerate(wrapped(place, " " * len(head))):
            print(head + line.lstrip() if not i else line)


def aligned(emit, headings, rows, right=()):
    """Pad by terminal cells, including double-width Korean text."""

    lines = [list(map(cell, row)) for row in [headings, *rows]]
    widths = [max(map(width, col)) for col in zip(*lines, strict=True)]
    lines.insert(1, ["─" * n for n in widths])
    for line in lines:
        padded = (
            " " * (n - width(v)) + v if i in right else v + " " * (n - width(v))
            for i, (v, n) in enumerate(zip(line, widths))
        )
        emit("  ".join(padded).rstrip())


def step_names(steps):
    """What the job calls each table step and its check, by step key.

    Nobody wrote "publish_2" or "verify" into a job. A record of 0.1.0 does not
    say which table a check guards, but the step after the check loads it.
    """
    names = {k: s["table"] for k, s in steps.items() if s.get("table")}
    keys = list(steps)
    for i, key in enumerate(keys):
        step = steps[key]
        if table := step.get("check_of"):
            names[key] = table + ".check"
        elif (
            re.fullmatch(r"verify(_\d+)?", key)
            and step.get("checks")
            and i + 1 < len(keys)
            and steps[keys[i + 1]].get("table")
        ):
            names[key] = steps[keys[i + 1]]["table"] + ".check"
    return names


def show_eval(data, t):
    """The two numbers, then the questions behind them."""

    def said(text, indent):
        for line in wrapped(text, indent):
            print(line)

    def names(documents):
        return ", ".join(cell(d) for d in documents) or t["evalNothing"]

    def place(value):
        return t["evalAbsent"] if value is None else t["evalAt"].format(place=f"{value:,}")

    top, against = data["top"], data.get("against")
    said(t["evalQuestions"].format(**data), "")
    for key, field in (("evalFirst", "first"), ("evalWithin", "within")):
        values = dict(top=top, questions=data["questions"])
        if key == "evalWithin" and top == 1:
            key += "First"
        if against:
            line = t[key + "Both"].format(
                **values, before=against[field], now=data[field]
            )
        else:
            line = t[key].format(
                **values, found=data[field]
            )
        said(line, "")
    missed = [r for r in data["results"] if r["place"] is None or r["place"] > top]
    if missed:
        print()
        said(t["evalMissedFirst" if top == 1 else "evalMissed"].format(top=top), "")
    for r in missed:
        said(r["question"], "  ")
        expected = t["evalExpected"].format(documents=names(r["documents"]))
        if r["missing"]:
            expected += " · " + t["evalGone"]
        elif r["place"] is not None:
            expected += " · " + t["evalPlace"].format(place=f"{r['place']:,}")
        said(expected, "    ")
        said(t["evalFound"].format(documents=names(r["found"])), "    ")
    if not against:
        return
    if not (against["better"] or against["worse"]):
        print()
        said(t["evalSame"], "")
    for key, field in (("evalBetter", "better"), ("evalWorse", "worse")):
        if against[field]:
            print()
            said(t[key], "")
        for r in against[field]:
            said(r["question"], "  ")
            expected = t["evalExpected"].format(documents=names(r["documents"]))
            moved = t["evalMoved"].format(
                before=place(r["before"]), now=place(r["place"])
            )
            said(f"{expected} · {moved}", "    ")


def new_column_lines(step, t):
    """What a preview says of the columns ``new_columns: add`` will change."""
    words = dict(
        int="typeInt", long="typeLong", float="typeDecimal", double="typeDecimal",
        string="typeText", date="typeDate", timestamp="typeTime",
        timestamptz="typeTime", boolean="typeBool",
    )

    def said(kind):
        return t[words[kind]] if kind in words else kind

    lines = []
    if added := step.get("new_columns"):
        columns = ", ".join(f"{c['name']} ({said(c['type'])})" for c in added)
        line = t["ncNew" if len(added) == 1 else "ncNewMany"].format(columns=columns)
        if rows := step.get("empty_rows"):
            key = "ncEarlierOne" if rows == 1 else "ncEarlier"
            line += "; " + t[key].format(rows=f"{rows:,}")
        lines.append(line)
    for c in step.get("widened_columns", ()) if "new_table" in step else ():
        lines.append(
            t["ncWidened"].format(
                column=c["column"], before=said(c["before"]), after=said(c["after"])
            )
        )
    if (empty := step.get("empty_columns")) and "new_table" in step:
        lines.append(t["emptyColumnsAhead"].format(columns=", ".join(empty)))
    return lines


def with_subject(name, lang):
    """A name as the subject of a sentence: Korean marks it by its last sound."""
    if lang != "ko":
        return name
    last = name[-1:]
    if "가" <= last <= "힣":
        return name + ("이" if (ord(last) - ord("가")) % 28 else "가")
    return name + "이(가)"


def stopped_said(run, lang):
    """What is said of a run which somebody stopped."""
    t = strings(lang)
    if tables := run.get("stopped_loaded"):
        return t["runStoppedAfter"].format(tables=", ".join(tables))
    return t["runStoppedNone"]


def held_because(name, lang, held=False):
    """Why a job which follows ``name`` did not run: that one failed, or with
    ``held`` its run was held back."""
    if held:
        return strings(lang)["heldWaits"].format(job=with_subject(name, lang))
    return strings(lang)["heldBecause"].format(job=with_subject(name, lang))


def display(data, cmd, lang):
    t = strings(lang)

    def label(k):
        key = {"no_new_files": "noNewFiles", "partial": "partialRun"}.get(k, k)
        return t.get(key, k)

    def memory_summary(row):
        report = row.get("memory")
        if not report:
            return ""
        parts = [
            f"{t[key]} {size_text(report[field])}"
            for key, field in (
                ("historyPeakRSS", "peak_bytes"),
                ("historyRSSLimit", "limit_bytes"),
            )
            if report.get(field) is not None
        ]
        if step := report.get("peak_step"):
            # A history row which holds no steps brings the name with it.
            name = report.get("peak_name") or step_names(row.get("steps", {})).get(
                step, step
            )
            parts.append(f"{t['historyPeakStep']} {name}")
        return " · ".join(parts)

    if cmd == "init":
        print(t["initDone"])
        return
    if cmd == "reembed":
        key = "reembedDone" if data["done"] else "reembedPlan"
        if data["former"] == data["model"]:
            key = "reembedSame"
        print(t[key].format(**data))
        return
    if cmd == "search":
        from .retrieval import source

        for nth, row in enumerate(data, 1):
            if nth > 1:
                print()
            head = f"{nth}. "
            indent = " " * len(head)
            first = True
            named = source(row, t) or "—"
            if places := row.get("places"):
                named += " · " + t["searchMeaning"].format(place=places["meaning"])
                if places["words"]:
                    named += " · " + t["searchWords"].format(place=places["words"])
            for line in wrapped(named, indent):
                print(head + line[len(indent) :] if first else line)
                first = False
            for line in wrapped((row["text"] or "").strip(), indent):
                print(line)
        return
    if cmd == "ask":
        show_answer(data, t)
        return
    if cmd == "eval":
        show_eval(data, t)
        return
    if cmd == "notify":
        print(t["notifySent"])
        return
    if cmd == "test-connection":
        print(t["dbSuccess"])
        return
    if cmd == "apply":
        print(t["unchangedJob" if data == "unchanged" else data])
        return
    if cmd == "delete":
        print(t["deleteDone"].format(job=data))
        return
    if cmd == "list":
        # Only where some job has a record, so that else nothing changes.
        numbered = any("version" in j for j in data)
        print(
            t["jobId"],
            t["jobName"],
            t["status"],
            t["time"],
            t["duration"],
            t["nextJobs"],
            t["memoryPeak"],
            t["fileStatus"],
            *([t["versionColumn"]] if numbered else []),
            sep="\t",
        )
        for j in data:
            r = j["last"] or {}
            state = label(r.get("status", "never"))
            if blocked := r.get("blocked_by"):
                state += " (" + held_because(blocked["name"], lang, blocked.get("held")) + ")"
            print(
                j["id"],
                j["name"],
                state,
                format_time(r.get("started"), lang),
                f"{r['duration']:,.3f}" + t["sec"] if "duration" in r else "—",
                ", ".join(j["next"]),
                size_text(r["memory"]["peak_bytes"])
                if (r.get("memory") or {}).get("peak_bytes") is not None
                else "",
                t["changed"] if j["changed"] else "",
                *([f"v{j['version']}" if "version" in j else ""] if numbered else []),
                sep="\t",
            )
        return
    def unconfirmed(row):
        tables = row.get("needs_reconciliation")
        return [t["unconfirmed"].format(tables=", ".join(tables))] if tables else []

    if isinstance(data, list):
        for r in data:
            if cmd == "history":
                timestamp = (
                    datetime.fromtimestamp(r["timestamp_ms"] / 1000)
                    .astimezone()
                    .isoformat()
                )
                print(
                    r["snapshot"],
                    format_time(timestamp, lang),
                    "—" if r["rows"] is None else number(r["rows"]),
                    r["run_id"],
                    t["currentHead"] if r["current"] else "",
                    sep="\t",
                )
            else:
                print(
                    r["run_id"],
                    t["runStopped"] if r.get("stopped") else label(r["status"]),
                    format_time(r["started"], lang),
                    f"{r['duration']:,.3f}" + t["sec"],
                    memory_summary(r),
                    *(
                        [stopped_said(r, lang)]
                        if r.get("stopped")
                        else [t["interruptedReason"]]
                        if r.get("interrupted")
                        else []
                    ),
                    *(
                        [held_because(r["blocked_by"]["name"], lang, r["blocked_by"].get("held"))]
                        if r.get("blocked_by")
                        else []
                    ),
                    *([t["runDate"] + " " + r["run_date"]] if r.get("run_date") else []),
                    *scheduled_marks(r, t),
                    *unconfirmed(r),
                    *(
                        t[v["raw_status"]] + " " + v["raw"]
                        for v in r.get("steps", {}).values()
                        if v.get("raw_status")
                    ),
                    sep="\t",
                )
                # What happened before the run went on, the newest first.
                for a in reversed(r.get("attempts", [])):
                    said = (
                        held_because(a["name"], lang, a.get("held"))
                        if a["status"] == "not_run"
                        else " · ".join(
                            filter(
                                None,
                                [
                                    label(a["status"]),
                                    a.get("error")
                                    and translate_error(a["error"], lang),
                                ],
                            )
                        )
                    )
                    print("", "", format_time(a["started"], lang), said, sep="\t")
        return
    from .comparison_view import blocks, display_types

    marker = t["sample"] + " · " if data.get("partial") else ""

    def emit(*args):
        print(marker + " ".join(map(str, args)))

    failed_preview = cmd == "verify" and not data["ok"]
    if failed_preview:
        # A check and its load, and the tables of one collect step, fail alike.
        for line in dict.fromkeys(translate_error(e, lang) for e in data["errors"]):
            emit(line)
    if cmd == "run" and data.get("tables_total") == 0:
        emit(t["noDestination"])
    if data.get("run_id"):
        emit(t["runId"], data["run_id"])
    if data.get("run_date"):
        emit(t["runDate"], data["run_date"])
    # The report of a run which just failed says it already.
    if cmd == "logs":
        for line in unconfirmed(data):
            emit(line)
    if summary := memory_summary(data):
        emit(summary)
    names = step_names(data.get("steps", {}))
    for k, s in data.get("steps", {}).items():
        location = data.get("locations", {}).get(k, "")
        if location.endswith(".check") and location.startswith("serve."):
            continue
        if s.get("raw_status"):
            # A copy which was only read saved no rows, as the editor shows it.
            # Older progress records named the status without a count.
            saved = (
                []
                if s["raw_status"] == "rawUsed" or "raw_rows" not in s
                else [number(s["raw_rows"])]
            )
            emit(t[s["raw_status"]], s["raw"], *saved)
        rows = s.get("rows")
        if cmd == "verify" and (read := s.get("collect")) and rows is not None:
            said = [t["collectRead"].format(step=names.get(k, k), rows=number(rows))]
            if read["stopped"]:
                said.append(t["collectStopped"])
            elif read["more"]:
                said.append(t["positionMore"])
            if read["label"]:
                said.append(t["position"].format(label=read["label"]))
            emit(" · ".join(said))
        if failed_preview and "table" in s:
            # A comparison may finish before schema validation or a later
            # target fails. Only the diagnostics are meaningful in this case.
            diagnostics = {
                "table",
                "mode",
                "schema",
                "differences",
                "preview",
                "checks",
                "error",
                "files",
                "new_table",
                "documents",
                "unreadable",
            }
            s = {key: value for key, value in s.items() if key in diagnostics}
        if s.get("error") == "Interrupted":
            s = dict(s, status="interrupted")
        a = s.get("account", {})
        if "embedded" in a:
            emit(
                t["embedded"],
                number(a["embedded"]),
                t["skipVectors"],
                number(a["skipped"]),
            )
        if "anew" in a:
            emit(t["embedAnew"].format(count=number(a["anew"])))
        documents = s.get("documents")
        left = s.get("unreadable", [])
        if documents:
            emit(
                t["documentsLine"].format(
                    **{k: number(v) for k, v in documents.items() if k != "list"}
                )
            )
            left = [d for d in documents["list"] if d["state"] == "unreadable"]
        elif left and "table" in s:
            emit(t["documentsLeftOut"].format(count=number(len(left))))
        else:
            left = []
        for d in left:
            emit(f"  {d['name']}: {translate_error(d['reason'], lang)}")
        if "pieces" in a and cmd == "verify":
            for piece in s.get("preview", [])[:3]:
                emit(number(piece["position"]), piece["text"])
        if s.get("check_step"):
            continue
        if cmd == "verify" and "table" in s:
            s = display_types(s)
            emit()
            emit(
                s["table"],
                "·",
                label(s["mode"]),
                label(
                    "sameRows"
                    if s.get("status") == "unchanged"
                    else s.get("status", "")
                ),
            )
            for block in blocks(s, lang, concise=True):
                emit(block["note"])
                if block["labels"]:
                    emit(" · ".join(f"{k} {v}" for k, v in block["labels"]))
                for headings, values, *right in block["tables"]:
                    aligned(emit, headings, values, *right)
        else:
            status = s.get("status", "")
            if status == "unchanged":
                status = "sameRows"
            elif status == "skipped" and s.get("outcome") == "already_loaded":
                status = "stepAlreadyDone"
            elif status == "skipped" and s.get("outcome") == "no_new_files":
                status = "noNewFiles"
            elif s.get("outcome") == "nothing_new" or (
                "replaced" in s and s.get("outcome") == "unchanged"
            ):
                status = "nothingNew"
            elif status == "skipped" and not s.get("outcome"):
                status = "notStarted"
            elif status == "blocked":
                status = "blockedStep"
            table = re.fullmatch(r"serve\.(.+?) \(line \d+\)", location)
            emit(
                names.get(k) or (table[1] if table else k),
                label(status),
                format(rows, ",") + t["row" if rows == 1 else "rows"]
                if rows is not None
                else "—",
                f"{s['duration']:,.3f}" + t["sec"] if "duration" in s else "",
            )
        replaced = s.get("replaced")
        # A preview counts the rows it would replace under the same name.
        if isinstance(replaced, dict) and (
            int(replaced["removed"]) or int(replaced["above"])
        ):
            emit(
                t["collectReplaced"].format(
                    removed=f"{int(replaced['removed']):,}",
                    new=f"{int(replaced['above']):,}",
                )
            )
        if a.get("inputs") and "table" not in s:
            emit(
                t["input"], ", ".join(f"{key} {v:,}" for key, v in a["inputs"].items())
            )
        warnings = a.get("warnings", [])
        warned = {w["kind"] for w in warnings}
        for key in (
            "removed",
            "null_removed",
            "duplicates_removed",
            "duplicate_keys",
            "ties",
            "grouped",
            "groups",
            "unmatched_left",
            "unmatched_right",
            "added_left",
            "added_right",
            "dropped",
        ):
            if key in warned or (key.startswith("added_") and "multiplied" in warned):
                continue
            if a.get(key):
                emit(label(key), f"{a[key]:,}")
        if "inserted" in a:
            for key in ("inserted", "updated", "unchanged", "deleted"):
                emit(
                    label(
                        {"updated": "rowsUpdated", "unchanged": "sameRows"}.get(
                            key, key
                        )
                    ),
                    f"{a[key]:,}",
                )
        # The run itself says it on stderr. A record of it says it here.
        if cmd == "logs" and a.get("unused_date"):
            emit("⚠", t["unusedDate"].format(date=a["unused_date"]))
        for note in a.get("python_notes", ()):
            emit(translate_error(note, lang))
        if a.get("unreadable_ignored"):
            emit("⚠", t["unreadableIgnored"])
        if name := a.get("wrapped_list"):
            quoted = name if re.fullmatch("[a-z_][a-z_0-9]*", name) else (
                '"' + name.replace('"', '""') + '"'
            )
            query = f"SELECT unnest({quoted}) AS item FROM {k}"
            emit("⚠", t["wrappedList"].format(field=name, query=query))
        for original, alias in a.get("renamed", {}).items():
            emit(t["renamedColumns"], original, "→", alias)
        for w in warnings:
            kind = w["kind"]
            # The run itself says it on stderr. A record of it says it here.
            if (kind.startswith("newFiles") or kind == "checkWarned") and cmd == "run":
                continue
            if kind in ("emptied", "collectEdited", "collectLacks", "dayThere", "checkWarned") or kind.startswith(
                "newFiles"
            ):
                emit("⚠", t[kind].format(**w))
                continue
            parts = [label(kind)]
            if kind == "dropped":
                parts[0] += f" · {a['dropped']:,}"
            elif kind == "multiplied":
                parts.extend(
                    f"{label(side)} {a[side]:,}"
                    for side in ("added_left", "added_right")
                    if a.get(side)
                )
            if w.get("columns"):
                parts.append(", ".join(w["columns"]))
            if w.get("keys"):
                parts.append(t["exampleKeys"] + " · " + ", ".join(map(cell, w["keys"])))
            emit("⚠", " · ".join(parts))
        if chain := s.get("lineage"):
            parts = []
            for i, x in enumerate(chain):
                rows = x["rows"]
                part = x["title"] + " " + (
                    "—" if rows is None else f"{rows:,}" + t["row" if rows == 1 else "rows"]
                )
                # A table's own delta compares it with the batch, and groups
                # from an aggregate are not rows added or removed.
                grouped = (
                    "groups"
                    in data["steps"].get(x.get("step"), {}).get("account", {})
                )
                delta = x.get("delta")
                if delta and not grouped and (i < len(chain) - 1 or "table" not in s):
                    count = f"{abs(delta):,}" + t["row" if abs(delta) == 1 else "rows"]
                    key = "rowsAdded" if delta > 0 else "rowsRemoved"
                    part += " (" + t[key].format(count=count) + ")"
                parts.append(part)
            emit(" → ".join(parts))
        if s.get("files") and isinstance(s["files"], dict):
            for source, paths in s["files"].items():
                emit(t["selectedFiles"], source, number(len(paths)))
                if cmd == "verify":
                    for path in paths:
                        emit(" ", path)
        for source, count in s.get("file_counts", {}).items():
            emit(t["selectedFiles"], source, number(count))
        if "table" in s and cmd == "verify":
            metrics = [
                ("current", "now"),
                ("incoming", "incoming"),
                ("after", "afterLoad"),
            ]
            if s["mode"] == "overwrite":
                metrics.append(("replaced", "replaced"))
            if "current" in s and not (
                s.get("edit")
                and s["mode"] == "overwrite"
                and "changed" in s.get("comparison", {})
            ):
                aligned(
                    emit,
                    [label(l) for _, l in metrics],
                    [[f"{s[f]:,}" for f, _ in metrics]],
                    range(len(metrics)),
                )
            for line in new_column_lines(s, t):
                emit(line)
            if (differences := s.get("differences")) and not s.get(
                "comparison", {}
            ).get("schema"):
                emit(t["differences"])
                aligned(
                    emit,
                    [t["column"], t["incoming"], t["table"]],
                    [
                        [key, v["incoming"] or "—", v["target"] or "—"]
                        for key, v in differences.items()
                    ],
                )
            if (schema := s.get("schema")) and ("preview" in s or not s.get("error")):
                emit(
                    t["preview"],
                    "·",
                    t["newTable"] if s.get("new_table") else t["schema"],
                )
                aligned(
                    emit,
                    list(schema),
                    [
                        list(schema.values()),
                        *[
                            [sample_value(row, k) for k in schema]
                            for row in s.get("preview", [])
                        ],
                    ],
                )
        for c in s.get("checks", []):
            called = {"min_rows": "minimum", "search": "searchCheck"}
            emit(
                label(called.get(c["rule"], c["rule"])),
                *([",".join(c["columns"])] if c["columns"] else []),
                t["checkedAtRun"]
                if c.get("later")
                else label("success" if c["ok"] else "failed"),
            )
            if c["rule"] == "search" and "found" in c:
                emit(t["searchFoundFirst" if c["top"] == 1 else "searchFound"].format(**c))
            if c["rule"] == "search" and not c["ok"] and "found" not in c:
                if c.get("error"):
                    emit(translate_error(c["error"], lang))
            if not c["ok"] and c["rule"] not in ("min_rows", "search"):
                if not (c["new"] or c["existing"]) and c.get("error"):
                    emit(translate_error(c["error"], lang))
                    continue
                emit(
                    t["newFailures"],
                    number(c["new"]),
                    ", ".join(map(cell, c.get("new_examples", []))),
                    t["existing"],
                    number(c["existing"]),
                    ", ".join(map(cell, c.get("existing_examples", []))),
                )
        if s.get("committed") is not None:
            rows = s["committed"]
            emit(
                t["committed"] + ":", number(rows) + t["row" if rows == 1 else "rows"]
            )
        if not failed_preview and s.get("error") and "locations" not in data:
            emit(translate_error(s["error"], lang))
    for job, reason in data.get("skipped_downstream", {}).items():
        said = data.get("called", {}).get(job, job)
        emit(t[SKIPPED.get(reason, "skippedParents")].format(job=said))
    for job, result in data.get("downstream", {}).items():
        emit(job)
        display(result, cmd, lang)
