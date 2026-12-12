# CanonMaxx

**An entire shelf of classic literature — 19 novels, 3.04 million tokens — in ONE SubQ Savant request, hunting continuity contradictions with mechanically verified citations.**

Built for the SubQ Contextmaxxing Competition (Best Document Intelligence).

No chunking. No embeddings. No RAG. The complete Sherlock Holmes canon, four Dickens novels, and six Austen novels go into a single `subq-savant-1.4` context, and the model is asked to find facts that contradict each other across books — Watson's war wound in his shoulder in one novel and his leg in another, a wife who calls her husband by the wrong first name, dates that cannot both be true. Every finding must cite two verbatim quotes, one from each side of the contradiction, and CanonMaxx then verifies every quote against the corpus text on disk. A quote that cannot be found is flagged, not trusted.

## Measured results (2026-12-12)

### Contradiction hunt — one request, whole corpus

| Metric | Value |
|---|---|
| Corpus | 19 novels, 12,365,021 chars |
| Prompt tokens (API usage) | **3,040,186** |
| Completion tokens | 39,227 (37,790 reasoning) |
| Latency | 823s (~14 min), streamed, `reasoning_effort=high` |
| Findings returned | 10 |
| Citations verified exact | **19 / 20** |
| Known-contradiction score | **4 / 8** (see below) |

Findings included: Watson's Jezail wound moving from shoulder (*A Study in Scarlet*) to leg (*The Sign of the Four*); Holmes's "temperance" ruling out narcotics vs. thrice-daily cocaine injections; the Red-Headed League advertisement dated April 27 "just two months ago" yet dissolved October 9; *The Sign of the Four*'s July 7 letter answered on a September evening; Holmes working a case in March 1892 after dying at Reichenbach in 1891; Watson having a wife in 1887 before his 1888 engagement to Mary Morstan; Major Sholto's retirement/death arithmetic; the *Hound of the Baskervilles* three-months-vs-October timeline; and Holmes's literature knowledge rated "Nil" while he quotes Goethe in German.

**The one failed citation is instructive.** For the famous "James" contradiction the model cited `"Is that you, James?"` — a plausible-sounding line that does not exist in the text. The real line is *"Or should you rather that I sent James off to bed?"* The contradiction is genuine; the quote was fabricated in form, and the verifier caught it. That is exactly why the verification step exists.

### Ground-truth scoring

Before running the hunt we wrote down 8 famous Holmes continuity contradictions (`results/known-contradictions.json`) and scored the output against them mechanically (same-issue keyword match, reviewed by hand):

- ✅ Watson's wound: shoulder vs. leg
- ✅ Watson's first name: John vs. "James"
- ✅ Watson's marriage/wife timeline
- ✅ Jezail wound details varying *(matched by the same finding as the wound-location item — one finding covering two ground-truth entries, so 3 distinct findings cover 4 of 8)*
- ❌ Holmes's retirement/beekeeping chronology
- ❌ The "late Irene Adler" / photograph timeline
- ❌ Watson's bull pup (mentioned once, never again)
- ❌ Holmes's university/athletic background (Gloria Scott vs. Musgrave Ritual)

### Cross-book questions — one request, five questions

A second whole-corpus request answered 5 known-answer questions spanning all three authors (the exact "James" wording; Betsey Trotwood's name for David; Darcy's first name and estate; the "best of times" novel and Madame Defarge's city; Jane Fairfax's secret fiancé): **5/5 answers correct, 8/8 citations verified exact**, 3,040,068 prompt tokens, 103s.

Full reports: [`results/hunt-20261212-040827.md`](results/hunt-20261212-040827.md), [`results/ask-20261212-041029.json`](results/ask-20261212-041029.json).

## How it uses Savant

The core long-context work is the hunt itself: contradiction detection requires holding every statement of a fact across 19 books simultaneously — a shoulder wound in book 1 against a leg wound in book 2, a date on page 40 against a date 800,000 tokens later. Retrieval over chunks cannot do this reliably, because neither side of a contradiction is known in advance to be retrieved. CanonMaxx puts the entire corpus in one Savant context (3.04M prompt tokens), asks for structured findings with verbatim two-sided citations, streams the response (giant non-streamed requests die behind proxies), and then verifies citations locally with whitespace/quote-mark-normalized substring search. Verification proves the model quoted real text; whether a finding is a *genuine* contradiction still needs human judgement, and the ground-truth score above is reported warts and all.

## Corpus

All texts are public domain, downloaded from [Project Gutenberg](https://www.gutenberg.org) (`fetch` command; boilerplate stripped; texts are gitignored and not redistributed here).

| Author | Books | Chars |
|---|---|---:|
| Arthur Conan Doyle | Complete Holmes canon: *A Study in Scarlet*, *The Sign of the Four*, *The Adventures…*, *The Memoirs…*, *The Hound of the Baskervilles*, *The Return…*, *The Valley of Fear*, *His Last Bow*, *The Case-Book…* (9) | 3,722,299 |
| Charles Dickens | *A Tale of Two Cities*, *Great Expectations*, *Oliver Twist*, *David Copperfield* (4) | 4,580,110 |
| Jane Austen | *Pride and Prejudice*, *Sense and Sensibility*, *Emma*, *Mansfield Park*, *Persuasion*, *Northanger Abbey* (6) | 4,062,612 |
| **Total** | **19 novels** | **12,365,021** |

Per-book manifest with Gutenberg IDs: [`results/corpus-manifest.json`](results/corpus-manifest.json). *Bleak House* and *The Pickwick Papers* were dropped to keep the corpus near ~3M tokens with headroom under the 4M context window.

## How to run

```bash
pip install -r requirements.txt
export SUBQ_API_KEY=<your key from console.subq.ai>
python3 canonmaxx.py fetch    # download corpus from Project Gutenberg
python3 canonmaxx.py pack     # corpus statistics
python3 canonmaxx.py hunt     # contradiction hunt: ONE ~3M-token request + citation verification
python3 canonmaxx.py ask "In Emma, who is secretly engaged to Jane Fairfax?"
```

The key can also live in a local `.env` file (`SUBQ_API_KEY=...`); it is never printed or committed.

## Honest limitations

- **All 10 hunt findings were Holmes.** The prompt prioritized the Holmes canon, and Dickens/Austen internal contradictions were not surfaced in this run. A differently-weighted prompt would likely find some; we report what the run produced.
- **4/8 ground truth**, and two of the four were covered by a single finding. The misses (retirement chronology, Irene Adler, bull pup, university background) are subtler or require reasoning about publication order rather than direct textual conflict.
- **1 of 20 hunt citations was fabricated in form** (real contradiction, invented wording). Citation verification catches this; without it, the finding would have looked fully sourced.
- chars/4 estimated 3.09M tokens; actual prompt was 3.04M — close for English prose.
- One hunt is one sample: findings will vary between runs, and severity/genuineness of each contradiction is a human call.
- Latency is real: ~14 minutes for the hunt at `reasoning_effort=high`. This is a batch audit tool, not an interactive one.
- Repeated multi-million-token requests hit an input-tokens-per-minute rate limit (HTTP 429); space giant requests out.

## Licence

MIT — see [LICENSE](LICENSE). Book texts are public domain via Project Gutenberg and are fetched at runtime, not included in this repo.
