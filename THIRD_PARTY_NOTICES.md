# Third-party notices and data scope — ItemForge

This file records what is covered by the repository's MIT license (see `LICENSE`)
and what is not.

## 1. Covered by the MIT license

Unless a file says otherwise, the MIT license applies to:

- the team's original source code: `run.py`, `web/`, `modules/`, `tools/`, `tests/`, `config/`, `spec/`, `prompts/`
- the team's original documentation and examples: `README.md`, `AGENTS.md`, `docs/`, `examples/`
- team-compiled derived data: `data/knowledge.json`, `data/formulas.json`, `data/exam_fingerprints.json`, `data/exam_index.json`, `data/_fp/`, `data/kp_excerpts.json`
  - `data/kp_excerpts.json` contains short excerpts from the textbooks and exam papers; those excerpts remain the property of their original rights holders and are included only for course study and research.

## 2. NOT covered by the MIT license

The following third-party teaching materials are **not** covered by the MIT license
and are **not distributed** in this public repository:

| Material | Original source | Rights holder |
|---|---|---|
| 人教A版高中数学教材 PDF（5 册）、转换 Markdown、896 张插图 | 人民教育出版社 普通高中教科书·数学（A 版） | 人民教育出版社 / 原出版方 |
| 2021–2026 高考真题解析（6 套，123 题） | 历年高考数学试卷 | 原命题与出版方 |

They are not included in the public release because the team does not hold
redistribution rights. The application reads `data/kp_excerpts.json` and
`data/exam_fingerprints.json` at runtime and degrades gracefully (empty
reference material) when other textbook files are absent. To use the full
reference material locally, place your own licensed copies under
`data/textbooks/` and `data/exams_parsed/`; `.gitignore` keeps them out of Git.

## 3. Vendored third-party code: KaTeX

`web/vendor/katex/` (katex.min.js, katex.min.css, fonts/) is the
[KaTeX](https://katex.org/) math typesetting library, distributed under the MIT
License:

```text
Copyright (c) 2013-2020 Khan Academy and other contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

The team did not modify KaTeX; it is embedded by `web/index.html` and by the
single-file HTML export template (`web/export_template.html`).

## 4. Python dependencies (not vendored)

`requirements.txt` lists packages installed by the user via pip and not stored
in this repository. Each is used under its own license: `openai` (Apache-2.0),
`pyyaml` (MIT), `tiktoken` (MIT), `fastapi` (MIT), `uvicorn` (BSD-3-Clause),
`jsonschema` (MIT).

## 5. Model output

Question statements, solutions, blind-solve reports and verdicts produced by
calling third-party model APIs are generated at runtime by the user's own API
account and are not part of this repository's licensed content.
