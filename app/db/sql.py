"""Small, stateful SQL compiler for DB-API parameter dialect differences.

This is intentionally not a general SQL rewriter. It only translates qmark
bind markers while respecting quoted strings, quoted identifiers, comments,
and PostgreSQL dollar-quoted blocks. Dialect-specific statements remain
explicit in backend code or migrations.
"""

import re


class SQLCompileError(ValueError):
    pass


_DOLLAR_QUOTE = re.compile(r"\$[A-Za-z_][A-Za-z0-9_]*\$|\$\$")


def compile_qmark_to_postgres(sql):
    text = str(sql)
    output = []
    index = 0
    state = "code"
    dollar_tag = None
    while index < len(text):
        char = text[index]
        following = text[index + 1] if index + 1 < len(text) else ""
        if state == "code":
            if char == "%":
                output.append("%%")
            elif char.isalpha() or char == "_":
                end = index + 1
                while end < len(text) and (
                        text[end].isalnum() or text[end] in ("_", "$")):
                    end += 1
                identifier = text[index:end]
                output.append({
                    "LIKE": "ILIKE",
                    "INSTR": "strpos",
                    "CHAR": "chr",
                }.get(identifier.upper(), identifier))
                index = end - 1
            elif char == "'":
                state = "single"
                output.append(char)
            elif char == '"':
                state = "double"
                output.append(char)
            elif char == "-" and following == "-":
                state = "line_comment"
                output.extend((char, following))
                index += 1
            elif char == "/" and following == "*":
                state = "block_comment"
                output.extend((char, following))
                index += 1
            elif char == "$":
                match = _DOLLAR_QUOTE.match(text, index)
                if match:
                    dollar_tag = match.group(0)
                    state = "dollar"
                    output.append(dollar_tag)
                    index = match.end() - 1
                else:
                    output.append(char)
            elif char == "?":
                output.append("%s")
            else:
                output.append(char)
        elif state == "single":
            output.append("%%" if char == "%" else char)
            if char == "'":
                if following == "'":
                    output.append(following)
                    index += 1
                else:
                    state = "code"
        elif state == "double":
            output.append("%%" if char == "%" else char)
            if char == '"':
                if following == '"':
                    output.append(following)
                    index += 1
                else:
                    state = "code"
        elif state == "line_comment":
            output.append("%%" if char == "%" else char)
            if char in "\r\n":
                state = "code"
        elif state == "block_comment":
            output.append("%%" if char == "%" else char)
            if char == "*" and following == "/":
                output.append(following)
                index += 1
                state = "code"
        elif state == "dollar":
            if dollar_tag and text.startswith(dollar_tag, index):
                output.append(dollar_tag)
                index += len(dollar_tag) - 1
                state = "code"
                dollar_tag = None
            else:
                output.append("%%" if char == "%" else char)
        index += 1
    if state in ("single", "double", "block_comment", "dollar"):
        raise SQLCompileError(f"unterminated SQL {state}")
    return "".join(output)
