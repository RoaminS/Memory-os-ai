"""4.4.0, Lot 3 (chantier 2, SEP-1865 "MCP Apps"; arbitrages A9-A11, A13, A21, A22, A26-A28; D6, D7, D8, D24): THE
policy of the two MCP App pages, sole owner of it (A11; the server only tests sha256, MIME, size and the round trip).

The pages are checked as SHIPPED bytes (``v4/src/memory_os_v4/resources/ui/``): ``dashboard.html`` (the view served
as ``ui://memory-os/dashboard.html``) and ``admin_host.html`` (the page of ``memory-os-admin ui``). Each one is
pinned by ``mcp_app.UI_FILES``, within the size budget, printable ASCII and LF, carries the exact hash-based CSP of its
target, exactly one inline script and one style, no inline handler or style or URL attribute, no HTML sink, no dynamic
code, no external URL (the SVG namespace literal excepted, once) nor font; the view has no network, storage or
navigation API (``fetch`` and ``sessionStorage`` exist in the host page only); the view names exactly the app tools
(D8/D24) and both pages only the bridge methods of ``mcp_app.BRIDGE_*``.

Python never runs Node (D6). The determinism of the build is proved twice: by Node (``node ui/build.mjs --check`` and
``node --test`` in ``ui/``, outside pytest, step UI-D6 of the qualification) and here by a Python MIRROR of the build
algorithm (UIB1, ``ui/build.mjs``) that rebuilds both pages byte for byte from ``ui/``. ``ui/`` is excluded from the
wheel AND from the sdist: in an unpacked sdist (recognized by its seed ``_memory_os_build_source.json``) the checks of
the sources prove that exclusion instead; anywhere else a missing ``ui/`` is a failure. The refusals of the mirror run
on a synthetic tree, everywhere.

Lexical, collected on every cell: no engine, no marker, no skip, no native test.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import tomllib
from pathlib import Path

import pytest

from memory_os_v4 import mcp_app

ROOT = Path(__file__).resolve().parents[2]
UI_DIR = ROOT / "v4" / "src" / "memory_os_v4" / "resources" / "ui"
UI_SRC = ROOT / "ui"
SEED = ROOT / "_memory_os_build_source.json"            # memory_os_build.SEED: present in an unpacked sdist only
SVG_NS = '"http://www.w3.org/2000/svg"'
# UIB1 (ui/build.mjs), mirrored: the directives a target adds to the fixed policy, and the template markers.
POLICIES = {"view": "connect-src 'none'", "host": "connect-src 'self'; frame-src 'self'"}
MARKERS = ("<!--@@CSP@@-->", "<!--@@STYLE@@-->", "<!--@@SCRIPT@@-->")
PAGES = {"dashboard.html": "view", "admin_host.html": "host"}
BRIDGE_METHODS = (set(mcp_app.BRIDGE_REQUESTS) | set(mcp_app.BRIDGE_VIEW_NOTIFICATIONS)
                  | set(mcp_app.BRIDGE_HOST_NOTIFICATIONS))


# ------------------------------------------------------------------------------------------------- the pages
def page(name: str) -> str:
    return (UI_DIR / name).read_bytes().decode("ascii")


def blocks(html: str) -> tuple[str, str, str]:
    """(markup without the script and style contents, the script text, the style text) of a page."""
    script = re.fullmatch(r"(?s)(.*)<script>(.*)</script>(.*)", html)
    assert script, "one <script> without attribute"
    style = re.fullmatch(r"(?s)(.*)<style>(.*)</style>(.*)", script.group(1))
    assert style, "one <style> without attribute"
    markup = style.group(1) + "<style></style>" + style.group(3) + "<script></script>" + script.group(3)
    return markup, script.group(2), style.group(2)


def csp_hash(text: str) -> str:
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode("ascii")).digest()).decode("ascii") + "'"


def expected_csp(policy: str, script: str, style: str) -> str:
    return ("default-src 'none'; " + POLICIES[policy] + "; script-src " + csp_hash(script) + "; style-src "
            + csp_hash(style) + "; base-uri 'none'; form-action 'none'; require-trusted-types-for 'script'; "
            "trusted-types 'none'")


def test_resources_ui_holds_exactly_the_pinned_pages_within_budget():
    assert set(PAGES) == set(mcp_app.UI_FILES) == {path.name for path in UI_DIR.iterdir()}
    assert mcp_app.BUDGET_BYTES == 128 * 1024 <= mcp_app.MAX_BYTES
    for name, pinned in mcp_app.UI_FILES.items():
        data = (UI_DIR / name).read_bytes()
        assert hashlib.sha256(data).hexdigest() == pinned, name
        assert len(data) <= mcp_app.BUDGET_BYTES, (name, len(data))
        assert all(byte == 0x0A or 0x20 <= byte <= 0x7E for byte in data), name      # ASCII, LF, no CR, tab, BOM
        assert data.endswith(b"</html>\n") and not data.endswith(b"\n\n"), name
    assert not list((ROOT / "v4" / "src").rglob("*.sha256"))                     # A9: constants only


@pytest.mark.parametrize("name", sorted(PAGES))
def test_each_page_carries_the_exact_hash_based_csp_of_its_target_first(name):
    html = page(name)
    markup, script, style = blocks(html)
    metas = re.findall(r"(?i)<meta\s+http-equiv=", html)
    assert len(metas) == 1
    found = re.search(r'<head>\n<meta charset="utf-8">\n'
                      r'<meta http-equiv="Content-Security-Policy" content="([^"]+)">\n', html)
    assert found and found.start() < html.index("<style>") < html.index("<script>")
    assert found.group(1) == expected_csp(PAGES[name], script, style)
    assert "'unsafe-inline'" not in html and "'unsafe-eval'" not in html and "'unsafe-hashes'" not in html
    assert html.startswith('<!DOCTYPE html>\n<html lang="en" data-theme="auto">\n<head>\n')


@pytest.mark.parametrize("name", sorted(PAGES))
def test_one_inline_script_and_style_and_no_external_element(name):
    html = page(name)
    markup, _, _ = blocks(html)
    assert len(re.findall(r"(?i)<script", html)) == 1 and len(re.findall(r"(?i)</script", html)) == 1
    assert len(re.findall(r"(?i)<style", html)) == 1 and len(re.findall(r"(?i)</style", html)) == 1
    elements = re.findall(r"(?i)<(link|iframe|frame|frameset|img|picture|video|audio|source|track|a|form|base|object|"
                          r"embed|applet|portal|template)\b", markup)
    assert elements == []
    assert not re.search(r'(?i)<meta[^>]+(refresh|set-cookie)', markup)


@pytest.mark.parametrize("name", sorted(PAGES))
def test_markup_has_no_inline_handler_style_or_url_attribute(name):
    markup, _, _ = blocks(page(name))
    attributes = re.findall(r"(?i)\s(on[a-z]+|style|src|srcset|href|xlink:href|action|formaction|srcdoc|poster|"
                            r"background|ping|allow)\s*=", markup)
    assert attributes == []


@pytest.mark.parametrize("name", sorted(PAGES))
def test_no_external_url_nor_font_anywhere(name):
    html = page(name)
    assert html.count(SVG_NS) == (1 if name == "dashboard.html" else 0)         # the ONE exempted literal (A11)
    text = html.replace(SVG_NS, '""')
    forbidden = [r"(?i)\b(https?|wss?|ftp|file|javascript|vbscript|blob|filesystem):",
                 r"(?i)\bdata:\s*[a-z]+/[a-z0-9.+-]+[;,]", r"[\"'(=]\s*//[A-Za-z0-9]", r"(?i)@import", r"(?i)\burl\(",
                 r"(?i)@font-face", r"(?i)font-src", r"(?i)\.(woff2?|ttf|otf|eot)\b", r"(?i)\bsrc\s*:"]
    assert [pattern for pattern in forbidden if re.search(pattern, text)] == []


@pytest.mark.parametrize("name", sorted(PAGES))
def test_no_html_sink_and_no_dynamic_code(name):
    _, script, _ = blocks(page(name))
    forbidden = [r"\beval\s*\(", r"\bnew\s+Function\b", r"\bFunction\s*\(", r"innerHTML", r"outerHTML",
                 r"insertAdjacentHTML", r"document\.write", r"execCommand", r"createContextualFragment", r"DOMParser",
                 r"srcdoc", r"cssText", r"\bimport\s*\(", r"importScripts", r"\bset(Timeout|Interval)\s*\(\s*[\"'`]",
                 r"setAttribute\(\s*[\"'](style|src|srcset|href|srcdoc|action|formaction|allow|on[a-z]*)[\"']",
                 r"\.(href|action|formAction|srcset|outerText)\s*=", r"\bwith\s*\(", r"\bdocument\.domain\b",
                 r"createElement\(\s*[\"'](script|a|form|object|embed|link|base|img)[\"']",
                 r"createElementNS\([^)]*[\"']script[\"']"]
    assert [pattern for pattern in forbidden if re.search(pattern, script)] == []


def test_the_view_has_no_network_storage_navigation_or_clipboard_api():
    _, script, _ = blocks(page("dashboard.html"))
    forbidden = [r"\bfetch\s*\(", r"XMLHttpRequest", r"WebSocket", r"EventSource", r"sendBeacon", r"RTCPeerConnection",
                 r"\bnew\s+Image\b", r"\bnew\s+(Shared)?Worker\b", r"serviceWorker", r"window\.open", r"localStorage",
                 r"sessionStorage", r"indexedDB", r"document\.cookie", r"window\.top", r"\.opener\b", r"Math\.random",
                 r"\blocation\b", r"\bhistory\.(pushState|replaceState|back|forward|go)\b|window\.history",
                 r"\.src\s*=", r"navigator\.clipboard", r"\bcaches\b",
                 r"\bopenDatabase\b", r"\bBroadcastChannel\b", r"\bMessageChannel\b", r"createElement\(\s*[\"']iframe"]
    assert [pattern for pattern in forbidden if re.search(pattern, script)] == []
    assert script.count("postMessage(") == 1 and script.count('addEventListener("message"') == 1
    assert "getRandomValues" in script                                            # request ids: secure source only


def test_the_host_page_talks_to_its_own_origin_and_frames_the_view_sandboxed():
    _, script, _ = blocks(page("admin_host.html"))
    forbidden = [r"XMLHttpRequest", r"WebSocket", r"EventSource", r"sendBeacon", r"RTCPeerConnection",
                 r"\bnew\s+Image\b", r"\bnew\s+(Shared)?Worker\b", r"serviceWorker", r"window\.open", r"localStorage",
                 r"indexedDB", r"document\.cookie", r"window\.top", r"\.opener\b", r"Math\.random",
                 r"location\.(href|assign|replace)", r"\blocation\s*=", r"navigator\.clipboard", r"allow-same-origin",
                 r"allow-popups", r"allow-top-navigation", r"allow-forms", r"allow-modals", r"\bsrcdoc\b"]
    assert [pattern for pattern in forbidden if re.search(pattern, script)] == []
    assert len(re.findall(r"\bfetch\s*\(", script)) == 1 and "sessionStorage" in script
    assert re.findall(r"\.src\s*=\s*([^;]+);", script) == ["HOST_PATHS.app"]
    assert 'var HOST_PATHS = {rpc: "/rpc", bye: "/bye", app: "/app/dashboard.html"};' in script
    assert 'setAttribute("sandbox", "allow-scripts")' in script and 'var HOST_KEY_HEADER = "X-MOS-UI-Key";' in script
    for option in ('credentials: "same-origin"', 'cache: "no-store"', 'redirect: "error"',
                   'referrerPolicy: "no-referrer"'):
        assert option in script, option
    assert script.count("postMessage(") == 1 and script.count('addEventListener("message"') == 1
    assert 'toolInfo: {tool: {name: HOST_OPEN_TOOL}}' in script                       # A16: the host sets toolInfo


def test_the_view_names_exactly_the_app_tools_and_the_host_only_the_bootstrap():
    """D8/D24: data only through mcp_app.APP_TOOLS; mutations only task_update and forget (by compare-and-set)."""
    def tools(html):
        return {name for name in re.findall(r"\bmemory_[a-z_]+", html) if not name.startswith("memory_os")}

    def quoted(script):
        return set(re.findall(r"[\"'](memory_[a-z0-9_]+)[\"']", script))

    dashboard, host = page("dashboard.html"), page("admin_host.html")
    assert tools(dashboard) == quoted(blocks(dashboard)[1]) == set(mcp_app.APP_TOOLS)
    assert tools(host) == quoted(blocks(host)[1]) == {mcp_app.OPEN_DASHBOARD}
    assert mcp_app.APP_MUTATIONS == {"memory_task_update", "memory_forget"}
    _, script, _ = blocks(dashboard)
    assert 'var MUTATING = {taskUpdate: true, forget: true};' in script
    assert "expected_revision: item.revision" in script and "expected_etag: task.etag" in script
    assert "client_provenance" not in script and "query:" not in script.split("function forgetArgs")[1][:600]


@pytest.mark.parametrize("name", sorted(PAGES))
def test_only_the_bridge_subset_of_methods_and_protocol_version(name):
    _, script, _ = blocks(page(name))
    methods = set(re.findall(r"[\"']((?:ui/[a-z/-]+)|tools/call|resources/read|ping)[\"']", script))
    assert methods and methods <= BRIDGE_METHODS, methods - BRIDGE_METHODS
    assert {"ui/initialize", "tools/call"} <= methods
    for absent in ("ui/open-link", "ui/message", "ui/update-model-context", "sampling/", "notifications/message"):
        assert absent not in script, absent
    assert script.count('"' + mcp_app.APPS_PROTOCOL_VERSION + '"') == 1


@pytest.mark.parametrize("name", sorted(PAGES))
def test_no_date_path_version_or_credential_material(name):
    html = page(name)
    assert set(re.findall(r"\b\d{4}-\d{2}-\d{2}\b", html)) == {mcp_app.APPS_PROTOCOL_VERSION}
    for pattern in (r"/Users/", r"/home/", r"(?i)\b[a-z]:\\", r"(?i)\bbearer\b", r"(?i)authorization", r"MEMORY_V4_",
                    r"(?i)\btoken\b", r"(?i)api[_-]?key", r"(?i)password", r"4\.(?:4\.[01]|5\.0)", r"__version__"):
        assert not re.search(pattern, html), pattern


# ------------------------------------------------------------------------------------- design (addendum, A22)
PALETTE = {
    "light": {"bg": "#FAF9F6", "surface": "#FFFFFF", "hover": "#F2F1ED", "text": "#1A1A18", "text-2": "#66655F",
              "accent": "#2563EB", "accent-fill": "#2563EB", "ok": "#15803D", "warn": "#B45309", "err": "#B91C1C"},
    "dark": {"bg": "#0D0E11", "surface": "#15171C", "hover": "#1D2028", "text": "#F3F4F6", "text-2": "#9CA3AF",
             "accent": "#3B82F6", "accent-fill": "#2563EB", "ok": "#4ADE80", "warn": "#FBBF24", "err": "#F87171"},
}
BORDERS = {"light": "rgba(0,0,0,0.08)", "dark": "rgba(255,255,255,0.08)"}


def luminance(color: str) -> float:
    channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(a: str, b: str) -> float:
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def variables(block: str) -> dict:
    return dict(re.findall(r"--mo-([a-z0-9-]+):([^;}]+)", block))


def test_palette_is_the_addendum_with_contrast():
    _, _, style = blocks(page("dashboard.html"))
    light = re.search(r':root,:root\[data-theme="light"\]\{([^}]*)\}', style).group(1)
    dark = re.search(r':root\[data-theme="dark"\]\{([^}]*)\}', style).group(1)
    auto = re.search(r'@media \(prefers-color-scheme:dark\)\{:root\[data-theme="auto"\]\{([^}]*)\}\}', style).group(1)
    assert auto == dark                                                           # auto + dark system = dark
    for theme, block in (("light", light), ("dark", dark)):
        found = variables(block)
        assert {key: found[key] for key in PALETTE[theme]} == PALETTE[theme], theme
        assert found["border"] == BORDERS[theme] and found["on-accent"] == "#FFFFFF"
        p = PALETTE[theme]
        for fg in ("text", "text-2"):
            for bg in ("bg", "surface", "hover"):
                assert contrast(p[fg], p[bg]) >= 4.5, (theme, fg, bg)
        for fg in ("accent", "ok", "warn", "err"):
            assert contrast(p[fg], p["surface"]) >= 4.5, (theme, fg)
        assert contrast(p["accent"], p["bg"]) >= 4.5 and contrast(p["accent"], p["hover"]) >= 3.0
        assert contrast("#FFFFFF", p["accent-fill"]) >= 4.5
    accents = {variables(block)[key] for block in (light, dark) for key in ("accent", "accent-fill")}
    assert accents == {"#2563EB", "#3B82F6"}                                      # ONE cobalt accent (2 shades)


def test_typography_is_system_and_icons_are_16px_stroke_1_5():
    html = page("dashboard.html")
    _, script, style = blocks(html)
    sans = re.search(r"--mo-font-sans:([^;]+);", style).group(1).split(",")
    mono = re.search(r"--mo-font-mono:([^;]+);", style).group(1).split(",")
    assert [f.strip('"') for f in sans] == ["system-ui", "-apple-system", "Segoe UI", "Roboto", "Helvetica Neue",
                                            "Arial", "sans-serif"]
    assert [f.strip('"') for f in mono] == ["ui-monospace", "SF Mono", "SFMono-Regular", "Menlo", "Consolas",
                                            "Liberation Mono", "monospace"]
    assert "font-variant-numeric:tabular-nums" in style
    widths = re.findall(r"stroke-width[\"']?\s*[:=,]\s*[\"']?([0-9.]+)", html)
    assert widths and set(widths) == {"1.5"}
    assert 'viewBox: "0 0 16 16", width: "16", height: "16"' in script
    assert 'class="logo" viewBox="-79 -79 158 158" width="28" height="28" aria-hidden="true"' in html    # 4.5.0: the cube


def test_the_header_carries_the_cube_of_the_logo():
    """4.5.0 (Lot 3): the validated 3D cube, drawn for 28 px: the silhouette and the three visible faces of 3 x 3 facets
    in the colours and the projection of ``integrations/*/assets/logo.svg`` (no plate, no animation, no rounded facet),
    presentation attributes only (the CSP refuses a ``style``), no reference to another element or file."""
    html = page("dashboard.html")
    [cube] = re.findall(r'<svg class="logo".*?</svg>', html)
    assert len(cube) <= 1024 and html.count('class="logo"') == 1 and 'class="logo"' not in page("admin_host.html")
    assert not re.search(r"(?i)style|href|url\(|<(use|image|animate|script|text|title|defs|filter)", cube)
    faces = re.findall(r'<g transform="matrix\(([^)]+)\)"><path fill="(#[0-9A-F]{6})" d="([^"]+)"/>'
                       r'<path fill="(#[0-9A-F]{6})" d="([^"]+)"/></g>', cube)
    assert [(colour, red) for _, colour, _, red, _ in faces] == [
        ("#5A5A62", "#FF4D4D"), ("#F2F2F4", "#FF4D4D"), ("#9A9AA3", "#FF4D4D")]
    for _, _, facets, _, centre in faces:
        assert facets.count("M") == 8 and centre == "M34 34h28v28h-28z" and centre not in facets
    if not (ROOT / "integrations").is_dir():        # an unpacked sdist has no plugin
        return
    logo = (ROOT / "integrations" / "claude-plugin" / "assets" / "logo.svg").read_text(encoding="utf-8")
    drawn = [[float(value) for value in matrix.split()] for matrix in re.findall(r'matrix\(([^)]+)\)', logo)]
    for matrix, colour, _, _, _ in faces:
        a, b, c, d, e, f = (float(value) for value in matrix.split())
        for x in range(3):
            for y in range(3):      # every facet of the header is a facet of the logo, at the same place
                at = (e + 32 * (a * x + c * y), f + 32 * (b * x + d * y))
                assert any(abs(m[0] - a) + abs(m[1] - b) + abs(m[2] - c) + abs(m[3] - d) < 0.001
                           and abs(m[4] - at[0]) < 0.05 and abs(m[5] - at[1]) < 0.05 for m in drawn), (colour, x, y)


def test_top_bar_is_one_44px_row_from_720px_and_two_rows_below_as_documented():
    """Addendum: a compact 44 px top bar. Below 720 px (the aux_pane) the bar takes two rows (44 + 36 px): an
    interpretation pinned here and documented (ui/README.md, MCP_APP_v1.md) until Point B decides (review of Lot 3)."""
    _, _, style = blocks(page("dashboard.html"))
    assert "--mo-bar-h:44px" in style and "--mo-sub-h:36px" in style
    narrow = style.split("@media (max-width:719px){", 1)[1].split("\n}", 1)[0]
    assert "grid-template-rows:var(--mo-bar-h) var(--mo-sub-h)" in narrow
    wide = style.split("@media (max-width:719px){", 1)[0].split(".bar{", 1)[1].split("}", 1)[0]
    assert "grid-template-rows:var(--mo-bar-h);" in wide                       # one row of 44 px from 720 px
    docs = [" ".join((ROOT / "v4" / "docs" / "MCP_APP_v1.md").read_text(encoding="utf-8").split())]
    root = ui_sources()
    if root is not None:
        docs.append(" ".join((root / "README.md").read_text(encoding="ascii").split()))
    for text in docs:
        assert "two rows of 44 px + 36 px" in text and "Point B" in text


def test_accessibility_scaffolding():
    html = page("dashboard.html")
    _, script, style = blocks(html)
    for needle in ('<html lang="en"', "<title>Memory OS ai</title>", 'role="tablist"', 'role="tab"', 'role="tabpanel"',
                   'aria-live="polite"', 'aria-keyshortcuts="/"', 'aria-controls="mo-panel"', '<h1 class="sr-only">'):
        assert needle in html, needle
    for needle in ('role: "alert"', '"aria-modal", "true"', '"aria-current", "true"', '"aria-busy"'):
        assert needle in script, needle
    for needle in (":focus-visible{outline:2px solid var(--mo-accent)", "@media (prefers-reduced-motion:reduce)",
                   "@media (forced-colors:active)", ".sr-only{"):
        assert needle in style, needle
    assert not re.search(r"outline\s*:\s*(none|0)\b", style)
    host = page("admin_host.html")
    assert '<html lang="en"' in host and 'role="status"' in host and "<title>Memory OS ai</title>" in host


# ------------------------------------------------------------------------------------------- UIB1, mirrored
class Refused(Exception):
    """A source, the manifest or the template the build refuses (Node: exit 2)."""


def read_source(root: Path, rel: str) -> str:
    data = (root / rel).read_bytes()
    if not data or any(byte != 0x0A and not 0x20 <= byte <= 0x7E for byte in data):
        raise Refused(rel)
    if data[-1:] != b"\n" or data[-2:] == b"\n\n":
        raise Refused(rel)
    return data.decode("ascii")


def load_manifest(root: Path) -> dict:
    try:
        manifest = json.loads(read_source(root, "manifest.json"))
    except ValueError:
        raise Refused("manifest.json") from None
    if (not isinstance(manifest, dict) or sorted(manifest) != ["schema", "targets"]
            or type(manifest["schema"]) is not int or manifest["schema"] != 1
            or not isinstance(manifest["targets"], list) or not manifest["targets"]):
        raise Refused("manifest")
    names, used = set(), set()
    patterns = {"template": r"src/[a-z0-9_]+\.html", "styles": r"src/[a-z0-9_]+\.css", "scripts": r"src/[a-z0-9_]+\.js"}
    for target in manifest["targets"]:
        if not isinstance(target, dict) or sorted(target) != ["name", "policy", "scripts", "styles", "template"]:
            raise Refused("target keys")
        if not isinstance(target["name"], str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", target["name"]) \
                or target["name"] in names:
            raise Refused("target name")
        names.add(target["name"])
        if not isinstance(target["policy"], str) or target["policy"] not in POLICIES:
            raise Refused("policy")
        if not isinstance(target["styles"], list) or not isinstance(target["scripts"], list) or not target["styles"] \
                or not target["scripts"]:
            raise Refused("styles and scripts")
        own = set()
        for role, file in [("template", target["template"])] + [("styles", f) for f in target["styles"]] + \
                [("scripts", f) for f in target["scripts"]]:
            if not isinstance(file, str) or not re.fullmatch(patterns[role], file) or file in own:
                raise Refused("entry")
            own.add(file)
            used.add(file)
    present = set()
    for entry in (root / "src").iterdir():
        if entry.is_symlink() or not entry.is_file():          # Node's Dirent.isFile(): no link, no folder
            raise Refused("not a regular file")
        present.add("src/" + entry.name)
    if present != used:
        raise Refused("src holds exactly the files of the manifest")
    return manifest


def assemble(root: Path, target: dict) -> str:
    template = read_source(root, target["template"])
    last = -1
    for marker in MARKERS:
        at = template.find(marker)
        if at < 0 or at < last or template.find(marker, at + 1) >= 0:
            raise Refused("marker")
        last = at
    if template.count("<!--@@") != len(MARKERS):
        raise Refused("unknown marker")
    styles = [read_source(root, rel) for rel in target["styles"]]
    scripts = [read_source(root, rel) for rel in target["scripts"]]
    if any(re.search(r"(?i)</style|<!--", css) for css in styles) or \
            any(re.search(r"(?i)</script|<script|<!--", js) for js in scripts):
        raise Refused("closing tag or comment opener")
    style = "\n" + "".join(styles)
    script = '\n(function () {\n"use strict";\n' + "".join(scripts) + "}());\n"
    csp = expected_csp(target["policy"], script, style)
    return (template.replace(MARKERS[0], '<meta http-equiv="Content-Security-Policy" content="' + csp + '">')
            .replace(MARKERS[1], "<style>" + style + "</style>").replace(MARKERS[2], "<script>" + script + "</script>"))


def build_all(root: Path) -> dict:
    return {target["name"] + ".html": assemble(root, target) for target in load_manifest(root)["targets"]}


def ui_sources():
    """``ui/`` of a checkout; None in an unpacked sdist (which must then exclude it, D6); a failure anywhere else."""
    if UI_SRC.is_dir():
        return UI_SRC
    assert SEED.is_file(), "ui/ is missing outside an unpacked sdist"
    return None


def test_pages_are_rebuilt_byte_for_byte_from_ui_sources_without_node():
    root = ui_sources()
    if root is None:                     # unpacked sdist: no sources by design; the pages are still checked above
        assert not (ROOT / "ui").exists()
        return
    built = build_all(root)
    assert list(built) == ["dashboard.html", "admin_host.html"]
    for name, html in built.items():
        assert html.encode("ascii") == (UI_DIR / name).read_bytes(), "stale page (run: node ui/build.mjs) " + name
        assert hashlib.sha256(html.encode("ascii")).hexdigest() == mcp_app.UI_FILES[name]


def test_only_the_bridge_sources_talk_to_other_windows():
    root = ui_sources()
    if root is None:
        return
    manifest = load_manifest(root)
    owners = {"dashboard": "src/bridge.js", "admin_host": "src/host_bridge.js"}
    assert {target["name"] for target in manifest["targets"]} == set(owners) == {Path(n).stem for n in mcp_app.UI_FILES}
    for target in manifest["targets"]:
        for rel in target["scripts"]:
            text = (root / rel).read_text(encoding="ascii")
            talks = "postMessage" in text or 'addEventListener("message"' in text or \
                (target["name"] == "dashboard" and re.search(r"\bparent\b", text) is not None)
            assert talks == (rel == owners[target["name"]]), rel


def synthetic(tmp_path: Path) -> Path:
    """A minimal valid ui/ tree (independent of the real one: runs in an sdist too). Here and in the cases below every
    file is written as LF bytes, never with ``write_text``: on Windows that writes CRLF, which the build refuses, so a
    valid edit would be refused, and a malformed case refused for its CR, not its own defect (CI-J0, windows-p1)."""
    root = tmp_path / "ui"
    (root / "src").mkdir(parents=True)
    files = {"src/page.html": "<!DOCTYPE html>\n<head>\n<!--@@CSP@@-->\n<!--@@STYLE@@-->\n</head>\n<body>\n"
                              "<!--@@SCRIPT@@-->\n</body>\n",
             "src/a.css": "body{color:#1A1A18}\n", "src/a.js": "var a = 1;\n", "src/b.js": "var b = \"$& $' $1\";\n"}
    for rel, text in files.items():
        (root / rel).write_bytes(text.encode("ascii"))
    manifest = {"schema": 1, "targets": [{"name": "page", "policy": "view", "template": "src/page.html",
                                          "styles": ["src/a.css"], "scripts": ["src/a.js", "src/b.js"]}]}
    (root / "manifest.json").write_bytes((json.dumps(manifest, indent=2) + "\n").encode("ascii"))
    return root


def edit_manifest(root: Path, change) -> None:
    manifest = json.loads((root / "manifest.json").read_text())
    change(manifest)
    (root / "manifest.json").write_bytes((json.dumps(manifest) + "\n").encode("ascii"))


def append(root: Path, rel: str, data: bytes, first: bool = False) -> None:
    old = (root / rel).read_bytes()
    (root / rel).write_bytes(data + old if first else old + data)


MALFORMED = {
    "cr": lambda r: (r / "src/a.js").write_bytes(b"var a = 1;\r\n"),
    "tab": lambda r: append(r, "src/a.css", b"\t", first=True),
    "non_ascii": lambda r: append(r, "src/a.js", "// caf\u00e9\n".encode("utf-8")),
    "bom": lambda r: append(r, "src/a.js", b"\xef\xbb\xbf", first=True),
    "no_final_lf": lambda r: (r / "src/a.js").write_bytes(b"var a = 1;"),
    "double_final_lf": lambda r: append(r, "src/a.js", b"\n"),
    "empty": lambda r: (r / "src/a.css").write_bytes(b""),
    "marker_missing": lambda r: (r / "src/page.html").write_bytes(b"<!--@@CSP@@-->\n<!--@@SCRIPT@@-->\n"),
    "marker_twice": lambda r: append(r, "src/page.html", b"<!--@@SCRIPT@@-->\n"),
    "markers_out_of_order": lambda r: (r / "src/page.html").write_bytes(
        b"<!--@@STYLE@@-->\n<!--@@CSP@@-->\n<!--@@SCRIPT@@-->\n"),
    "unknown_marker": lambda r: append(r, "src/page.html", b"<!--@@X@@-->\n"),
    "close_script_in_js": lambda r: append(r, "src/b.js", b"var c = \"</SCRIPT>\";\n"),
    "open_script_in_js": lambda r: append(r, "src/b.js", b"var c = \"<script\";\n"),
    "comment_in_js": lambda r: append(r, "src/b.js", b"var c = \"<!--\";\n"),
    "close_style_in_css": lambda r: append(r, "src/a.css", b"a{content:\"</style>\"}\n"),
    "unlisted_file": lambda r: (r / "src/c.js").write_bytes(b"var c = 1;\n"),
    "listed_missing": lambda r: (r / "src/b.js").unlink(),
    "folder_in_src": lambda r: (r / "src/x").mkdir(),
    "duplicate_entry": lambda r: edit_manifest(r, lambda m: m["targets"][0]["scripts"].append("src/a.js")),
    "invalid_name": lambda r: edit_manifest(r, lambda m: m["targets"][0].update(name="Page-1")),
    "duplicate_target": lambda r: edit_manifest(r, lambda m: m["targets"].append(dict(m["targets"][0]))),
    "unknown_policy": lambda r: edit_manifest(r, lambda m: m["targets"][0].update(policy="open")),
    "unknown_key": lambda r: edit_manifest(r, lambda m: m["targets"][0].update(csp="x")),
    "bad_role_extension": lambda r: edit_manifest(r, lambda m: m["targets"][0].update(styles=["src/a.js"])),
    "boolean_schema": lambda r: edit_manifest(r, lambda m: m.update(schema=True)),
    "no_targets": lambda r: edit_manifest(r, lambda m: m.update(targets=[])),
}


def test_the_mirror_builds_a_valid_tree_literally(tmp_path):
    root = synthetic(tmp_path)
    html = build_all(root)["page.html"]
    _, script, style = blocks(html)
    assert script == '\n(function () {\n"use strict";\nvar a = 1;\nvar b = "$& $\' $1";\n}());\n'
    assert style == "\nbody{color:#1A1A18}\n"
    assert expected_csp("view", script, style) in html and build_all(root) == {"page.html": html}


@pytest.mark.parametrize("case", sorted(MALFORMED))
def test_the_mirror_refuses_malformed_sources(tmp_path, case):
    root = synthetic(tmp_path)
    MALFORMED[case](root)
    with pytest.raises(Refused):
        build_all(root)


def test_one_source_byte_changes_only_the_hash_of_its_block(tmp_path):
    root = synthetic(tmp_path)
    before = build_all(root)["page.html"]
    (root / "src/a.js").write_bytes(b"var a = 2;\n")
    after = build_all(root)["page.html"]
    def hashes(html):
        return re.search(r"script-src ('[^']+')", html).group(1), re.search(r"style-src ('[^']+')", html).group(1)
    assert hashes(before)[0] != hashes(after)[0] and hashes(before)[1] == hashes(after)[1]


# ----------------------------------------------------------------------------------- D6: outside the Python build
def test_ui_sources_never_enter_the_wheel_or_the_sdist(monkeypatch):
    lines = [line.split() for line in (ROOT / "MANIFEST.in").read_text(encoding="utf-8").splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    assert ["recursive-include", "v4/src/memory_os_v4/resources/ui", "*.html"] in lines
    for words in lines:
        assert words[0] not in {"graft", "global-include", "prune"}, words
        assert not any(word == "ui" or word.startswith(("ui/", "./ui")) for word in words[1:]), words
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    setuptools = project["tool"]["setuptools"]
    assert setuptools["packages"]["find"] == {"where": ["v4/src"], "include": ["memory_os_v4*"]}
    assert [p for p in setuptools["package-data"]["memory_os_v4"] if "ui" in p] == ["resources/ui/*.html"]
    for name in ("setup.py", "memory_os_build.py", "pyproject.toml", "MANIFEST.in", "tools/build-requirements.txt"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert not re.search(r"(?i)\bnode\b|\bnpm\b|build\.mjs|setuptools[-_]scm", text), name
    root = ui_sources()
    if root is None:
        return
    monkeypatch.syspath_prepend(str(ROOT))
    import memory_os_build
    files = [p.relative_to(ROOT).as_posix() for p in root.rglob("*") if p.is_file() and "node_modules" not in p.parts]
    assert len(files) >= 20
    assert [name for name in files if memory_os_build.selected(name, ROOT)] == []
    assert not any(name.startswith("ui/") for name in memory_os_build.source_inventory(ROOT))


def test_ui_toolchain_has_no_dependency_is_pinned_and_its_ci_is_read_only():
    """A26: no npm package, Node pinned exactly; A13, 4.5.0 (Lot 4): the job ``ui`` of ``ci.yml``, active, setup-node
    pinned; it replaces the workflow that waited in ``ui/ci/``."""
    root = ui_sources()
    if root is None:
        return
    package = json.loads((root / "package.json").read_text(encoding="utf-8"))
    assert package["private"] is True and package["license"] == "LGPL-3.0-or-later" and package["version"] == "0.0.0"
    assert package["dependencies"] == {} and package["devDependencies"] == {}
    assert package["engines"] == {"node": "26.13.1"}
    lock = json.loads((root / "package-lock.json").read_text(encoding="utf-8"))
    assert lock["lockfileVersion"] == 3 and list(lock["packages"]) == [""]
    assert lock["packages"][""] == {"name": package["name"], "version": "0.0.0", "license": "LGPL-3.0-or-later",
                                    "engines": {"node": "26.13.1"}}
    npmrc = (root / ".npmrc").read_text(encoding="utf-8").splitlines()
    assert {"engine-strict=true", "ignore-scripts=true", "audit=false", "update-notifier=false"} <= set(npmrc)
    assert not (root / "node_modules").exists()
    build = (root / "build.mjs").read_text(encoding="ascii")
    assert "import.meta.url" in build
    # correction of the Lot 3 review: the entry point compares the real paths of BOTH sides (a --check reached through
    # a symbolic link with --preserve-symlinks-main would otherwise do nothing and exit 0; Node test in build.test.mjs)
    assert "realpathSync(process.argv[1]) === realpathSync(fileURLToPath(import.meta.url))" in build
    assert not re.search(r"\bDate\b|process\.env|process\.cwd|Math\.random|node:os|\bfetch\b", build)
    imports = sorted(set(re.findall(r'from "(node:[a-z]+)"', build)))
    assert imports == ["node:crypto", "node:fs", "node:path", "node:url"]
    assert not (root / "ci").exists() and not list((ROOT / ".github" / "workflows").glob("ui*"))      # one place only
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "permissions:\n  contents: read" in ci
    workflow = re.search(r"(?ms)^  ui:\n(.*?)(?=^  \S)", ci).group(1)
    assert "if:" not in workflow                                                   # played at every push
    for needle in ('node-version: "26.13.1"', "npm ci --ignore-scripts",
                   "node build.mjs --check", 'node --test "tests/*.test.mjs"', "persist-credentials: false",
                   # correction of the Lot 3 review: the check must have checked BOTH pages, and the built bytes
                   # must be the ones pinned in mcp_app.UI_FILES (not merely printed)
                   """test "$(grep -c ' up to date$' "$RUNNER_TEMP/ui-check.out")" = 2""",
                   "for page in dashboard.html admin_host.html; do",
                   "../v4/src/memory_os_v4/mcp_app.py"):
        assert needle in workflow, needle
    for needle in ("secrets.", "contents: write", "npm publish", "git push", "pull_request_target"):
        assert needle not in workflow, needle
    uses = re.findall(r"uses: (\S+)", workflow)
    assert {use.split("@")[0] for use in uses} == {"actions/checkout", "actions/setup-node"}
    assert all(re.fullmatch(r"[0-9a-f]{40}", use.split("@")[1]) for use in uses)     # which ones: test_ci_retention_440


def test_the_browser_checks_are_isolated_locked_and_cover_both_pages_and_the_three_engines():
    """4.5.0 (Lot 4): Playwright and axe-core live in ``ui/browser/`` only, exact versions with their integrity; the
    checks themselves need no package. That they PASS is proved by a browser, not here (``ui-browser``, ``chrome.mjs``)."""
    root = ui_sources()
    if root is None:
        return
    browser = root / "browser"
    package = json.loads((browser / "package.json").read_text(encoding="ascii"))
    assert package["private"] is True and "dependencies" not in package and "version" in package
    assert all(re.fullmatch(r"\d+\.\d+\.\d+", version) for version in package["devDependencies"].values())
    assert set(package["devDependencies"]) == {"axe-core", "playwright"}
    locked = json.loads((browser / "package-lock.json").read_text(encoding="ascii"))["packages"]
    assert locked.pop("")["devDependencies"] == package["devDependencies"]
    assert set(locked) == {"node_modules/axe-core", "node_modules/playwright", "node_modules/playwright-core"}
    assert all(entry["dev"] and entry["integrity"].startswith("sha512-") for entry in locked.values())
    assert not (browser / "node_modules").exists()
    checks, runner = ((browser / name).read_text(encoding="ascii") for name in ("checks.mjs", "playwright.mjs"))
    for text in (checks, (browser / "chrome.mjs").read_text(encoding="ascii"), (browser / "start.mjs").read_text(encoding="ascii")):
        assert all(name.startswith(("node:", "./")) for name in re.findall(r'(?m)^import .* from "([^"]+)"', text))
    assert '["chromium", "firefox", "webkit"]' in runner and '["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]' in runner
    for page_of_it in ("page.axe(\"view\")", "page.axe(\"host\")"):
        assert page_of_it in checks
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "node ui/browser/playwright.mjs\n" in ci and "playwright install --with-deps chromium firefox webkit" in ci


def test_ui_tree_is_ascii_lf_and_only_known_kinds_of_files():
    root = ui_sources()
    if root is None:
        return
    for path in root.rglob("*"):
        if path.is_file():
            known = {".json", ".mjs", ".js", ".css", ".html", ".md", ".py"}
            assert path.suffix in known or path.name == ".npmrc", path
            data = path.read_bytes()
            assert all(byte == 0x0A or 0x20 <= byte <= 0x7E for byte in data), path
            assert data.endswith(b"\n") and not data.endswith(b"\n\n"), path
