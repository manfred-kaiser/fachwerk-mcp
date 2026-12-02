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
steps = [("Syntax", "ast", 96), ("Structure", "tree diff", 104), ("Fix + format", "isort · black", 120), ("Lint", "ruff · flake8 · pylint · bandit", 200), ("Types", "ty · mypy", 110)]
x0, gap = 112, 14
# bracket label
bx1 = x0 - 10; bx2 = x0 + sum(s[2] for s in steps) + (len(steps)-1)*gap + 10
g += f'  <rect x="{bx1}" y="{y-14}" width="{bx2-bx1}" height="{h+28}" rx="14" fill="none" stroke="{GOLD}" stroke-width="1.5" stroke-dasharray="6 5"/>\n'
g += text((bx1+bx2)/2, y-22, "write gate", 12, fill=GOLD, weight=700)
# edit node
g += f'  <circle cx="52" cy="{y+h/2}" r="30" fill="{GOLD}" stroke="#12284A" stroke-width="3"/>\n'
g += text(52, y+h/2+5, "edit", 15, fill="#12284A", weight=700)
g += f'  <line x1="84" y1="{y+h/2}" x2="{bx1-3}" y2="{y+h/2}" stroke="#FFFFFF" stroke-width="2" marker-end="url(#arr)"/>\n'
x = x0
for i, (a, b, bw) in enumerate(steps):
    g += box(x, y, bw, h, a, b)
    if i < len(steps)-1:
        g += f'  <line x1="{x+bw+1}" y1="{y+h/2}" x2="{x+bw+gap-2}" y2="{y+h/2}" stroke="#FFFFFF" stroke-width="2" marker-end="url(#arr)"/>\n'
    x += bw + gap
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
clients = ["OpenCode", "Claude Code", "Cursor · VS Code · Zed"]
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
mods = [("Project registry", "allowlist of roots, one lock per project"), ("Symbol index", "cached in $XDG_CACHE_HOME"), ("Language servers", "ty · ruff, shared, stop when idle"), ("Write gate", "your strict chain, only new findings block"), ("Sandbox", "tests and commands without network")]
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

# ------------------------------------------------------------ 2b. the chain, the policy and the baseline
W, H = 960, 560
c = head(W, H, "The chain: one strict policy runs black, isort, ruff, flake8, pylint, bandit, mypy and ty on every edit of the agent. The settings of the project are ignored in the default profile; only findings the edit adds block it.")
c += text(W/2, 38, "Your strictest checks, in front of every write", 22, weight=700)
c += text(W/2, 62, "One policy, eight tools, one verdict", 14, opacity=0.8)
# the agent
c += box(24, 150, 150, 70, "Coding agent", "OpenCode · Claude Code", size=15)
c += f'  <line x1="176" y1="185" x2="210" y2="185" stroke="#FFFFFF" stroke-width="2" marker-end="url(#arr)"/>\n'
# the gate with the chain
gx, gy, gw, gh = 214, 96, 560, 236
c += f'  <rect x="{gx}" y="{gy}" width="{gw}" height="{gh}" rx="18" fill="#FFFFFF" fill-opacity="0.07" stroke="{GOLD}" stroke-width="2"/>\n'
c += text(gx+gw/2, gy+28, "fachwerk-mcp write gate", 17, weight=700, fill=GOLD)
cx = gx + 40
groups = [("format", ["black", "isort"], 1), ("lint", ["ruff", "flake8", "pylint", "bandit"], 2), ("types", ["mypy", "ty"], 1)]
for label, tools, cols in groups:
    gwid = cols*96 + (cols-1)*8
    c += text(cx + gwid/2, gy+54, label, 12, weight=700, opacity=0.8)
    for i, tname in enumerate(tools):
        col, row = i % cols, i // cols
        c += box(cx + col*104, gy+64 + row*42, 96, 34, tname, size=13, accent=GOLD if label == "lint" else None)
    cx += gwid + 24
# the policy feeds the tools
c += box(gx+40, gy+160, 230, 56, "Recommended policy", "strict, ships with the server", accent=GREEN, size=14)
c += f'  <path d="M{gx+155} {gy+158} V{gy+150} H{gx+272} V{gy+146}" stroke="{GREEN}" stroke-width="2.5" fill="none" marker-end="url(#arrg)"/>\n'
c += text(gx+gw-132, gy+178, "all or nothing:", 13, weight=700)
c += text(gx+gw-132, gy+197, "one failure, nothing written", 12, opacity=0.85)
c += text(gx+gw-132, gy+215, "only new findings count", 12, opacity=0.85)
# the project's own settings
c += box(24, 262, 150, 70, "Your tool settings", "pyproject.toml ...", size=14)
c += f'  <path d="M176 297 H{gx-4}" stroke="{RED}" stroke-width="2" fill="none" stroke-dasharray="6 5"/>\n'
c += f'  <circle cx="{(176+gx)/2}" cy="297" r="11" fill="{RED}"/>\n'
c += text((176+gx)/2, 303, "×", 16, fill="#12284A", weight=700)
c += text(24, 352, "ignored by default (profile recommended)", 12, fill=RED, weight=600, anchor="start")
c += text(24, 370, "profile project: your tools and settings;", 12, opacity=0.85, anchor="start")
c += text(24, 386, "the server then cannot ensure its strict rules", 12, opacity=0.85, anchor="start")
# outcomes
ox = gx + gw + 36
ow = W - ox - 22
c += f'  <line x1="{gx+gw+2}" y1="168" x2="{ox-4}" y2="168" stroke="{GREEN}" stroke-width="2.5" marker-end="url(#arrg)"/>\n'
c += f'  <rect x="{ox}" y="146" width="{ow}" height="44" rx="22" fill="{GREEN}"/>\n'
c += text(ox+ow/2, 174, "written", 15, fill="#12284A", weight=700)
c += f'  <line x1="{gx+gw+2}" y1="262" x2="{ox-4}" y2="262" stroke="{RED}" stroke-width="2.5" marker-end="url(#arrr)"/>\n'
c += f'  <rect x="{ox}" y="232" width="{ow}" height="62" rx="12" fill="{RED}" fill-opacity="0.14" stroke="{RED}" stroke-width="1.5"/>\n'
c += text(ox+ow/2, 258, "rejected", 14, fill=RED, weight=700)
c += text(ox+ow/2, 278, "every finding", 12, opacity=0.85)
# baseline strip
by = 412
c += f'  <rect x="24" y="{by}" width="{W-48}" height="126" rx="16" fill="#FFFFFF" fill-opacity="0.07" stroke="#FFFFFF" stroke-opacity="0.35" stroke-width="1.5"/>\n'
c += text(W/2, by+30, "Baseline: a project that is not clean yet still works (example numbers)", 16, weight=700)
c += text(W/2, by+50, "Findings a file had before the agent started are counted and never block; only what the edit adds does", 12.5, opacity=0.85)
c += f'  <rect x="170" y="{by+70}" width="150" height="34" rx="8" fill="#A0AEC0" fill-opacity="0.55"/>\n'
c += text(245, by+92, "12 existing", 13, weight=600)
c += text(170, by+120, "before the agent's work", 11.5, opacity=0.8, anchor="start")
c += f'  <rect x="410" y="{by+70}" width="150" height="34" rx="8" fill="#A0AEC0" fill-opacity="0.55"/>\n'
c += text(485, by+92, "12 existing", 13, weight=600)
c += f'  <rect x="566" y="{by+70}" width="86" height="34" rx="8" fill="{RED}" fill-opacity="0.9"/>\n'
c += text(609, by+92, "1 new", 13, fill="#12284A", weight=700)
c += text(410, by+120, "after the edit: the 1 new finding blocks it", 11.5, opacity=0.8, anchor="start")
c += f'  <line x1="330" y1="{by+87}" x2="402" y2="{by+87}" stroke="#FFFFFF" stroke-width="2" marker-end="url(#arr)"/>\n'
c += f'  <rect x="700" y="{by+70}" width="228" height="34" rx="8" fill="{GREEN}" fill-opacity="0.9"/>\n'
c += text(814, by+92, "fixed by the agent: 0 new → written", 12, fill="#12284A", weight=700)
c += "</svg>\n"
(out/"chain.svg").write_text(c)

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
