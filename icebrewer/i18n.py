"""Localize presentation only. Machine reports and pipeline data stay untouched."""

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
    return json.loads(Path(__file__).with_name(lang + ".json").read_text())


def language(explicit=None):
    value = explicit or os.getenv("ICEBREWER_LANG") or "en"
    return "ko" if value.lower().split("_")[0].split("-")[0] == "ko" else "en"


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
        r"Unknown column (?P<column>.+?) in the table columns, available (?P<columns>.+)",
        "unknownTableColumn",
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
        r"(?:Upsert|Source) columns differ: missing (?P<missing>.*), new (?P<extra>.*)",
        "sourceDiff",
    ),
    (r"Tab in YAML on line (?P<line>\d+), column (?P<col>\d+)", "yamlTab"),
    (r"Invalid YAML on line (?P<line>\d+), column (?P<col>\d+)", "yamlProblem"),
    (
        r"Schema error: No field named (?P<field>.+?)\.(?: Did you mean [\s\S]*?)?\s+Valid fields are (?P<fields>.+)",
        "sqlField",
    ),
    (
        r"SQL error: ParserError\(.*?Line: (?P<line>\d+), Column: (?P<col>\d+).*",
        "sqlParse",
    ),
    (r"Duplicate key: incoming (?P<keys>\[.*\])", "upsertBatch"),
    (
        r"Union input (?P<name>\w+) column (?P<column>.+?) has type .+, expected .+",
        "unionCast",
    ),
    (
        r"PyArrow table contains more columns: (?P<columns>.+)\. Update the schema first.*",
        "extraColumns",
    ),
    (
        r"\[Errno \d+\] (?:Permission denied|Read-only file system): (?P<path>.+)",
        "deniedPath",
    ),
    (
        r"Cannot read the folder (?P<path>.+)\. Check its permissions",
        "unreadableFolder",
    ),
    (r"Empty CSV file", "emptyCsv"),
    (r"Invalid step ID", "stepFormat"),
    (r"Table already exists", "existsHint"),
)


_SAFETY_KO = (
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
        r"date_column needs a table\. In a query, use \$run_date",
        "date_column은 table과 함께 써요. query에서는 $run_date를 사용하세요.",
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
        r"Cannot verify the original job file for this older run\. Check loaded tables before starting a new run\.",
        "이전 실행에서 사용한 작업 파일을 확인할 수 없어요. 새 실행을 시작하기 전에 적재된 테이블을 확인하세요.",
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
        r"No type for column (.+)\. Set CSV types or use CAST in SQL",
        "{} 열의 형식을 알 수 없어요. CSV의 types에 형식을 지정하거나 SQL에서 CAST를 사용하세요.",
    ),
    (
        r"Cannot verify numeric column (.+)\. Use an explicit CAST on the operands",
        "{} 열의 숫자 형식을 확인할 수 없어요. CAST로 연산에 사용할 형식을 지정하세요.",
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
        r"Null key in (?:incoming|existing) column (.+) \(None\)\. Supply a value for every key",
        "{} 열의 키가 비어 있어요. 모든 키에 값을 입력하세요.",
    ),
    (
        r"Column (.+) mixes text and numbers\. Quote text such as '1' or use an explicit CAST",
        "{} 열에 텍스트와 숫자가 섞였어요. 텍스트는 '1'처럼 따옴표로 감싸거나 CAST로 형식을 지정하세요.",
    ),
    (
        r"Column (.+) is text\. Use quotes around each allowed value",
        "{} 열은 텍스트예요. 각 허용 값을 따옴표로 감싸세요.",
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
        r"Numeric overflow or precision loss in column (.+)\. Use a wider DECIMAL type or reduce the range",
        "{} 열의 숫자 범위를 벗어나거나 정밀도가 손실돼요. 더 큰 DECIMAL 형식을 쓰거나 값의 범위를 줄이세요.",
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
        r"Column (.+) contains identifiers\. Set types: .+",
        "{} 열에 식별자가 있어요. types에 text를 지정하세요.",
    ),
    (
        r"Column (.+) mixes numbers and other JSON types\. Use one type",
        "{} 열에 숫자와 다른 JSON 형식이 섞였어요. 한 가지 형식을 사용하세요.",
    ),
    (
        r"Cannot verify SQL column types\. Simplify the expression or use an explicit CAST",
        "SQL 열 형식을 확인할 수 없어요. 식을 단순화하거나 CAST로 형식을 지정하세요.",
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


def number(value):
    """Thousands separators for a computed number; every digit is kept."""
    if isinstance(value, str) and (
        match := re.fullmatch(r"(-?\d+)(\.\d+)?", value)
    ):
        return f"{int(match[1]):,}{match[2] or ''}"
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        return format(value, ",")
    return cell(value)


def translate_error(message, lang, names=None):
    from .database import localized_failure
    from .run_date import ZONE_CHANGED
    from .privacy import diagnostic

    message = diagnostic(message)
    if not message:
        return message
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
    en = strings("en")
    t = strings(lang)
    if match := re.fullmatch(
        r"(Column|Group) (.+?): ((?:Schema error|SQL error|Error during planning)[\s\S]*)",
        message,
    ):
        where = t["stepAt" + match[1]].format(name=match[2])
        return f"{where}: {translate_error(match[3], lang)}"
    if message == "source_changed":
        return t["resumeSource"]
    if message == ZONE_CHANGED:
        return t["resumeTimezone"]
    if match := re.fullmatch(
        r"File changed while reading: (.+)\. Run again\.", message, re.S
    ):
        return f"{t['readChanged']} · {match[1]} · {t['readRetry']}"
    for key, pattern in en.items():
        if key.startswith("conn") and isinstance(pattern, str):
            if pattern == message:
                return t[key]
            for field in ("variable", "extra"):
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
    if match := re.fullmatch(r"Memory limit (\d+) bytes reached at (.+)", message):
        step, _, tables = match[2].partition(". Already published ")
        detail = (
            t["memPublished"].format(tables=tables) if tables else t["memUnpublished"]
        )
        return (
            t["memLimit"].format(
                limit=f"{int(match[1]) / 1e9:,.9f}".rstrip("0").rstrip(".") + " GB",
                step=step,
            )
            + " "
            + detail
        )
    for key in ("csvWidth", "csvQuotes"):
        pattern = re.sub(r"{(\w+)}", r"(?P<\1>[0-9,]+)", en[key].replace(".", r"\."))
        if match := re.fullmatch(pattern, message):
            return t[key].format(**match.groupdict())
    for pattern, key in _DIAGNOSTICS:
        if match := re.fullmatch(pattern, message):
            values = match.groupdict()
            if key == "availableKey" and values["source"] in ("incoming", "existing"):
                values["source"] = t[
                    "table" if values["source"] == "existing" else "incoming"
                ]
            return t[key].format(**values)
    if "; " in message:
        return "; ".join(translate_error(part, lang) for part in message.split("; "))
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
    templates = list(en)[list(en).index("unknownJob") :]
    for key in templates:
        hint = t.get(key + "Hint")
        if lang == "en" and not hint:
            continue
        template = en[key]
        parts = re.split(r"(\{\w+\})", template)
        pattern = "".join(
            f"(?P<{v[1:-1]}>.+?)" if v.startswith("{") else re.escape(v) for v in parts
        )
        match = re.fullmatch(pattern, message)
        if match:
            text = t[key].format(**match.groupdict())
            return f"{text} · {hint}" if hint else text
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
    if sep and ("/" in prefix or "\\" in prefix):
        return prefix + ": " + translate_error(detail, lang)
    if sep and re.fullmatch(r"[\w. -]+(?:\(line \d+\)(?:\.check)?)?", prefix):
        return prefix + ": " + translate_error(detail, lang)
    if lang == "en":
        return message
    # History keeps only a category, so a reopened job has nothing longer to say.
    name = message.title().replace(" ", "")
    if reason := t.get("listReason" + name) or t.get("notifyReason" + name):
        return reason.rstrip(".") + "."
    if "No such file" in message or "FileNotFound" in message:
        return t["badFile"] + " · " + message
    if "SQL" in message or "DataFusion" in message:
        return t["badSQL"] + " · " + message
    return t["badData"] + " · " + message


def size_text(value):
    for scale, unit in ((10**12, "TB"), (10**9, "GB"), (10**6, "MB"), (10**3, "KB")):
        if value >= scale:
            return f"{value / scale:,.1f} {unit}"
    return f"{value:,} B"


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


def cell(value):
    if isinstance(value, (list, tuple, dict)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return "null" if value is None else " ".join(str(value).splitlines()).expandtabs()


def aligned(emit, headings, rows, right=()):
    """Pad by terminal cells, including double-width Korean text."""

    def width(text):
        return sum(
            0
            if unicodedata.combining(ch)
            else 2
            if unicodedata.east_asian_width(ch) in "WF"
            else 1
            for ch in text
        )

    lines = [list(map(cell, row)) for row in [headings, *rows]]
    widths = [max(map(width, col)) for col in zip(*lines, strict=True)]
    lines.insert(1, ["─" * n for n in widths])
    for line in lines:
        padded = (
            " " * (n - width(v)) + v if i in right else v + " " * (n - width(v))
            for i, (v, n) in enumerate(zip(line, widths))
        )
        emit("  ".join(padded).rstrip())


def display(data, cmd, lang):
    t = strings(lang)

    def label(k):
        return t["noNewFiles"] if k == "no_new_files" else t.get(k, k)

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
        if report.get("peak_step"):
            parts.append(f"{t['historyPeakStep']} {report['peak_step']}")
        return " · ".join(parts)

    if cmd == "init":
        print(t["initDone"])
        return
    if cmd == "search":
        for row in data:
            print(f"{row['distance']:.5f}", row["path"] or "", row["text"], sep="\t")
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
        print(
            t["jobId"],
            t["jobName"],
            t["status"],
            t["time"],
            t["duration"],
            t["nextJobs"],
            t["memoryPeak"],
            t["fileStatus"],
            sep="\t",
        )
        for j in data:
            r = j["last"] or {}
            print(
                j["id"],
                j["name"],
                label(r.get("status", "never")),
                format_time(r.get("started"), lang),
                f"{r['duration']:,.3f}" + t["sec"] if "duration" in r else "—",
                ", ".join(j["next"]),
                size_text(r["memory"]["peak_bytes"])
                if (r.get("memory") or {}).get("peak_bytes") is not None
                else "",
                t["changed"] if j["changed"] else "",
                sep="\t",
            )
        return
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
                    number(r["rows"]),
                    r["run_id"],
                    t["currentHead"] if r["current"] else "",
                    sep="\t",
                )
            else:
                print(
                    r["run_id"],
                    label(r["status"]),
                    format_time(r["started"], lang),
                    f"{r['duration']:,.3f}" + t["sec"],
                    memory_summary(r),
                    *([t["runDate"] + " " + r["run_date"]] if r.get("run_date") else []),
                    *(
                        t[v["raw_status"]] + " " + v["raw"]
                        for v in r.get("steps", {}).values()
                        if v.get("raw_status")
                    ),
                    sep="\t",
                )
        return
    from .comparison_view import blocks, display_types

    marker = t["sample"] + " · " if data.get("partial") else ""

    def emit(*args):
        print(marker + " ".join(map(str, args)))

    failed_preview = cmd == "verify" and not data["ok"]
    if failed_preview:
        for error in data["errors"]:
            emit(translate_error(error, lang))
    if cmd == "run" and data.get("tables_total") == 0:
        emit(t["noDestination"])
    if data.get("run_id"):
        emit(t["runId"], data["run_id"])
    if data.get("run_date"):
        emit(t["runDate"], data["run_date"])
    if summary := memory_summary(data):
        emit(summary)
    for k, s in data.get("steps", {}).items():
        location = data.get("locations", {}).get(k, "")
        if location.endswith(".check") and location.startswith("serve."):
            continue
        if s.get("raw_status"):
            emit(t[s["raw_status"]], s["raw"], number(s["raw_rows"]))
        rows = s.get("rows")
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
            }
            s = {key: value for key, value in s.items() if key in diagnostics}
        a = s.get("account", {})
        if "embedded" in a:
            emit(
                t["embedded"],
                number(a["embedded"]),
                t["skipVectors"],
                number(a["skipped"]),
            )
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
            emit(
                location if location.startswith("serve.") else k,
                label(
                    "sameRows"
                    if s.get("status") == "unchanged"
                    else s.get("status", "")
                ),
                format(rows, ",") + t["row" if rows == 1 else "rows"]
                if rows is not None
                else "—",
                f"{s['duration']:,.3f}" + t["sec"] if "duration" in s else "",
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
        for original, alias in a.get("renamed", {}).items():
            emit(t["renamedColumns"], original, "→", alias)
        for w in warnings:
            kind = w["kind"]
            parts = [label(kind)]
            if kind == "dropped":
                parts[0] += f" · {a['dropped']:,}"
            elif kind == "multiplied":
                parts.extend(
                    f"{label(side)} {a[side]:,}"
                    for side in ("added_left", "added_right")
                    if a.get(side)
                )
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
            emit(
                label({"min_rows": "minimum"}.get(c["rule"], c["rule"])),
                *([",".join(c["columns"])] if c["columns"] else []),
                label("success" if c["ok"] else "failed"),
            )
            if not c["ok"] and c["rule"] != "min_rows":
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
            emit(t["committed"], number(s["committed"]))
        if not failed_preview and s.get("error") and "locations" not in data:
            emit(translate_error(s["error"], lang))
    for job, reason in data.get("skipped_downstream", {}).items():
        if lang == "ko":
            emit(
                job,
                "등록이 삭제되어 건너뛰었어요."
                if reason == "removed"
                else "선행 작업이 변경되어 건너뛰었어요.",
            )
        else:
            emit(
                job,
                "Skipped because the job was removed."
                if reason == "removed"
                else "Skipped because the prerequisites changed.",
            )
    for job, result in data.get("downstream", {}).items():
        emit(job)
        display(result, cmd, lang)
