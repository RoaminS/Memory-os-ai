# ONNX encoder (experimental, 4.5.0)

The semantic profile can compute its vectors with ONNX Runtime on the CPU instead of PyTorch. It is **experimental**: it
was measured on one Mac only, it has no qualified package lock, and its vectors differ from those of the PyTorch encoder
(see "What was measured"). **Every start encodes the whole store again** (extrapolated for that Mac, never measured:
about 50 seconds for 1,000 memories and 8 minutes for 10,000; see "An existing store"). The default does not change: PyTorch for the semantic profile, no
model at all for the lexical one.

## What it is

- The same model as the PyTorch encoder, `ibm-granite/granite-embedding-97m-multilingual-r2` at the same pinned revision,
  in the 8-bit export that its authors publish: `onnx/model_quint8_avx2.onnx`. The model card documents no score for that
  file.
- Files: 123.6 MB (98.2 MB of weights, 25.3 MB of tokenizer), against 220.2 MB for the PyTorch set.
- Packages: `onnxruntime`, `tokenizers` and `faiss-cpu`, without `torch` nor `transformers`. `tokenizers` itself depends on
  `huggingface-hub`, which is installed and never used.
- CPU only (`CPUExecutionProvider`), at most 4 threads. Nothing is downloaded by the server.

## Telemetry of onnxruntime: turned off

**onnxruntime sends telemetry to Microsoft by default.** Its official builds, on Linux, macOS and Windows, send usage events
and write a persistent device identifier below the home folder, as soon as the library is imported. Memory OS ai prevents
it: it sets `ORT_DISABLE_TELEMETRY=1` before it loads the library, whatever your environment says. On macOS we checked that
no event, no identifier and no connection remain; **on Linux and Windows this is not checked**, it relies on the library's
own documentation.

- The check: onnxruntime 1.32.0 on one Mac, in a sandbox that kills the process at its first network operation or at its
  first write outside a disposable home. The encoder loaded, encoded, searched, and stayed idle for 30 seconds.
- **Only onnxruntime 1.32.0 is accepted**, because only that version was checked. Any other one is refused, with that
  reason in the message.
- If something else has already imported onnxruntime in the same process, the encoder refuses to start.
- This covers Memory OS ai only. Another program, or your own script that imports onnxruntime, has its telemetry on unless
  you set that variable yourself.
- We found no telemetry code in `tokenizers` and `faiss-cpu`. `huggingface-hub` has some, but the server never imports it.

## Use it

```bash
pip install --no-deps "memory-os-ai==<version>"
pip install -c "$(memory-os-constraints lexical)" "memory-os-ai[ops,brief,onnx]==<version>"
memory-os-admin provision --resources granite-onnx                                 # preview: writes nothing
memory-os-admin provision --resources granite-onnx --apply --download-approved     # 123.6 MB, sizes and SHA-256 checked
export MEMORY_V4_EMBED_MODEL='ibm-granite/granite-embedding-97m-multilingual-r2#onnx-quint8'
```

Then start the server itself (`memory-os-ai`, or `python -m memory_os_v4.server`) with that variable. It is the only way to
choose this encoder: it is never selected because a package is installed, and never used as a fallback.

- `quickstart` and `setup` do not offer it. `memory-os-admin serve --profile semantic` **ignores that variable**: it starts
  the PyTorch encoder, with a warning, and a store written with ONNX is then encoded again.
- The name must be exact: any other `…#…` name is refused, with the right one in the message.
- The files go to the folder `onnx-quint8` inside the model cache of Memory OS ai (`MEMORY_V4_MODEL_CACHE`, else the owned
  cache). They are separate from the PyTorch files; neither set completes or damages the other.
- Refused: `MEMORY_V4_DEVICE` other than `auto` or `cpu`, `MEMORY_V4_EMBED_DTYPE=float32`, a missing package,
  any version of `onnxruntime` other than 1.32.0, or one installed under another name (`onnxruntime-gpu`), a missing, altered or
  linked-out file. `MEMORY_V4_EMBED_BATCH_SIZE` does not change the vectors, but changing it encodes the
  store again: leave it at its default.
- `memory-os-admin doctor` checks the files (`model-cache`), compares only the core packages with a qualified lock, and
  always reports `encoder-runtime` as WARN.

## An existing store

The vectors of the two encoders are never mixed. The identity of the encoder holds the SHA-256 of the weights and of the
tokenizer, the versions of onnxruntime, tokenizers and numpy, the execution provider, the system and architecture, the
SHA-256 of the encoding module, and the fingerprint of what this machine computes, each time it loads the model, for every
token of five fixed texts and for their final vectors.

**No ONNX vector is reused from one start to the next.** Equal identities and equal fingerprints do not prove that every
other text gives the same vector, so a vector computed by another process, even an earlier start on the same machine, is
never served. At every start (or at the first search, when retrieval is deferred), every memory is encoded again, one text
at a time, before the search uses vectors; with `MEMORY_V4_MULTI_VECTOR`, every chunk too. In a SQLite store a stored row
is kept when the new vector has the same bytes, and replaced otherwise; nothing is added, so the store does not grow. In a
JSONL store the vectors are written again.

- **What it costs at start**: the time of encoding the whole store, instead of nothing with PyTorch or before this rule.
  **Extrapolated, not measured on a store**: at the 21 quotes per second of "Speed and memory" (quotes of at most 1,024
  characters, on that loaded Mac, up to 4 CPU threads), about 50 seconds for 1,000 memories and 8 minutes for 10,000; longer
  memories take longer. `memory-os-admin doctor` repeats that cost. Meanwhile:
  - SQLite store: the tasks and the other operations that need no model are served; a search is refused (by a server
    started with `--warm`, which loads in the background) or waits until the encoding ends.
  - JSONL store: the store opens only once everything is encoded; until then every operation, writes included, is
    refused or waits.
  PyTorch is unchanged: its vectors are still reused.
- **A read writes no vector.** The first search can encode the store. A vector that differs by one byte from its stored row
  is used at once but waits in memory; the next mutation writes it, in its own transaction. In a `read_only` window nothing
  is written, and the next start encodes the store again. `embedding_cache` is derived state, never a memory.
- A store written with PyTorch, opened with this encoder: everything is encoded again. Memories are not modified.
- Back to PyTorch: unset the variable. With SQLite the PyTorch vectors were kept, so nothing is encoded again; the store
  keeps both sets and is larger. A JSONL store keeps one set and is encoded again.
- A store moved to another machine is encoded again, like any start; its SQLite rows are not even looked up when the
  system, the architecture or the fingerprint differs. No other processor was available to measure it.
- **Restored backups.** The private check that follows a SQLite restore (`ops/sqlite_probe.py`) starts a read-only
  server on the private copy, with the encoder of the store; that server encodes every memory of the copy again before it
  is ready. The check then compares the encoder identity with the one recorded in the backup. When they differ (another
  machine, another version, another fingerprint), the restore is refused: the copy is never promoted, the store itself is
  not rebuilt, and a rebuild needs a separate qualification. With the same identity, the check passes only if every vector
  has the same bytes as the restored one. The server must be ready within 240 seconds: above roughly 5,000 memories on the
  Mac above (extrapolated, not measured), the restore is refused for that delay ("exceeded 240 s"), whatever the identity.

## Why one text at a time

The weights are quantized dynamically: the scale of each activation is computed for the whole batch. In a batch, the vector
of a text would depend on the other texts. Measured on 200 texts in padded batches of 8: the cosine with the vector of the
same text alone has a median of 0.971 and a minimum of 0.926. This encoder therefore runs one text per inference. Its
vectors were then byte-identical whatever the order, the grouping of the calls, the number of threads (1, 2, 4, 8) and the
process.

## What was measured

On 2026-12-17, one Apple M4 (16 GB, macOS 15.3, Python 3.11, onnxruntime 1.32.0), shared with other jobs. The protocol and
the acceptance margin were written before any comparison.

**Same preparation.** Token identifiers equal to those of the PyTorch path for 16,016 texts (all the quotes and questions of
BEAM 100K, and 32 hand-written cases: French, English, code, emoji, other scripts, empty, longer than 512 tokens).

**Same network in 32 bits.** With the 32-bit export of the same revision, the cosine with PyTorch (CPU, float32) is at least
0.99999999 on 1,000 texts: pooling, normalisation and truncation agree. That export was used for the comparison only.

**Different vectors in 8 bits.** On the same 1,000 texts, 8-bit against 32-bit: median cosine 0.967, 1st percentile 0.938,
minimum 0.923. The PyTorch default on Apple silicon (bfloat16 on the GPU) stays above 0.9998 of PyTorch float32.

**Recall.** BEAM 100K, 20 conversations, 355 scored questions, the capture, search, packing and scoring of
[`BENCHMARKS.md`](../../BENCHMARKS.md) §4, queries and corpus both in 8 bits. This is a development measurement, not an
attested replay of that benchmark.

| Recall@10 | PyTorch (default) | ONNX 8-bit | Paired difference | 95% CI |
|---|---:|---:|---:|---:|
| Full search (words, vectors, entities) | 0.4576 | 0.4599 | +0.23 point | [−0.77, +1.28] |
| Vectors alone | 0.3957 | 0.3796 | −1.61 points | [−3.51, +0.20] |

- **Statistically fragile.** The margin, written first, was a lower bound of at least −0.84 point: half of the measured
  advantage of PyTorch over the lexical profile. The planned interval passes with −0.77, so this encoder is "non-inferior"
  by that rule, but only by that rule: a Student interval over the 20 conversations gives −0.87 and fails, and removing a
  single conversation makes the planned test fail in 5 or 6 cases out of 20, depending on the random draw.
- The gain does not come from more questions answered better: out of 355 questions, 13 are better, 16 are worse and 326 are equal.
- Neither encoder is shown to beat the lexical profile, which needs no model at all: +1.68 points for PyTorch, 95% CI
  [−0.43, +3.74], and +1.90 for ONNX, 95% CI [−0.61, +4.46]. The margin itself rests on that unproven advantage.
- The full search hides part of the loss, because the word search and its protected ranks do not use the vectors. With
  the vectors alone, the interval goes down to −3.5 points and the two encoders share only 61% of their ten first results.
  A search that relies on meaning rather than on common words can therefore be worse than with PyTorch.
- One turn out of 5,732 was masked in every arm, because the secret guard refuses it since 4.4.0. It is one
  of the eleven expected turns of one question; no arm found it (effect at most 0.03 point).

**Speed and memory.** Medians of three processes per mode, on that loaded machine (load average 8 to 11): orders of magnitude
only. PyTorch uses one CPU thread in this product, ONNX four.

| | PyTorch, default (GPU) | PyTorch, CPU float32 | ONNX 8-bit |
|---|---:|---:|---:|
| Load and first vector, new process | 7.5 s | 5.7 s | 0.7 s |
| One question, median / 95th percentile | 26 / 60 ms | 17 / 26 ms | 6 / 9 ms |
| Indexing 500 quotes of at most 1,024 characters, per second | 26.8 | 12.7 | 20.9 |
| Peak memory of the process | 856 MB | 1,512 MB | 760 MB |

## Not measured, not promised

- **No x86-64 and no Linux or Windows measurement**: neither quality nor speed. The file was exported for AVX2 processors; the
  figures above come from an ARM processor.
- **No wheel for macOS on Intel**: onnxruntime 1.32.0 publishes none, so the extra cannot be installed there. On Apple
  silicon it needs macOS 14 or later.
- `memory-os-admin provision` accepts this set only where it accepts the semantic profile.
- One data set, already seen during earlier work, in English. Nothing is known about French recall, long documents or the
  quality of answers.
