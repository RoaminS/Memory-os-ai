# Third-party notices

Memory OS AI is distributed under `LGPL-3.0-or-later` (see `LICENSE` and `LICENSE.GPL-3.0`). The wheel also ships
the third-party data file below, under its own licence. The package licence expression is therefore
`LGPL-3.0-or-later AND MIT`.

## `cl100k_base.tiktoken` (OpenAI tiktoken), MIT

- Shipped as `memory_os_v4/resources/cl100k_base.tiktoken`: the `cl100k_base` byte-pair-encoding ranks, used to
  count the tokens of the compact brief exactly and offline.
- Source: `https://openaipublic.blob.core.windows.net/encodings/cl100k_base.tiktoken`, published by OpenAI for the
  `tiktoken` library (`https://github.com/openai/tiktoken`).
- SHA-256: `223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7`, 1,681,126 bytes. It is verified each
  time the table is loaded.
- The table file has no licence header of its own. It is distributed by OpenAI as data of `tiktoken`, whose licence
  follows. The regular expression `PATTERN` in `memory_os_v4/brief_tokens.py` also comes from `tiktoken`
  (`tiktoken_ext/openai_public.py`).
- `MEMORY_V4_CL100K_PATH` can still point to another copy of the same table. Its SHA-256 must then be identical.

```text
MIT License

Copyright (c) 2022 OpenAI, Shantanu Jain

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

## Benchmark datasets (repository only, never shipped in the wheel or the sdist)

The evaluation bench (`v4/bench/`) reads public datasets that the user downloads separately; none of them is
redistributed in the packages. Their licences govern their use and any file derived from them.

### BEAM, CC BY-SA 4.0

- *Beyond a Million Tokens: Benchmarking and Enhancing Long-Term Memory in LLMs* (arXiv 2510.27246), Mohammad
  Tavakoli, Alireza Salemi, Carrie Ye, Mohamed Abdalla, Hamed Zamani, J Ross Mitchell.
- Source: `https://huggingface.co/datasets/Mohammadta/BEAM`. Licence: Creative Commons Attribution-ShareAlike 4.0
  International (`https://creativecommons.org/licenses/by-sa/4.0/`).
- Used by the measurements of `BENCHMARKS.md`. The repository holds no BEAM text, only aggregate results and
  SHA-256 values (`v4/bench/results/beam_*_summary.json`).

### LongMemEval, MIT

- Source: `https://github.com/xiaowu0162/LongMemEval` and `https://huggingface.co/datasets/xiaowu0162/longmemeval`.
- The repository holds facets that an LLM extracted from LongMemEval user turns and questions
  (`v4/bench/data/enrich/lme_facets/`, `lme_qfacets/`), short paraphrases without the turns themselves. The
  verbatim extracts that fed them are no longer committed (4.2.0).

```text
MIT License

Copyright (c) 2024 Di Wu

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

### LoCoMo, CC BY-NC 4.0 (cited only)

- *Evaluating Very Long-Term Conversational Memory of LLM Agents* (ACL 2024, arXiv 2402.17753), Adyasha Maharana,
  Dong-Ho Lee, Sergey Tulyakov, Mohit Bansal, Francesco Barbieri, Yuwei Fang. Source:
  `https://github.com/snap-research/locomo`. Licence: Creative Commons Attribution-NonCommercial 4.0 International
  (`https://creativecommons.org/licenses/by-nc/4.0/`).
- Cited by the exploratory history of the bench (`v4/RESULTS.md`, `v4/docs/ABLATIONS.md`, per-question metrics under
  `v4/bench/results/`, which hold question ids and scores, no LoCoMo text). **No LoCoMo text and no file derived
  from it is in the repository since 4.2.0.** The enrichment files derived from LoCoMo were removed from Git;
  `v4/bench/data/.gitignore` keeps them out.
- **Git history.** The commits up to and including 4.1.3 contain LoCoMo-derived enrichment files
  (`v4/bench/data/enrich/locomo_*`), licensed CC BY-NC 4.0. The history is not rewritten. These files are **absent from
  every artefact published on PyPI** (wheels and sdists), which never shipped `v4/bench/data/`.
