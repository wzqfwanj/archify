"""把源码压缩包静态解析成「模块依赖图」。

设计原则（对应项目约束「只实现最小功能」）：
- 只用 Python 标准库，不联网、不调用大模型，结果可复现；
- 支持 Python / JS / TS / Vue / Go / Java / C / C# 的 import 关系，其余语言只计入文件；
- 输出扁平 JSON，前端只负责画，不参与解析。
"""

from __future__ import annotations

import ast
import io
import json
import os
import posixpath
import re
import tarfile
import zipfile
from dataclasses import dataclass, field

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_FILES = 8000
MAX_TOTAL_BYTES = 80 * 1024 * 1024
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_NODES = 24
MAX_GROUPS = 5
MAX_PER_GROUP = 10

SKIP_DIRS = {
    "node_modules", "bower_components", "vendor", "dist", "build", "out", "target",
    "coverage", ".git", ".svn", ".hg", ".idea", ".vscode", "__pycache__", ".venv",
    "venv", "env", "site-packages", ".next", ".nuxt", ".cache", ".tox", ".mypy_cache",
    ".pytest_cache", "Pods", ".gradle", "obj", "Debug", "Release",
    "docs", "doc", "assets", "static", "public", "images", "img", "media", "fonts",
    "test", "tests", "__tests__", "spec", "specs", "e2e", "fixtures", "__mocks__", "mocks",
}

SKIP_EXT = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".svg", ".pdf",
    ".zip", ".gz", ".tar", ".tgz", ".7z", ".rar", ".exe", ".dll", ".so", ".dylib",
    ".woff", ".woff2", ".ttf", ".otf", ".eot", ".mp3", ".mp4", ".webm", ".mov",
    ".wav", ".ogg", ".wasm", ".pck", ".map", ".lock", ".log", ".pyc", ".class",
    ".jar", ".keystore", ".min.js", ".min.css",
}

LANG_BY_EXT = {
    ".py": "python", ".pyi": "python",
    ".js": "js", ".jsx": "js", ".mjs": "js", ".cjs": "js",
    ".ts": "ts", ".tsx": "ts", ".mts": "ts", ".cts": "ts",
    ".vue": "vue", ".svelte": "vue",
    ".go": "go", ".java": "java", ".kt": "java",
    ".rs": "rust", ".rb": "ruby", ".php": "php", ".cs": "csharp",
    ".c": "c", ".h": "c", ".cc": "c", ".cpp": "c", ".cxx": "c", ".hpp": "c",
    ".swift": "swift", ".scala": "scala", ".sh": "shell", ".lua": "lua",
}

JS_EXTS = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".vue", ".svelte", ".json")
JS_INDEX = tuple("/index" + e for e in JS_EXTS)

RE_JS_IMPORT = re.compile(r"""\bimport\s+(?:[^'"();]*?\s+from\s+)?["']([^"']+)["']""")
RE_JS_EXPORT = re.compile(r"""\bexport\s+(?:\*|\{[^}]*\})\s+from\s+["']([^"']+)["']""")
RE_JS_REQUIRE = re.compile(r"""\brequire\(\s*["']([^"']+)["']\s*\)""")
RE_JS_DYNAMIC = re.compile(r"""\bimport\(\s*["']([^"']+)["']\s*\)""")
RE_JS_SCRIPT = re.compile(r"<script[^>]*>(.*?)</script>", re.S)
RE_GO_BLOCK = re.compile(r"\bimport\s*\(([^)]*)\)", re.S)
RE_GO_SINGLE = re.compile(r"""^\s*import\s+(?:[\w.]+\s+)?"([^"]+)"\s*$""", re.M)
RE_GO_QUOTED = re.compile(r'"([^"]+)"')
RE_JAVA = re.compile(r"^\s*import\s+(?:static\s+)?([\w.]+)\s*;", re.M)
RE_CS = re.compile(r"^\s*using\s+(?:static\s+)?([\w.]+)\s*;", re.M)
RE_C_INCLUDE = re.compile(r'^\s*#\s*include\s+"([^"]+)"', re.M)
RE_RS_USE = re.compile(r"\b(?:use|extern\s+crate)\s+(?:crate|super|self)::([\w:]+)")
RE_RB = re.compile(r"""^\s*require(?:_relative)?\s+["']([^"']+)["']""", re.M)
RE_PHP = re.compile(r"""\b(?:require|include)(?:_once)?\s*\(?\s*["']([^"']+)["']""")
RE_SWIFT = re.compile(r"^\s*import\s+(\w+)", re.M)


class AnalyzeError(Exception):
    """可以直接展示给用户的输入错误。"""


@dataclass
class SourceFile:
    path: str
    lang: str
    loc: int
    imports: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- 读压缩包


def _safe_name(name: str) -> str | None:
    name = name.replace("\\", "/")
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        return None
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return None
    return "/".join(parts) if parts else None


def _keep_name(name: str) -> str | None:
    """先按名字过滤，避免把图片 / 构建产物读进内存。"""
    safe = _safe_name(name)
    if not safe:
        return None
    low = safe.lower()
    if any(f"/{d.lower()}/" in f"/{low}" for d in SKIP_DIRS):
        return None
    if any(low.endswith(ext) for ext in SKIP_EXT):
        return None
    return safe


def read_archive(data: bytes) -> dict[str, bytes]:
    """从 zip / tar 里读出文本候选文件，顺手挡掉越界路径与超大包。"""
    files: dict[str, bytes] = {}
    total = 0

    def add(name: str, blob: bytes) -> None:
        nonlocal total
        safe = _keep_name(name)
        if not safe or len(files) >= MAX_FILES:
            return
        if len(blob) > MAX_FILE_BYTES:
            return
        total += len(blob)
        if total > MAX_TOTAL_BYTES:
            return
        files[safe] = blob

    if zipfile.is_zipfile(io.BytesIO(data)):
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for info in zf.infolist():
                if info.is_dir() or info.file_size > MAX_FILE_BYTES:
                    continue
                if _keep_name(info.filename) is None:
                    continue
                add(info.filename, zf.read(info))
        return files

    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tf:
            for member in tf.getmembers():
                if not member.isfile() or member.size > MAX_FILE_BYTES:
                    continue
                if _keep_name(member.name) is None:
                    continue
                handle = tf.extractfile(member)
                if handle is not None:
                    add(member.name, handle.read())
        return files
    except tarfile.TarError as exc:
        raise AnalyzeError("只支持 zip / tar.gz 压缩包，这个文件解不开。") from exc


ROOT_MARKERS = (
    "readme.md", "readme", "readme.txt", "package.json", "pyproject.toml", "setup.py",
    "go.mod", "cargo.toml", "pom.xml", "requirements.txt", ".gitignore", "license",
    "index.html", "makefile", "composer.json", "gemfile",
)


def _strip_common_prefix(files: dict[str, bytes]) -> dict[str, bytes]:
    """GitHub 导出的包多一层 repo-main/，去掉它，模块名才干净。

    只有「整个包只有一个顶层目录、且该目录里有仓库标志文件」时才剥，
    避免把 pkg/ 这种真实目录吃掉。
    """
    if not files:
        return files
    first = {p.split("/")[0] for p in files if "/" in p}
    naked = [p for p in files if "/" not in p]
    if len(first) != 1 or naked:
        return files
    prefix = first.pop()
    inside = {
        p[len(prefix) + 1:].lower()
        for p in files
        if p.startswith(prefix + "/") and "/" not in p[len(prefix) + 1:]
    }
    if not inside & set(ROOT_MARKERS):
        return files
    return {p[len(prefix) + 1:]: b for p, b in files.items()}


# ---------------------------------------------------------------- 抽 import


def _decode(blob: bytes) -> str | None:
    for enc in ("utf-8", "utf-8-sig", "gb18030", "latin-1"):
        try:
            return blob.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


def _py_imports(text: str) -> list[str]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                found.append("." * node.level + module)
            elif module:
                found.append(module)
                # from pkg import sub 也可能是在引用 pkg.sub
                found.extend(f"{module}.{alias.name}" for alias in node.names if alias.name != "*")
    return found


def _js_imports(text: str) -> list[str]:
    found = []
    for pattern in (RE_JS_IMPORT, RE_JS_EXPORT, RE_JS_REQUIRE, RE_JS_DYNAMIC):
        found.extend(pattern.findall(text))
    return found


def extract_imports(path: str, lang: str, text: str) -> list[str]:
    if lang == "python":
        return _py_imports(text)
    if lang in ("js", "ts", "vue"):
        chunk = text
        if lang == "vue":
            scripts = RE_JS_SCRIPT.findall(text)
            chunk = "\n".join(scripts) if scripts else text
        return _js_imports(chunk)
    if lang == "go":
        found = list(RE_GO_SINGLE.findall(text))
        for block in RE_GO_BLOCK.findall(text):
            found.extend(RE_GO_QUOTED.findall(block))
        return found
    if lang in ("java", "scala"):
        return RE_JAVA.findall(text)
    if lang == "csharp":
        return RE_CS.findall(text)
    if lang == "c":
        return RE_C_INCLUDE.findall(text)
    if lang == "rust":
        return ["crate::" + m for m in RE_RS_USE.findall(text)]
    if lang == "ruby":
        return RE_RB.findall(text)
    if lang == "php":
        return RE_PHP.findall(text)
    if lang == "swift":
        return RE_SWIFT.findall(text)
    return []


# ---------------------------------------------------------------- 解析路径


def _exists(files: set[str], candidate: str) -> str | None:
    if candidate in files:
        return candidate
    for ext in JS_EXTS:
        if candidate + ext in files:
            return candidate + ext
    for index in JS_INDEX:
        if candidate + index in files:
            return candidate + index
    return None


def _resolve_python(spec: str, path: str, files: set[str]) -> tuple[str | None, str | None]:
    level = len(spec) - len(spec.lstrip("."))
    module = spec.lstrip(".")
    base_dir = posixpath.dirname(path)
    if level:
        for _ in range(level - 1):
            base_dir = posixpath.dirname(base_dir)
        target = posixpath.join(base_dir, module.replace(".", "/")) if module else base_dir
    else:
        target = module.replace(".", "/")
    for cand in (target, target + "/__init__", target + ".py"):
        if cand in files:
            return cand, None
    if level:
        return None, None
    return None, module.split(".")[0]


def _resolve_js(spec: str, path: str, files: set[str]) -> tuple[str | None, str | None]:
    spec = spec.split("?")[0].split("#")[0]
    if spec.startswith("."):
        base = posixpath.normpath(posixpath.join(posixpath.dirname(path), spec))
        hit = _exists(files, base)
        return (hit, None) if hit else (None, None)
    if spec.startswith("/"):
        hit = _exists(files, spec.lstrip("/"))
        return (hit, None) if hit else (None, None)
    parts = spec.split("/")
    pkg = "/".join(parts[:2]) if spec.startswith("@") else parts[0]
    return None, pkg or None


def _resolve_go(spec: str, path: str, files: set[str], module: str | None) -> tuple[str | None, str | None]:
    if module and (spec == module or spec.startswith(module + "/")):
        rel = spec[len(module):].lstrip("/")
        base = rel
        for cand in (base, base + "/main"):
            if base and any(f == cand + ".go" or f.startswith(cand + "/") for f in files):
                return cand + ".go" if cand + ".go" in files else None, None
        return None, None
    if spec.startswith("."):
        base = posixpath.normpath(posixpath.join(posixpath.dirname(path), spec))
        hit = _exists(files, base)
        return (hit, None) if hit else (None, None)
    return None, spec.split("/")[0] if "/" in spec and "." in spec.split("/")[0] else spec


def _resolve_c(spec: str, path: str, files: set[str]) -> tuple[str | None, str | None]:
    base = posixpath.normpath(posixpath.join(posixpath.dirname(path), spec))
    hit = _exists(files, base)
    return (hit, None) if hit else (None, None)


def resolve(spec: str, path: str, lang: str, files: set[str], go_module: str | None) -> tuple[str | None, str | None]:
    if lang == "python":
        return _resolve_python(spec, path, files)
    if lang in ("js", "ts", "vue"):
        return _resolve_js(spec, path, files)
    if lang == "go":
        return _resolve_go(spec, path, files, go_module)
    if lang == "c":
        return _resolve_c(spec, path, files)
    if lang in ("java", "scala"):
        tail = spec.split(".")[-1]
        for cand in (spec.replace(".", "/") + ".java", "/".join(spec.split(".")) + ".java",
                     tail + ".java"):
            if cand in files:
                return cand, None
        return None, spec.split(".")[0]
    if lang in ("rust", "ruby", "php", "swift", "csharp", "shell", "lua"):
        base = posixpath.normpath(posixpath.join(posixpath.dirname(path), spec)) if spec.startswith(".") else None
        if base:
            hit = _exists(files, base)
            return (hit, None) if hit else (None, None)
        return None, spec.split("/")[0] if "/" in spec else spec
    return None, None


# ---------------------------------------------------------------- 构建图


def _module_of(path: str, depth: int) -> str:
    parts = path.split("/")
    if len(parts) == 1:
        return "（根目录）"
    keep = min(depth, len(parts) - 1)
    return "/".join(parts[:keep])


def _group_of(module: str) -> str:
    return module.split("/")[0] if "/" in module else module


def _module_for(path: str, modules: set[str]) -> str:
    """文件归属哪个模块：取最长的前缀匹配。"""
    best = None
    for module in modules:
        if path == module or path.startswith(module + "/"):
            if best is None or len(module) > len(best):
                best = module
    return best or "（根目录）"


def _tarjan(nodes: list[str], adj: dict[str, set[str]]) -> list[list[str]]:
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    result: list[list[str]] = []
    counter = 0

    def visit(v: str) -> None:
        nonlocal counter
        index[v] = low[v] = counter
        counter += 1
        stack.append(v)
        on_stack.add(v)
        for w in adj.get(v, ()):
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.discard(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                result.append(comp)

    for node in nodes:
        if node not in index:
            visit(node)
    return result


def analyze(data: bytes, filename: str = "") -> dict:
    if not data:
        raise AnalyzeError("压缩包是空的。")
    if len(data) > MAX_UPLOAD_BYTES:
        raise AnalyzeError("压缩包超过 50 MB，先裁剪一下再上传。")

    raw = read_archive(data)
    raw = _strip_common_prefix(raw)
    if not raw:
        raise AnalyzeError("压缩包里没有可分析的源码文件（已忽略图片、依赖目录和构建产物）。")

    sources: dict[str, SourceFile] = {}
    languages: dict[str, int] = {}
    for path, blob in sorted(raw.items()):
        ext = posixpath.splitext(path)[1].lower()
        lang = LANG_BY_EXT.get(ext)
        if not lang:
            continue
        text = _decode(blob)
        if text is None:
            continue
        sources[path] = SourceFile(
            path=path,
            lang=lang,
            loc=text.count("\n") + 1,
            imports=extract_imports(path, lang, text),
        )
        languages[lang] = languages.get(lang, 0) + 1

    if not sources:
        raise AnalyzeError("没有识别出受支持的源码文件（支持 python / js / ts / vue / go / java / c / c# 等）。")

    go_module = None
    if "go.mod" in raw:
        text = _decode(raw["go.mod"]) or ""
        match = re.search(r"^module\s+(\S+)", text, re.M)
        go_module = match.group(1) if match else None

    file_set = set(sources)
    file_edges: list[tuple[str, str]] = []
    externals: dict[str, int] = {}
    unresolved = 0

    for path, src in sources.items():
        for spec in src.imports:
            if not spec:
                continue
            target, external = resolve(spec, path, src.lang, file_set, go_module)
            if target and target != path:
                file_edges.append((path, target))
            elif external:
                externals[external] = externals.get(external, 0) + 1
            elif not target:
                unresolved += 1

    base_depth = 3 if len(sources) > 150 else 2
    raw_module = {path: _module_of(path, base_depth) for path in sources}
    module_files: dict[str, int] = {}
    module_loc: dict[str, int] = {}
    for path, src in sources.items():
        module = raw_module[path]
        module_files[module] = module_files.get(module, 0) + 1
        module_loc[module] = module_loc.get(module, 0) + src.loc

    # 一、分组太多时只保留代码量前几组，其余并进「其它」这一列
    group_loc: dict[str, int] = {}
    for module, loc in module_loc.items():
        group = _group_of(module)
        group_loc[group] = group_loc.get(group, 0) + loc
    ordered_groups = sorted(group_loc, key=lambda g: (-group_loc[g], g))
    kept_groups = set(ordered_groups[:MAX_GROUPS])

    def final_group(module: str) -> str:
        group = _group_of(module)
        return group if group in kept_groups else "其它"

    # 二、模块太多时只画最大的那些，其余并进所在列的「其余」节点
    ranked = sorted(module_loc, key=lambda m: (-module_files[m], -module_loc[m], m))
    kept = set(ranked[:MAX_NODES])
    per_group: dict[str, int] = {}
    for module in ranked:
        if module not in kept:
            continue
        group = final_group(module)
        per_group[group] = per_group.get(group, 0) + 1
        if per_group[group] > MAX_PER_GROUP:
            kept.discard(module)
    folded: set[str] = set(module_loc) - kept

    def module_id(module: str) -> str:
        if module not in folded:
            return module
        group = final_group(module)
        return "·其余" if group in ("其它", "（根目录）") else group + "/·其余"

    module_group: dict[str, str] = {}
    for module in module_loc:
        module_group[module_id(module)] = final_group(module)

    file_module: dict[str, str] = {path: module_id(raw_module[path]) for path in sources}

    modules: dict[str, dict] = {}
    for path, src in sources.items():
        module = file_module[path]
        entry = modules.setdefault(module, {
            "id": module, "files": 0, "loc": 0, "imports": set(), "importedBy": set(),
            "example": path, "internal": 0, "folded": [],
        })
        entry["files"] += 1
        entry["loc"] += src.loc
        if len(path) < len(entry["example"]):
            entry["example"] = path

    for module in sorted(folded):
        bucket = module_id(module)
        if bucket in modules:
            modules[bucket]["folded"].append(module)

    weights: dict[tuple[str, str], int] = {}
    for src_path, dst_path in file_edges:
        src_module = file_module[src_path]
        dst_module = file_module[dst_path]
        if src_module == dst_module:
            modules[src_module]["internal"] += 1
            continue
        weights[(src_module, dst_module)] = weights.get((src_module, dst_module), 0) + 1

    adj: dict[str, set[str]] = {m: set() for m in modules}
    for (src_module, dst_module) in weights:
        modules[src_module]["imports"].add(dst_module)
        modules[dst_module]["importedBy"].add(src_module)
        adj[src_module].add(dst_module)

    cycles = _tarjan(sorted(modules), adj)
    cycle_nodes = {node for comp in cycles for node in comp}

    nodes = []
    for module, entry in modules.items():
        group = module_group.get(module, _group_of(module))
        parts = module.split("/")
        if module.endswith("·其余"):
            label = "其余"
        elif group == "其它":
            label = module
        else:
            label = "/".join(parts[-2:]) if len(parts) >= 2 else parts[0]
        nodes.append({
            "id": module,
            "label": label,
            "group": group,
            "files": entry["files"],
            "loc": entry["loc"],
            "fanIn": len(entry["importedBy"]),
            "fanOut": len(entry["imports"]),
            "internal": entry["internal"],
            "cycle": module in cycle_nodes,
            "example": entry["example"],
            "folded": entry["folded"][:20],
            "imports": sorted(entry["imports"])[:8],
            "importedBy": sorted(entry["importedBy"])[:8],
        })
    nodes.sort(key=lambda n: (-n["fanIn"], -n["loc"], n["id"]))

    groups: dict[str, dict] = {}
    for node in nodes:
        g = groups.setdefault(node["group"], {"id": node["group"], "label": node["group"], "modules": 0, "loc": 0})
        g["modules"] += 1
        g["loc"] += node["loc"]
    group_list = sorted(groups.values(), key=lambda g: (-g["loc"], g["id"]))
    for i, g in enumerate(group_list):
        g["order"] = i

    findings = []
    for comp in sorted(cycles, key=lambda c: -len(c)):
        if any(node.endswith("·其余") for node in comp):
            continue  # 聚合出来的「其余」节点不参与结论，避免假阳性
        findings.append({
            "type": "cycle",
            "title": "循环依赖",
            "nodes": sorted(comp),
            "detail": "这些模块互相引用，改动时容易互相牵连。",
        })

    edges = [
        {"from": src_module, "to": dst_module, "weight": weight}
        for (src_module, dst_module), weight in sorted(weights.items())
    ]

    name = filename.rsplit("/", 1)[-1]
    for suffix in (".zip", ".tar.gz", ".tgz", ".tar"):
        if name.lower().endswith(suffix):
            name = name[: -len(suffix)]
            break

    return {
        "meta": {
            "name": name or "源码分析",
            "files": len(raw),
            "parsed": len(sources),
            "modules": len(modules),
            "edges": len(edges),
            "depth": base_depth,
            "folded": len(folded),
            "externals": [{"name": k, "count": v} for k, v in sorted(externals.items(), key=lambda kv: -kv[1])[:12]],
            "unresolved": unresolved,
            "languages": languages,
        },
        "groups": group_list,
        "nodes": nodes,
        "edges": edges,
        "findings": findings,
    }


def analyze_file(path: str) -> dict:
    with open(path, "rb") as handle:
        return analyze(handle.read(), os.path.basename(path))


if __name__ == "__main__":
    import sys

    target = sys.argv[1] if len(sys.argv) > 1 else ""
    if not target:
        raise SystemExit("用法: python analyzer.py <压缩包>")
    print(json.dumps(analyze_file(target), ensure_ascii=False, indent=2))
