"""Modernization analysis over tokenized ABL.

The point is not to translate ABL to TypeScript automatically. That is where
these projects usually go wrong: a mechanical port reproduces the legacy design
in a new language, and you end up maintaining the same awkward workflow with a
larger test surface.

The useful output is an inventory and a risk list - what a module touches, what
business rules are buried in it, and which patterns will behave differently once
the code is a web request rather than a long-running client session. That is the
input to a conversion decision, and it is what someone has to produce by hand
otherwise.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum

from .lexer import Token, TokenKind, tokenize


class Severity(str, Enum):
    BLOCKER = "blocker"
    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True)
class Finding:
    rule: str
    severity: Severity
    line: int
    detail: str
    why_it_matters: str


@dataclass
class TableAccess:
    table: str
    line: int
    lock: str
    has_where: bool


@dataclass
class Procedure:
    name: str
    line: int
    parameters: list[str] = field(default_factory=list)


@dataclass
class ModuleReport:
    procedures: list[Procedure] = field(default_factory=list)
    variables: dict[str, str] = field(default_factory=dict)
    table_access: list[TableAccess] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    business_rules: list[str] = field(default_factory=list)

    @property
    def tables(self) -> list[str]:
        return sorted({access.table for access in self.table_access})

    def by_severity(self, severity: Severity) -> list[Finding]:
        return [f for f in self.findings if f.severity is severity]


def _kw(token: Token | None, word: str) -> bool:
    return token is not None and token.kind is TokenKind.KEYWORD and token.lower == word


def analyze(source: str) -> ModuleReport:
    tokens = tokenize(source)
    report = ModuleReport()
    i = 0

    def peek(offset: int = 0) -> Token | None:
        index = i + offset
        return tokens[index] if 0 <= index < len(tokens) else None

    while i < len(tokens):
        token = tokens[i]

        # DEFINE VARIABLE name AS type
        if _kw(token, "define") and _kw(peek(1), "variable"):
            name_token = peek(2)
            if name_token:
                type_token = None
                for offset in range(3, 8):
                    if _kw(peek(offset), "as"):
                        type_token = peek(offset + 1)
                        break
                report.variables[name_token.text] = (
                    type_token.text.lower() if type_token else "unknown"
                )
            i += 1
            continue

        # PROCEDURE name:  -  but not `END PROCEDURE.`
        if _kw(token, "procedure") and not _kw(peek(-1), "end"):
            name_token = peek(1)
            if name_token:
                report.procedures.append(Procedure(name=name_token.text, line=token.line))
            i += 1
            continue

        # FOR EACH table ... / FIND FIRST table ...
        if (_kw(token, "for") and _kw(peek(1), "each")) or _kw(token, "find"):
            offset = 2 if _kw(token, "for") else 1
            if _kw(peek(offset), "first") or _kw(peek(offset), "last"):
                offset += 1

            table_token = peek(offset)
            if table_token and table_token.kind is TokenKind.IDENTIFIER and "." not in table_token.text:
                # Scan to the statement terminator for the clauses that matter.
                lock = "share-lock"
                has_where = False
                scan = i
                while scan < len(tokens) and tokens[scan].kind is not TokenKind.PERIOD:
                    lowered = tokens[scan].lower
                    if lowered in {"no-lock", "exclusive-lock", "share-lock"}:
                        lock = lowered
                    if lowered == "where":
                        has_where = True
                    # A FOR EACH block header ends at the colon, not a period.
                    if tokens[scan].kind is TokenKind.COLON:
                        break
                    scan += 1

                access = TableAccess(
                    table=table_token.text, line=token.line, lock=lock, has_where=has_where
                )
                report.table_access.append(access)

                if lock == "share-lock":
                    report.findings.append(
                        Finding(
                            rule="implicit-share-lock",
                            severity=Severity.BLOCKER,
                            line=token.line,
                            detail=f"read of '{access.table}' does not specify a lock",
                            why_it_matters=(
                                "ABL defaults to SHARE-LOCK, which is held for the "
                                "transaction. Harmless in a long-running client session, "
                                "a source of blocking once the same code runs per web "
                                "request. Reads should be NO-LOCK unless the row is "
                                "about to be updated."
                            ),
                        )
                    )
                if not has_where:
                    report.findings.append(
                        Finding(
                            rule="unfiltered-scan",
                            severity=Severity.WARNING,
                            line=token.line,
                            detail=f"'{access.table}' is read with no WHERE clause",
                            why_it_matters=(
                                "A full-table scan that was acceptable against a "
                                "grower's table years ago is a timeout once the same "
                                "table has a decade more data behind it."
                            ),
                        )
                    )
            i += 1
            continue

        i += 1

    _detect_business_rules(source, report)
    _detect_hardcoded_values(source, report)
    return report


def _detect_business_rules(source: str, report: ModuleReport) -> None:
    """Pulls IF conditions out as candidate business rules.

    These are the lines that carry the domain knowledge and are the reason a
    rewrite from a specification alone loses behaviour nobody documented - the
    rule exists only in the code and in the head of whoever wrote it.
    """
    for match in re.finditer(r"\bIF\b(.+?)\bTHEN\b", source, re.IGNORECASE | re.DOTALL):
        condition = " ".join(match.group(1).split())
        if condition and condition not in report.business_rules:
            report.business_rules.append(condition)


def _detect_hardcoded_values(source: str, report: ModuleReport) -> None:
    """Flags literal numbers in comparisons.

    A tax rate or a credit limit written inline is a business rule that cannot
    be changed without a release, and it is exactly the kind of thing a
    modernization is an opportunity to lift into configuration.
    """
    for line_number, line in enumerate(source.splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("/*") or stripped.startswith("//"):
            continue
        # `(?:\.\d+)?` and not `\.?\d*`: in ABL a trailing period is the
        # statement terminator, so the lazy version captured "1." from
        # `ASSIGN y = 1.` and it no longer matched the 0/1 exclusion below.
        for match in re.finditer(r"[<>=]\s*(\d+(?:\.\d+)?)", line):
            value = match.group(1)
            if value in {"0", "1"}:
                # 0 and 1 are usually structural rather than policy.
                continue
            report.findings.append(
                Finding(
                    rule="hardcoded-threshold",
                    severity=Severity.INFO,
                    line=line_number,
                    detail=f"literal {value} used in a comparison",
                    why_it_matters=(
                        "A threshold compiled into the code cannot be changed "
                        "without a release. Worth lifting into configuration "
                        "during conversion rather than reproducing as-is."
                    ),
                )
            )


def render_report(report: ModuleReport) -> str:
    lines: list[str] = []
    lines.append(f"procedures      {len(report.procedures)}")
    lines.append(f"variables       {len(report.variables)}")
    lines.append(f"tables touched  {', '.join(report.tables) or '(none)'}")
    lines.append(f"business rules  {len(report.business_rules)}")
    lines.append("")

    for severity in (Severity.BLOCKER, Severity.WARNING, Severity.INFO):
        findings = report.by_severity(severity)
        if not findings:
            continue
        lines.append(f"{severity.value.upper()} ({len(findings)})")
        for finding in findings:
            lines.append(f"  line {finding.line:>4}  {finding.rule}: {finding.detail}")
        lines.append("")

    return "\n".join(lines)
