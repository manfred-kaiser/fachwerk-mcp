"""Generates the images of the README and the documentation (SVG).

The demo shows the text of real answers of the server (version 0.2.0.dev0 with ruff 0.17.6
and ty 1.1.0), taken from a run against a small example project. Long lines are wrapped at word
boundaries and whole lines are left out with `...`; nothing else is changed.

Usage: python scripts/make_images.py docs/_static
"""
import pathlib, sys
out = pathlib.Path(sys.argv[1])
FONT = "system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, 'DejaVu Sans Mono', monospace"
GOLD, GREEN, RED, WHITE = "#F6B91D", "#68D391", "#FC8181", "#FFFFFF"

def head(w, h, title, desc):
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-labelledby="title desc">
  <title id="title">{title}</title>
  <desc id="desc">{desc}</desc>
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#2C5282"/><stop offset="1" stop-color="#12284A"/></linearGradient>
    <marker id="arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10 z" fill="#FFFFFF"/></marker>
    <marker id="arrs" viewBox="0 0 10 10" refX="2" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M10 0 L0 5 L10 10 z" fill="#FFFFFF"/></marker>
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
        s += text(x + w/2, y + h/2 - 4, label, size, weight=600)
        s += text(x + w/2, y + h/2 + 17, sub, 14, opacity=0.92)
    else:
        s += text(x + w/2, y + h/2 + 5, label, size, weight=600)
    return s

# ------------------------------------------------------------ 1. architecture
W, H = 960, 490
ARCH_ALT = "OpenCode, Claude Code and other MCP clients connect over stdio or HTTP to one fachwerk-mcp server. The server holds a registry of allowed projects, a symbol index, ruff, ty as language server and a sandbox, and works on several Python projects."
ARCH_DESC = "Left: three boxes, OpenCode, Claude Code and other MCP clients, with two-way arrows to the server. Below them: stdio serves one client, HTTP serves several clients and needs a bearer token. Middle: the box fachwerk-mcp, built on the official MCP SDK, with five parts: project registry (allowlist of roots, one lock per project), symbol index (cached outside your project), ruff (fixed rules and security rules on every write), ty as language server (your ty: write advice, navigation) and sandbox (tests and commands, bubblewrap, no network). Right: three project folders with two-way arrows to the server. Index, state and tokens live in the XDG folders, not in your projects."
a = head(W, H, ARCH_ALT, ARCH_DESC)
a += text(W/2, 38, "One server for several clients and projects", 22, weight=700)
# clients
a += text(119, 84, "MCP clients", 14, weight=700, fill=GOLD)
clients = ["OpenCode", "Claude Code", "other MCP clients"]
for i, c in enumerate(clients):
    a += box(24, 98 + i*74, 190, 52, c, size=15)
# two-way arrows between clients and server
for i in range(3):
    yy = 124 + i*74
    a += f'  <path d="M216 {yy} C 240 {yy}, 240 {205+i*30}, 262 {205+i*30}" stroke="#FFFFFF" stroke-width="2" fill="none" marker-start="url(#arrs)" marker-end="url(#arr)"/>\n'
for k, line in enumerate(["stdio: one client", "HTTP: several clients,", "bearer token"]):
    a += text(24, 350 + k*20, line, 14, anchor="start", opacity=0.92)
# server
sx, sy, sw, sh = 266, 62, 428, 402
a += f'  <rect x="{sx}" y="{sy}" width="{sw}" height="{sh}" rx="18" fill="#FFFFFF" fill-opacity="0.07" stroke="{GOLD}" stroke-width="2"/>\n'
a += text(sx+sw/2, sy+30, "fachwerk-mcp", 19, weight=700)
a += text(sx+sw/2, sy+52, "built on the official MCP SDK", 14, opacity=0.92)
mods = [("Project registry", "allowlist of roots, one lock per project"), ("Symbol index", "cached outside your project"), ("ruff", "fixed rules and security rules on every write"), ("ty, as language server", "your ty: write advice, navigation"), ("Sandbox", "tests and commands, bubblewrap, no network")]
for i, (m, d) in enumerate(mods):
    acc = GOLD if m in ("ruff", "ty, as language server") else None
    a += box(sx+24, sy+72 + i*64, sw-48, 56, m, d, accent=acc, size=15)
# projects
a += text(842, 84, "Your projects", 14, weight=700, fill=GOLD)
projs = ["~/shop", "~/lib", "~/api"]
for i, pj in enumerate(projs):
    yy = 98 + i*74
    a += f'  <path d="M740 {yy+10} h22 l8 9 h38 a6 6 0 0 1 6 6 v36 a6 6 0 0 1 -6 6 h-68 a6 6 0 0 1 -6 -6 z" fill="#FFFFFF" fill-opacity="0.92"/>\n'
    a += text(836, yy+37, pj, 14, weight=600, mono=True, anchor="start")
for i in range(3):
    yy = 98 + i*74 + 34
    a += f'  <path d="M698 {205+i*30} C 718 {205+i*30}, 718 {yy}, 736 {yy}" stroke="#FFFFFF" stroke-width="2" fill="none" marker-start="url(#arrs)" marker-end="url(#arr)"/>\n'
for k, line in enumerate(["Index, state and tokens", "live in the XDG folders,", "not in your projects."]):
    a += text(842, 350 + k*20, line, 14, opacity=0.92)
a += "</svg>\n"
(out/"architecture.svg").write_text(a, encoding="utf-8")

# ------------------------------------------------------------ 2. demo: real answers
BG, BAR, DIM = "#0E1A2E", "#182A47", "#9FB3CF"
WRAP = 106  # characters per line at font size 14; a longer line is wrapped at a word boundary, the continuation is indented by two spaces

def wrap(line, indent="  "):
    if len(line) <= WRAP:
        return [line]
    cut = line.rfind(" ", 0, WRAP + 1)
    return [line[:cut]] + wrap(indent + line[cut + 1:], indent)

# (kind, text); kinds: call, plain, bad, good, src, srcbad, gap. Every line other than `call` and `...` is a whole line of an answer.
rows = [
    ("call", "code_apply_changes  4 changes in shop/orders.py, shop/cart.py, shop/settings.py"),
    ("bad", "Nothing was written (all or nothing), the check refuses:"),
    ("plain", "- shop/settings.py (changes 3, 4): Nothing was written: the new code has errors that would make the run fail or insecure patterns:"),
    ("plain", "- shop/settings.py:14:22 ruff S506 [error] Probable use of unsafe `yaml.load`. Allows instantiation of arbitrary objects. Consider `yaml.safe_load`. Safe alternative: Use `yaml.safe_load` or `Loader=yaml.SafeLoader`. If the risk is accepted, add `# noqa: S506` to the line."),
    ("src", "    12  def load_settings(path):"),
    ("src", "    13      with open(path) as fh:"),
    ("srcbad", "    14>         return merge(yaml.load(fh))"),
    ("src", "    15  "),
    ("plain", "Correct the code and try again."),
    ("gap", ""),
    ("call", "code_git_status"),
    ("plain", "Branch: main"),
    ("good", "No changes since the last commit."),
    ("gap", ""),
    ("call", "code_apply_changes  the same 4 changes, with yaml.safe_load"),
    ("good", "4 changes in 3 files applied (checked once per file at the end)."),
    ("plain", "shop/orders.py written."),
    ("plain", "Checks: syntax ok; universal lint: 0 new findings (ruff 0.17.6); ty 1.1.0, project: 0 new findings"),
    ("plain", "Syntax checked against Python 3.12 (requires-python)."),
    ("plain", "shop/cart.py written."),
    ("plain", "Checks: syntax ok; universal lint: 0 new findings, 1 advice (ruff 0.17.6); ty 1.1.0, project: 0 new findings"),
    ("plain", "Advice (ruff 0.17.6, ty 1.1.0, project; advice never blocks a write, you decide):"),
    ("plain", "- shop/cart.py:6:5 ruff F841 [error] Local variable `count` is assigned to but never used"),
    ("src", "    4  def checkout(items):"),
    ("src", "    5      order = Order(items)"),
    ("srcbad", "    6>     count = len(items)"),
    ("src", "    7      return order.total()"),
    ("src", "    8  "),
    ("plain", "shop/settings.py written."),
    ("plain", "..."),
]
COLORS = {"call": WHITE, "plain": WHITE, "bad": RED, "good": GREEN, "src": DIM, "srcbad": GOLD}
STEP = 22
W = 960
lines = [(kind, part) for kind, t in rows for part in (wrap(t) if kind not in ("src", "srcbad") else [t])]
H = 64 + len(lines) * STEP + 28
DEMO_ALT = "Answers of fachwerk-mcp for a change of four edits in three files. One edit uses yaml.load: the answer names the rule S506, the line and the safe alternative, and git status shows that nothing was written. With yaml.safe_load all three files are written, with an advice about an unused variable."
DEMO_DESC = "Terminal-style text copied from real answers of fachwerk-mcp 0.2.0.dev0 with ruff 0.17.6 and ty 1.1.0 for a small example project. First call, apply_changes: refused as a whole, with rule S506 (yaml.load) at line 14 of shop/settings.py, the safe alternative and the text Nothing was written. Second call, git_status: no changes since the last commit. Third call, the same changes with yaml.safe_load: all three files are written, with a note on the Python version of the syntax check and an advice about the unused variable count (ruff F841). Whole lines left out are marked with three dots."
d = head(W, H, DEMO_ALT, DEMO_DESC)
d = d.replace('fill="url(#bg)"/>', f'fill="{BG}"/>', 1)
d += f'  <path d="M0 20 a20 20 0 0 1 20 -20 h{W-40} a20 20 0 0 1 20 20 v28 h-{W} z" fill="{BAR}"/>\n'
for i, col in enumerate([RED, GOLD, GREEN]):
    d += f'  <circle cx="{28+i*22}" cy="24" r="6" fill="{col}"/>\n'
d += text(W/2, 30, "answers of fachwerk-mcp", 14, fill=DIM, weight=600)
y = 80
for kind, t in lines:
    if kind != "gap":
        t = t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        pre = '<tspan fill="#F6B91D" font-weight="700">\u25cf </tspan>' if kind == "call" else ""
        wt = 700 if kind in ("call", "bad", "good") else 400
        d += f'  <text x="28" y="{y}" font-family="{MONO}" font-size="14" font-weight="{wt}" fill="{COLORS[kind]}" xml:space="preserve">{pre}{t}</text>\n'
    y += STEP
d += "</svg>\n"
(out/"demo.svg").write_text(d, encoding="utf-8")

print(f"written to {out}")
