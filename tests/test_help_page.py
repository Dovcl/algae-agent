"""The in-app help link shows the user manual as a readable page."""
from html.parser import HTMLParser
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runtime"))
from help_page import manual_page, render_markdown  # noqa: E402


class Tags(HTMLParser):
    VOID = {"meta", "br", "hr"}
    OPTIONAL_END = {"li"}

    def __init__(self):
        super().__init__()
        self.count: dict[str, int] = {}
        self.stack: list[str] = []
        self.text: list[str] = []

    def handle_starttag(self, tag, attrs):
        self.count[tag] = self.count.get(tag, 0) + 1
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        while self.stack and self.stack[-1] in self.OPTIONAL_END and self.stack[-1] != tag:
            self.stack.pop()
        if not self.stack or self.stack.pop() != tag:
            raise AssertionError(f"unbalanced </{tag}>")

    def handle_data(self, data):
        self.text.append(data)


def parse(page: str) -> Tags:
    tags = Tags()
    tags.feed(page)
    tags.close()
    while tags.stack and tags.stack[-1] in Tags.OPTIONAL_END:
        tags.stack.pop()
    return tags


class HelpPageTests(unittest.TestCase):
    def test_manual_renders_as_balanced_html_without_markdown_markers(self):
        markdown = (ROOT / "docs/사용자_매뉴얼.md").read_text(encoding="utf-8")
        page = manual_page(markdown)
        tags = parse(page)
        self.assertEqual(tags.stack, [])
        self.assertEqual(tags.count["h1"], 1)
        self.assertEqual(tags.count.get("h2", 0), sum(line.startswith("## ") for line in markdown.splitlines()))
        self.assertEqual(tags.count["table"], sum(line.startswith("|---") for line in markdown.splitlines()))
        self.assertEqual(tags.count["pre"], sum(line.startswith("```") for line in markdown.splitlines()) // 2)
        text = "".join(tags.text)
        for marker in ("\n## ", "**", "|---", "](http"):
            self.assertNotIn(marker, text)
        self.assertIn('href="https://github.com/Dovcl/algae-agent/releases"', page)

    def test_blocks_lists_and_escaping(self):
        body = render_markdown(
            "# 제목\n\n문단 <b>그대로</b> & `a<b>`\n\n"
            "- 바깥\n  1. 안쪽 하나\n  2. 안쪽 둘\n- 다음\n\n"
            "3. 셋째부터\n\n> 인용 **굵게**\n\n"
            "| 설정 | 값 |\n|---|---|\n| `APP_PORT` | `8100` |\n\n"
            "```bash\necho '<x>'\n```\n\n[검증 결과](검증결과.md) · [README](../README.md)\n"
        )
        self.assertIn("<h1>제목</h1>", body)
        self.assertIn("<p>문단 &lt;b&gt;그대로&lt;/b&gt; &amp; <code>a&lt;b&gt;</code></p>", body)
        self.assertIn("<ul>\n<li>바깥\n<ol>\n<li>안쪽 하나\n<li>안쪽 둘\n</ol>\n<li>다음\n</ul>", body)
        self.assertIn('<ol start="3">\n<li>셋째부터\n</ol>', body)
        self.assertIn("<blockquote><p>인용 <strong>굵게</strong></p></blockquote>", body)
        self.assertIn("<td><code>APP_PORT</code></td><td><code>8100</code></td>", body)
        self.assertIn("<pre><code>echo &#x27;&lt;x&gt;&#x27;</code></pre>", body)
        self.assertIn("검증 결과(배포 폴더의 <code>docs/검증결과.md</code>)", body)
        self.assertIn("README(배포 폴더의 <code>README.md</code>)", body)
        self.assertEqual(parse(body).stack, [])


if __name__ == "__main__":
    unittest.main()
