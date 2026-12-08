"""Export the six-table schema as editable SVG from the saved MySQL metadata."""
import csv
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree as ET

HERE = Path(__file__).resolve().parent
SQL = HERE.parents[1] / "evidence" / "mysql"
columns = defaultdict(list)
with (SQL / "columns.tsv").open(encoding="utf-8") as stream:
    for table, field, dtype, nullable, key in csv.reader(stream, delimiter="\t"):
        columns[table].append((field, dtype, nullable, key))
with (SQL / "foreign-keys.tsv").open(encoding="utf-8") as stream:
    links = list(csv.DictReader(stream, delimiter="\t"))
foreign_keys = {(r["TABLE_NAME"], r["COLUMN_NAME"]) for r in links}

width = 468
row_height = 26
header = 37
locations = {
    "router_users": (10, 14), "router_models": (566, 14),
    "router_api_keys": (10, 333), "router_access_logs": (566, 270),
    "router_upstreams": (10, 684), "router_bills": (566, 735),
}
assert columns.keys() == locations.keys()
svg = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", width="1046", height="1072",
                 viewBox="0 0 1046 1072", role="img")
ET.SubElement(svg, "title").text = "LLM Router physical schema"
ET.SubElement(svg, "desc").text = ("Each access log references one user, API key, model and upstream. "
                                   "A user owns zero or more keys. A log can have zero or one bill.")


def node(parent, kind, **attrs):
    return ET.SubElement(parent, kind, {k.replace("_", "-"): str(v) for k, v in attrs.items()})


def text_at(parent, x, y, value, **attrs):
    element = node(parent, "text", x=x, y=y, **attrs)
    element.text = value


def height(table):
    return header + len(columns[table]) * row_height + 6


def marker(parent, x, y, direction, cardinality):
    group = node(parent, "g", transform=f"translate({x} {y}) rotate({direction})")
    if cardinality in ("one", "optional"):
        bars = (6, 13) if cardinality == "one" else (7,)
        for offset in bars:
            node(group, "line", x1=offset, y1=-7, x2=offset, y2=7)
    else:
        node(group, "path", d="M 0 -8 L 13 0 L 0 8", fill="none")
    if cardinality != "one":
        node(group, "circle", cx=20, cy=0, r=4.5, fill="white")


node(svg, "rect", width="100%", height="100%", fill="#ffffff")
edges = node(svg, "g", stroke="#426187", stroke_width=2.4, fill="none", stroke_linejoin="round")
# Each path starts at its parent and ends at its child. The markers point away from each table.
routes = {
    ("router_users", "router_api_keys"): ([(180, 14 + height("router_users")), (180, 333)], 90, -90),
    ("router_models", "router_access_logs"): ([(800, 14 + height("router_models")), (800, 270)], 90, -90),
    ("router_users", "router_access_logs"): ([(478, 64), (534, 64), (534, 554), (566, 554)], 0, 180),
    ("router_api_keys", "router_access_logs"): ([(478, 383), (502, 383), (502, 580), (566, 580)], 0, 180),
    ("router_upstreams", "router_access_logs"): ([(478, 734), (522, 734), (522, 632), (566, 632)], 0, 180),
    ("router_access_logs", "router_bills"): ([(800, 270 + height("router_access_logs")), (800, 735)], 90, -90),
}
assert set(routes) == {(r["REFERENCED_TABLE_NAME"], r["TABLE_NAME"]) for r in links}
for r in links:
    parent, child = r["REFERENCED_TABLE_NAME"], r["TABLE_NAME"]
    points, start, end = routes[parent, child]
    col = next(c for c in columns[child] if c[0] == r["COLUMN_NAME"])
    assert col[2] == "NO" and r["REFERENCED_COLUMN_NAME"] == "id"
    node(edges, "polyline", points=" ".join(f"{x},{y}" for x, y in points))
    marker(edges, *points[0], start, "one")
    marker(edges, *points[-1], end, "optional" if col[3] == "UNI" else "many")

for x, y, field in [(192, 291, "user_id"), (813, 229, "model_id"), (813, 700, "log_id")]:
    text_at(svg, x, y, field, font_family="Consolas,monospace", font_size=16, fill="#365576")

for table, (x, y) in locations.items():
    group = node(svg, "g", id=table, transform=f"translate({x} {y})")
    node(group, "rect", width=width, height=height(table), fill="#ffffff", stroke="#9eb0c5", rx=4)
    node(group, "rect", width=width, height=header, fill="#243f63", rx=3)
    text_at(group, 12, 26, table, fill="#ffffff", font_family="Consolas,monospace", font_size=23, font_weight="bold")
    for i, (field, dtype, nullable, key) in enumerate(columns[table]):
        top = header + i * row_height
        if i % 2 == 1:
            node(group, "rect", x=1, y=top, width=width-2, height=row_height, fill="#f2f5f8")
        flags = []
        if key == "PRI":
            flags.append("PK")
        if (table, field) in foreign_keys:
            flags.append("FK")
        if key == "UNI":
            flags.append("UQ")
        text_at(group, 12, top+20, field, fill="#17283c", font_family="Consolas,monospace", font_size=18)
        text_at(group, 187, top+20, dtype + (" ?" if nullable == "YES" else ""),
                fill="#304861", font_family="Consolas,monospace", font_size=17)
        text_at(group, width-10, top+20, " ".join(flags), fill="#1e5b72", text_anchor="end",
                font_family="Arial,sans-serif", font_size=15, font_weight="bold")

legend = node(svg, "g", font_family="Arial,sans-serif", font_size=18, fill="#233e5c")
node(legend, "line", x1=10, y1=1002, x2=1034, y2=1002, stroke="#cad4df")
text_at(legend, 12, 1030, "PK = primary key     ·     FK = foreign key     ·     UQ = unique     ·     ? = nullable")
for x, cardinality, label in [(12,"one","Exactly one"), (258,"many","Zero or more"), (550,"optional","Zero or one")]:
    sample = node(legend, "g", stroke="#426187", stroke_width=2.4, fill="none")
    node(sample, "line", x1=x, y1=1056, x2=x+38, y2=1056)
    marker(sample,x,1056,0,cardinality)
    text_at(legend,x+49,1062,label)
ET.indent(svg)
ET.ElementTree(svg).write(HERE / "schema.svg", encoding="utf-8", xml_declaration=True)
