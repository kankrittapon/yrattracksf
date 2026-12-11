"""Statically unpack a HippoJs / Dean-Edwards-style ``eval(function(E,I,A,D,J,K,L,H){...}('payload', 'w1|w2'.split('|'), N, N, /[\\w\\$]+/g, {}, {}, []))`` file.

Pure string processing in Python: nothing from the packed file is executed. The packer's
decoder maps every identifier token in the payload through a dictionary whose keys are the
packer's base-64 counter (C(n) -> word[n-1]); this re-implements that mapping.

    python3 -I unpack_hippo.py appX.min.js appX.unpacked.js
"""
import re
import sys

# Object.prototype names: the JS decoder keeps these tokens as-is (L[token] is truthy for them)
PROTO = {"constructor", "__proto__", "hasOwnProperty", "isPrototypeOf", "propertyIsEnumerable",
         "toLocaleString", "toString", "valueOf", "__defineGetter__", "__defineSetter__",
         "__lookupGetter__", "__lookupSetter__"}


def read_js_string(src: str, start: int) -> tuple[str, int]:
    """Parse a single-quoted JS string literal starting at src[start] == "'"; return (value, index after it)."""
    assert src[start] == "'"
    out, i = [], start + 1
    simple = {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}
    while True:
        c = src[i]
        if c == "'":
            return "".join(out), i + 1
        if c == "\\":
            n = src[i + 1]
            if n in simple:
                out.append(simple[n]); i += 2
            elif n == "x":
                out.append(chr(int(src[i + 2:i + 4], 16))); i += 4
            elif n == "u":
                out.append(chr(int(src[i + 2:i + 6], 16))); i += 6
            elif n in "\r\n":  # line continuation
                i += 2
            else:
                out.append(n); i += 2
        else:
            out.append(c); i += 1


def key(n: int) -> str:
    if n < 62:
        return chr(n + 65) if n < 26 else chr(n + 71) if n < 52 else chr(n - 4)
    if n < 63:
        return "_"
    if n < 64:
        return "$"
    return key(n >> 6) + key(n & 63)


def unpack(src: str) -> str:
    i = src.index("eval(function(")
    p = src.index("}('", i) + 2
    payload, j = read_js_string(src, p)
    words_start = src.index("'", j)
    words_str, k = read_js_string(src, words_start)
    words = words_str.split("|")
    m = re.match(r"\.split\('\|'\),(\d+),(\d+),", src[k:])
    count = int(m.group(1))
    table = {key(n): words[n - 1] for n in range(1, count + 1)}

    def sub(t: re.Match) -> str:
        tok = t.group(0)
        if tok in PROTO:
            return tok
        return table.get(tok) or tok

    return re.sub(r"[\w$]+", sub, payload)


if __name__ == "__main__":
    text = open(sys.argv[1], encoding="utf-8").read()
    result = unpack(text)
    open(sys.argv[2], "w", encoding="utf-8").write(result)
    print(f"unpacked {len(text)} -> {len(result)} chars")
