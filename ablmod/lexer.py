"""Lexer for a subset of Progress ABL (OpenEdge 4GL).

Two things about ABL bite immediately and are the reason a regex pass is not
good enough.

**Block comments nest.** In C, `/* a /* b */` ends at the first `*/`. In ABL it
does not — the inner `/*` opens a new level and the comment runs until the
matching close. This is how developers comment out a block that already contains
comments, so it is common in exactly the old code a modernization project has to
read. A lexer that treats `*/` as an unconditional terminator starts parsing
commented-out code as live code, which is worse than failing.

**Keywords are case-insensitive and routinely abbreviated.** `FOR EACH`,
`for each`, and `For Each` are the same, and real code mixes all three within a
file. Matching on exact case silently misses statements.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class TokenKind(str, Enum):
    KEYWORD = "keyword"
    IDENTIFIER = "identifier"
    STRING = "string"
    NUMBER = "number"
    OPERATOR = "operator"
    PERIOD = "period"
    COLON = "colon"


KEYWORDS = frozenset(
    {
        "define", "variable", "as", "character", "integer", "decimal", "logical",
        "date", "no-undo", "initial", "for", "each", "first", "last", "where",
        "no-lock", "exclusive-lock", "share-lock", "by", "break", "if", "then",
        "else", "end", "do", "procedure", "run", "assign", "display", "message",
        "return", "and", "or", "not", "available", "find", "create", "delete",
        "buffer", "temp-table", "field", "index", "input", "output", "parameter",
        "leave", "next", "repeat", "transaction", "of",
    }
)


@dataclass(frozen=True)
class Token:
    kind: TokenKind
    text: str
    line: int

    @property
    def lower(self) -> str:
        return self.text.lower()


class LexError(SyntaxError):
    pass


def tokenize(source: str) -> list[Token]:
    tokens: list[Token] = []
    i = 0
    line = 1
    n = len(source)

    while i < n:
        char = source[i]

        if char == "\n":
            line += 1
            i += 1
            continue
        if char.isspace():
            i += 1
            continue

        # Nested block comment.
        if source.startswith("/*", i):
            depth = 0
            start_line = line
            while i < n:
                if source.startswith("/*", i):
                    depth += 1
                    i += 2
                elif source.startswith("*/", i):
                    depth -= 1
                    i += 2
                    if depth == 0:
                        break
                else:
                    if source[i] == "\n":
                        line += 1
                    i += 1
            if depth != 0:
                raise LexError(f"unterminated block comment opened on line {start_line}")
            continue

        # Single-line comment.
        if source.startswith("//", i):
            while i < n and source[i] != "\n":
                i += 1
            continue

        # String literal. ABL escapes an embedded quote by doubling it.
        if char in {'"', "'"}:
            quote = char
            start_line = line
            i += 1
            buffer: list[str] = []
            while i < n:
                if source[i] == quote:
                    if i + 1 < n and source[i + 1] == quote:
                        buffer.append(quote)
                        i += 2
                        continue
                    i += 1
                    break
                if source[i] == "\n":
                    line += 1
                buffer.append(source[i])
                i += 1
            else:
                raise LexError(f"unterminated string opened on line {start_line}")
            tokens.append(Token(TokenKind.STRING, "".join(buffer), start_line))
            continue

        if char.isdigit():
            start = i
            while i < n and (source[i].isdigit() or source[i] == "."):
                # A trailing period is statement termination, not a decimal
                # point: `x = 5.` ends a statement, `x = 5.0` does not.
                if source[i] == "." and (i + 1 >= n or not source[i + 1].isdigit()):
                    break
                i += 1
            tokens.append(Token(TokenKind.NUMBER, source[start:i], line))
            continue

        # Identifiers may contain hyphens (no-lock, cust-num), which is why a
        # word-boundary regex mangles them.
        #
        # A qualified reference like `order-line.order-num` is lexed as ONE
        # token. The period in ABL is both a statement terminator and a field
        # separator, and splitting here made the parser think a statement ended
        # mid-clause - which silently hid the NO-LOCK that followed.
        if char.isalpha() or char == "_":
            start = i
            while i < n and (source[i].isalnum() or source[i] in "_-"):
                i += 1
            # Only a period immediately followed by a letter is a qualifier;
            # `x = 5.` and end-of-statement periods are not.
            while i + 1 < n and source[i] == "." and (source[i + 1].isalpha() or source[i + 1] == "_"):
                i += 1
                while i < n and (source[i].isalnum() or source[i] in "_-"):
                    i += 1
            text = source[start:i]
            kind = TokenKind.KEYWORD if text.lower() in KEYWORDS else TokenKind.IDENTIFIER
            tokens.append(Token(kind, text, line))
            continue

        if char == ".":
            tokens.append(Token(TokenKind.PERIOD, ".", line))
            i += 1
            continue
        if char == ":":
            tokens.append(Token(TokenKind.COLON, ":", line))
            i += 1
            continue

        for op in ("<=", ">=", "<>", "=", "<", ">", "+", "-", "*", "/", "(", ")", ","):
            if source.startswith(op, i):
                tokens.append(Token(TokenKind.OPERATOR, op, line))
                i += len(op)
                break
        else:
            raise LexError(f"unexpected character {char!r} on line {line}")

    return tokens
