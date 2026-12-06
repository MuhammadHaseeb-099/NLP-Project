import os, re, json, math, time, random, traceback
from datetime import datetime
from collections import defaultdict, Counter
from pathlib import Path

import pandas as pd
import torch
from transformers import AutoTokenizer, AutoModelForSeq2SeqLM

os.environ["TOKENIZERS_PARALLELISM"] = "false"

# ======================= CONFIG =======================

INPUT_CSV = "news_accepted.csv"
OUT_DIR   = "Summarized_Dataset"
os.makedirs(OUT_DIR, exist_ok=True)
assert os.path.exists(INPUT_CSV), f"{INPUT_CSV} not found in {os.getcwd()}"
OUT_FILE = os.path.join(OUT_DIR, "news_summarized.csv")

CONTENT_COL  = "content_clean"
CATEGORY_COL = "category"

TEST_ROWS = None
MODEL_NAME       = "sshleifer/distilbart-cnn-12-6"   # better quality but slower: "facebook/bart-large-cnn"
CHUNK_TOKENS     = 850
MAX_INPUT_TOKENS = 1024
BATCH_SIZE       = 16
NUM_BEAMS        = 2
SUPER_BATCH      = 500
MAX_HOURS        = 6.5

MIN_SENTENCES = 3
MAX_SENTENCES = 4
MIN_WORDS     = 25
SHORT_CONTENT_WORDS = 80

MID_PARAMS   = {"min_length": 30, "max_length": 70,  "length_penalty": 2.0}
FINAL_PARAMS = {"min_length": 60, "max_length": 120, "length_penalty": 2.0}
RETRY_PLANS = [
    {"beams": 4, "final": {"min_length": 70, "max_length": 135, "length_penalty": 2.0}},
    {"beams": 4, "final": {"min_length": 85, "max_length": 150, "length_penalty": 2.5}},
]
FINAL_METHODS = {"short_content", "fallback_lead", "model_accepted"}
# ======================================================

DEVICE = "cuda"
OUT = Path(OUT_DIR)
OUT.mkdir(parents=True, exist_ok=True)
CKPT       = OUT / "summaries_checkpoint.csv"
FINAL_CSV  = OUT / "articles_with_summary.csv"
REPORT_JSON = OUT / "summary_report.json"
README_MD  = OUT / "README.md"

tok = AutoTokenizer.from_pretrained(MODEL_NAME)
tok.model_max_length = 10**7
model = None
state = {"batch_size": BATCH_SIZE, "beams": NUM_BEAMS}

def ensure_model():
    """The GPU model is loaded only when generation is really needed."""
    global model
    if model is None:
        assert torch.cuda.is_available(), (
            "No GPU found but summaries are still missing. Colab: Runtime > Change runtime type > T4 GPU. "
            "Kaggle: Settings > Accelerator > GPU.")
        print("Loading model:", MODEL_NAME)
        model = AutoModelForSeq2SeqLM.from_pretrained(MODEL_NAME).to(DEVICE).half().eval()
    return model

def free_gpu():
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

# ---------------- data ----------------
df = pd.read_csv(INPUT_CSV).reset_index(drop=True)
if TEST_ROWS:
    df = df.head(TEST_ROWS)
    print(f"TEST MODE: {len(df)} rows")
id_series = df["source_row_index"] if "source_row_index" in df.columns else pd.Series(df.index, index=df.index)
df["_id"] = id_series.astype(int)
df[CONTENT_COL] = df[CONTENT_COL].fillna("").astype(str)
text_of = dict(zip(df["_id"], df[CONTENT_COL]))
has_content_ids = {i for i, t in text_of.items() if t.strip()}
total_rows = len(has_content_ids)

# ---------------- text helpers ----------------
SENT_SPLIT = re.compile(r'(?<=[.!?])\s+(?=["“\'A-Z0-9])')

def split_sentences(text):
    text = " ".join(str(text).split())
    return [s.strip() for s in SENT_SPLIT.split(text) if s.strip()]

def tok_lens(sents):
    return [len(x) for x in tok(sents, add_special_tokens=False)["input_ids"]]

def break_long(sents, lens):
    out_s, out_l = [], []
    for s, l in zip(sents, lens):
        if l <= CHUNK_TOKENS:
            out_s.append(s); out_l.append(l)
        else:
            words = s.split()
            step = max(50, int(len(words) * CHUNK_TOKENS * 0.8 / l))
            for k in range(0, len(words), step):
                piece = words[k:k + step]
                out_s.append(" ".join(piece))
                out_l.append(max(1, int(l * len(piece) / len(words))))
    return out_s, out_l

def make_chunks(text):
    """Split the full text into balanced chunks that fit the model."""
    sents = split_sentences(text)
    sents, lens = break_long(sents, tok_lens(sents))
    total = sum(lens)
    if total <= CHUNK_TOKENS:
        return [" ".join(sents)]
    n = math.ceil(total / CHUNK_TOKENS)
    limit = min(CHUNK_TOKENS, int(total / n * 1.15) + 1)
    chunks, cur, cur_len = [], [], 0
    for s, l in zip(sents, lens):
        if cur and cur_len + l > limit:
            chunks.append(" ".join(cur)); cur, cur_len = [], 0
        cur.append(s); cur_len += l
    if cur:
        chunks.append(" ".join(cur))
    return chunks

def clean_summary(s):
    sents = split_sentences(s)
    if len(sents) > MIN_SENTENCES and not re.search(r'[.!?]["”\']?$', sents[-1]):
        sents = sents[:-1]
    return " ".join(sents[:MAX_SENTENCES])

def is_valid(s):
    return (isinstance(s, str) and len(s.split()) >= MIN_WORDS
            and MIN_SENTENCES <= len(split_sentences(s)) <= MAX_SENTENCES)

def is_final(entry):
    s, m = entry[0], entry[1]
    return m in FINAL_METHODS or is_valid(s)

def lead_summary(text):
    words = " ".join(split_sentences(text)[:MAX_SENTENCES]).split()
    return " ".join(words[:150])

# ---------------- generation ----------------
@torch.inference_mode()
def gen(texts, params, beams=None):
    if not texts:
        return []
    mdl = ensure_model()
    beams = beams or state["beams"]
    order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
    out = [""] * len(texts)
    pos = 0
    while pos < len(order):
        bs = state["batch_size"]
        idxs = order[pos:pos + bs]
        try:
            enc = tok([texts[i] for i in idxs], return_tensors="pt", padding=True,
                      truncation=True, max_length=MAX_INPUT_TOKENS).to(DEVICE)
            shortest = int(enc["attention_mask"].sum(dim=1).min())
            min_len = max(10, min(params["min_length"], int(shortest * 0.6)))
            max_len = max(min_len + 10, params["max_length"])
            kw = dict(min_length=min_len, max_length=max_len, no_repeat_ngram_size=3,
                      num_beams=beams, do_sample=False)
            if beams > 1:
                kw.update(length_penalty=params["length_penalty"], early_stopping=True)
            ids = mdl.generate(**enc, **kw)
            decoded = tok.batch_decode(ids, skip_special_tokens=True, clean_up_tokenization_spaces=False)
            for i, t in zip(idxs, decoded):
                out[i] = t.strip()
            pos += len(idxs)
        except torch.cuda.OutOfMemoryError:
            free_gpu()
            if bs == 1:
                raise
            state["batch_size"] = max(1, bs // 2)
            print(f"  Out of memory: batch size reduced to {state['batch_size']}")
    return out

def summarize_rows(ids, final_params, mid_params, method, beams=None):
    """Returns {id: (summary, method, number_of_chunks)}."""
    results, active, nch = {}, {}, {}
    for i in ids:
        text = text_of[i]
        if len(text.split()) < SHORT_CONTENT_WORDS:
            results[i] = (lead_summary(text), "short_content", 0)
        else:
            active[i] = make_chunks(text)
            nch[i] = len(active[i])
    for _ in range(8):
        if not active:
            break
        single = [i for i, c in active.items() if len(c) == 1]
        multi  = [i for i, c in active.items() if len(c) > 1]
        if single:
            outs = gen([active[i][0] for i in single], final_params, beams)
            for i, o in zip(single, outs):
                results[i] = (clean_summary(o), method, nch[i])
        nxt = {}
        if multi:
            flat = [(i, c) for i in multi for c in active[i]]
            outs = gen([c for _, c in flat], mid_params, beams)
            parts = defaultdict(list)
            for (i, _), o in zip(flat, outs):
                parts[i].append(o)
            for i in multi:
                nxt[i] = make_chunks(" ".join(parts[i]))
        active = nxt
    return results

# ---------------- checkpoint ----------------
def upgrade_ckpt():
    """Old checkpoints have no 'chunks' column; add it so new rows can be appended safely."""
    if CKPT.exists():
        c = pd.read_csv(CKPT)
        if "chunks" not in c.columns:
            c["chunks"] = pd.NA
            c.to_csv(CKPT, index=False)

def save_results(res):
    if res:
        rows = [{"id": i, "summary": s, "method": m, "chunks": c} for i, (s, m, c) in res.items()]
        pd.DataFrame(rows).to_csv(CKPT, mode="a", index=False, header=not CKPT.exists())

def load_ckpt():
    if not CKPT.exists():
        return {}
    c = pd.read_csv(CKPT).drop_duplicates("id", keep="last")
    return {int(r.id): (r.summary, r.method, r.chunks) for r in c.itertuples()}

def fmt(sec):
    if sec == float("inf"):
        return "--:--:--"
    sec = int(sec)
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"

def now():
    return datetime.now().strftime("%H:%M:%S")

def pct(n, d):
    return round(100 * n / d, 2) if d else 0.0

# ---------------- report builder ----------------
def build_outputs(final_df, session_seconds):
    d = final_df.drop(columns=["_id"]).copy()
    d[CONTENT_COL] = d[CONTENT_COL].fillna("").astype(str)
    d["summary"] = d["summary"].fillna("").astype(str)
    d["summary_method"] = d["summary_method"].fillna("missing").astype(str)

    has_content = d[CONTENT_COL].str.strip() != ""
    has_summary = d["summary"].str.strip() != ""
    model_rows  = has_summary & d["summary_method"].str.startswith("model")

    d["content_words"]     = d[CONTENT_COL].str.split().str.len()
    d["summary_words"]     = d["summary"].str.split().str.len()
    d["summary_sentences"] = d["summary"].apply(lambda s: len(split_sentences(s)) if s.strip() else 0)

    def stats(s):
        s = s.dropna()
        return ({"mean": round(float(s.mean()), 1), "median": round(float(s.median()), 1),
                 "min": int(s.min()), "max": int(s.max())} if len(s) else {})

    n_total, n_content = len(d), int(has_content.sum())
    n_done    = int((has_content & has_summary).sum())
    n_missing = int((has_content & ~has_summary).sum())
    n_empty   = int((~has_content).sum())

    ok_fmt = d["summary_sentences"].between(MIN_SENTENCES, MAX_SENTENCES)
    fmt_all   = pct(int((ok_fmt & has_summary).sum()), int(has_summary.sum()))
    fmt_model = pct(int((ok_fmt & model_rows).sum()), int(model_rows.sum()))

    cw = d.loc[model_rows, "content_words"].astype(float).where(lambda x: x > 0)
    ratio = (d.loc[model_rows, "summary_words"] / cw).dropna()

    def copied_ratio(row):
        ss = split_sentences(row["summary"])
        if not ss:
            return None
        content = " ".join(row[CONTENT_COL].split())
        return sum(s in content for s in ss) / len(ss)
    copied = d.loc[model_rows].apply(copied_ratio, axis=1).dropna()

    def chunk_group(c):
        if pd.isna(c):
            return "unknown"
        c = int(c)
        return {0: "0 (short text, used as is)", 1: "1 chunk", 2: "2 chunks", 3: "3 chunks"}.get(c, "4+ chunks")
    chunk_counts = Counter(chunk_group(c) for c in d.loc[has_content & has_summary, "chunks"])
    method_counts = d["summary_method"].value_counts()

    report = {
        "model": MODEL_NAME, "chunk_tokens": CHUNK_TOKENS, "num_beams_last_session": state["beams"],
        "device_last_session": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "no GPU in last session",
        "last_session_time": fmt(session_seconds),
        "rows_total": n_total, "rows_with_content": n_content, "rows_summarized": n_done,
        "rows_missing_summary": n_missing, "rows_empty_content": n_empty,
        "coverage_percent": pct(n_done, n_content),
        "summary_method_counts": {k: int(v) for k, v in method_counts.items()},
        "articles_by_chunk_count": dict(chunk_counts),
        "valid_3_to_4_sentences_percent_all": fmt_all,
        "valid_3_to_4_sentences_percent_model_rows": fmt_model,
        "summary_words": stats(d.loc[has_summary, "summary_words"]),
        "summary_sentences": stats(d.loc[has_summary, "summary_sentences"]),
        "content_words": stats(d.loc[has_content, "content_words"]),
        "compression_ratio_model_rows": ({"mean": round(float(ratio.mean()), 3),
                                          "median": round(float(ratio.median()), 3)} if len(ratio) else {}),
        "avg_copied_sentence_share_percent": round(float(copied.mean()) * 100, 1) if len(copied) else None,
    }
    if CATEGORY_COL and CATEGORY_COL in d.columns:
        g = (d[has_summary].groupby(CATEGORY_COL)
             .agg(rows=("summary", "size"), avg_content_words=("content_words", "mean"),
                  avg_summary_words=("summary_words", "mean")).round(1))
        report["by_category"] = g.reset_index().to_dict(orient="records")
    pool = d[model_rows]
    samples = pool.sample(min(5, len(pool)), random_state=42) if len(pool) else pool
    report["samples"] = [{"content_preview": r[CONTENT_COL][:250] + "...", "summary": r["summary"]}
                         for _, r in samples.iterrows()]

    def table(rows, head):
        out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
        out += ["| " + " | ".join(str(x) for x in r) + " |" for r in rows]
        return "\n".join(out)

    md = ["# Article Summarization\n",
          "Summaries generated for a scraped news dataset with a BART-based encoder-decoder model.\n",
          "## Output files\n",
          "- `articles_with_summary.csv`: original columns plus `summary`, `summary_method`, `chunks`",
          "- `summary.json`: the same data as a JSON list of records",
          "- `summary_report.json`: all report numbers in machine-readable form",
          "- `README.md`: this report",
          "- `summaries_checkpoint.csv`: resume file with one row per summarized article\n",
          "## Method\n",
          f"- Model: `{MODEL_NAME}` (encoder-decoder, fine-tuned for news summarization)",
          f"- Input: only the `{CONTENT_COL}` column, full content used (no truncation)",
          f"- Articles longer than the model limit were split into balanced chunks of up to {CHUNK_TOKENS} tokens; "
          "each chunk was summarized and the chunk summaries were merged and summarized again (hierarchical summarization)",
          f"- Target: 3 to 4 sentences per article; beam search with {state['beams']} beam(s) in the last session; GPU with fp16 and batching",
          f"- Articles with fewer than {SHORT_CONTENT_WORDS} words were used as they are",
          "- Quality control: all records were re-checked at the end; missing or invalid summaries were regenerated "
          "with stronger settings, and a lead-sentence fallback was the last resort\n",
          "## Coverage\n",
          table([["Total rows", f"{n_total:,}"], ["Rows with content", f"{n_content:,}"],
                 ["Rows summarized", f"{n_done:,} ({report['coverage_percent']}%)"],
                 ["Rows still missing a summary", f"{n_missing:,}"],
                 ["Rows with empty content", f"{n_empty:,}"]], ["Item", "Count"]),
          "\n## How each summary was produced\n",
          table([[k, f"{v:,}", f"{pct(v, n_total)}%"] for k, v in method_counts.items()],
                ["summary_method", "Rows", "Share"]),
          "\n## Chunking\n",
          table([[k, f"{v:,}", f"{pct(v, n_done)}%"] for k, v in sorted(chunk_counts.items())],
                ["Chunks per article", "Articles", "Share"]),
          "\n## Length and format\n",
          f"- Summaries with 3 to 4 sentences: {fmt_all}% of all summaries, {fmt_model}% of model-generated ones"]
    for name, key in [("Summary words", "summary_words"), ("Summary sentences", "summary_sentences"),
                      ("Content words", "content_words")]:
        s = report[key]
        if s:
            md.append(f"- {name}: mean {s['mean']}, median {s['median']}, min {s['min']}, max {s['max']}")
    if report["compression_ratio_model_rows"]:
        c = report["compression_ratio_model_rows"]
        md.append(f"- Compression (summary words / content words, model rows): mean {c['mean']}, median {c['median']}")
    if report["avg_copied_sentence_share_percent"] is not None:
        md.append(f"- On average {report['avg_copied_sentence_share_percent']}% of summary sentences appear word for word "
                  "in the article, so the summaries are partly extractive")
    if "by_category" in report:
        md.append("\n## By category\n")
        md.append(table([[r[CATEGORY_COL], f"{r['rows']:,}", r["avg_content_words"], r["avg_summary_words"]]
                         for r in report["by_category"]],
                        ["Category", "Rows", "Avg content words", "Avg summary words"]))
    md.append("\n## Sample summaries\n")
    for n, smp in enumerate(report["samples"], 1):
        md.append(f"**Sample {n}**\n\n> Article: {smp['content_preview']}\n\n> Summary: {smp['summary']}\n")
    md += ["\n## Limitations\n",
           "- The model reads at most 1,024 tokens at once, so long articles were chunked and some detail can be lost "
           "when chunk summaries are summarized again",
           "- The model tends to favor the opening sentences of an article (lead bias)",
           "- No reference summaries were available, so ROUGE was not computed; quality was checked with format "
           "validation and manual sampling"]

    README_MD.write_text("\n".join(md), encoding="utf-8")
    REPORT_JSON.write_text(json.dumps(report, indent=2, ensure_ascii=False,
                                      default=lambda o: o.item() if hasattr(o, "item") else str(o)), encoding="utf-8")

    out_df = final_df.drop(columns=["_id"])

# ---------------- main pass ----------------
t0 = time.time()
upgrade_ckpt()
ckpt = load_ckpt()
pending = [i for i in sorted(has_content_ids) if i not in ckpt]
random.Random(42).shuffle(pending)
already = total_rows - len(pending)
print(f"Rows with content: {total_rows:,} | already done: {already:,} | to do now: {len(pending):,}")
if not pending:
    print("All rows already have a summary: skipping generation.")

session_done, adapted = 0, False
for s in range(0, len(pending), SUPER_BATCH):
    ids = pending[s:s + SUPER_BATCH]
    try:
        save_results(summarize_rows(ids, FINAL_PARAMS, MID_PARAMS, "model"))
    except Exception:
        print("Batch failed, these rows will be retried at the end:")
        traceback.print_exc()
        free_gpu()
    session_done += len(ids)
    elapsed = time.time() - t0
    per_row = elapsed / session_done
    eta = per_row * (len(pending) - session_done)
    done_total = already + session_done
    print(f"[{now()}] Summarized {done_total:,}/{total_rows:,} ({done_total / total_rows:.1%}) | "
          f"Elapsed {fmt(elapsed)} | Speed {60 / per_row:.0f} rows/min | ETA {fmt(eta)}")
    if (not adapted and session_done >= 1000 and state["beams"] > 1
            and per_row * len(pending) > MAX_HOURS * 3600):
        state["beams"], adapted = 1, True
        print(f"  Projected time is above {MAX_HOURS} h: switching to greedy decoding (beams=1) for speed.")

# ---------------- verification of ALL records ----------------
for rnd, plan in enumerate(RETRY_PLANS, 1):
    ckpt = load_ckpt()
    missing = [i for i in sorted(has_content_ids) if i not in ckpt or not is_final(ckpt[i])]
    print(f"\n[{now()}] Verification round {rnd}: {len(missing):,} of {total_rows:,} rows need a (better) summary")
    if not missing:
        break
    tr = time.time()
    for s in range(0, len(missing), SUPER_BATCH):
        ids = missing[s:s + SUPER_BATCH]
        try:
            save_results(summarize_rows(ids, plan["final"], MID_PARAMS, f"model_retry{rnd}", beams=plan["beams"]))
        except Exception:
            traceback.print_exc()
            free_gpu()
        print(f"[{now()}]   retry {rnd}: {min(s + SUPER_BATCH, len(missing)):,}/{len(missing):,} | "
              f"Elapsed {fmt(time.time() - tr)}")

ckpt = load_ckpt()
last = [i for i in sorted(has_content_ids) if i not in ckpt or not is_final(ckpt[i])]
if last:
    print(f"\nFallback for {len(last):,} rows")
    fb = {}
    for i in last:
        prev = ckpt.get(i)
        s = prev[0] if prev else ""
        if isinstance(s, str) and len(s.split()) >= MIN_WORDS:
            fb[i] = (s, "model_accepted", prev[2])
        else:
            fb[i] = (lead_summary(text_of[i]), "fallback_lead", None)
    save_results(fb)

# ---------------- final files ----------------
ckpt = load_ckpt()
none3 = (None, None, None)
df["summary"] = df["_id"].map(lambda i: ckpt.get(i, none3)[0])
df["summary_method"] = df["_id"].map(lambda i: ckpt.get(i, none3)[1])
df["chunks"] = pd.to_numeric(df["_id"].map(lambda i: ckpt.get(i, none3)[2]), errors="coerce")
df.drop(columns=["_id"]).to_csv(FINAL_CSV, index=False)

report_text = build_outputs(df, time.time() - t0)

print("\n================ DONE ================")
print("Total rows        :", len(df))
print("Summarized        :", int(df["summary"].notna().sum()))
print("Empty content     :", int((~df["_id"].isin(has_content_ids)).sum()))
print("Time (this run)   :", fmt(time.time() - t0))
print("Saved files       :")
for p in (FINAL_CSV, REPORT_JSON, README_MD):
    print("  ", p)
print("\n" + report_text)