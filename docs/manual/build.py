"""Build the PDF manuals from manual.en.html and manual.de.html.

    python docs/manual/build.py

Needs Google Chrome or Chromium (path in $CHROME if it is not found).  The
page numbers in the table of contents come from a first run whose outline is
read with PDFKit, so they appear only on macOS; the links work everywhere.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from meteorscan import __version__  # noqa: E402
from meteorscan.locales.de import TEXTS  # noqa: E402

OUT = {"en": "meteor-scanner-manual-en.pdf", "de": "meteor-scanner-handbuch-de.pdf"}
TITLE = {"en": "Meteor-Scanner - User manual", "de": "Meteor-Scanner - Handbuch"}
CHAPTER = {"en": "chapter", "de": "Kapitel"}
CHROMES = ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
           "google-chrome", "chromium", "chromium-browser")

# Page on which each chapter starts, in the order of the outline.
PAGES_JXA = """
ObjC.import('PDFKit');
function run(argv) {
  const url = $.NSURL.fileURLWithPath(argv[0]);
  const doc = $.PDFDocument.alloc.initWithURL(url);
  const root = doc.outlineRoot, pages = [];
  for (let i = 0; i < root.numberOfChildren; i++) {
    const item = root.childAtIndex(i);
    pages.push([ObjC.unwrap(item.label),
                Number(doc.indexForPage(item.destination.page)) + 1]);
  }
  return JSON.stringify(pages);
}
"""


def find_chrome() -> str:
    for name in (os.environ.get("CHROME", ""), *CHROMES):
        if name and (path := shutil.which(name)):
            return path
    sys.exit("Chrome or Chromium not found - set $CHROME")


def ui_text(text: str) -> str:
    """The German label of an element, so that manual and program agree."""
    if text in TEXTS:
        return TEXTS[text]
    for key, german in TEXTS.items():
        if key.startswith(text):
            return re.split(r"\s*[{(]", german)[0].strip()
    raise KeyError(text)


def document(lang: str, pages: dict[str, int]) -> str:
    body = (HERE / f"manual.{lang}.html").read_text(encoding="utf-8")
    heads = re.findall(r'<h1 id="(\w+)">(.*?)</h1>', body)
    number = {key: i for i, (key, _) in enumerate(heads, 1)}
    for key, title in heads:
        body = body.replace(f'<h1 id="{key}">{title}</h1>',
                            f'<h1 id="{key}">{number[key]}&ensp;{title}</h1>')
    toc = "".join(
        f'<a href="#{key}"><span>{number[key]}</span><b>{title}</b>'
        f'<em>{pages.get(str(number[key]), "")}</em></a>'
        for key, title in heads)
    today = date.today()
    values = {"version": __version__, "toc": toc,
              "date": f"{today:%d.%m.%Y}" if lang == "de" else f"{today}"}

    def fill(match: re.Match) -> str:
        what, _, arg = match.group(1).partition(":")
        if what == "ref":
            return (f'<a href="#{arg}">{CHAPTER[lang]}&nbsp;'
                    f"{number[arg]}</a>")
        return ui_text(arg) if what == "ui" else values[what]

    body = re.sub(r"\{\{(.+?)\}\}", fill, body)
    style = (HERE / "style.css").read_text(encoding="utf-8")
    style = style.replace("FOOTER", TITLE[lang].replace(" - ", " \u00b7 "))
    return (f'<!doctype html><html lang="{lang}"><meta charset="utf-8">'
            f"<title>{TITLE[lang]}</title><base href=\"{HERE.as_uri()}/\">"
            f"<style>{style}</style><body>{body}</body></html>")


def render(chrome: str, html: str, target: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "manual.html"
        page.write_text(html, encoding="utf-8")
        subprocess.run(
            [chrome, "--headless", "--disable-gpu", "--no-first-run",
             "--allow-file-access-from-files", "--no-pdf-header-footer",
             "--generate-pdf-document-outline",
             f"--user-data-dir={tmp}/profile", f"--print-to-pdf={target}",
             page.as_uri()], check=True, capture_output=True, timeout=180)


def chapter_pages(pdf: Path) -> dict[str, int]:
    if sys.platform != "darwin":
        return {}
    out = subprocess.run(["osascript", "-l", "JavaScript", "-e", PAGES_JXA,
                          str(pdf)], check=True, capture_output=True,
                         text=True).stdout
    return {label.split()[0]: page for label, page in json.loads(out)
            if label.split()[0].isdigit()}


def main() -> None:
    chrome = find_chrome()
    for lang, name in OUT.items():
        target = HERE.parent / name
        render(chrome, document(lang, {}), target)
        pages = chapter_pages(target)
        render(chrome, document(lang, pages), target)
        print(f"{target}  ({target.stat().st_size / 1e6:.1f} MB)")
        print(f"  chapters on pages {list(pages.values())}")


if __name__ == "__main__":
    main()
