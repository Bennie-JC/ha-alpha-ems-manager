"""Browser half of the dashboard release check: page checks and the JSON report.

Playwright is imported lazily, so the report logic runs (and is unit-tested)
without a browser. The real path is exercised by the release-check CI run.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

LANGUAGES = ("nl", "en")
BAD_TEXT = re.compile(
    r"entity not available|entity not found"
    r"|entiteit niet gevonden|entiteit niet beschikbaar",
    re.I,
)
#: Console messages from the Lovelace config (card or view schema errors).
LOVELACE_ERROR = re.compile(r"lovelace|hui-|card", re.I)
SETTLE_TIMEOUT_MS = 30_000
#: View name of the per-language scenario result; never a Lovelace view path (the
#: managed dashboard has a real ``expectations`` view).
EXPECTATIONS_VIEW = "@scenario-texts"
#: Default viewport of every view; the financial view is shot at the widths below.
DEFAULT_VIEWPORT = (1400, 1000)
#: Path of the financial view (``generator.py``) and its (width, height) viewports.
FINANCIAL_VIEW = "financial"
FINANCIAL_VIEWPORTS = ((390, 844), (1440, 1000))

#: Walks the DOM including open shadow roots; returns error cards and bad texts.
COLLECT_JS = """(pattern) => {
  const re = new RegExp(pattern, 'i');
  const cards = [], texts = [];
  const walk = (node) => {
    if (node.nodeType === 3) {
      if (re.test(node.textContent)) texts.push(node.textContent.trim().slice(0, 200));
      return;
    }
    if (node.localName === 'hui-error-card') {
      cards.push((node.shadowRoot || node).textContent.trim().slice(0, 300));
    }
    if (node.shadowRoot) walk(node.shadowRoot);
    for (const child of node.childNodes) walk(child);
  };
  walk(document);
  return {cards, texts};
}"""

#: Visible text of the page (display:none and hidden subtrees skipped), walking
#: open shadow roots in one recursive pass.
TEXT_JS = """() => {
  const out = [];
  const walk = (node) => {
    if (node.nodeType === 3) {
      out.push(node.textContent);
      return;
    }
    if (node.nodeType === 1) {
      const style = getComputedStyle(node);
      if (style.display === 'none' || style.visibility === 'hidden') return;
    }
    if (node.shadowRoot) walk(node.shadowRoot);
    for (const child of node.childNodes) walk(child);
  };
  walk(document);
  return out.join('\\n');
}"""

#: Elements (open shadow roots included) whose content is wider than their box.
#: Boxes that scroll on purpose (overflow-x auto/scroll) are not clipping.
OVERFLOW_JS = """() => {
  const out = [];
  const name = (el) => {
    const id = el.id ? '#' + el.id : '';
    const cls = typeof el.className === 'string' && el.className.trim()
      ? '.' + el.className.trim().split(/\\s+/).join('.') : '';
    const text = (el.textContent || '').trim().replace(/\\s+/g, ' ').slice(0, 40);
    return el.localName + id + cls + (text ? ' "' + text + '"' : '');
  };
  const walk = (node) => {
    if (node.nodeType === 1 && node.clientWidth > 0
        && node.scrollWidth > node.clientWidth) {
      const ox = getComputedStyle(node).overflowX;
      if (ox !== 'auto' && ox !== 'scroll') {
        out.push(name(node) + ' (scrollWidth ' + node.scrollWidth
          + ' > clientWidth ' + node.clientWidth + ')');
      }
    }
    if (node.shadowRoot) walk(node.shadowRoot);
    for (const child of node.childNodes) walk(child);
  };
  walk(document);
  return out.slice(0, 20);
}"""


@dataclass
class PageResult:
    view: str
    language: str
    scenario: str = ""
    error_cards: list[str] = field(default_factory=list)
    bad_texts: list[str] = field(default_factory=list)
    missing_texts: list[str] = field(default_factory=list)
    console_errors: list[str] = field(default_factory=list)
    screenshot: str = ""
    width: int = 0
    overflow: list[str] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        return bool(
            self.error_cards
            or self.bad_texts
            or self.missing_texts
            or self.console_errors
            or self.overflow
        )


def build_report(results: list[PageResult]) -> dict:
    failing = [
        {
            "scenario": r.scenario,
            "view": r.view,
            "language": r.language,
            "error_cards": r.error_cards,
            "bad_texts": r.bad_texts,
            "missing_texts": r.missing_texts,
            "console_errors": r.console_errors,
            "overflow": r.overflow,
            "width": r.width,
        }
        for r in results
        if r.failed
    ]
    return {
        "ok": bool(results) and not failing,
        "pages_checked": len(results),
        "failing": failing,
        "results": [
            {
                "scenario": r.scenario,
                "view": r.view,
                "language": r.language,
                "width": r.width,
                "ok": not r.failed,
            }
            for r in results
        ],
        "screenshots": [r.screenshot for r in results if r.screenshot],
    }


def exit_code(report: dict) -> int:
    return 0 if report["ok"] else 1


def check_artifacts_dir(path: Path, repo_root: Path) -> Path:
    """Resolve ``path``; raise ``ValueError`` when it is inside the repo tree."""
    resolved = path.resolve()
    if resolved == repo_root or repo_root in resolved.parents:
        raise ValueError(f"--artifacts-dir {resolved} is inside the repository tree")
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def seed_login(base_url: str, access_token: str, language: str) -> str:
    """Init script that stores the token and language where the frontend reads them."""
    tokens = {
        "access_token": access_token,
        "token_type": "Bearer",
        "expires_in": 1800,
        "hassUrl": base_url,
        "clientId": base_url + "/",
        "expires": 4_102_444_800_000,
        "refresh_token": "e2e-not-refreshable",
    }
    return (
        f"localStorage.setItem('hassTokens', {json.dumps(json.dumps(tokens))});"
        f"localStorage.setItem('selectedLanguage', {json.dumps(json.dumps(language))});"
    )


def screenshot_name(
    scenario: str,
    dashboard: str,
    view: str,
    language: str,
    width: int,
    with_width: bool,
) -> str:
    """File name of a screenshot; the financial view carries its width."""
    suffix = f"-w{width}" if with_width else ""
    return f"{scenario or 'run'}-{dashboard}-{view}-{language}{suffix}.png"


def check_views(
    base_url: str,
    access_token: str,
    views: list[str],
    artifacts: Path,
    dashboard: str,
    set_language,
    scenario: str = "",
    check_text: Callable[[str, str], list[str]] | None = None,
) -> list[PageResult]:
    """Open every view in every language; screenshot each. Needs playwright.

    ``check_text(language, page_text)`` returns the failed expectations about the
    text of all views together; they land in one extra ``EXPECTATIONS_VIEW`` result per
    language, so a missing text fails the run.
    """
    from playwright.sync_api import sync_playwright

    results: list[PageResult] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            for language in LANGUAGES:
                set_language(base_url, access_token, language)
                context = browser.new_context(viewport={"width": 1400, "height": 1000})
                context.add_init_script(seed_login(base_url, access_token, language))
                texts: list[str] = []
                for view in views:
                    viewports = (
                        FINANCIAL_VIEWPORTS
                        if view == FINANCIAL_VIEW
                        else (DEFAULT_VIEWPORT,)
                    )
                    for width, height in viewports:
                        page = context.new_page()
                        page.set_viewport_size({"width": width, "height": height})
                        result = PageResult(
                            view=view, language=language, scenario=scenario, width=width
                        )
                        page.on(
                            "console",
                            lambda msg, r=result: (
                                r.console_errors.append(msg.text[:300])
                                if msg.type == "error"
                                and LOVELACE_ERROR.search(msg.text)
                                else None
                            ),
                        )
                        page.goto(f"{base_url}/{dashboard}/{view}")
                        page.wait_for_selector(
                            "hui-view, hui-sections-view, hui-error-card"
                        )
                        page.wait_for_load_state(
                            "networkidle", timeout=SETTLE_TIMEOUT_MS
                        )
                        page.wait_for_timeout(2000)  # lazy cards render after idle
                        found = page.evaluate(COLLECT_JS, BAD_TEXT.pattern)
                        result.error_cards = found["cards"]
                        result.bad_texts = found["texts"]
                        if view == FINANCIAL_VIEW:
                            result.overflow = page.evaluate(OVERFLOW_JS)
                        if width == viewports[-1][0]:  # text once per view
                            texts.append(page.evaluate(TEXT_JS))
                        shot = artifacts / screenshot_name(
                            scenario,
                            dashboard,
                            view,
                            language,
                            width,
                            view == FINANCIAL_VIEW,
                        )
                        page.screenshot(path=str(shot), full_page=True)
                        result.screenshot = str(shot)
                        results.append(result)
                        page.close()
                if check_text is not None:
                    results.append(
                        PageResult(
                            view=EXPECTATIONS_VIEW,
                            language=language,
                            scenario=scenario,
                            missing_texts=check_text(language, "\n".join(texts)),
                        )
                    )
                context.close()
        finally:
            browser.close()
    return results
