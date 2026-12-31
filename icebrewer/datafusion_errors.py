"""How the texts which DataFusion raises are recognised. No import of it, so
that putting an error into words loads no engine."""

from .calculation_errors import Errors

_TABLE = r"table '(?:datafusion\.public\.)?(?P<name>[^']+)' not found"

ERRORS = Errors(
    name="DataFusion",
    starts=r"SQL error|Schema error|Error during planning|DataFusion error|Execution error|External error|Arrow error",
    wrapped=r"Schema error|SQL error|Error during planning",
    schema="Schema error: ",
    no_field="No field named ",
    syntax="SQL error: ParserError",
    position=r"Line: (\d+), Column: (\d+)",
    missing_table=r"table '(?:datafusion\.public\.)?([^']+)' not found",
    cast=r"Failed to cast field '([^']+)' from \w+ to (\w+)",
    planning=r"(?:^|: )(?:DataFusion error: )?(?:Error during planning|Schema error|"
    r"This feature is not implemented): ([^\n]+)",
    diagnostics=(
        (
            r"DataFusion error: Failed to cast field '(?P<column>[^']+)' from \w+ to "
            r"(?P<type>\w+)[\s\S]*?Cannot cast string '(?P<value>.*)' to value of [\s\S]*",
            "castSaid",
        ),
        (r"Error during planning: " + _TABLE, "noSuchInput"),
        (
            r'SQL error: ParserError\("Expected: (?P<expected>.+?), found: EOF"\)',
            "sqlEnd",
        ),
        (
            r"Schema error: No field named (?P<field>.+?)\.(?: Did you mean [\s\S]*?)?\s+Valid fields are (?P<fields>.+)",
            "sqlField",
        ),
        (
            r"SQL error: ParserError\(.*?Line: (?P<line>\d+), Column: (?P<col>\d+).*",
            "sqlParse",
        ),
    ),
)
