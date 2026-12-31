"""Законы природы — основа мира (уровень 4). Эхо не помнит готовые ответы, а выводит их.

Закон хранится как данные — уравнение («g = G*M/R**2») с переменными и единицами
(data/core/laws.json). Решатель свой, без библиотек:
  * чтобы найти неизвестное, Эхо ищет цепочку законов: на каждом шаге берёт закон, где
    неизвестна ровно одна величина, и находит её (так из массы и радиуса Марса выходит
    ускорение падения, а из него — время падения камня);
  * любое уравнение решается относительно любой своей величины численно (поиск смены знака
    и деление пополам), поэтому не нужно заранее выписывать «t = sqrt(2h/g)» — достаточно «h = g·t²/2»;
  * каждый шаг записывается: Эхо может объяснить, из каких законов и чисел получила ответ.

Новые законы добавляются как данные — тем же форматом, без кода.
"""
import ast
import json
import math
import os
from typing import Dict, List, Optional, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAWS_PATH = os.path.join(ROOT, "data", "core", "laws.json")

_FUNCS = {"sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan, "log": math.log,
          "exp": math.exp, "abs": abs}
_ALLOWED = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Name, ast.Load, ast.Constant, ast.Call,
            ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.USub, ast.UAdd)


def _compile(expr: str):
    tree = ast.parse(expr, mode="eval")
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED):
            raise ValueError(f"в законе недопустимое: {type(node).__name__}")
        if isinstance(node, ast.Call) and not (isinstance(node.func, ast.Name) and node.func.id in _FUNCS):
            raise ValueError("в законе неизвестная функция")
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} - set(_FUNCS)
    return compile(tree, "<закон>", "eval"), names


class Law:
    def __init__(self, data: dict):
        self.id = data["id"]
        self.ru = data.get("ru", "")
        self.eq = data["eq"]
        left, right = self.eq.split("=", 1)
        self.left, lv = _compile(left.strip())
        self.right, rv = _compile(right.strip())
        self.vars = lv | rv

    def residual(self, env: Dict[str, float]) -> float:
        scope = dict(_FUNCS, **env)
        return eval(self.left, {"__builtins__": {}}, scope) - eval(self.right, {"__builtins__": {}}, scope)

    def solve_for(self, x: str, env: Dict[str, float], angle: bool = False) -> Optional[float]:
        """Найти x, при котором левая часть равна правой. Положительные величины ищутся на шкале
        от 1e-30 до 1e30, углы — от 0 до 90°."""
        def f(val):
            try:
                e = dict(env)
                e[x] = val
                return self.residual(e)
            except (ValueError, ZeroDivisionError, OverflowError):
                return None
        if angle:
            grid = [math.radians(d) for d in [i * 0.5 for i in range(1, 180)]]
        else:
            grid = [10 ** (k / 4) for k in range(-120, 121)]
        prev_v, prev_f = None, None
        for v in grid:
            fv = f(v)
            if fv is None:
                prev_v, prev_f = None, None
                continue
            if fv == 0:
                return v
            if prev_f is not None and (prev_f < 0) != (fv < 0):
                a, b, fa = prev_v, v, prev_f
                for _ in range(200):
                    mid = math.sqrt(a * b) if (a > 0 and b > 0 and not angle) else (a + b) / 2
                    fm = f(mid)
                    if fm is None:
                        break
                    if (fa < 0) != (fm < 0):
                        b = mid
                    else:
                        a, fa = mid, fm
                    if abs(b - a) <= 1e-12 * max(abs(a), abs(b), 1e-300):
                        break
                return (a + b) / 2
            prev_v, prev_f = v, fv
        return None


class Laws:
    def __init__(self, path: str = LAWS_PATH):
        with open(path, encoding="utf8") as f:
            data = json.load(f)
        self.constants = {k: v["value"] for k, v in data.get("constants", {}).items()}
        self.variables = data.get("variables", {})
        self.laws = [Law(x) for x in data.get("laws", [])]
        self.bodies = data.get("bodies", {})

    def derive(self, known: Dict[str, float], want: str, max_steps: int = 12) -> Tuple[Optional[float], List[dict]]:
        """Вывести величину want из известных. Возвращает (значение, шаги вывода)."""
        env = dict(self.constants)
        env.update(known)
        steps: List[dict] = []
        used = set()
        for _ in range(max_steps):
            if want in env:
                return env[want], steps
            progress = False
            # сначала законы, которые сразу дают искомое
            order = sorted(self.laws, key=lambda l: (want not in l.vars, l.id))
            for law in order:
                if law.id in used:
                    continue
                unknown = [v for v in law.vars if v not in env]
                if len(unknown) != 1:
                    continue
                x = unknown[0]
                if not self._useful(x, want, env, used | {law.id}) and x != want:
                    continue
                val = law.solve_for(x, env, angle=self.variables.get(x, {}).get("dim") == "angle")
                if val is None:
                    continue
                env[x] = val
                used.add(law.id)
                steps.append({"law": law.id, "ru": law.ru, "eq": law.eq, "found": x, "value": val})
                progress = True
                break
            if not progress:
                break
        return env.get(want), steps

    def _useful(self, x: str, want: str, env: Dict[str, float], used) -> bool:
        """Поможет ли найденное x дойти до искомого (есть закон с want и x, где остальное известно или выводимо)."""
        frontier, seen = {x}, set(env) | {x}
        for _ in range(6):
            nxt = set()
            for law in self.laws:
                if law.id in used or not (law.vars & frontier):
                    continue
                rest = law.vars - seen
                if want in law.vars and rest <= {want}:
                    return True
                if len(rest) == 1:
                    nxt |= rest
            if not nxt:
                return False
            seen |= nxt
            frontier = nxt
        return False
