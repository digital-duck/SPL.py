"""SPL source post-processing shared by text2spl and mmd2spl."""




# ------------------------------------------------------------------ #
# SPL Formatter                                                        #
# ------------------------------------------------------------------ #

def format_spl(spl_code: str) -> str:
    """Apply cosmetic formatting to generated SPL source.

    Rules:
    1. Put RETURNS <type> AS $$ on its own line after the closing paren
       of a CREATE FUNCTION signature, for readability.
    2. Escape bare single quotes inside $$ prompt bodies as '' so the SPL
       lexer does not treat them as unterminated string literals.
    """
    import re as _re

    # Rule 1: split RETURNS onto its own line
    spl_code = _re.sub(
        r'\)\s+(RETURNS\s+\S+\s+AS\s+[$][$])',
        lambda m: ')\n' + m.group(1),
        spl_code,
    )

    # Rule 1b: strip spurious TYPE keyword in INPUT/OUTPUT declarations
    # LLMs sometimes emit "INPUT @var TYPE text" instead of "INPUT @var text"
    spl_code = _re.sub(r'\bTYPE\s+(?=\w)', '', spl_code)

    # Rule 1c: uppercase type names — LLMs emit lowercase (text, string, list…)
    # Covers: RETURNS <type> AS $$  and  INPUT/OUTPUT @var <type>
    _TYPES = r'(text|string|number|boolean|integer|float|list|matrix|vector|index|document|dict|any)'
    spl_code = _re.sub(r'\bRETURNS\s+' + _TYPES + r'\b',
                       lambda m: 'RETURNS ' + m.group(1).upper(), spl_code, flags=_re.IGNORECASE)
    spl_code = _re.sub(r'(@\w+)\s+' + _TYPES + r'\b',
                       lambda m: m.group(1) + ' ' + m.group(2).upper(), spl_code, flags=_re.IGNORECASE)

    # Rule 2: inside each $$ ... $$ block, replace lone ' with ''
    # A lone ' is one that is not already doubled (i.e. not preceded or
    # followed by another single quote).
    def _escape_quotes_in_body(m):
        body = m.group(1)
        # Replace single ' not already part of '' with ''
        body = _re.sub(r"(?<!')'(?!')", "''", body)
        return '$$' + body + '$$'

    spl_code = _re.sub(r'[$][$](.*?)[$][$]', _escape_quotes_in_body, spl_code,
                       flags=_re.DOTALL)

    return spl_code


def _rewrite_for_loops(spl_text: str) -> str:
    """Rewrite FOR @var IN @collection DO...END to index-based WHILE loop.

    Gemini (and some other LLMs) generate FOR loops for map-reduce patterns;
    SPL has no FOR construct.  The rewrite produces a WHILE loop with a
    fixed ceiling of 10 iterations — structurally equivalent for validation
    and S4/S5 describe runs.
    """
    import re as _re

    lines = spl_text.split('\n')
    result = []
    i = 0
    for_counter = 0

    while i < len(lines):
        line = lines[i]
        m = _re.match(r'^(\s*)FOR\s+(@\w+)\s+IN\s+(@\w+)\s+DO\s*$', line.rstrip(), _re.IGNORECASE)
        if not m:
            result.append(line)
            i += 1
            continue

        indent = m.group(1)
        loop_var = m.group(2)
        collection = m.group(3)
        for_counter += 1
        idx_var = f'@_for_idx_{for_counter}'

        # Collect body lines until the matching END, tracking nested blocks.
        body_lines = []
        i += 1
        depth = 1
        while i < len(lines):
            bl = lines[i]
            bs = bl.strip()
            # WHILE/FOR lines end with DO and open a new block
            if _re.search(r'\bDO\s*$', bs, _re.IGNORECASE):
                depth += 1
            # EVALUATE opens a block without DO
            elif _re.match(r'^EVALUATE\b', bs, _re.IGNORECASE):
                depth += 1
            elif _re.match(r'^END[;]?\s*$', bs, _re.IGNORECASE):
                depth -= 1
                if depth == 0:
                    i += 1   # consume END
                    break
            body_lines.append(bl)
            i += 1

        result.append(f'{indent}/* FOR {loop_var} IN {collection} — rewritten to WHILE */')
        result.append(f'{indent}{idx_var} := 0;')
        result.append(f'{indent}WHILE {idx_var} < 10 DO')
        result.extend(body_lines)
        result.append(f'{indent}    {idx_var} := {idx_var} + 1;')
        result.append(f'{indent}END')

    return '\n'.join(result)
