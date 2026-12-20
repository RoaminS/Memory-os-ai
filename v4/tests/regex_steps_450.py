"""4.5.0, Lot 1: ``Counting``, a compiled pattern that COUNTS the steps of its backtracking search (never a clock).

Not a test module. The C engine of ``re`` does not say how many steps it took; this one walks the same parse tree
(``re._parser``) with the same rules: leftmost start, first branch first, greedy then backtracking, possessive and
atomic parts never re-entered. One step is one character (or one zero-width check) examined. It offers the calls
``secret_guard`` makes (``finditer``, ``match``, ``search``, ``fullmatch``, ``sub``) and returns the real ``re.Match``
objects: every span it finds is asserted equal to the one of the C engine, so the count is that of the same search.

An attempt that looked at a few characters only is remembered by those characters: one megabyte of a repeated text
costs seconds, not hours; its steps are still counted each time.
"""
from __future__ import annotations

import re
from re import _constants as c, _parser as parser

WINDOW = 24


def _single(code, argument, flags):
    """The test of one character for a node that consumes exactly one, or None."""
    fold = flags & re.IGNORECASE
    if code is c.LITERAL or code is c.NOT_LITERAL or code is c.IN or code is c.ANY:
        source = re.compile(_source(code, argument), flags & (re.IGNORECASE | re.DOTALL))
        known = {}

        def test(char):
            if char not in known:
                known[char] = source.match(char) is not None
            return known[char]
        return test
    assert not fold or code is not c.CATEGORY
    return None


def _source(code, argument) -> str:
    if code is c.ANY:
        return "."
    if code is c.LITERAL:
        return re.escape(chr(argument))
    if code is c.NOT_LITERAL:
        return f"[^{re.escape(chr(argument))}]"
    parts, negate = [], ""
    for kind, value in argument:
        if kind is c.NEGATE:
            negate = "^"
        elif kind is c.LITERAL:
            parts.append(re.escape(chr(value)))
        elif kind is c.RANGE:
            parts.append(re.escape(chr(value[0])) + "-" + re.escape(chr(value[1])))
        else:
            parts.append({c.CATEGORY_SPACE: r"\s", c.CATEGORY_NOT_SPACE: r"\S", c.CATEGORY_DIGIT: r"\d",
                          c.CATEGORY_WORD: r"\w"}[value])
    return f"[{negate}{''.join(parts)}]"


class Steps:
    """The shared counter of a family of patterns."""

    def __init__(self):
        self.count = 0


class Counting:
    def __init__(self, pattern: re.Pattern, steps: Steps):
        self.real, self.steps = pattern, steps
        self.pattern, self.flags, self.groupindex = pattern.pattern, pattern.flags, pattern.groupindex
        self.width = parser.parse(pattern.pattern, pattern.flags).getwidth()
        tree = parser.parse(pattern.pattern, pattern.flags & ~re.UNICODE)
        self.program = self._sequence(list(tree), tree.state.flags, self._accept)
        self.seen = {}

    # Each compiled node is ``run(i) -> end or None``, its continuation included.
    def _accept(self, i):
        return i if self.must_end is None or i == self.must_end else None

    def _char(self, i, test):
        self.steps.count += 1
        self.reach = max(self.reach, i)
        return i < self.end and test(self.text[i])

    def _sequence(self, nodes, flags, after):
        for code, argument in reversed(nodes):
            after = self._node(code, argument, flags, after)
        return after

    def _atomic(self, nodes, flags):
        """The sequence alone, its first way to match only."""
        return self._sequence(nodes, flags, lambda i: i)

    def _node(self, code, argument, flags, after):
        test = _single(code, argument, flags)
        if test is not None:
            return lambda i: after(i + 1) if self._char(i, test) else None
        if code is c.SUBPATTERN:
            group, add, remove, inner = argument
            if group is None:
                return self._sequence(list(inner), (flags | add) & ~remove, after)

            def opened(i, name=group):
                self.groups[name] = (i, None)
                return body(i)

            def closed(i, name=group):
                self.groups[name] = (self.groups[name][0], i)
                return after(i)
            body = self._sequence(list(inner), (flags | add) & ~remove, closed)
            return opened
        if code is c.BRANCH:
            branches = [self._sequence(list(branch), flags, after) for branch in argument[1]]
            return lambda i: next((end for branch in branches if (end := branch(i)) is not None), None)
        if code is c.ATOMIC_GROUP:
            inner = self._atomic(list(argument), flags)
            return lambda i: None if (end := inner(i)) is None else after(end)
        if code in (c.ASSERT, c.ASSERT_NOT):
            direction, sub = argument
            width = sub.getwidth()[1] if direction < 0 else 0
            inner, wanted = self._atomic(list(sub), flags), code is c.ASSERT

            def asserted(i):
                found = i - width >= 0 and inner(i - width) is not None
                return after(i) if found is wanted else None
            return asserted
        if code is c.GROUPREF:
            def reference(i):
                start, stop = self.groups[argument]
                self.steps.count += stop - start
                self.reach = max(self.reach, i + stop - start)
                return after(i + stop - start) if self.text[i:i + stop - start] == self.text[start:stop] else None
            return reference
        if code in (c.MAX_REPEAT, c.POSSESSIVE_REPEAT):
            least, most, sub = argument
            inner = self._atomic(list(sub), flags)

            def repeated(i):
                ends = [i]
                while most is c.MAXREPEAT or len(ends) <= most:
                    end = inner(ends[-1])
                    if end is None or end == ends[-1]:
                        break
                    ends.append(end)
                if code is c.POSSESSIVE_REPEAT:
                    return after(ends[-1]) if len(ends) > least else None
                while len(ends) > least:
                    end = after(ends.pop())
                    if end is not None:
                        return end
                return None
            return repeated
        raise NotImplementedError(str(code))

    def _attempt(self, text, i, end, must_end=None):
        key = None
        if end == len(text) and must_end is None:
            key = (text[max(0, i - 4):i + WINDOW], min(i, 4))
            if key in self.seen:
                length, steps = self.seen[key]
                self.steps.count += steps
                return None if length is None else i + length
        before, self.reach = self.steps.count, i
        self.text, self.end, self.must_end, self.groups = text, end, must_end, {}
        found = self.program(i)
        if key is not None and self.reach < i + WINDOW and (self.reach < end or end - i < WINDOW):
            self.seen[key] = (None if found is None else found - i, self.steps.count - before)
        return found

    def _search(self, text, start, end):
        for i in range(start, end + 1):
            found = self._attempt(text, i, end)
            if found is not None:
                return i, found
        return None

    def _same(self, mine, real):
        assert mine == (None if real is None else real.span()), (self.pattern[:40], mine, real)
        return real

    def match(self, text, start=0, end=None):
        end = len(text) if end is None else end
        found = self._attempt(text, start, end)
        return self._same(None if found is None else (start, found), self.real.match(text, start, end))

    def fullmatch(self, text, start=0, end=None):
        end = len(text) if end is None else end
        found = self._attempt(text, start, end, must_end=end)
        return self._same(None if found is None else (start, found), self.real.fullmatch(text, start, end))

    def search(self, text, start=0, end=None):
        end = len(text) if end is None else end
        return self._same(self._search(text, start, end), self.real.search(text, start, end))

    def finditer(self, text):
        start = 0
        for real in self.real.finditer(text):
            self._same(self._search(text, start, len(text)), real)
            yield real
            start = real.end()
        assert self._search(text, start, len(text)) is None

    def sub(self, replacement, text):
        for _match in self.finditer(text):
            pass
        return self.real.sub(replacement, text)
