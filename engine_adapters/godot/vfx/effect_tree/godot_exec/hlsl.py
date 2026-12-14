# -*- coding: utf-8 -*-
"""HLSL snippet -> Godot shading language, for `custom_material.hlsl`.

The snippet is the body a tree writes for the UE custom-material node: a few statements that read `uv`, `TreeTime`,
`env`, `m`, `Fres` (and `a`, `col`, `idx`, `prog` on cards) and assign `em` / `op`. The translation works on tokens:

  * types      float2/3/4 -> vec2/3/4, int2.. -> ivec.., float3x3 -> mat3, half / fixed / double -> float
  * functions  lerp -> mix, frac -> fract, atan2 -> atan, rsqrt -> inversesqrt, ddx / ddy -> dFdx / dFdy,
               saturate(x) -> clamp(x, 0.0, 1.0), fmod(a, b) -> a - b * trunc(a / b), mul(a, b) -> a * b,
               rcp, log10, clip, pow (mixed vector / scalar arguments, see POW below)
  * textures   Texture2DSample(T, TSampler, uv), Texture2DSampleLevel, tex2D, T.Sample(S, uv) -> _tx(T, uv)
  * numbers    1.0f -> 1.0, .5 -> 0.5; integer literals become floats outside integer context (HLSL converts them
               implicitly, Godot does not). Integer context: array indices, `int` declarations, `for (int ...)` headers.
               A variable declared `int` is wrapped in float() where it is used in a float expression.
  * casts      (float3)x -> vec3(x), (int)x -> int(x)
  * `float3 c = 1.0;` -> `vec3 c = vec3(1.0);`

What it does not do: infer expression types. HLSL that relies on other implicit conversions (a vector truncated on
assignment, a bool used as a number, `%` on floats) fails to compile in Godot; the error then lands in the report.
"""
import re

_TOK = re.compile(r"""
    (?P<ws>\s+)
  | (?P<lc>//[^\n]*)
  | (?P<bc>/\*.*?\*/)
  | (?P<num>0[xX][0-9a-fA-F]+[uU]?|(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?[fFhHuUlL]?)
  | (?P<id>[A-Za-z_]\w*)
  | (?P<op><<=|>>=|\+\+|--|&&|\|\||[<>=!+\-*/%&|^]=|<<|>>|[-+*/%<>=!&|^~?:;,.(){}\[\]\#])
""", re.X | re.S)

TYPES = {"float2": "vec2", "float3": "vec3", "float4": "vec4", "half": "float", "half2": "vec2", "half3": "vec3",
         "half4": "vec4", "fixed": "float", "fixed2": "vec2", "fixed3": "vec3", "fixed4": "vec4", "double": "float",
         "int2": "ivec2", "int3": "ivec3", "int4": "ivec4", "uint2": "uvec2", "uint3": "uvec3", "uint4": "uvec4",
         "bool2": "bvec2", "bool3": "bvec3", "bool4": "bvec4",
         "float2x2": "mat2", "float3x3": "mat3", "float4x4": "mat4"}
_GD_TYPES = {"float", "int", "uint", "bool", "vec2", "vec3", "vec4", "ivec2", "ivec3", "ivec4", "uvec2", "uvec3", "uvec4",
             "bvec2", "bvec3", "bvec4", "mat2", "mat3", "mat4"}
_INT_TYPES = {"int", "uint", "ivec2", "ivec3", "ivec4", "uvec2", "uvec3", "uvec4"}
_VEC_TYPES = {"vec2", "vec3", "vec4"}
FUNCS = {"lerp": "mix", "frac": "fract", "atan2": "atan", "rsqrt": "inversesqrt", "ddx": "dFdx", "ddy": "dFdy"}
_ASSIGN = {"=", "+=", "-=", "*=", "/=", "%=", "++", "--", "<<=", ">>=", "&=", "|=", "^="}
_DROP = {"static", "uniform", "inline", "precise", "nointerpolation"}

# pow(x, y): HLSL promotes a scalar exponent to the base's size, Godot wants both of one type. Without expression
# types the only safe form is per component for scalars, so pow goes through _pw, which HELPERS overloads.
HELPERS = """
vec4 _tx(sampler2D t, vec2 p) { vec4 c = texture(t, p); return vec4(mix(c.rgb / 12.92, pow((c.rgb + 0.055) / 1.055, vec3(2.4)), step(vec3(0.04045), c.rgb)), c.a); }
vec4 _txl(sampler2D t, vec2 p, float l) { vec4 c = textureLod(t, p, l); return vec4(mix(c.rgb / 12.92, pow((c.rgb + 0.055) / 1.055, vec3(2.4)), step(vec3(0.04045), c.rgb)), c.a); }
float _pw(float a, float b) { return pow(a, b); }
vec2 _pw(vec2 a, float b) { return pow(a, vec2(b)); }
vec3 _pw(vec3 a, float b) { return pow(a, vec3(b)); }
vec4 _pw(vec4 a, float b) { return pow(a, vec4(b)); }
vec2 _pw(vec2 a, vec2 b) { return pow(a, b); }
vec3 _pw(vec3 a, vec3 b) { return pow(a, b); }
vec4 _pw(vec4 a, vec4 b) { return pow(a, b); }
"""


class HlslError(ValueError):
    pass


def _tokens(code):
    out, pos = [], 0
    while pos < len(code):
        m = _TOK.match(code, pos)
        if not m:
            raise HlslError(f"cannot read the HLSL at: {code[pos:pos + 24]!r}")
        pos = m.end()
        k = m.lastgroup
        if k in ("ws", "lc", "bc"):
            continue
        out.append((k, m.group()))
    return _no_attributes(out)


_ATTRIBUTES = {"unroll", "loop", "branch", "flatten", "fastopt", "allow_uav_condition", "call", "forcecase"}


def _no_attributes(toks):
    """Drops the compiler hints HLSL puts before a loop or a branch: [unroll], [unroll(8)], [loop], [branch], [flatten]."""
    out, i, n = [], 0, len(toks)
    while i < n:
        if toks[i][1] == "[" and i + 2 < n and toks[i + 1][1] in _ATTRIBUTES and (not out or out[-1][1] in (";", "{", "}", ")")):
            j = i + 2
            if toks[j][1] == "(":
                j = _match(toks, j) + 1
            if j < n and toks[j][1] == "]":
                i = j + 1
                continue
        out.append(toks[i])
        i += 1
    return out


def _match(toks, i):
    """Index of the bracket that closes toks[i]."""
    close = {"(": ")", "[": "]", "{": "}"}[toks[i][1]]
    depth = 0
    for j in range(i, len(toks)):
        t = toks[j][1]
        if t == toks[i][1]:
            depth += 1
        elif t == close:
            depth -= 1
            if depth == 0:
                return j
    raise HlslError(f"unbalanced {toks[i][1]!r}")


def _split(toks, sep=","):
    """Split a token list at top-level separators."""
    parts, cur, depth = [], [], 0
    for t in toks:
        if t[1] in "([{":
            depth += 1
        elif t[1] in ")]}":
            depth -= 1
        if t[1] == sep and depth == 0:
            parts.append(cur)
            cur = []
        else:
            cur.append(t)
    parts.append(cur)
    return parts


def _num(text, intctx):
    if text[:2].lower() == "0x":
        return text
    unsigned = text[-1] in "uU"
    body = text.rstrip("fFhHuUlL")
    if "." not in body and "e" not in body.lower():
        if unsigned:
            return body + "u"
        return body if intctx else body + ".0"
    if body.startswith("."):
        body = "0" + body
    mant, exp = (re.split(r"[eE]", body) + [""])[:2]
    if mant.endswith("."):
        mant += "0"
    if "." not in mant:
        mant += ".0"
    return mant + ("e" + exp if exp else "")


def _type(name):
    name = TYPES.get(name, name)
    return name if name in _GD_TYPES else None


class _Tr:
    def __init__(self):
        self.ints = set()

    def _operand_end(self, toks, i):
        """End (exclusive) of the operand that starts at toks[i]: unary signs, a primary, then calls / indices / members."""
        n = len(toks)
        while i < n and toks[i][1] in ("-", "+", "!", "~"):
            i += 1
        if i >= n:
            raise HlslError("a cast with nothing after it")
        if toks[i][1] == "(":
            i = _match(toks, i) + 1
        else:
            i += 1
        while i < n:
            t = toks[i][1]
            if t in ("(", "["):
                i = _match(toks, i) + 1
            elif t == "." and i + 1 < n and toks[i + 1][0] == "id":
                i += 2
            else:
                break
        return i

    def _decl_names(self, toks):
        """Variables declared by `int a = .., b = ..` (toks start after the type)."""
        for part in _split(toks):
            if part and part[0][0] == "id":
                self.ints.add(part[0][1])

    def _intlike(self, toks):
        """Only integer variables, integer literals and int(..) casts: the operand of an integer `%`."""
        i, n, seen = 0, len(toks), False
        while i < n:
            k, t = toks[i]
            if k == "id" and t in ("int", "uint") and i + 1 < n and toks[i + 1][1] == "(":
                i = _match(toks, i + 1) + 1
                seen = True
                continue
            if k == "id" and t not in self.ints:
                return False
            if k == "num" and t[:2].lower() != "0x" and re.search(r"[.eEfFhH]", t):
                return False
            seen = seen or k in ("id", "num")
            i += 1
        return seen

    _MOD_STOP = {"=", "+=", "-=", "*=", "/=", "%=", "==", "!=", "<", ">", "<=", ">=", "&&", "||", "?", ":", ",", ";", "{", "}",
                 "return", "&", "|", "^", "<<", ">>", "<<=", ">>=", "&=", "|=", "^="}

    def _mod(self, toks, intctx):
        """HLSL takes `%` on floats (fmod), Godot only on integers. A top-level `a % b` whose operands are not both
        integers becomes fmod(a, b); an integer one in a float statement is wrapped in float(..). `a %= b` likewise."""
        while True:
            depth, at = 0, -1
            for i, (k, t) in enumerate(toks):
                if t in ("(", "[", "{"):
                    depth += 1
                elif t in (")", "]", "}"):
                    depth -= 1
                elif depth == 0 and k == "op" and t in ("%", "%="):
                    at = i
                    break
            if at < 0 or intctx:
                return toks
            if toks[at][1] == "%=":
                lhs, rhs = toks[:at], toks[at + 1:]
                return self._mod(lhs + [("op", "="), ("id", "fmod"), ("op", "(")] + lhs + [("op", ",")] + rhs + [("op", ")")], intctx)
            j, a0 = at - 1, 0
            while j >= 0:
                t = toks[j][1]
                if t in (")", "]"):
                    d = 0
                    while j >= 0:
                        d += toks[j][1] in (")", "]")
                        d -= toks[j][1] in ("(", "[")
                        if d == 0:
                            break
                        j -= 1
                    if j < 0:
                        raise HlslError("unbalanced bracket before %")
                elif t in self._MOD_STOP or (t in ("+", "-") and j > 0 and (toks[j - 1][0] in ("id", "num", "raw") and toks[j - 1][1] != "return"
                                                                         or toks[j - 1][1] in (")", "]"))):
                    a0 = j + 1
                    break
                j -= 1
            b1 = self._operand_end(toks, at + 1)
            A, B = toks[a0:at], toks[at + 1:b1]
            if not A or not B:
                raise HlslError("% with a missing operand")
            if self._intlike(A) and self._intlike(B):
                mid = [("raw", f"float(({self.expr(A, True)}) % ({self.expr(B, True)}))")]
            else:
                mid = [("id", "fmod"), ("op", "(")] + A + [("op", ",")] + B + [("op", ")")]
            toks = toks[:a0] + mid + toks[b1:]

    def expr(self, toks, intctx=False):
        toks = self._mod(list(toks), intctx)
        out, i, n = [], 0, len(toks)
        while i < n:
            k, t = toks[i]
            nxt = toks[i + 1][1] if i + 1 < n else ""
            prev = toks[i - 1][1] if i else ""
            if k == "num":
                out.append(_num(t, intctx))
            elif t == "(" and i + 2 < n and toks[i + 2][1] == ")" and _type(toks[i + 1][1]) and i + 3 < n \
                    and (toks[i + 3][0] in ("id", "num") or toks[i + 3][1] in ("(", "-", "+", "!")):
                ty = _type(toks[i + 1][1])                                  # C-style cast
                j = self._operand_end(toks, i + 3)
                out.append(f"{ty}({self.expr(toks[i + 3:j], False)})")
                i = j
                continue
            elif t == "(":
                j = _match(toks, i)
                out.append("(" + self.expr(toks[i + 1:j], intctx) + ")")
                i = j
            elif t == "[":
                j = _match(toks, i)
                out.append("[" + self.expr(toks[i + 1:j], True) + "]")
                i = j
            elif k == "id" and prev == ".":
                out.append(t)                                               # member / swizzle
            elif k == "id" and nxt == "." and i + 3 < n and toks[i + 2][1] in ("Sample", "SampleLevel") and toks[i + 3][1] == "(":
                j = _match(toks, i + 3)                                     # T.Sample(S, uv)
                args = _split(toks[i + 4:j])
                lod = toks[i + 2][1] == "SampleLevel"
                if len(args) != (3 if lod else 2):
                    raise HlslError(f"{t}.{toks[i + 2][1]} takes {(3 if lod else 2)} arguments")
                out.append((f"_txl({t}, {self.expr(args[1])}, {self.expr(args[2])})" if lod else f"_tx({t}, {self.expr(args[1])})"))
                i = j
            elif k == "id" and nxt == "(" and t in _SPECIAL:
                j = _match(toks, i + 1)
                args = [a for a in _split(toks[i + 2:j])]
                out.append(_SPECIAL[t](self, t, args))
                i = j
            elif k == "id" and t in _DROP:
                pass
            elif k == "id" and t in TYPES:
                out.append(TYPES[t])
            elif k == "id" and t in FUNCS and nxt == "(":
                out.append(FUNCS[t])
            elif k == "id" and t in self.ints and not intctx and nxt not in _ASSIGN and prev not in ("++", "--"):
                out.append(f"float({t})")
            else:
                out.append(t)
            i += 1
        return _join(out)

    def block(self, toks):
        """Statements: decides the integer context statement by statement."""
        out, i, n = [], 0, len(toks)
        while i < n:
            k, t = toks[i]
            if t in ("{", "}"):
                out.append(t)
                i += 1
                continue
            if t == "for" and i + 1 < n and toks[i + 1][1] == "(":
                j = _match(toks, i + 1)
                parts = _split(toks[i + 2:j], ";")
                if len(parts) != 3:
                    raise HlslError("a for header needs three parts")
                ty = _type(parts[0][0][1]) if parts[0] else None
                isint = ty in _INT_TYPES or (parts[0] and parts[0][0][1] in self.ints)
                if ty in _INT_TYPES:
                    self._decl_names(parts[0][1:])
                out.append("for (" + "; ".join(self.expr(p, bool(isint)) for p in parts) + ")")
                i = j + 1
                continue
            if t in ("if", "while") and i + 1 < n and toks[i + 1][1] == "(":
                j = _match(toks, i + 1)
                out.append(f"{t} (" + self.expr(toks[i + 2:j]) + ")")
                i = j + 1
                continue
            if t in ("else", "do"):
                out.append(t)
                i += 1
                continue
            j = i                                                           # one statement, up to its `;`
            depth = 0
            while j < n and not (toks[j][1] == ";" and depth == 0):
                if toks[j][1] in "([":
                    depth += 1
                elif toks[j][1] in ")]":
                    depth -= 1
                elif toks[j][1] in "{}" and depth == 0 and not self._is_init(toks, i, j):
                    break
                elif toks[j][1] == "{":
                    j = _match(toks, j)
                j += 1
            stmt = toks[i:j]
            if stmt:
                out.append(self.statement(stmt) + (";" if j < n and toks[j][1] == ";" else ""))
            i = j + 1 if j < n and toks[j][1] == ";" else j
        return "\n".join(out)

    @staticmethod
    def _is_init(toks, i, j):
        """A `{` that opens an array initialiser (`float a[2] = {..}`), not a block."""
        return toks[j][1] == "{" and j > i and toks[j - 1][1] == "="

    def statement(self, stmt):
        head = [x for x in stmt if x[1] not in _DROP and x[1] != "const"]
        ty = _type(head[0][1]) if head else None
        if ty in _INT_TYPES and len(head) > 1 and head[1][0] == "id":
            self._decl_names(head[1:])
            return self.expr(stmt, True)
        if head and head[0][1] in self.ints and len(head) > 1 and head[1][1] in _ASSIGN:
            return self.expr(stmt, True)
        if ty in _VEC_TYPES and len(head) == 4 and head[1][0] == "id" and head[2][1] == "=" and head[3][0] == "num":
            pre = "const " if any(x[1] == "const" for x in stmt) else ""    # float3 c = 1.0;
            return f"{pre}{ty} {head[1][1]} = {ty}({_num(head[3][1], False)})"
        return self.expr(stmt, False)


_BIN = {"+", "-", "*", "/", "%", "=", "==", "!=", "<", ">", "<=", ">=", "&&", "||", "?", ":", ",", "(", "[", "{", ";",
        "+=", "-=", "*=", "/=", "return", "&", "|", "^", "<<", ">>", "!", "~"}


def _join(parts):
    """Put the pieces back together: no space inside calls, indices and members, none after a unary sign."""
    s, prev, glue = "", "", False
    for p in parts:
        unary = p in ("-", "+", "!", "~", "++", "--") and (not prev or prev in _BIN)
        if not s or glue:
            s += p
        elif p in (",", ";", ")", "]", ".") or prev in ("(", "[", ".") or (p in ("++", "--") and not unary):
            s += p
        elif p[0] in "([" and (re.fullmatch(r"\w+", prev) and prev not in ("return", "if", "for", "while", "else") or prev in (")", "]")):
            s += p
        else:
            s += " " + p
        glue = unary
        prev = p if len(p) < 3 or not p[0] in "([" else ")"
    return s


def _need(name, args, n):
    if len(args) != n or any(not a for a in args):
        raise HlslError(f"{name} takes {n} argument{'s' if n > 1 else ''}")


def _saturate(tr, name, args):
    _need(name, args, 1)
    return f"clamp({tr.expr(args[0])}, 0.0, 1.0)"


def _fmod(tr, name, args):
    _need(name, args, 2)
    a, b = tr.expr(args[0]), tr.expr(args[1])
    return f"(({a}) - ({b}) * trunc(({a}) / ({b})))"


def _mul(tr, name, args):
    _need(name, args, 2)
    return f"(({tr.expr(args[0])}) * ({tr.expr(args[1])}))"


def _rcp(tr, name, args):
    _need(name, args, 1)
    return f"(1.0 / ({tr.expr(args[0])}))"


def _log10(tr, name, args):
    _need(name, args, 1)
    return f"(log({tr.expr(args[0])}) * 0.4342944819)"


def _clip(tr, name, args):
    _need(name, args, 1)
    return f"if (({tr.expr(args[0])}) < 0.0) discard"


def _pow(tr, name, args):
    _need(name, args, 2)
    return f"_pw({tr.expr(args[0])}, {tr.expr(args[1])})"


def _sample(tr, name, args):
    lod = name in ("Texture2DSampleLevel", "tex2Dlod")
    want = {"Texture2DSample": 3, "Texture2DSampleLevel": 4, "tex2D": 2}.get(name)
    _need(name, args, want)
    tex = tr.expr(args[0])
    if not re.fullmatch(r"[A-Za-z_]\w*", tex):
        raise HlslError(f"{name}: the first argument must be a texture name")
    if lod:
        return f"_txl({tex}, {tr.expr(args[2])}, {tr.expr(args[3])})"
    return f"_tx({tex}, {tr.expr(args[-1])})"


_SPECIAL = {"saturate": _saturate, "fmod": _fmod, "mul": _mul, "rcp": _rcp, "log10": _log10, "clip": _clip, "pow": _pow,
            "Texture2DSample": _sample, "Texture2DSampleLevel": _sample, "tex2D": _sample}


def _rename(toks, taken):
    """Variables the snippet declares under a name the shader already uses get a suffix (Godot rejects the shadowing)."""
    clash = set()
    for i in range(1, len(toks) - 1):
        if toks[i][0] == "id" and toks[i][1] in taken and _type(toks[i - 1][1]) and toks[i + 1][1] in ("=", ";", ",", "[", ")"):
            clash.add(toks[i][1])
    if not clash:
        return toks
    return [(k, t + "_u") if k == "id" and t in clash and (i == 0 or toks[i - 1][1] != ".") else (k, t)
            for i, (k, t) in enumerate(toks)]


_KEYWORDS = {"if", "else", "for", "while", "do", "return", "break", "continue", "true", "false", "const", "in", "out",
             "inout", "void", "discard", "struct", "switch", "case", "default"}


def _unknown(toks, known):
    """A variable the snippet reads without declaring it, when it is not one the shader provides. Function calls are
    left to the engine. Anything after a type or a comma counts as declared, so this errs on the side of passing."""
    declared = {toks[i][1] for i in range(1, len(toks))
                if toks[i][0] == "id" and (_type(toks[i - 1][1]) or toks[i - 1][1] == ",")}
    for i, (k, t) in enumerate(toks):
        if k != "id" or t in known or t in declared or t in _KEYWORDS or t in _DROP or _type(t) or t.endswith("Sampler"):
            continue
        if (i and toks[i - 1][1] == ".") or (i + 1 < len(toks) and toks[i + 1][1] == "("):
            continue
        return t
    return None


def to_godot(code, taken=(), known=None):
    """HLSL statements -> Godot shader statements. Raises HlslError on text it cannot read.
    taken: names of the shader's uniforms and functions; a variable the snippet declares with one of them is renamed.
    known: when given, the variables the snippet may read besides its own (the shader's inputs and uniforms); a name
    outside them raises HlslError, so the caller can keep the default material instead of a shader the engine rejects."""
    toks = _tokens(str(code or ""))
    if known is not None:
        bad = _unknown(toks, set(known) | set(taken))
        if bad:
            raise HlslError(f"'{bad}' is not a variable the material provides")
    return _Tr().block(_rename(toks, set(taken)))
