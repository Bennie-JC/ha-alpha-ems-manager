"""Browser half of the dashboard release check: page checks and the JSON report.

Playwright is imported lazily, so the report logic runs (and is unit-tested)
without a browser. The real path is exercised by the release-check CI run.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

LANGUAGES = ("nl", "en")
BAD_TEXT = re.compile(r"entity not available|entity not found", re.I)
#: Console messages from the Lovelace config (card or view schema errors).
LOVELACE_ERROR = re.compile(r"lovelace|hui-|card", re.I)
SETTLE_TIMEOUT_MS = 30_000

#: Walks the DOM including open shadow roots; returns error cards and bad texts.
COLLECT_JS = """(pattern) => {
  const re = new RegExp(pattern, 'i');
  const cards = [], texts = [];
  const walk = (root) => {
    for (const el of root.querySelectorAll('*')) {
      if (el.localName === 'hui-error-card') {
        cards.push((el.shadowRoot ? el.shadowRoot.textContent : el.textContent)
          .trim().slice(0, 300));
      }
      if (el.shadowRoot) walk(el.shadowRoot);
    }
    for (const node of root.childNodes) {
      if (node.nodeType === 3 && re.test(node.textContent)) {
        texts.push(node.textContent.trim().slice(0, 200));
      }
    }
  };
  const visit = (root) => {
    walk(root);
    for (const el of root.querySelectorAll('*')) {
      if (el.shadowRoot) { for (const n of el.shadowRoot.querySelectorAll('*'))
        for (const c of n.childNodes)
          if (c.nodeType === 3 && re.test(c.textContent))
            texts.push(c.textContent.trim().slice(0, 200)); }
    }
  };
  visit(document);
  return {cards, texts};
}"""


@dataclass
class PageResult:
    view: str
    language: str
    error_cards: list[str] = field(default_factory=list)
    bad_texts: list[str] = field(default_factory=list)
    console_errors: list[str] = field(default_factory=list)
    screenshot: str = ""

    @property
    def failed(self) -> bool:
        return bool(self.error_cards or self.bad_texts or self.console_errors)


def build_report(results: list[PageResult]) -> dict:
    failing = [
        {
            "view": r.view,
            "language": r.language,
            "error_cards": r.error_cards,
            "bad_texts": r.bad_texts,
            "console_errors": r.console_errors,
        }
        for r in results
        if r.failed
    ]
    return {
        "ok": bool(results) and not failing,
        "pages_checked": len(results),
        "failing": failing,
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


def check_views(
    base_url: str,
    access_token: str,
    views: list[str],
    artifacts: Path,
    dashboard: str,
    set_language,
) -> list[PageResult]:
    """Open every view in every language; screenshot each. Needs playwright."""
    from playwright.sync_api import sync_playwright

    results: list[PageResult] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            for language in LANGUAGES:
                set_language(base_url, access_token, language)
                context = browser.new_context(viewport={"width": 1400, "height": 1000})
                context.add_init_script(seed_login(base_url, access_token, language))
                for view in views:
                    page = context.new_page()
                    result = PageResult(view=view, language=language)
                    page.on(
                        "console",
                        lambda msg, r=result: (
                            r.console_errors.append(msg.text[:300])
                            if msg.type == "error" and LOVELACE_ERROR.search(msg.text)
                            else None
                        ),
                    )
                    page.goto(f"{base_url}/{dashboard}/{view}")
                    page.wait_for_selector(
                        "hui-view, hui-sections-view, hui-error-card"
                    )
                    page.wait_for_load_state("networkidle", timeout=SETTLE_TIMEOUT_MS)
                    page.wait_for_timeout(2000)  # lazy cards render after idle
                    found = page.evaluate(COLLECT_JS, BAD_TEXT.pattern)
                    result.error_cards = found["cards"]
                    result.bad_texts = found["texts"]
                    shot = artifacts / f"{dashboard}-{view}-{language}.png"
                    page.screenshot(path=str(shot), full_page=True)
                    result.screenshot = str(shot)
                    results.append(result)
                    page.close()
                context.close()
        finally:
            browser.close()
    return results
