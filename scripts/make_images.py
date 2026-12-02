"""Generates the images of the README and the documentation (SVG).

Usage: python scripts/make_images.py docs/_static
"""
import pathlib, sys
out = pathlib.Path(sys.argv[1])
FONT = "system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, 'DejaVu Sans Mono', monospace"
GOLD, GREEN, RED, WHITE = "#F6B91D", "#68D391", "#FC8181", "#FFFFFF"

def head(w, h, title):
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="{title}">
  <title>{title}</title>
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#2C5282"/><stop offset="1" stop-color="#12284A"/></linearGradient>
    <marker id="arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10 z" fill="#FFFFFF"/></marker>
    <marker id="arrg" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10 z" fill="{GREEN}"/></marker>
    <marker id="arrr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10 z" fill="{RED}"/></marker>
  </defs>
  <rect width="{w}" height="{h}" rx="20" fill="url(#bg)"/>
'''

def text(x, y, s, size=15, fill=WHITE, weight=400, anchor="middle", mono=False, opacity=1):
    fam = MONO if mono else FONT
    return f'  <text x="{x}" y="{y}" font-family="{fam}" font-size="{size}" font-weight="{weight}" fill="{fill}" text-anchor="{anchor}" opacity="{opacity}">{s}</text>\n'

def box(x, y, w, h, label, sub=None, accent=None, size=15):
    stroke = accent or "#FFFFFF"
    so = 1 if accent else 0.4
    s = f'  <rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="#FFFFFF" fill-opacity="0.10" stroke="{stroke}" stroke-opacity="{so}" stroke-width="1.5"/>\n'
    if sub:
        s += text(x + w/2, y + h/2 - 2, label, size, weight=600)
        s += text(x + w/2, y + h/2 + 17, sub, 12, opacity=0.75)
    else:
        s += text(x + w/2, y + h/2 + 5, label, size, weight=600)
    return s

# ------------------------------------------------------------ 1. write gate pipeline
W, H = 960, 330
g = head(W, H, "The write gate: an edit passes syntax, structure, format, lint, types and mypy in one call; only then is it written. A failed check writes nothing.")
g += text(W/2, 40, "One call: edit, check, write", 22, weight=700)
g += text(W/2, 64, "Nothing reaches your files until every check has passed", 14, opacity=0.8)
y, h = 110, 62
steps = [("Syntax", "ast"), ("Structure", "tree diff"), ("Fix + format", "isort · black"), ("Lint", "ruff"), ("Types", "ty"), ("mypy", "shadow file")]
x0, gap, bw = 112, 14, 104
# bracket label
bx1 = x0 - 10; bx2 = x0 + len(steps)*bw + (len(steps)-1)*gap + 10
g += f'  <rect x="{bx1}" y="{y-14}" width="{bx2-bx1}" height="{h+28}" rx="14" fill="none" stroke="{GOLD}" stroke-width="1.5" stroke-dasharray="6 5"/>\n'
g += text((bx1+bx2)/2, y-22, "write gate", 12, fill=GOLD, weight=700)
# edit node
g += f'  <circle cx="52" cy="{y+h/2}" r="30" fill="{GOLD}" stroke="#12284A" stroke-width="3"/>\n'
g += text(52, y+h/2+5, "edit", 15, fill="#12284A", weight=700)
g += f'  <line x1="84" y1="{y+h/2}" x2="{bx1-3}" y2="{y+h/2}" stroke="#FFFFFF" stroke-width="2" marker-end="url(#arr)"/>\n'
xs = []
for i, (a, b) in enumerate(steps):
    x = x0 + i*(bw+gap); xs.append(x)
    g += box(x, y, bw, h, a, b)
    if i < len(steps)-1:
        g += f'  <line x1="{x+bw+1}" y1="{y+h/2}" x2="{x+bw+gap-2}" y2="{y+h/2}" stroke="#FFFFFF" stroke-width="2" marker-end="url(#arr)"/>\n'
# written node
wx = bx2 + 30
g += f'  <line x1="{bx2+2}" y1="{y+h/2}" x2="{wx-2}" y2="{y+h/2}" stroke="{GREEN}" stroke-width="2.5" marker-end="url(#arrg)"/>\n'
g += f'  <rect x="{wx}" y="{y+h/2-24}" width="{W-wx-20}" height="48" rx="24" fill="{GREEN}"/>\n'
g += text(wx + (W-wx-20)/2, y+h/2+5, "written", 15, fill="#12284A", weight=700)
# rejection branch
ry = 250
g += f'  <path d="M{(bx1+bx2)/2} {y+h+14} V{ry-14}" stroke="{RED}" stroke-width="2.5" fill="none" stroke-dasharray="5 4" marker-end="url(#arrr)"/>\n'
g += text((bx1+bx2)/2 + 14, y+h+38, "any failure", 12, fill=RED, weight=600, anchor="start")
g += f'  <rect x="{(bx1+bx2)/2-300}" y="{ry-14}" width="600" height="50" rx="12" fill="{RED}" fill-opacity="0.14" stroke="{RED}" stroke-width="1.5"/>\n'
g += text((bx1+bx2)/2, ry+7, "Rejected: nothing is written", 16, fill=RED, weight=700)
g += text((bx1+bx2)/2, ry+26, "every finding (file, line, rule, source lines) goes back to the agent", 12.5, opacity=0.85)
g += f'  <path d="M{(bx1+bx2)/2-300} {ry+11} H52 V{y+h/2+34}" stroke="{RED}" stroke-width="2" fill="none" marker-end="url(#arrr)"/>\n'
g += text(66, ry-2, "tries again", 12, fill=RED, weight=600, anchor="start")
g += "</svg>\n"
(out/"write-gate.svg").write_text(g)

# ------------------------------------------------------------ 2. architecture
W, H = 960, 470
a = head(W, H, "Architecture: MCP clients connect over Streamable HTTP or stdio to fachwerk-mcp, which serves several Python projects with an index, language servers, the write gate and a sandbox.")
a += text(W/2, 38, "One server, many clients, many projects", 22, weight=700)
# clients
a += text(120, 82, "MCP clients", 13, weight=700, fill=GOLD)
clients = ["Claude Code", "Codex CLI", "Cursor · VS Code · Zed"]
for i, c in enumerate(clients):
    a += box(30, 98 + i*74, 180, 52, c, size=14)
# arrows to server
for i in range(3):
    yy = 124 + i*74
    a += f'  <path d="M212 {yy} C 250 {yy}, 250 235, 286 235" stroke="#FFFFFF" stroke-width="2" fill="none" marker-end="url(#arr)"/>\n'
a += text(248, 408, "Streamable HTTP", 12, opacity=0.9)
a += text(248, 426, "or stdio", 12, opacity=0.9)
a += text(248, 444, "bearer token", 12, opacity=0.9)
# server
sx, sy, sw, sh = 290, 66, 380, 376
a += f'  <rect x="{sx}" y="{sy}" width="{sw}" height="{sh}" rx="18" fill="#FFFFFF" fill-opacity="0.07" stroke="{GOLD}" stroke-width="2"/>\n'
a += text(sx+sw/2, sy+30, "fachwerk-mcp", 19, weight=700)
a += text(sx+sw/2, sy+50, "built on the official MCP SDK", 12, opacity=0.8)
mods = [("Project registry", "allowlist of roots, one lock per project"), ("Symbol index", "cached in $XDG_CACHE_HOME"), ("Language servers", "ruff · ty, shared, stop when idle"), ("Write gate", "syntax · structure · format · lint · types"), ("Sandbox", "commands without network")]
for i, (m, d) in enumerate(mods):
    acc = GOLD if m == "Write gate" else None
    a += box(sx+24, sy+72 + i*58, sw-48, 48, m, d, accent=acc, size=14)
# projects
a += text(820, 82, "Your projects", 13, weight=700, fill=GOLD)
projs = ["~/projects/app", "~/projects/lib", "~/projects/api"]
for i, pj in enumerate(projs):
    yy = 98 + i*74
    a += f'  <path d="M730 {yy+10} h22 l8 9 h38 a6 6 0 0 1 6 6 v36 a6 6 0 0 1 -6 6 h-68 a6 6 0 0 1 -6 -6 z" fill="#FFFFFF" fill-opacity="0.92"/>\n'
    a += text(818, yy+37, pj, 13, fill="#FFFFFF", weight=600, mono=True, anchor="start")
    a += f'  <path d="M672 235 C 700 235, 700 {yy+36}, 724 {yy+36}" stroke="#FFFFFF" stroke-width="2" fill="none" marker-end="url(#arr)"/>\n' if False else ''
for i in range(3):
    yy = 98 + i*74 + 34
    a += f'  <path d="M672 {200+i*30} C 705 {200+i*30}, 705 {yy}, 726 {yy}" stroke="#FFFFFF" stroke-width="2" fill="none" marker-end="url(#arr)"/>\n'
a += text(820, 332, "nothing is written", 12, opacity=0.9)
a += text(820, 350, "into your projects:", 12, opacity=0.9)
a += text(820, 368, "caches and tokens live in", 12, opacity=0.9)
a += text(820, 386, "the XDG folders", 12, opacity=0.9)
a += "</svg>\n"
(out/"architecture.svg").write_text(a)

# ------------------------------------------------------------ 3. demo session (animated terminal)
def demo(animated=True):
    W, H = 960, 440
    CYCLE = 22
    lines = []   # (time %, svg fragment without opacity handling)
    BG, BAR = "#0E1A2E", "#182A47"
    dim = "#9FB3CF"
    def ln(y, parts, t):
        frag = f'<text x="40" y="{y}" font-family="{MONO}" font-size="15" xml:space="preserve">'
        for txt, col, wt in parts:
            frag += f'<tspan fill="{col}" font-weight="{wt}">{txt}</tspan>'
        frag += "</text>"
        lines.append((t, frag))
    y = 104; step = 28
    ln(y, [("› ", GOLD, 700), ("Add a discount to Order.total", WHITE, 400)], 2); y += step + 8
    ln(y, [("● code_replace_symbol  ", WHITE, 700), ("shop/orders.py::Order.total", dim, 400)], 12); y += step
    ln(y, [("  ✗ Rejected: nothing written", RED, 700)], 20); y += step
    ln(y, [("    shop/orders.py:42:12  ", dim, 400), ("mypy  union-attr  ", RED, 400), ('Item "None" has no attribute "rate"', WHITE, 400)], 27); y += step
    ln(y, [("    shop/orders.py:43:21  ", dim, 400), ("ruff  F821  ", RED, 400), ("Undefined name `Decimal`", WHITE, 400)], 33); y += step + 8
    ln(y, [("● code_replace_symbol  ", WHITE, 700), ("shop/orders.py::Order.total", dim, 400)], 46); y += step
    ln(y, [("  ✓ Written  ", GREEN, 700), ("formatted · imports sorted · 0 lint · 0 type errors", dim, 400)], 54); y += step
    ln(y, [("    Used in  ", dim, 400), ("shop/cart.py:88 (Cart.checkout)", WHITE, 400)], 61); y += step
    ln(y, [("    Tests    ", dim, 400), ("tests/test_orders.py::test_total", WHITE, 400)], 66); y += step
    ln(y, [("    Run      ", dim, 400), ("pytest tests/test_orders.py", GOLD, 400)], 71)
    out = head(W, H, "Illustrative session: the agent's first edit is rejected with every finding and nothing is written; the corrected edit is written, and the answer says where the code is used and which tests to run.")
    out = out.replace('fill="url(#bg)"/>', f'fill="{BG}"/>', 1)
    if animated:
        css = "<style>\n"
        for i, (t, _) in enumerate(lines):
            css += f".l{i}{{animation:a{i} {CYCLE}s infinite}}@keyframes a{i}{{0%{{opacity:0}}{t}%{{opacity:0}}{t+1.5}%{{opacity:1}}94%{{opacity:1}}98%{{opacity:0}}100%{{opacity:0}}}}\n"
        css += '@media (prefers-reduced-motion: reduce){[class^="l"]{animation:none}}\n</style>\n'
        out = out.replace("</defs>", "</defs>\n" + css, 1)
    # title bar
    out += f'  <path d="M0 20 a20 20 0 0 1 20 -20 h{W-40} a20 20 0 0 1 20 20 v28 h-{W} z" fill="{BAR}"/>\n'
    for i, c in enumerate(["#FC8181", "#F6B91D", "#68D391"]):
        out += f'  <circle cx="{28+i*22}" cy="24" r="6" fill="{c}"/>\n'
    out += text(W/2, 29, "claude · fachwerk-mcp", 13, fill=dim, weight=600)
    out += text(W-24, 29, "illustrative session", 12, fill=dim, anchor="end", opacity=0.8)
    for i, (t, frag) in enumerate(lines):
        out += f'  <g class="l{i}">{frag}</g>\n' if animated else f'  {frag}\n'
    out += "</svg>\n"
    return out
(out/"demo.svg").write_text(demo(True))

print(f"written to {out}")
