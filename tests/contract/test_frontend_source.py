
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "frontend" / "src"
DIST = ROOT / "frontend" / "dist"

SOURCE_SUFFIXES = {".ts", ".tsx", ".css"}

ROUTE_NAMES = ("stores", "recommendation", "decisions", "review", "metrics")
ROUTE_CALL = r"\b(?:api|postJson)\s*(?:<[^>]*>)?\s*\(\s*\"{}\""
EXPORT_LINK = "/api/log/export"


def production_sources() -> dict[str, str]:
    files = {}
    for path in sorted(SOURCE.rglob("*")):
        if path.suffix not in SOURCE_SUFFIXES or not path.is_file():
            continue
        if ".test." in path.name:
            continue
        files[str(path.relative_to(SOURCE))] = path.read_text(encoding="utf-8")
    return files


def strip_comments(source: str) -> str:
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)
    return re.sub(r"(?m)^\s*//.*$", "", source)


def source_violations(files: dict[str, str]) -> list[str]:
    violations = []
    forbidden_markers = (
        "baseItems",
        "dataAdapter",
        "createDemoItems",
        "SKU-0001",
        "autoEligible",
        "Демо-черновик",
        "Синтетический демо-снимок",
    )
    checks = (
        ("demo/fixed marker", None),
        ("mock dataset identifier", r"\bmock[\w$]*"),
        ("fixed store", r"\bFIXTURE-\d+\b"),
        ("fixed ISO date", r"(?<!\d)20\d{2}-\d{2}-\d{2}(?!\d)"),
        ("string SKU literal", r"\bSKU-\d+\b"),
        (
            "string SKU converted to numeric backend sku",
            r"\b(?:Number|parseInt|parseFloat)\s*\(\s*[^)\n]*(?:\.sku\b|\[\s*['\"]sku['\"]\s*\])",
        ),
        ("frontend CSV join/input", r"\b(?:fetch|axios(?:\.get)?)\s*\([^)\n]*\.csv\b|\bd3\.csv|\bPapa\.parse"),
        (
            "client-side eligibility recomputation",
            r"\b\w*eligible\w*\s*=\s*[^;\n]*(?:fallback_used|reference_qty|recommended_qty)",
        ),

        ("literal numeric sku in data", r"\bsku\s*:\s*\d+"),
    )
    for name, text in files.items():
        body = strip_comments(text)
        for marker in forbidden_markers:
            if marker in body:
                violations.append(f"{name}: demo/fixed marker {marker}")
        for label, pattern in checks:
            if pattern is None:
                continue
            if re.search(pattern, body, re.IGNORECASE):
                violations.append(f"{name}: {label}")
    return violations


def test_production_sources_exist():
    files = production_sources()
    assert files, "frontend/src должен содержать исходники React-приложения"
    assert any(name.endswith(".tsx") for name in files), "ожидается хотя бы один компонент .tsx"


def test_production_sources_have_no_demo_data_sku_conversion_or_eligibility_copy():
    violations = source_violations(production_sources())
    assert not violations, "\n".join(violations)


def test_source_guard_catches_mutants():
    mutant = {
        "bad.tsx": """
        const baseItems = [{ id: "SKU-0001" }];
        const dataAdapter = createDemoItems("2026-11-28");
        const eligible = !item.fallback_used && item.reference_qty > 0;
        const sku = Number(item.sku.replace("SKU-", ""));
        fetch("/sku_master.csv");
        """,
    }
    found = set(source_violations(mutant))
    assert "bad.tsx: demo/fixed marker baseItems" in found
    assert "bad.tsx: demo/fixed marker dataAdapter" in found
    assert "bad.tsx: string SKU converted to numeric backend sku" in found
    assert "bad.tsx: frontend CSV join/input" in found
    assert "bad.tsx: client-side eligibility recomputation" in found

    renamed = {"mutant.ts": 'const mockItems = [{ sku: "SKU-0002", store: "FIXTURE-32", date: "2026-11-29" }];'}
    assert {
        "mutant.ts: mock dataset identifier",
        "mutant.ts: fixed store",
        "mutant.ts: fixed ISO date",
        "mutant.ts: string SKU literal",
    } <= set(source_violations(renamed))

    numeric_fixture = {"fixture.ts": "const fixtureItems = [{ sku: 287, recommended_qty: 3.5 }];"}
    assert "fixture.ts: literal numeric sku in data" in set(source_violations(numeric_fixture))

    honest = {
        "fine.ts": """
        const sku = 2;
        const label = `Товар ${item.sku}`;
        const sourceLabel = "Данные на 29.06.2024";
        const quantity = 0.800000001;
        const autopilotEligible = item.autopilot_eligible;
        """,
    }
    assert not source_violations(honest)


def test_interface_calls_only_same_origin_api():
    files = production_sources()
    combined = "\n".join(strip_comments(text) for text in files.values())

    assert '`/api/${path}' in combined or '/api/' in combined, "клиент обязан добавлять префикс /api/"
    for route in ROUTE_NAMES:
        assert re.search(ROUTE_CALL.format(route), combined), f"в исходниках нет вызова {route}"
    assert EXPORT_LINK in combined, f"в исходниках нет ссылки {EXPORT_LINK}"

    assert not re.search(r"""fetch\s*\(\s*['"`](?:https?:)?//""", combined), "внешний fetch запрещён"
    assert not re.search(r"""['"`]https?://""", combined), "внешние адреса в исходниках запрещены"
    assert re.search(r"""method:\s*["']POST["']""", combined), "POST /api/decisions должен остаться"


def test_stale_response_guard_and_save_blocking_exist():
    sources = {name: strip_comments(text) for name, text in production_sources().items()}


    loaders = [
        name
        for name, body in sources.items()
        if re.search(ROUTE_CALL.format("recommendation"), body)
    ]
    assert loaders, "не найден загрузчик рекомендации"
    for name in loaders:
        body = sources[name]
        assert "AbortController" in body, f"{name}: загрузчик обязан отменять предыдущий запрос"
        assert re.search(r"\.abort\s*\(", body), f"{name}: предыдущий запрос должен реально отменяться"
        assert re.search(r"\.aborted\b", body) or "AbortError" in body, (
            f"{name}: устаревший ответ должен распознаваться по aborted/AbortError"
        )


    saver = [
        body
        for body in sources.values()
        if re.search(ROUTE_CALL.format("decisions"), body)
    ]
    assert saver, "не найден код сохранения решений"
    assert all("saveBlockedForPhase(" in body for body in saver), (
        "решение о сохранении обязано учитывать фазу загрузки, а не только pending/invalid"
    )

    combined = "\n".join(sources.values())


    assert re.search(r"\baria-disabled=\{data\.saveBlocked !== null\}", combined), (
        "кнопка сохранения должна быть связана с причиной блокировки"
    )
    assert re.search(r"if \(data\.saveBlocked !== null\) return;", combined), (
        "обработчик сохранения обязан сам проверять причину блокировки"
    )
    assert re.search(r"storeRef\.current !== capturedStore", combined), (
        "ответ сохранения должен сверяться с контекстом точки/даты"
    )


def test_committed_frontend_dist_matches_sources():
    stamp_path = DIST / "build-fingerprint.json"
    assert stamp_path.is_file(), "нет отпечатка сборки: выполните npm --prefix frontend run build"
    stamp = json.loads(stamp_path.read_text(encoding="utf-8"))

    root = SOURCE.parent
    files: list[str] = []
    for target in (
        "src",
        "public",
        "index.html",
        "package.json",
        "package-lock.json",
        "vite.config.ts",
        "tsconfig.json",
        "tsconfig.app.json",
        "tsconfig.node.json",
    ):
        collect(root / target, root, files)
    files.sort()

    digest = hashlib.sha256()
    for name in files:
        digest.update(name.encode("utf-8"))
        digest.update(normalized_bytes(root / name))

    assert stamp.get("files") == len(files), "изменился набор исходников сборки"
    assert stamp.get("value") == digest.hexdigest(), (
        "frontend/dist устарел относительно frontend/src: выполните npm --prefix frontend run build"
    )

    outputs = {}
    for path in sorted(DIST.rglob("*")):
        if not path.is_file() or path.name == "build-fingerprint.json":
            continue
        outputs[path.relative_to(DIST).as_posix()] = hashlib.sha256(normalized_bytes(path)).hexdigest()
    assert stamp.get("outputs") == dict(sorted(outputs.items())), (
        "содержимое frontend/dist изменено без пересборки: выполните npm --prefix frontend run build"
    )


def normalized_bytes(path: Path) -> bytes:
    data = path.read_bytes()
    if b"\x00" in data:
        return data
    return data.replace(b"\r\n", b"\n")


def collect(path: Path, root: Path, files: list[str]) -> None:
    if not path.exists():
        return
    if path.is_file():
        if path.name.endswith((".test.ts", ".test.tsx")):
            return
        files.append(path.relative_to(root).as_posix())
        return
    for child in sorted(path.iterdir()):
        collect(child, root, files)


def test_built_frontend_is_served_by_fastapi():
    index = DIST / "index.html"
    assert index.is_file(), "нет frontend/dist/index.html: выполните npm --prefix frontend run build"

    html = index.read_text(encoding="utf-8")
    assert 'lang="ru"' in html
    assert 'id="root"' in html
    assert not re.search(r"""['"`]https?://""", html), "собранный HTML не должен грузить внешние ресурсы"

    assets = re.findall(r"""(?:src|href)="(/assets/[^"]+)\"""", html)
    assert assets, "index.html должен ссылаться на собранные ассеты"

    bundle = ""
    for asset in assets:
        path = DIST / asset.lstrip("/")
        assert path.is_file(), f"index.html ссылается на отсутствующий ассет {asset}"
        if path.suffix == ".js":
            bundle += path.read_text(encoding="utf-8")

    assert "/api/" in bundle, "собранный бандл не содержит same-origin префикса /api/"
    for route in (*ROUTE_NAMES, EXPORT_LINK):
        assert route in bundle, f"собранный бандл не содержит {route}"
