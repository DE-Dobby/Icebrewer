"""Why an answer could not be used, as it may be said to the AI.

A sentence of the engine may hold a value of a row, in any form: quoted, cut,
over several lines. None of it is passed on, and none of it is covered in
pieces. What is said is built here, from the kind of the fault, a step and a
column or function whose names the AI has already, and the kind of a type.
"""

import re

from . import ai_draft

# Fixed words for the types of the engine: nothing of a sentence is copied.
TYPES = (
    (r"U?Int(?:8|16|32|64)", "a whole number"),
    (r"Float(?:16|32|64)|Decimal(?:32|64|128|256)?|Numeric", "a number"),
    (r"Boolean", "true or false"),
    (r"Date(?:32|64)?", "a date"),
    (r"Timestamp|Time(?:32|64)?", "a time"),
    (r"(?:Large)?Utf8(?:View)?", "text"),
    (r"Struct|List|Map", "a nested value"),
)
ANY_TYPE = "|".join(f"(?:{p})" for p, _ in TYPES)


def type_word(name):
    return next(said for p, said in TYPES if re.fullmatch(p, name, re.I))


def target(message):
    """The type a value was to become; the last one, which a value in the
    sentence cannot stand behind."""
    found = re.findall(
        rf"(?:to value of|as|to type|to) ({ANY_TYPE})(?:\([\d, +-]*\))? ?(?:type)?",
        message,
    )
    return f" as {type_word(found[-1])}" if found else ""


def column(message, names):
    found = re.search(
        r"(?:No field named|Unknown column(?: in \w+)?:?|has no column) "
        r"[\w\"`]*?\.?[\"`']?([^\s\"`'.,:;]+)",
        message,
    )
    return f" {found[1]}" if found and found[1] in names else ""


def of_column(message, names):
    found = re.match(r"(?:\w+: )?(?:DataFusion error: )?Failed to cast field '(\w+)'", message)
    return f" of column {found[1]}" if found and found[1] in names else ""


def function(message, names):
    found = re.search(r"(?:Invalid function|function) '(\w+)'", message)
    return f" {found[1]}" if found and found[1] in names else ""


def differing(message, names):
    # "Missing" alone was read as data which is not there, and given up on.
    said = "the columns are not those of the table which is there"
    for side, words in (
        ("missing", "the table has these, give them under these names"),
        ("new", "the table does not have these"),
    ):
        found = re.search(rf"\b{side} \[([^\]]*)\]", message)
        listed = re.findall(r"'([^']*)'", found[1]) if found else ()
        if kept := [n for n in listed if n in names]:
            said += f"; {words}: {', '.join(kept)}"
    return said


# (what the sentence of the engine says, what the AI is told). The first wins.
KINDS = (
    (r"Source columns differ", differing),
    (r"(?i)cannot (?:cast|convert|parse)|error parsing|unable to (?:cast|parse|convert)|cast error",
     lambda m, n: f"a value{of_column(m, n)} could not be read{target(m)}"),
    (r"(?i)divide by zero|division by zero", lambda m, n: "a division by zero"),
    (r"(?i)overflow|out of range|too large",
     lambda m, n: "a number or a date is out of range"),
    (r"(?i)no field named|unknown column|has no column",
     lambda m, n: f"there is no column{column(m, n) or ' of a name which is used'}"),
    (r"(?i)invalid function|no function|unknown function",
     lambda m, n: f"there is no function{function(m, n) or ' of a name which is used'}"),
    (r"(?i)must appear in the group by|aggregate function calls|neither grouped",
     lambda m, n: "a column is neither grouped nor added up"),
    (r"(?i)incompatible join key types",
     lambda m, n: "the two sides of the join name columns of different types"),
    (r"(?i)coerc|cannot infer common|no function matches|does not support|mismatch|incompatible",
     lambda m, n: "values of types which do not go together are used with each other"),
    (r"Duplicate key", lambda m, n: "two rows have the same key"),
    (r"Null key", lambda m, n: "a row has no key"),
    (r"Duplicate column|duplicate unqualified field|Projections require unique",
     lambda m, n: "two columns of a result have the same name"),
    (r"Required column", lambda m, n: "a column which the table needs has no value or is not there"),
    (r"Expected at least \d", lambda m, n: "the table gets fewer rows than its rule needs"),
    (r"(?i)sql(?: parser)? error|parsererror|parser error", lambda m, n: "the SQL cannot be read"),
    (r"(?i)table already exists", lambda m, n: "the table is there already"),
)
GENERAL = "the calculation engine could not run this step"


def engine(message, names):
    """A sentence about a fault of the engine, with nothing copied from it but
    names which the AI has already."""
    step = re.match(r"(\w+): ", message)
    said = next((tell(message, names) for p, tell in KINDS if re.search(p, message)), GENERAL)
    return f"{step[1]}: {said}" if step and step[1] in names else said


def safe(reason, names, renamed):
    """``reason`` is a refusal, or a sentence of the engine or of a run.
    ``renamed``: names of a file without a header row, which are its first row,
    and the names which are sent in their place."""
    if isinstance(reason, str):
        text = engine(reason, names)
    elif getattr(reason, "block", None) is not None:
        return f"Block {reason.block + 1}: {safe(reason.inner, names, renamed)}"
    elif reason.key or isinstance(reason, ai_draft.Written):
        # Our own sentence, or one about the text of the job: no row was read.
        text = str(reason)
    else:
        text = engine(str(reason), names)
    for real in sorted(renamed, key=len, reverse=True):
        if real.strip():
            text = re.sub(rf"(?<!\w){re.escape(real)}(?!\w)", renamed[real], text)
    return text[:600]
