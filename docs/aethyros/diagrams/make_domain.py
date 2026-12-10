"""The Aethyros problem-domain diagram: the things Aethyros deals with and how they relate, in six areas."""
import math

W, H = 1680, 940
BG, PANEL, CARD, INK, MUTED, FAINT = "#0E0F11", "#15171A", "#1C1E23", "#ECE8E0", "#A8A49C", "#77746D"
GOLD, GOLDSOFT, AMBER, RED = "#D4B26A", "rgba(212,178,106,0.16)", "#E3A548", "#E5484D"
FONT = "-apple-system, 'SF Pro Text', 'Inter', 'Helvetica Neue', Arial, sans-serif"

areas = [  # id, title, x, y, w, h, accent
    ("you", "YOU", 40, 120, 300, 400, GOLD),
    ("chat", "THE CHAT", 380, 120, 300, 400, MUTED),
    ("agents", "THE TEAM", 720, 120, 420, 400, GOLD),
    ("work", "THE WORK", 1180, 120, 460, 540, MUTED),
    ("knowledge", "WHAT IT REMEMBERS", 40, 580, 640, 300, GOLD),
    ("models", "MODELS", 720, 580, 420, 300, MUTED),
]

nodes = {  # id: (label, sublabel, x, y, w, kind)
    "user": ("You", "give tasks, decide, allow", 70, 175, 240, "actor"),
    "message": ("Message", "text, mode, addressee", 70, 265, 240, "entity"),
    "attachment": ("Attachment", "files, images, folders", 70, 345, 240, "entity"),
    "decision": ("Your decisions", "answers, permissions, rewinds", 70, 425, 240, "entity"),
    "chat": ("Chat", "one engine session per chat", 410, 175, 240, "entity"),
    "turn": ("Turn (task)", "status, answer, limits", 410, 265, 240, "entity"),
    "trace": ("Trace", "every step, as events", 410, 345, 240, "entity"),
    "rewind": ("Rewind / Edit", "back to an earlier message", 410, 425, 240, "entity"),
    "worker": ("Worker  (Y)", "does the task", 745, 175, 175, "actor"),
    "aethyros": ("Aethyros  (X)", "watches, steps in", 950, 175, 170, "gold"),
    "verdict": ("Verdict", "note · directive · ask you", 745, 280, 175, "entity"),
    "lens": ("Lens consult", "causal · pattern · plan …", 950, 280, 170, "entity"),
    "rules": ("Rules (code)", "release · gate · demotion · checks", 745, 385, 375, "rule"),
    "session": ("Engine session", "Aethyros Engine: messages, parts", 1210, 175, 190, "entity"),
    "tool": ("Tool call", "read, edit, run, browse, MCP", 1420, 175, 190, "entity"),
    "plan": ("Plan  (to-do)", "kept by the worker", 1210, 280, 190, "entity"),
    "permission": ("Permission", "answered by you", 1420, 280, 190, "entity"),
    "question": ("Question", "from the worker or Aethyros", 1210, 385, 190, "entity"),
    "failure": ("Failure", "tool error, provider error", 1420, 385, 190, "risk"),
    "project": ("Project files", "your folders, git snapshots", 1210, 490, 400, "entity"),
    "mcp": ("MCP servers", "yours + Aethyros's memory tools", 1210, 575, 400, "entity"),
    "technique": ("Technique", "how a problem was solved", 70, 635, 280, "entity"),
    "knowledge": ("Knowledge", "a project: structure, build, state", 370, 635, 280, "entity"),
    "episode": ("Episode", "what one session did", 70, 725, 280, "entity"),
    "abstraction": ("Principle", "shared by several sessions", 370, 725, 280, "gold"),
    "pattern": ("Failure pattern", "cause and fix of a known error, matched against new failures", 70, 805, 580, "entity"),
    "model": ("Model", "the worker's and Aethyros's, chosen by you", 745, 635, 375, "entity"),
    "provider": ("Provider", "only the ones you connect", 745, 740, 175, "entity"),
    "level": ("Reasoning level", "the provider's variants", 950, 740, 170, "entity"),
}

# from, to, label, style, route (points between the two ends; ends given explicitly), label point
edges = [
    ("user", "message", "writes", "solid", [(190, 233), (190, 265)], (190, 249)),
    ("message", "attachment", "carries", "solid", [(190, 323), (190, 345)], None),
    ("user", "decision", "makes", "solid", [(70, 204), (54, 204), (54, 454), (70, 454)], (54, 330)),
    ("message", "turn", "starts", "gold", [(310, 286), (410, 286)], (360, 286)),
    ("chat", "turn", "holds", "solid", [(530, 233), (530, 265)], (530, 249)),
    ("turn", "trace", "records", "solid", [(530, 323), (530, 345)], None),
    ("rewind", "turn", "rewinds", "dash", [(410, 454), (394, 454), (394, 304), (410, 304)], (394, 380)),
    ("turn", "worker", "is done by", "gold", [(650, 286), (700, 286), (700, 204), (745, 204)], (700, 245)),
    ("worker", "session", "works in", "gold", [(832, 175), (832, 112), (1305, 112), (1305, 175)], (1160, 112)),
    ("aethyros", "session", "reads", "dash", [(1120, 204), (1210, 204)], (1165, 204)),
    ("aethyros", "lens", "runs", "solid", [(1035, 233), (1035, 280)], (1035, 256)),
    ("lens", "verdict", "", "solid", [(950, 309), (920, 309)], None),
    ("verdict", "worker", "steers", "gold", [(832, 280), (832, 233)], (832, 256)),
    ("rules", "verdict", "check", "dash", [(832, 385), (832, 338)], (832, 361)),
    ("session", "tool", "", "solid", [(1400, 204), (1420, 204)], None),
    ("session", "plan", "holds", "solid", [(1305, 233), (1305, 280)], (1305, 256)),
    ("tool", "permission", "may need", "solid", [(1515, 233), (1515, 280)], (1515, 256)),
    ("lens", "plan", "reviews", "dash", [(1120, 309), (1210, 309)], (1165, 309)),
    ("session", "question", "asks you", "solid", [(1210, 222), (1195, 222), (1195, 414), (1210, 414)], (1195, 450)),
    ("tool", "failure", "can end in", "risk", [(1610, 215), (1625, 215), (1625, 414), (1610, 414)], (1625, 361)),
    ("tool", "project", "acts on", "solid", [(1420, 222), (1410, 222), (1410, 490)], (1410, 361)),
    ("failure", "lens", "triggers", "risk", [(1515, 443), (1515, 468), (1128, 468), (1128, 325), (1120, 325)], (1300, 468)),
    ("turn", "knowledge", "learned · recalled", "gold2", [(650, 312), (668, 312), (668, 600), (510, 600), (510, 635)], (668, 545)),
    ("rules", "model", "the team runs on", "solid", [(932, 520), (932, 635)], (932, 578)),
    ("model", "provider", "from", "solid", [(832, 693), (832, 740)], (832, 716)),
    ("model", "level", "at", "solid", [(1035, 693), (1035, 740)], (1035, 716)),
]

NODE_H = 58


def box(nid):
    label, sub, x, y, w, kind = nodes[nid]
    return x, y, w, NODE_H


def center(nid):
    x, y, w, h = box(nid)
    return x + w / 2, y + h / 2


def anchor(nid, toward):
    """Where a line from this node toward a point leaves the box."""
    x, y, w, h = box(nid)
    cx, cy = x + w / 2, y + h / 2
    dx, dy = toward[0] - cx, toward[1] - cy
    if dx == 0 and dy == 0:
        return cx, cy
    sx = (w / 2) / abs(dx) if dx else math.inf
    sy = (h / 2) / abs(dy) if dy else math.inf
    s = min(sx, sy)
    return cx + dx * s, cy + dy * s


out = []
o = out.append
o(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="{FONT}">')
o(f'''<defs>
  <radialGradient id="glow" cx="50%" cy="0%" r="75%"><stop offset="0" stop-color="#D4B26A" stop-opacity="0.10"/><stop offset="1" stop-color="#D4B26A" stop-opacity="0"/></radialGradient>
  <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{MUTED}"/></marker>
  <marker id="arrowGold" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{GOLD}"/></marker>
  <marker id="arrowRisk" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{AMBER}"/></marker>
</defs>''')
o(f'<rect width="{W}" height="{H}" fill="{BG}"/><rect width="{W}" height="{H}" fill="url(#glow)"/>')
# title
o(f'<text x="40" y="58" fill="{GOLD}" font-size="24" font-weight="600" letter-spacing="6">AETHYROS</text>')
o(f'<text x="232" y="58" fill="{INK}" font-size="22" font-weight="400">Problem domain</text>')
o(f'<text x="40" y="88" fill="{MUTED}" font-size="14">A worker does real work on your computer; Aethyros watches, steps in with evidence, asks you when only you can decide, and remembers what each session teaches.</text>')
o(f'<line x1="40" y1="100" x2="{W-40}" y2="100" stroke="{GOLD}" stroke-opacity="0.35"/>')

for aid, title, x, y, w, h, accent in areas:
    o(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="22" fill="{PANEL}" stroke="{accent}" stroke-opacity="0.22"/>')
    o(f'<text x="{x+22}" y="{y+30}" fill="{accent}" font-size="11.5" font-weight="700" letter-spacing="2.2">{title}</text>')

# lines under the nodes, labels over them
labels = []
for a, b, label, style, points, at in edges:
    color = {"gold": GOLD, "gold2": GOLD, "risk": AMBER}.get(style, MUTED)
    marker = {"gold": "arrowGold", "gold2": "arrowGold", "risk": "arrowRisk"}.get(style, "arrow")
    dash = ' stroke-dasharray="5 5"' if style == "dash" else ""
    width = 1.8 if style in ("gold", "gold2") else 1.3
    start_marker = ' marker-start="url(#arrowGold)"' if style == "gold2" else ""
    path = "M" + " L".join(f"{x},{y}" for x, y in points)
    o(f'<path d="{path}" fill="none" stroke="{color}" stroke-opacity="{0.95 if style in ("gold", "gold2") else 0.75}" stroke-width="{width}" stroke-linejoin="round"{dash} marker-end="url(#{marker})"{start_marker}/>')
    if label and at:
        labels.append((label, at, color, style))

for nid, (label, sub, x, y, w, kind) in nodes.items():
    stroke = {"gold": GOLD, "actor": INK, "rule": GOLD, "risk": AMBER}.get(kind, FAINT)
    fill = {"gold": GOLDSOFT, "rule": "rgba(212,178,106,0.08)", "risk": "rgba(227,165,72,0.10)"}.get(kind, CARD)
    rx = 29 if kind == "actor" else 14
    dash = ' stroke-dasharray="6 4"' if kind == "rule" else ""
    o(f'<rect x="{x}" y="{y}" width="{w}" height="{NODE_H}" rx="{rx}" fill="{fill}" stroke="{stroke}" stroke-opacity="{0.85 if kind in ("gold", "actor", "risk") else 0.45}" stroke-width="{1.6 if kind in ("gold", "actor") else 1.2}"{dash}/>')
    if nid in ("aethyros", "abstraction"):
        # the mark: orbit, peak, core
        mx, my = x + 24, y + NODE_H / 2
        o(f'<g stroke="{GOLD}" stroke-width="1.6" fill="none"><path d="M{mx-10},{my+4} A11,11 0 1,1 {mx+10},{my+4}"/><path d="M{mx-6},{my+9} L{mx},{my-10} L{mx+6},{my+9}"/></g><circle cx="{mx}" cy="{my+2}" r="2.6" fill="{GOLD}"/>')
        tx = x + 44
    elif kind == "actor":
        o(f'<circle cx="{x+24}" cy="{y+NODE_H/2}" r="11" fill="none" stroke="{INK}" stroke-opacity="0.8" stroke-width="1.4"/>')
        o(f'<text x="{x+24}" y="{y+NODE_H/2+4}" text-anchor="middle" fill="{INK}" font-size="10.5" font-weight="700">{label[0]}</text>')
        tx = x + 44
    else:
        tx = x + 16
    o(f'<text x="{tx}" y="{y+25}" fill="{INK}" font-size="14.5" font-weight="600">{label}</text>')
    o(f'<text x="{tx}" y="{y+43}" fill="{MUTED}" font-size="11.5">{sub}</text>')

for label, (mx, my), color, style in labels:
    tw = 6.6 * len(label) + 16
    o(f'<rect x="{mx - tw/2:.1f}" y="{my - 10:.1f}" width="{tw:.1f}" height="20" rx="10" fill="{BG}" stroke="{color}" stroke-opacity="0.45"/>')
    o(f'<text x="{mx:.1f}" y="{my + 4:.1f}" text-anchor="middle" fill="{color if style != "solid" else INK}" fill-opacity="{1 if style != "solid" else 0.8}" font-size="11" font-style="italic">{label}</text>')

# legend
lx, ly = 1180, 700
o(f'<rect x="{lx}" y="{ly}" width="460" height="180" rx="22" fill="{PANEL}" stroke="{MUTED}" stroke-opacity="0.22"/>')
o(f'<text x="{lx+22}" y="{ly+30}" fill="{MUTED}" font-size="11.5" font-weight="700" letter-spacing="2.2">LEGEND</text>')
items = [(GOLD, "", "the main path of a turn"), (MUTED, "", "a relation"), (MUTED, "5 5", "reads, reviews or answers"), (AMBER, "", "failure path")]
for i, (color, dash, text) in enumerate(items):
    yy = ly + 58 + i * 26
    d = f' stroke-dasharray="{dash}"' if dash else ""
    o(f'<line x1="{lx+24}" y1="{yy}" x2="{lx+74}" y2="{yy}" stroke="{color}" stroke-width="1.6"{d}/>')
    o(f'<text x="{lx+88}" y="{yy+4}" fill="{INK}" font-size="12.5">{text}</text>')
o(f'<text x="{lx+260}" y="{ly+62}" fill="{MUTED}" font-size="12">Authority:</text>')
o(f'<text x="{lx+260}" y="{ly+82}" fill="{INK}" font-size="12.5">You  ›  Rules (code)</text>')
o(f'<text x="{lx+260}" y="{ly+102}" fill="{INK}" font-size="12.5">›  Aethyros (X)  ›  Worker (Y)</text>')
o(f'<text x="{lx+260}" y="{ly+138}" fill="{MUTED}" font-size="11.5">Direct mode: the worker alone,</text>')
o(f'<text x="{lx+260}" y="{ly+155}" fill="{MUTED}" font-size="11.5">no lenses, memory or gate.</text>')

o(f'<text x="40" y="{H-24}" fill="{FAINT}" font-size="11.5">Aethyros · docs/aethyros/ARCHITECTURE.md</text>')
o("</svg>")
open("/home/claude/diagram/problem-domain.svg", "w").write("\n".join(out))
print("written")
