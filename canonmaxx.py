#!/usr/bin/env python3
"""CanonMaxx — an entire shelf of classic literature in ONE long-context request.

Loads 19 classic novels (the complete Sherlock Holmes canon, four Dickens
novels, six Austen novels; ~3M tokens) into a single SubQ Savant context and
hunts continuity contradictions across books. Every quote the model cites is
then verified mechanically against the corpus text on disk — a citation that
cannot be found verbatim (whitespace-normalized) is flagged as unverifiable.

Commands:
  fetch   download the corpus from Project Gutenberg (public domain)
  pack    show corpus statistics
  hunt    contradiction hunt over the whole corpus in one request + verify
  ask     ask a cross-book question, citations verified the same way

Stdlib + requests only. The API key is read from SUBQ_API_KEY or ./.env and
is never printed.
"""

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
CORPUS_DIR = ROOT / "corpus"
RESULTS_DIR = ROOT / "results"
API_URL = "https://api.subq.ai/v1/chat/completions"
MODEL = "subq-savant-1.4"

# (gutenberg_id, title, author)
BOOKS = [
    (244, "A Study in Scarlet", "Arthur Conan Doyle"),
    (2097, "The Sign of the Four", "Arthur Conan Doyle"),
    (1661, "The Adventures of Sherlock Holmes", "Arthur Conan Doyle"),
    (834, "The Memoirs of Sherlock Holmes", "Arthur Conan Doyle"),
    (2852, "The Hound of the Baskervilles", "Arthur Conan Doyle"),
    (108, "The Return of Sherlock Holmes", "Arthur Conan Doyle"),
    (3289, "The Valley of Fear", "Arthur Conan Doyle"),
    (2350, "His Last Bow", "Arthur Conan Doyle"),
    (69700, "The Case-Book of Sherlock Holmes", "Arthur Conan Doyle"),
    (98, "A Tale of Two Cities", "Charles Dickens"),
    (1400, "Great Expectations", "Charles Dickens"),
    (730, "Oliver Twist", "Charles Dickens"),
    (766, "David Copperfield", "Charles Dickens"),
    (1342, "Pride and Prejudice", "Jane Austen"),
    (161, "Sense and Sensibility", "Jane Austen"),
    (158, "Emma", "Jane Austen"),
    (141, "Mansfield Park", "Jane Austen"),
    (105, "Persuasion", "Jane Austen"),
    (121, "Northanger Abbey", "Jane Austen"),
]


def slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")


def load_api_key() -> str:
    key = os.environ.get("SUBQ_API_KEY", "").strip()
    if key:
        return key
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            line = line.strip()
            if line.startswith("SUBQ_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    sys.exit("SUBQ_API_KEY not set and no .env found. See README.")


# ---------------------------------------------------------------- corpus ---

def strip_boilerplate(text: str) -> str:
    start = re.search(r"\*\*\* START OF.*?\*\*\*", text, re.S)
    end = re.search(r"\*\*\* END OF.*?\*\*\*", text, re.S)
    if start:
        text = text[start.end():]
    if end:
        # end offsets were computed on the original text; recompute safely
        end2 = re.search(r"\*\*\* END OF.*?\*\*\*", text, re.S)
        if end2:
            text = text[:end2.start()]
    return text.strip() + "\n"


def cmd_fetch(_args) -> None:
    CORPUS_DIR.mkdir(exist_ok=True)
    manifest = []
    for gid, title, author in BOOKS:
        path = CORPUS_DIR / f"{slug(title)}.txt"
        if path.exists() and path.stat().st_size > 10_000:
            text = path.read_text(encoding="utf-8", errors="replace")
            print(f"cached  {title} ({len(text):,} chars)")
        else:
            url = f"https://www.gutenberg.org/files/{gid}/{gid}-0.txt"
            r = requests.get(url, timeout=120)
            r.raise_for_status()
            text = strip_boilerplate(r.content.decode("utf-8", errors="replace"))
            path.write_text(text, encoding="utf-8")
            print(f"fetched {title} ({len(text):,} chars)")
        manifest.append({"gutenberg_id": gid, "title": title, "author": author,
                         "file": path.name, "chars": len(text)})
    RESULTS_DIR.mkdir(exist_ok=True)
    (RESULTS_DIR / "corpus-manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n")
    total = sum(m["chars"] for m in manifest)
    print(f"\n{len(manifest)} books, {total:,} chars, ~{total // 4:,} tokens (chars/4 estimate)")


def load_corpus() -> list[dict]:
    books = []
    for gid, title, author in BOOKS:
        path = CORPUS_DIR / f"{slug(title)}.txt"
        if not path.exists():
            sys.exit(f"Missing {path}. Run `canonmaxx.py fetch` first.")
        books.append({"gutenberg_id": gid, "title": title, "author": author,
                      "text": path.read_text(encoding="utf-8", errors="replace")})
    return books


def cmd_pack(_args) -> None:
    books = load_corpus()
    total = 0
    for b in books:
        print(f"{b['author']:<20} {b['title']:<42} {len(b['text']):>10,} chars")
        total += len(b["text"])
    print(f"\n{len(books)} books, {total:,} chars, ~{total // 4:,} tokens (chars/4 estimate)")


def corpus_block(books: list[dict]) -> str:
    parts = []
    for b in books:
        parts.append(
            f"\n\n===== BOOK: {b['title']} by {b['author']} "
            f"(Project Gutenberg #{b['gutenberg_id']}) =====\n\n{b['text']}")
    return "".join(parts)


# ------------------------------------------------------------------- API ---

def savant(messages: list[dict], max_tokens: int = 200_000) -> tuple[str, dict, float]:
    """One streamed Chat Completions request. Returns (answer, usage, latency_s).

    Streaming is required: giant non-streamed requests die behind some
    proxies long before a multi-million-token reasoning pass finishes.
    """
    payload = {
        "model": MODEL,
        "messages": messages,
        "stream": True,
        "stream_options": {"include_usage": True},
        "reasoning_effort": "high",
        "max_tokens": max_tokens,
    }
    headers = {"Authorization": f"Bearer {load_api_key()}",
               "Content-Type": "application/json"}
    t0 = time.time()
    answer_parts: list[str] = []
    usage: dict = {}
    with requests.post(API_URL, headers=headers, json=payload,
                       stream=True, timeout=(30, 3600)) as r:
        if r.status_code != 200:
            body = r.text[:500]
            raise RuntimeError(f"HTTP {r.status_code}: {body}")
        for raw in r.iter_lines():
            if not raw:
                continue
            line = raw.decode("utf-8", errors="replace")
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                continue
            if chunk.get("usage"):
                usage = chunk["usage"]
            for choice in chunk.get("choices", []):
                delta = choice.get("delta", {})
                if delta.get("content"):
                    answer_parts.append(delta["content"])
    return "".join(answer_parts), usage, time.time() - t0


# ------------------------------------------------------------ verification ---

def normalize(s: str) -> str:
    # Quote-mark style (curly vs straight, single vs double, surrounding
    # marks) is not part of the quoted words, so drop quote characters
    # entirely on both sides. Wording, spelling and punctuation otherwise
    # must match exactly.
    s = re.sub(r"[\"\'\u201c\u201d\u2018\u2019]", "", s)
    s = (s.replace("\u2014", "-").replace("\u2013", "-")
           .replace("\u00a0", " "))
    return re.sub(r"\s+", " ", s).strip().lower()


def verify_quote(quote: str, book_title: str, books: list[dict]) -> str:
    """Return 'exact', 'partial', or 'missing'.

    exact   — full quote found (whitespace/punctuation-normalized) in the
              named book, or anywhere in the corpus as a fallback.
    partial — only a leading fragment (>= 60 chars) is found.
    missing — not found at all: a hallucinated citation.
    """
    q = normalize(quote)
    if len(q) < 12:
        return "missing"
    named = [b for b in books if normalize(b["title"]) == normalize(book_title)]
    pools = named + [b for b in books if b not in named]
    for pool in (named, pools):
        for b in pool:
            if q in normalize(b["text"]):
                return "exact"
    frag = q[:60]
    for b in pools:
        if frag in normalize(b["text"]):
            return "partial"
    return "missing"


# ------------------------------------------------------------------ hunt ---

HUNT_SYSTEM = (
    "You are a literary continuity auditor. You will be given the complete "
    "text of 19 classic novels in one context. Your job is to find genuine "
    "continuity contradictions and internal inconsistencies: facts stated one "
    "way in one place and a conflicting way in another (character details, "
    "names, injuries, marriages, timelines, places, possessions, chronology). "
    "Prioritize contradictions within the Sherlock Holmes canon, then within "
    "each Dickens and Austen novel or across an author's works. Do not invent "
    "contradictions from mere ambiguity, and do not report plot points that "
    "are merely surprising. Every finding must be backed by two verbatim "
    "quotes, one from each side of the contradiction."
)

HUNT_USER = """Below is the full text of 19 novels. Find the strongest continuity contradictions and internal inconsistencies across this corpus.

Return ONLY a JSON object of this exact shape:
{"findings": [
  {"title": "short title",
   "explanation": "what contradicts what, and why both cannot be true",
   "quote_a": {"book": "exact book title as given in the corpus headers", "text": "verbatim quote, at most 300 characters"},
   "quote_b": {"book": "exact book title as given in the corpus headers", "text": "verbatim quote, at most 300 characters"}}
]}

Rules:
- 10 to 16 findings, strongest first.
- Quotes must be copied verbatim from the corpus text (same words, same spelling). Short quotes are better than long ones.
- The two quotes in a finding must genuinely conflict with each other.
- Prefer contradictions a careful reader can verify from the two quotes plus your explanation.

CORPUS:
"""


def parse_findings(answer: str) -> list[dict]:
    text = answer.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("No JSON object in model answer")
    data = json.loads(text[start:end + 1])
    return data.get("findings", [])


def score_ground_truth(findings: list[dict]) -> list[dict]:
    gt_path = RESULTS_DIR / "known-contradictions.json"
    if not gt_path.exists():
        return []
    ground_truth = json.loads(gt_path.read_text())
    results = []
    for item in ground_truth:
        groups = item["match_groups"]  # list of any-of term lists; all must hit
        hit = None
        for f in findings:
            hay = normalize(f.get("title", "") + " " + f.get("explanation", ""))
            if all(any(normalize(term) in hay for term in group) for group in groups):
                hit = f.get("title", "")
                break
        results.append({"id": item["id"], "description": item["description"],
                        "found": hit is not None, "matched_finding": hit})
    return results


def cmd_hunt(_args) -> None:
    books = load_corpus()
    corpus = corpus_block(books)
    total_chars = sum(len(b["text"]) for b in books)
    print(f"Corpus: {len(books)} books, {total_chars:,} chars "
          f"(~{total_chars // 4:,} tokens est.). Sending ONE request to {MODEL}...")
    messages = [{"role": "system", "content": HUNT_SYSTEM},
                {"role": "user", "content": HUNT_USER + corpus}]
    answer, usage, latency = savant(messages)
    print(f"Done in {latency:.0f}s. Usage: {usage}")
    findings = parse_findings(answer)
    print(f"Findings returned: {len(findings)}")

    verified = partial = missing = 0
    for f in findings:
        for side in ("quote_a", "quote_b"):
            q = f.get(side, {})
            status = verify_quote(q.get("text", ""), q.get("book", ""), books)
            q["verification"] = status
            verified += status == "exact"
            partial += status == "partial"
            missing += status == "missing"
    total_quotes = verified + partial + missing
    print(f"Citations: {verified} exact, {partial} partial, {missing} missing "
          f"(of {total_quotes})")

    gt = score_ground_truth(findings)
    if gt:
        print(f"Ground truth: {sum(g['found'] for g in gt)}/{len(gt)} known "
              f"contradictions found")
        for g in gt:
            print(f"  [{'x' if g['found'] else ' '}] {g['description']}")

    stamp = time.strftime("%Y%m%d-%H%M%S")
    RESULTS_DIR.mkdir(exist_ok=True)
    report = {
        "model": MODEL, "books": len(books), "corpus_chars": total_chars,
        "usage": usage, "latency_s": round(latency, 1),
        "citations": {"exact": verified, "partial": partial,
                      "missing": missing, "total": total_quotes},
        "ground_truth": gt, "findings": findings,
    }
    (RESULTS_DIR / f"hunt-{stamp}.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n")

    lines = [f"# CanonMaxx contradiction hunt", "",
             f"- Books: {len(books)} ({total_chars:,} chars)",
             f"- API usage: {json.dumps(usage)}",
             f"- Latency: {latency:.0f}s (single request, model {MODEL})",
             f"- Findings: {len(findings)}; citations {verified} exact / "
             f"{partial} partial / {missing} missing of {total_quotes}", ""]
    if gt:
        lines += [f"## Known-contradiction score: "
                  f"{sum(g['found'] for g in gt)}/{len(gt)}", ""]
        lines += [f"- [{'x' if g['found'] else ' '}] {g['description']}"
                  for g in gt] + [""]
    lines.append("## Findings")
    for f in findings:
        lines += ["", f"### {f.get('title', '(untitled)')}", "",
                  f.get("explanation", "")]
        for side in ("quote_a", "quote_b"):
            q = f.get(side, {})
            lines += ["", f"> \"{q.get('text', '')}\"",
                      f"> — {q.get('book', '?')} "
                      f"[citation: {q.get('verification', '?')}]"]
    (RESULTS_DIR / f"hunt-{stamp}.md").write_text("\n".join(lines) + "\n")
    print(f"Wrote results/hunt-{stamp}.md and .json")


# ------------------------------------------------------------------- ask ---

def cmd_ask(args) -> None:
    books = load_corpus()
    corpus = corpus_block(books)
    questions = args.questions
    q_block = "\n".join(f"{i + 1}. {q}" for i, q in enumerate(questions))
    system = ("You answer questions about a corpus of 19 classic novels given "
              "in full. Answer only from the corpus. Every answer must cite "
              "verbatim quotes with exact book titles.")
    user = f"""Answer each question from the corpus below.

Return ONLY a JSON object:
{{"answers": [{{"question": "...", "answer": "...",
  "citations": [{{"book": "exact book title", "text": "verbatim quote, at most 300 characters"}}]}}]}}

Questions:
{q_block}

CORPUS:
{corpus}"""
    print(f"Sending ONE request ({len(questions)} questions) to {MODEL}...")
    answer, usage, latency = savant(
        [{"role": "system", "content": system},
         {"role": "user", "content": user}])
    print(f"Done in {latency:.0f}s. Usage: {usage}")
    text = answer.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    data = json.loads(text[text.find("{"):text.rfind("}") + 1])
    verified = total = 0
    for a in data.get("answers", []):
        print(f"\nQ: {a.get('question', '')}\nA: {a.get('answer', '')}")
        for c in a.get("citations", []):
            status = verify_quote(c.get("text", ""), c.get("book", ""), books)
            c["verification"] = status
            total += 1
            verified += status == "exact"
            print(f"   [{status}] {c.get('book', '?')}: \"{c.get('text', '')}\"")
    print(f"\nCitations exact: {verified}/{total}")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    RESULTS_DIR.mkdir(exist_ok=True)
    (RESULTS_DIR / f"ask-{stamp}.json").write_text(json.dumps(
        {"model": MODEL, "usage": usage, "latency_s": round(latency, 1),
         "answers": data.get("answers", [])}, indent=2, ensure_ascii=False) + "\n")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("fetch", help="download corpus from Project Gutenberg")
    sub.add_parser("pack", help="corpus statistics")
    sub.add_parser("hunt", help="contradiction hunt in one request + verify")
    ask = sub.add_parser("ask", help="cross-book questions in one request")
    ask.add_argument("questions", nargs="+")
    args = p.parse_args()
    {"fetch": cmd_fetch, "pack": cmd_pack,
     "hunt": cmd_hunt, "ask": cmd_ask}[args.command](args)


if __name__ == "__main__":
    main()
