"""A parser for the SCIM filter subset SIMQX supports.

An actual grammar — tokenise, then parse — rather than splitting on quotes and hoping.
The inherited implementation did the latter, which meant a filter it did not understand
was silently treated as "no filter" and the provisioning system received *every* user
instead of the one it asked for. A parser that refuses what it cannot do is safer than one
that guesses, so anything outside this subset raises `invalidFilter` and says which
operator it was.

Supported: equality on a small set of attributes, combined with `and` / `or`, with
parentheses. Everything else — `co`, `sw`, `pr`, `gt`, complex attribute paths — is refused
explicitly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

_TOKEN = re.compile(
    r"""
    \s*(?:
        (?P<lparen>\()
      | (?P<rparen>\))
      | (?P<string>"(?:[^"\\]|\\.)*")
      | (?P<word>[A-Za-z_][\w.:]*)
    )
    """,
    re.VERBOSE,
)

EQUALITY: Final = 'eq'
CONJUNCTIONS: Final = frozenset({'and', 'or'})
#: Operators the specification defines and this subset does not implement. Named so the
#: error can say which one was refused rather than "invalid filter".
UNSUPPORTED_OPERATORS: Final = frozenset({'ne', 'co', 'sw', 'ew', 'pr', 'gt', 'ge', 'lt', 'le'})


class InvalidFilterError(Exception):
    """A filter this implementation will not evaluate.

    Raised rather than swallowed: a filter that is quietly ignored returns every record
    instead of the one asked for.
    """

    def __init__(self, detail: str) -> None:
        self.detail = detail
        super().__init__(detail)


@dataclass(frozen=True, slots=True)
class Equals:
    attribute: str
    value: str


@dataclass(frozen=True, slots=True)
class And:
    left: Filter
    right: Filter


@dataclass(frozen=True, slots=True)
class Or:
    left: Filter
    right: Filter


Filter = Equals | And | Or


def _tokenise(source: str) -> list[str]:
    tokens: list[str] = []
    position = 0
    while position < len(source):
        match = _TOKEN.match(source, position)
        if match is None:
            remainder = source[position:].strip()
            if not remainder:
                break
            raise InvalidFilterError(f'Cannot parse filter at {remainder[:20]!r}.')
        tokens.append(match.group().strip())
        position = match.end()
    return [token for token in tokens if token]


class _Parser:
    def __init__(self, tokens: list[str]) -> None:
        self._tokens = tokens
        self._index = 0

    def parse(self) -> Filter:
        node = self._expression()
        if self._index != len(self._tokens):
            raise InvalidFilterError(f'Unexpected trailing input at {self._tokens[self._index]!r}.')
        return node

    def _expression(self) -> Filter:
        node = self._term()
        while self._peek() in CONJUNCTIONS:
            conjunction = self._next()
            right = self._term()
            node = And(node, right) if conjunction.lower() == 'and' else Or(node, right)
        return node

    def _term(self) -> Filter:
        if self._peek() == '(':
            self._next()
            node = self._expression()
            if self._next() != ')':
                raise InvalidFilterError('Unbalanced parentheses in filter.')
            return node
        return self._comparison()

    def _comparison(self) -> Filter:
        attribute = self._next()
        if attribute in {'(', ')'} or not attribute:
            raise InvalidFilterError('Expected an attribute name in filter.')

        operator = self._next().lower()
        if operator in UNSUPPORTED_OPERATORS:
            raise InvalidFilterError(f'The {operator!r} operator is not supported; only {EQUALITY!r} is.')
        if operator != EQUALITY:
            raise InvalidFilterError(f'Expected {EQUALITY!r} after {attribute!r}, got {operator!r}.')

        literal = self._next()
        if not (literal.startswith('"') and literal.endswith('"') and len(literal) >= 2):
            raise InvalidFilterError(f'Expected a quoted value after {attribute} eq, got {literal!r}.')

        return Equals(attribute=attribute, value=literal[1:-1].replace('\\"', '"').replace('\\\\', '\\'))

    def _peek(self) -> str:
        return self._tokens[self._index].lower() if self._index < len(self._tokens) else ''

    def _next(self) -> str:
        if self._index >= len(self._tokens):
            raise InvalidFilterError('Filter ended unexpectedly.')
        token = self._tokens[self._index]
        self._index += 1
        return token


def parse(source: str) -> Filter:
    """Parse a SCIM filter, or refuse it."""
    tokens = _tokenise(source or '')
    if not tokens:
        raise InvalidFilterError('Empty filter.')
    return _Parser(tokens).parse()


def attributes(node: Filter) -> set[str]:
    """Every attribute the filter mentions, for validating against what is supported."""
    match node:
        case Equals(attribute=attribute):
            return {attribute}
        case And(left=left, right=right) | Or(left=left, right=right):
            return attributes(left) | attributes(right)
    return set()  # pragma: no cover — the union above is exhaustive


__all__ = [
    'CONJUNCTIONS',
    'EQUALITY',
    'UNSUPPORTED_OPERATORS',
    'And',
    'Equals',
    'Filter',
    'InvalidFilterError',
    'Or',
    'attributes',
    'parse',
]
