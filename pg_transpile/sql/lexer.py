"""A small source-position-preserving lexer for the supported SQL subset."""

from dataclasses import dataclass
from enum import Enum

from .keywords import KEYWORD_VOCABULARY

from .errors import TranspileError


class TokenKind(Enum):
    KEYWORD = "keyword"
    IDENTIFIER = "identifier"
    QUOTED_IDENTIFIER = "quoted_identifier"
    PARAMETER = "parameter"
    GLOBAL_VARIABLE = "global_variable"
    STRING = "string"
    NUMBER = "number"
    SYMBOL = "symbol"
    EOF = "eof"


@dataclass(frozen=True)
class Token:
    kind: TokenKind
    text: str
    start: int
    end: int


def tokenize(source: str) -> tuple[Token, ...]:
    tokens: list[Token] = []
    i = 0
    while i < len(source):
        char = source[i]
        if char.isspace():
            i += 1
            continue
        if source.startswith("--", i):
            newline = source.find("\n", i + 2)
            i = len(source) if newline < 0 else newline + 1
            continue
        if source.startswith("/*", i):
            start = i
            depth = 1
            i += 2
            while i < len(source) and depth:
                if source.startswith("/*", i):
                    depth += 1
                    i += 2
                elif source.startswith("*/", i):
                    depth -= 1
                    i += 2
                else:
                    i += 1
            if depth:
                raise TranspileError("Comentário de bloco não terminado", source, start)
            continue

        start = i
        if char == "[":
            i += 1
            value = []
            while i < len(source):
                if source.startswith("]]", i):
                    value.append("]")
                    i += 2
                elif source[i] == "]":
                    i += 1
                    break
                else:
                    value.append(source[i])
                    i += 1
            else:
                raise TranspileError("Identificador entre colchetes não terminado", source, start)
            tokens.append(Token(TokenKind.QUOTED_IDENTIFIER, "".join(value), start, i))
            continue

        if char == '"':
            i += 1
            value = []
            while i < len(source):
                if source.startswith('""', i):
                    value.append('"')
                    i += 2
                elif source[i] == '"':
                    i += 1
                    break
                else:
                    value.append(source[i])
                    i += 1
            else:
                raise TranspileError("Identificador entre aspas não terminado", source, start)
            tokens.append(Token(TokenKind.QUOTED_IDENTIFIER, "".join(value), start, i))
            continue

        if char in "Nn" and i + 1 < len(source) and source[i + 1] == "'":
            i += 1
            token, i = _read_string(source, i, start)
            tokens.append(token)
            continue
        if char == "'":
            token, i = _read_string(source, i, start)
            tokens.append(token)
            continue

        if char == "@":
            i += 1
            kind = TokenKind.PARAMETER
            if i < len(source) and source[i] == "@":
                kind = TokenKind.GLOBAL_VARIABLE
                i += 1
            name_start = i
            if i >= len(source) or not _parameter_start(source[i]):
                raise TranspileError("Parâmetro T-SQL inválido", source, start)
            i += 1
            while i < len(source) and _identifier_continue(source[i]):
                i += 1
            tokens.append(Token(kind, source[name_start:i], start, i))
            continue

        if char.isdigit():
            i += 1
            while i < len(source) and source[i].isdigit():
                i += 1
            if i + 1 < len(source) and source[i] == "." and source[i + 1].isdigit():
                i += 1
                while i < len(source) and source[i].isdigit():
                    i += 1
            tokens.append(Token(TokenKind.NUMBER, source[start:i], start, i))
            continue

        if _identifier_start(char):
            i += 1
            while i < len(source) and _identifier_continue(source[i]):
                i += 1
            text = source[start:i]
            kind = TokenKind.KEYWORD if text.upper() in KEYWORD_VOCABULARY else TokenKind.IDENTIFIER
            tokens.append(Token(kind, text, start, i))
            continue

        operator = next(
            (candidate for candidate in ("<=", ">=", "<>", "!=", "!<", "!>") if source.startswith(candidate, i)),
            None,
        )
        if operator:
            i += len(operator)
            tokens.append(Token(TokenKind.SYMBOL, operator, start, i))
            continue
        if char in "(),.;+-*/%=<>":
            i += 1
            tokens.append(Token(TokenKind.SYMBOL, char, start, i))
            continue
        raise TranspileError("Caractere não suportado", source, start)

    tokens.append(Token(TokenKind.EOF, "", len(source), len(source)))
    return tuple(tokens)


def _read_string(source: str, i: int, start: int) -> tuple[Token, int]:
    i += 1  # opening apostrophe
    value = []
    while i < len(source):
        if source.startswith("''", i):
            value.append("''")
            i += 2
        elif source[i] == "'":
            i += 1
            return Token(TokenKind.STRING, "".join(value), start, i), i
        else:
            value.append(source[i])
            i += 1
    raise TranspileError("Literal de texto não terminado", source, start)


def _identifier_start(char: str) -> bool:
    return char in "_#" or char.isalpha()


def _parameter_start(char: str) -> bool:
    return char == "_" or char.isalpha()


def _identifier_continue(char: str) -> bool:
    return char == "_" or char.isalnum() or char in "$#"
