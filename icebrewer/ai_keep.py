"""Settings an answer of the AI leaves out are kept as they were.

The AI writes steps and tables anew and may forget a line which nobody asked it
to touch. Every key an entry of the job had and the answer does not have is put
back, unless the request speaks of it or the entry is of another kind now. The
rule names no key, so one added later is kept too; ``SPOKEN`` only says how a
request can speak of a key.
"""

import re

from . import pipeline

# Keys which say what an entry does. An answer without one says something else.
KIND = (
    "filter", "dedupe", "join", "union", "sql", "group_by", "metrics", "split",
    "embed", "python", "from", "mode", "path", "connection", "query",
)
# Keys which belong to a way of writing a table.
OF_MODE = ("key", "replace_by", "remove_missing", "date_column", "column", "max_back")
# Asked about by itself: see ai_removed.
ASKED = ("check",)

_MODE = r"추가|누적|덮어|갱신|업서트|키|append|overwrite|upsert|replace|key"
_COLUMNS = (
    r"(열|컬럼|column)s?[^.\n]{0,20}(이름|타입|형식|빼|제외|제거|지워|없|rename|remov|drop|type)"
    r"|(빼|제외|제거|지워|remov|drop|rename)[^.\n]{0,20}(열|컬럼|column)|rename|타입|형 ?변환"
)
# How a request can speak of each key.
SPOKEN = dict(
    title=r"이름|제목|라벨|title|\bname|renam|label",
    columns=_COLUMNS,
    skip=_COLUMNS + r"|skip|전부|모든 열|all columns",
    table=r"파티션|partition|정렬|\bsort|propert|테이블 (설정|옵션)",
    new_columns=r"새(로운)? ?(열|컬럼)|new[ _]?columns?",
    remove_missing=r"없어진|사라진|삭제|missing|remove",
    key=_MODE, replace_by=_MODE, date_column=_MODE + r"|날짜|date",
    column=_MODE, max_back=_MODE + r"|max_back|며칠|days",
    keep=r"최신|최근|처음|마지막|latest|oldest|newest|\bkeep",
    how=r"조인|\bjoin|짝|\b(left|inner|full|right)\b",
    take=r"가져|\btake\b|" + _COLUMNS,
    missing=r"null|missing|없는 (열|컬럼)",
    by=r"조인|\bjoin|기준",
    overlap=r"overlap|겹", cite=r"\bcite|출처", model=r"model|모델",
    settings=r"setting|설정", time_limit=r"time.?limit|시간 ?제한",
    connections=r"connection|연결", tables=r"\btables?\b|테이블",
    only_new=r"새 ?파일|새로 들어|only.?new|모든 파일|all files",
    parts=r"\bparts?\b|시트|sheet|표", unreadable=r"unreadable|읽(을 수 없|지 못)|건너",
    delimiter=r"delimiter|구분", encoding=r"encoding|인코딩", header=r"header|머리글",
    types=r"타입|type|형식", row_limit=r"row.?limit|행 (수|제한)",
    incremental=r"incremental|증분", snapshot=r"snapshot|스냅샷",
    read=r"\bread\b", save_raw=r"raw|원본", overwrite_raw=r"raw|원본",
)


def known():
    """Every key the product reads in an entry."""
    return {key for keys in pipeline.ENTRY_KEYS.values() for key in keys} | {"title"}


def spoken(key, request):
    pattern = SPOKEN.get(key)
    return bool(pattern and re.search(pattern, request or "", re.I))


def kind_of(entry):
    found = {k for k in KIND if k in entry} - {"from", "mode", "metrics"}
    if not found and ("columns" in entry or "skip" in entry):
        found = {"tidy"}
    return found


def column_spec(old, new, request):
    """Columns of ``columns:``: one left out, or what was said of one."""
    if spoken("columns", request):
        return new
    taken = {
        (spec or {}).get("from", name) for name, spec in new.items()
        if isinstance(spec, dict)
    }
    found = dict(new)
    for name, spec in old.items():
        if not isinstance(spec, dict):
            continue
        if name not in new:
            if spec.get("from", name) not in taken:
                found[name] = spec
        elif isinstance(new[name], dict):
            found[name] = {**spec, **new[name]}
            if "sql" in new[name]:
                found[name].pop("from", None)
            elif "from" in new[name]:
                found[name].pop("sql", None)
    return found


def keep(old, new, request, where, serve, skip=()):
    """``new``, an entry of the answer, with what it left out of ``old``.
    Returns it and the (where, key) which were put back."""
    if not isinstance(old, dict) or not isinstance(new, dict):
        return new, []
    other_mode = serve and old.get("mode") != new.get("mode")
    if not serve and kind_of(old) != kind_of(new):
        return new, []
    found, put = dict(new), []
    for key, value in old.items():
        if (where, key) in skip or key in ASKED or (serve and key == "from"):
            continue
        if key not in new:
            if key in KIND or (other_mode and key in OF_MODE) or spoken(key, request):
                continue
            found[key] = value
            put.append((where, key))
        elif key in ("columns", "table") and isinstance(value, dict):
            merged = (
                column_spec(value, new[key], request) if key == "columns"
                else new[key] if spoken(key, request)
                else {**value, **(new[key] or {})}
            )
            if merged != new[key]:
                found[key] = merged
                put.append((where, key))
    return found, put
