"""Draws one small picture per dish into app/web/static/food.svg.

They are drawings, not photos of a restaurant's food: python -m scripts.draw_food
"""
# ruff: noqa: E501 one drawing instruction per line reads better

import json
import math
import random
import re
from pathlib import Path

ROOT = Path(__file__).parent.parent
INK, LEAF, ONION = "#43301f", "#4f9a4a", "#b2567e"
Point = tuple[float, float]


def n(value: float) -> str:
    return f"{value:.1f}".removesuffix(".0")


class Plate:
    """A picture seen from above, 64 by 64."""

    def __init__(self, name: str):
        self.random = random.Random(name)  # noqa: S311 the same dish always looks the same
        self.parts: list[str] = []

    def add(self, shape: str) -> None:
        self.parts.append(shape)

    def circle(self, x, y, r, fill, line=1.4, ink=INK) -> None:
        stroke = f' stroke="{ink}" stroke-width="{line}"' if line else ""
        self.add(f'<circle cx="{n(x)}" cy="{n(y)}" r="{n(r)}" fill="{fill}"{stroke}/>')

    def path(self, d, stroke, width=1.4, fill="none") -> None:
        self.add(f'<path d="{d}" fill="{fill}" stroke="{stroke}" stroke-width="{width}"/>')

    def block(self, x, y, w, h, fill, turn=0, round_=2, line=1.4) -> None:
        self.add(
            f'<rect x="{n(x - w / 2)}" y="{n(y - h / 2)}" width="{n(w)}" height="{n(h)}" '
            f'rx="{round_}" fill="{fill}" stroke="{INK}" stroke-width="{line}" '
            f'transform="rotate({n(turn)} {n(x)} {n(y)})"/>'
        )

    # ---------- dishes to serve on ----------

    def plate(self) -> None:
        self.circle(32, 32, 28, "#fff")
        self.circle(32, 32, 22, "#f6f1e8", 1, "#d9cfc0")

    def bowl(self, food, rim="#fff", x=32, y=32, r=27) -> None:
        self.circle(x, y, r, rim)
        self.circle(x, y, r * 0.82, food, 1.2 if r > 12 else 1)

    # ---------- food ----------

    def spots(self, count, radius, gap, x=32, y=32) -> list[Point]:
        found: list[Point] = []
        for _ in range(3000):
            if len(found) == count:
                break
            angle, far = self.random.uniform(0, math.tau), radius * self.random.random() ** 0.5
            spot = (x + far * math.cos(angle), y + far * math.sin(angle))
            if all(math.dist(spot, other) >= gap for other in found):
                found.append(spot)
        return found

    def strokes(self, count, radius, color, length=3.0, width=1.8, x=32, y=32) -> None:
        """Rice, herbs or cut vegetables, all in one path."""
        d = ""
        for a, b in self.spots(count, radius, 1.2, x, y):
            turn = self.random.uniform(0, math.tau)
            d += f"M{n(a)} {n(b)}l{n(length * math.cos(turn))} {n(length * math.sin(turn))}"
        self.path(d, color, width)

    def balls(self, spots, r, fill) -> None:
        for x, y in spots:
            self.circle(x, y, r, fill)
            self.path(
                f"M{n(x - r * 0.5)} {n(y - r * 0.2)}q{n(r * 0.1)} {n(-r * 0.4)} {n(r * 0.5)} {n(-r * 0.4)}",
                "#fff",
                1.1,
            )

    def cubes(self, count, fill, size=8.0, radius=15.0) -> None:
        for x, y in self.spots(count, radius, size * 1.25):
            self.block(x, y, size, size, fill, self.random.uniform(0, 90), 1.5)

    def pieces(self, count, fill, radius=14.0) -> None:
        for x, y in self.spots(count, radius, 11):
            self.block(x, y, 12, 8.5, fill, self.random.uniform(0, 180), 4)

    def herbs(self, count=7, radius=17.0) -> None:
        self.strokes(count, radius, LEAF, 2.4, 2.2)

    def drumstick(self, x, y, turn, fill) -> None:
        self.add(
            f'<g transform="rotate({turn} {x} {y})" stroke="{INK}" stroke-width="1.4">'
            f'<path d="M{x + 5} {y}h9" stroke-width="4.6"/><path d="M{x + 5} {y}h9" stroke="#fff" stroke-width="2.2"/>'
            f'<ellipse cx="{x}" cy="{y}" rx="9" ry="6.5" fill="{fill}"/></g>'
        )

    def egg(self, x, y, turn=0) -> None:
        self.add(
            f'<g transform="rotate({turn} {x} {y})"><ellipse cx="{x}" cy="{y}" rx="7.5" ry="6" '
            f'fill="#fff" stroke="{INK}" stroke-width="1.4"/><circle cx="{x}" cy="{y}" r="3.2" fill="#f4b22e"/></g>'
        )

    def prawn(self, x, y, turn) -> None:
        d = f"M{x - 6} {y + 3}a7 7 0 1 1 11 3"
        self.add(
            f'<g transform="rotate({turn} {x} {y})" fill="none"><path d="{d}" stroke="{INK}" stroke-width="7.4"/>'
            f'<path d="{d}" stroke="#f58f6c" stroke-width="4.8"/><path d="{d}" stroke="#fbd0bd" '
            f'stroke-width="4.8" stroke-linecap="butt" stroke-dasharray="1.2 3.4"/></g>'
        )

    def bun(self, x, y, size=17) -> None:
        self.block(x, y, size, size, "#e0a04e", 0, 5)
        self.path(f"M{x - 4} {y - 4}h5M{x - 4} {y - 1}h2", "#f7d9a4", 1.6)

    def side(self, x, y, food, r=7.5) -> None:
        self.bowl(food, "#fff", x, y, r)


def curry(p: Plate, sauce: str, cream=False) -> None:
    p.bowl(sauce)
    if cream:
        p.path("M20 24c6-7 20-7 24 1s-4 16-13 15-10-10-3-12 9 5 4 6", "#fbe9d2", 1.8)


def biryani(p: Plate) -> None:
    p.bowl("#f3cf72", "#c96a3b")
    p.strokes(46, 19, "#fff4d2", 3.2)
    p.strokes(18, 19, "#e39127", 3.2)


def draw(p: Plate, dish: str) -> None:  # noqa: PLR0912, PLR0915 one short recipe per dish
    match dish:
        case "Butter Chicken":
            curry(p, "#e8752a", cream=True)
            p.pieces(4, "#c9551c")
            p.herbs(5)
        case "Paneer Butter Masala":
            curry(p, "#ec7f2e", cream=True)
            p.cubes(6, "#fff6e0")
            p.herbs(5)
        case "Kadai Paneer":
            curry(p, "#b8461f")
            p.cubes(6, "#fff1d6")
            p.strokes(8, 17, "#4f9a4a", 5, 3)
            p.strokes(5, 16, "#e0482e", 5, 3)
        case "Dal Makhani":
            curry(p, "#6b3a26", cream=True)
            p.balls(p.spots(10, 16, 6), 2.2, "#4a2417")
            p.herbs(4)
        case "Rogan Josh":
            curry(p, "#9e2a1c")
            p.pieces(5, "#6d2416")
            p.herbs(6)
        case "Chettinad Chicken":
            curry(p, "#7c3f1d")
            p.drumstick(27, 26, 25, "#b5662b")
            p.drumstick(33, 41, 200, "#b5662b")
            p.herbs(8)
        case "Prawn Curry":
            curry(p, "#e79a35")
            p.prawn(24, 26, 10)
            p.prawn(41, 29, 120)
            p.prawn(29, 43, 250)
            p.herbs(6)
        case "Crab Masala":
            curry(p, "#c4531f")
            for flip in (1, -1):
                g = f'<g transform="translate(32 33) scale({flip} 1)" fill="none" stroke="{INK}">'
                legs = "M8 1l8-3M8 4l9 2M6 7l7 6"
                claw = "M7-4c5-1 7-4 6-9"
                p.add(
                    f'{g}<path d="{legs}{claw}" stroke-width="4.4"/><path d="{legs}{claw}" stroke="#f0693a" stroke-width="2.2"/></g>'
                )
                p.circle(32 + flip * 13, 19, 3.6, "#f0693a")
            p.add(
                f'<ellipse cx="32" cy="34" rx="10.5" ry="8" fill="#f0693a" stroke="{INK}" stroke-width="1.4"/>'
            )
            p.path("M29 31v-2M35 31v-2M28 37q4 3 8 0", INK, 1.6)
            p.herbs(5, 19)
        case "Chilli Paneer":
            curry(p, "#a3301b")
            p.cubes(6, "#f3b15c")
            p.strokes(7, 17, "#4f9a4a", 5, 3)
            p.strokes(4, 16, "#e8432b", 5, 3)
        case "Veg Manchurian":
            curry(p, "#6e3016")
            p.balls(p.spots(6, 14.5, 11), 5.4, "#a9552a")
            p.herbs(9)
        case "Kung Pao Chicken":
            curry(p, "#8f3a17")
            p.pieces(4, "#c47433")
            p.balls(p.spots(7, 17, 6), 2.1, "#f0cf96")
            p.strokes(5, 17, "#d92f22", 6, 3)
            p.herbs(4)
        case "Hyderabadi Chicken Biryani":
            biryani(p)
            p.drumstick(30, 33, -20, "#b9612a")
            p.herbs(9, 19)
        case "Mutton Biryani":
            biryani(p)
            p.pieces(3, "#7a351c", 10)
            p.herbs(8, 19)
        case "Egg Biryani":
            biryani(p)
            p.egg(25, 28, -20)
            p.egg(39, 36, 30)
            p.herbs(8, 19)
        case "Paneer Biryani":
            biryani(p)
            p.cubes(4, "#fff6e0", 8, 12)
            p.herbs(8, 19)
        case "Veg Dum Biryani":
            biryani(p)
            p.strokes(7, 16, "#ea7a26", 4.5, 3.4)
            p.balls(p.spots(7, 17, 6), 2, "#74b354")
            p.herbs(6, 19)
        case "Lemon Rice":
            p.bowl("#f5d34b", "#5d9c59")
            p.strokes(54, 19, "#fdf0a8", 3.2)
            p.balls(p.spots(6, 15, 7), 1.9, "#c58a4b")
            p.herbs(6)
            p.path("M38 40a8 8 0 0 0 12-9z", INK, 1.4, "#f9e45f")
        case "Jeera Rice":
            p.bowl("#efe6d3", "#6a8fb0")
            p.strokes(58, 19, "#fff", 3.2)
            p.strokes(14, 18, "#8a5a33", 1.6, 1.3)
            p.herbs(4)
        case "Schezwan Fried Rice":
            p.bowl("#d9602b", "#43301f")
            p.strokes(52, 19, "#f6b178", 3.2)
            p.strokes(8, 18, "#c42a1c", 3.4, 2.6)
            p.herbs(9, 18)
        case "Egg Fried Rice":
            p.bowl("#e4bd73", "#43301f")
            p.strokes(50, 19, "#fff3d8", 3.2)
            p.strokes(9, 17, "#f6c22f", 4, 4)
            p.herbs(9, 18)
        case "Millet Khichdi":
            p.bowl("#e8c066", "#8a6a4a")
            p.strokes(60, 19, "#f6dfa0", 0.6, 2.4)
            p.path("M24 30a8 6 0 0 1 15 0q2 6-7 7t-8-7z", "#e0a126", 1.2, "#f8d255")
            p.herbs(6)
        case "Rava Upma":
            p.bowl("#f0dcae", "#5d8a8f")
            p.strokes(56, 19, "#fff7e2", 0.6, 2.4)
            p.strokes(7, 17, "#ea7a26", 2.4, 2.4)
            p.balls(p.spots(6, 16, 7), 1.7, "#74b354")
            p.herbs(6)
        case "Masala Dosa" | "Mysore Masala Dosa":
            p.plate()
            red = dish.startswith("Mysore")
            p.block(31, 27, 50, 15, "#d98a2f" if red else "#eab155", -18, 7.5)
            p.path("M12 34l36-12M14 38l36-12", "#a85f1c" if red else "#c98632", 1.3)
            if red:
                p.path("M10 32q4-2 5 3", "#c2321d", 3)
            p.side(26, 46, "#f4f1e4")
            p.side(42, 43, "#d9632a")
        case "Idli Sambar":
            p.plate()
            for x, y in ((23, 23), (40, 22), (22, 40)):
                p.circle(x, y, 9.5, "#fffdf8")
                p.path(f"M{x - 5} {y - 2}q2-4 6-4", "#e8dfcf", 1.6)
            p.side(41, 41, "#d9812a", 9.5)
            p.strokes(3, 4, LEAF, 2, 2, 41, 41)
        case "Medu Vada":
            p.plate()
            for x, y in ((23, 23), (41, 24), (24, 41)):
                p.circle(x, y, 9.5, "#c97b30")
                p.circle(x, y, 3, "#f6f1e8")
                p.path(f"M{x - 6} {y - 2}q1-4 5-4", "#eab876", 1.6)
            p.side(42, 42, "#f4f1e4", 9)
        case "Veg Thali":
            p.circle(32, 32, 28, "#dfe3e6")
            p.circle(32, 32, 25, "#eef1f3", 1, "#b9c0c6")
            p.circle(32, 34, 9.5, "#fff")
            p.strokes(14, 6.5, "#eadfca", 2.4, 1.5, 32, 34)
            for angle, food in (
                (200, "#e8752a"),
                (248, "#6b3a26"),
                (296, "#f3cf55"),
                (344, "#5d9c4c"),
            ):
                a = math.radians(angle)
                p.side(32 + 18 * math.cos(a), 32 + 18 * math.sin(a), food, 6.8)
            p.path("M15 42a18 18 0 0 0 34 0q-17 9-34 0z", INK, 1.4, "#e7b566")
            p.strokes(5, 4, "#a8692b", 0.6, 2.4, 32, 50)
        case "Chole Bhature":
            p.plate()
            for x, y in ((24, 22), (41, 26)):
                p.circle(x, y, 12, "#eeb75c")
                p.path(f"M{x - 7} {y - 3}q2-5 7-5", "#fbe3ad", 2)
            p.bowl("#8a4a20", "#fff", 30, 43, 12)
            p.balls(p.spots(6, 7, 4.6, 30, 43), 2.5, "#d39a4c")
        case "Aloo Paratha":
            p.plate()
            p.circle(29, 29, 19, "#e6b05c")
            p.strokes(13, 15, "#a9682b", 1.4, 3, 29, 29)
            p.block(29, 28, 8, 7, "#fdeb9d", 15, 1.5)
            p.side(46, 45, "#fbfaf5", 8.5)
        case "Pav Bhaji":
            p.plate()
            p.bowl("#d8512a", "#fff", 26, 30, 17)
            p.block(26, 29, 7, 6, "#fdeb9d", 20, 1.5)
            p.strokes(6, 11, LEAF, 2.2, 2.2, 26, 30)
            p.bun(47, 24, 15)
            p.bun(43, 45, 15)
        case "Vada Pav" | "Dabeli":
            p.plate()
            p.path("M12 38h40v4a6 6 0 0 1-6 6H18a6 6 0 0 1-6-6z", INK, 1.4, "#e0a04e")
            if dish == "Vada Pav":
                p.add(
                    f'<ellipse cx="32" cy="34" rx="17" ry="8" fill="#c97b30" stroke="{INK}" stroke-width="1.4"/>'
                )
                p.path("M13 39q5-4 10 0t10 0 10 0 8 0", LEAF, 3)
            else:
                p.path("M12 35q5-5 10 0t10 0 10 0 10 0v4H12z", INK, 1.2, "#b04a25")
                p.balls([(18, 36), (28, 37), (38, 36), (47, 37)], 2.1, "#d6304a")
            p.path("M12 30c0-10 9-15 20-15s20 5 20 15z", INK, 1.4, "#e8ab58")
            p.path("M21 23q4-4 9-4", "#fbe0ae", 2)
        case "Pani Puri":
            p.plate()
            for step in range(6):
                a = math.tau * step / 6
                x, y = 32 + 16.5 * math.cos(a), 32 + 16.5 * math.sin(a)
                p.circle(x, y, 6.8, "#e6ab4c")
                p.circle(x, y, 3.2, "#7fa83c", 1)
            p.side(32, 32, "#7fa83c", 8)
        case "Bhel Puri" | "Sprouts Chaat":
            sprouts = dish == "Sprouts Chaat"
            p.bowl("#a9c46c" if sprouts else "#dba75a", "#5d8a8f" if sprouts else "#d86a4a")
            if sprouts:
                for x, y in p.spots(14, 18, 6):
                    p.circle(x, y, 2.4, "#6f9d3b", 1)
                    p.path(f"M{n(x + 2)} {n(y)}q4-1 3-5", "#fdfbee", 1.8)
            else:
                p.balls(p.spots(16, 18, 6), 2.6, "#f8e5bb")
                p.strokes(18, 18, "#f2c14b", 5, 1.3)
            p.strokes(8, 17, "#d9402c", 1.4, 3.2)
            p.strokes(5, 16, ONION, 3.6, 1.6)
            p.herbs(8)
        case "Paneer Tikka Salad" | "Quinoa Salad":
            p.bowl("#8cbc5f", "#fff")
            for x, y in p.spots(9, 17, 8):
                p.block(
                    x,
                    y,
                    13,
                    9,
                    p.random.choice(["#6ca548", "#a5cf74"]),
                    p.random.uniform(0, 180),
                    4.5,
                    1,
                )
            if dish == "Quinoa Salad":
                p.strokes(40, 13, "#f3e2b8", 0.6, 2.4)
            else:
                p.cubes(4, "#eda04a", 8, 12)
            p.balls(p.spots(4, 17, 11), 3.2, "#de3f2d")
            p.strokes(4, 15, ONION, 4, 1.6)
        case "Grilled Chicken Bowl":
            p.bowl("#efe6d3", "#43301f")
            p.strokes(30, 18, "#fff", 3)
            p.path("M12 38a22 22 0 0 0 19 15.5l1-20z", INK, 1.2, "#7eb457")
            for offset in (0, 7, 14):
                p.block(26 + offset, 25 + offset * 0.4, 6, 18, "#c97a35", 25, 3)
                p.path(
                    f"M{22 + offset} {n(23 + offset * 0.4)}l6 3M{21 + offset} {n(28 + offset * 0.4)}l6 3",
                    "#7c4318",
                    1.4,
                )
            p.balls([(42, 43), (48, 38), (36, 47)], 3, "#de3f2d")
        case "Veg Hakka Noodles":
            p.bowl("#dba24a", "#c23b2a")
            for color in ("#a86a22", "#f4cf82", "#f8dfa6"):
                d = ""
                for x, y in p.spots(7, 12, 5):
                    r = p.random.uniform(4, 7)
                    d += f"M{n(x - r)} {n(y)}a{n(r)} {n(r)} 0 1 1 {n(r * 1.4)} {n(r * 0.8)}"
                p.path(d, color, 2)
            p.strokes(6, 17, "#ea7a26", 5, 2.4)
            p.strokes(8, 17, LEAF, 4, 2.4)
        case "Chicken Kathi Roll":
            p.plate()
            for y in (24, 40):
                p.block(30, y, 36, 13, "#e9b863", -14, 5)
                p.path(f"M20 {y - 1}l3 4M28 {y - 3}l3 4", "#b0702e", 2)
                p.block(42, y - 3, 14, 14, "#f4f6f7", -14, 2)
                p.path(f"M38 {y - 6}l3 11M43 {y - 7}l3 11", "#c4ccd1", 1.3)
                p.circle(13, y + 4, 4.6, "#a9552a", 1.2)
                p.path(f"M11 {y + 3}l4 2", LEAF, 2)
        case "Fish Fry":
            p.plate()
            p.path("M10 34c6-13 24-15 35-4l9-6v18l-9-6c-11 9-29 8-35-2z", INK, 1.4, "#d8872f")
            p.path("M24 27l3 12M31 26l3 13M38 28l2 9", "#8d4c17", 1.8)
            p.circle(16, 32, 1.5, INK, 0)
            p.path("M38 49a8 8 0 0 0 13-6z", INK, 1.4, "#f9e45f")
            p.herbs(4, 20)
        case "Gulab Jamun":
            p.bowl("#e2a13c")
            p.balls([(24, 25), (40, 26), (25, 41), (41, 41)], 7.4, "#7d3714")
            p.strokes(7, 17, "#8fbf5a", 1.6, 1.8)
        case "Rasmalai":
            p.bowl("#fdf3cf", "#d7a64a")
            for x, y in ((24, 25), (41, 27), (30, 42)):
                p.circle(x, y, 8.2, "#f8dc7c")
            p.strokes(12, 18, "#8fbf5a", 1.6, 1.8)
            p.strokes(8, 18, "#e07a1f", 2.4, 1.1)
        case "Fruit Custard":
            p.bowl("#fbe08a", "#e08aa0")
            p.balls(p.spots(5, 16, 9), 3.6, "#7b3f8f")
            p.cubes(4, "#f0603f", 6, 15)
            p.balls(p.spots(4, 16, 10), 3, "#9ccb5b")
        case "Chocolate Brownie":
            p.plate()
            p.block(25, 28, 20, 20, "#5b2f1b", -12, 3)
            p.block(40, 39, 18, 18, "#6b3920", 14, 3)
            p.path("M17 26l4-5 3 8 4-8 3 8 3-6", "#c98a55", 1.8)
            p.balls([(38, 37), (44, 42)], 2, "#d9a566")
        case "Peanut Chikki":
            p.plate()
            for x, y, turn in ((22, 29, -20), (36, 30, 5), (44, 42, 60)):
                p.block(x, y, 13, 24, "#c67a26", turn, 2)
            p.balls(p.spots(13, 17, 5.4, 32, 33), 2.1, "#f3d49b")
        case _:
            raise ValueError(f"No picture for {dish}")


def main() -> None:
    dishes = json.loads((ROOT / "data" / "dishes.json").read_text(encoding="utf-8"))
    names = sorted({re.sub(r" \(.*\)$", "", dish["name"]) for dish in dishes})
    symbols = []
    for name in names:
        picture = Plate(name)
        draw(picture, name)
        slug = name.lower().replace(" ", "-")
        symbols.append(f'<symbol id="{slug}" viewBox="0 0 64 64">{"".join(picture.parts)}</symbol>')
    text = (
        '<svg xmlns="http://www.w3.org/2000/svg" stroke-linecap="round" stroke-linejoin="round">\n'
        + "\n".join(symbols)
        + "\n</svg>\n"
    )
    target = ROOT / "app" / "web" / "static" / "food.svg"
    target.write_text(text, encoding="utf-8", newline="\n")
    print(f"{len(names)} pictures, {len(text) // 1024} KB")


if __name__ == "__main__":
    main()
