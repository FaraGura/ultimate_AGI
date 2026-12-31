import os
import ast

PROJECT_DIR = "."  # Текущая папка
OUTPUT_FILE = "ECHO_ARCHITECTURE_MAP.md"

def analyze_file(filepath):
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            code = f.read()
        tree = ast.parse(code)
    except Exception as e:
        return f"Error parsing {filepath}: {e}"

    result = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            docstring = ast.get_docstring(node) or "No docstring"
            docstring = docstring.split('\n')[0] # Только первая строка
            result.append(f"  CLASS: {node.name} -> {docstring}")

            for item in node.body:
                if isinstance(item, ast.FunctionDef):
                    args = [arg.arg for arg in item.args.args]
                    item_doc = ast.get_docstring(item) or ""
                    item_doc = item_doc.split('\n')[0]
                    result.append(f"    def {item.name}({', '.join(args)}) -> {item_doc}")

        elif isinstance(node, ast.FunctionDef) and not isinstance(getattr(node, 'parent', None), ast.ClassDef):
            # Функции верхнего уровня (вне классов)
            args = [arg.arg for arg in node.args.args]
            docstring = ast.get_docstring(node) or ""
            docstring = docstring.split('\n')[0]
            result.append(f"  FUNC: {node.name}({', '.join(args)}) -> {docstring}")

    return "\n".join(result)

def main():
    print(f"Сканирую проект...")
    with open(OUTPUT_FILE, "w", encoding="utf-8") as out:
        out.write("# Архитектурная карта Эхо\n\n")

        for root, dirs, files in os.walk(PROJECT_DIR):
            # Игнорируем мусорные папки (виртуальные окружения, кеш, тяжелые данные)
            dirs[:] = [d for d in dirs if d not in ['.git', '__pycache__', 'venv', '.venv', 'libs', 'data', 'models']]

            for file in files:
                if file.endswith(".py"):
                    filepath = os.path.join(root, file)
                    out.write(f"\n## Файл: {filepath}\n")
                    structure = analyze_file(filepath)
                    if structure:
                        out.write(structure + "\n")
                    else:
                        out.write("  (Пустой или нет классов/функций)\n")

    print(f"Готово! Карта сохранена в {OUTPUT_FILE}")

if __name__ == "__main__":
    main()
