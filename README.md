# News Article Classification Pipeline

An end-to-end NLP project that collects news articles from the web, cleans and validates them, summarizes them, turns them into embeddings, explores their structure with clustering, and finally trains a RoBERTa model to classify each article into one of four categories: **Technology, Health, Politics and Sport**.

The project covers the full path from raw web pages to a tested classifier, and every stage is its own script or notebook so it can be run and checked separately.

## Results at a glance

| Item | Value |
|---|---|
| Articles scraped | ~60,000 |
| Summarization model | distilbart-cnn-12-6 (local) |
| Best number of clusters | k = 4 |
| Classifier | roberta-base |
| Test accuracy (held-out split) | 97.04% |
| Test macro F1 (held-out split) | 0.9709 |
| Accuracy on newly scraped articles | 91.33% |

## Pipeline overview

```
Web scraping  ->  Preprocessing  ->  Validation  ->  Summarization
                                                          |
                    Classification  <-  Clustering  <-  Embeddings
```

| Stage | Input | Output |
|---|---|---|
| 1. Web scraping | RSS feeds, sitemaps, article pages | Articles CSV, `summary_report.json` |
| 2. Preprocessing | Raw articles CSV | Cleaned CSV |
| 3. Validation | Cleaned CSV | Validated CSV, list of flagged rows |
| 4. Summarization | Title + content | One summary per article |
| 5. Feature engineering | Title, description, summary | Merged and separate `.npy` embedding files |
| 6. Clustering | Embeddings | Cluster labels, k selection plots |
| 7. Model training | Labeled articles | Fine-tuned RoBERTa model, evaluation report |
| 8. Prediction on new data | Freshly scraped articles | Accuracy, F1, confusion pairs |

## 1. Web scraping

Articles are collected from four categories: technology, health, politics and sport. For every news website the scraper first reads `robots.txt` to see what is allowed, then discovers article links through the site's **RSS feeds** and **XML sitemaps**.

Two scraping methods are used, depending on how the site delivers its pages:

- **Static websites:** plain `requests` calls with `BeautifulSoup` for parsing.
- **Dynamic websites (JavaScript-rendered or protected):** `Playwright`, with `Selenium` as a fallback.

For each article we store the title, URL, published time, author, description and full content. Duplicate URLs are skipped while scraping.

**Output:** a CSV with about 60k articles and a `summary_report.json` file holding the collection statistics (per-category and per-source counts).

Scraper settings (sources, targets, timeouts) are kept in a separate config file instead of being hard-coded.

## 2. Data cleaning

Cleaning is split into two notebooks so that fixing data and checking data stay separate steps.

### 2.1 Preprocessing (`data_preprocessing.ipynb`)

1. Load the data.
2. Inspect it: data types and null values.
3. Clean `title`, `description` and `content`: remove markup and HTML tags, collapse extra whitespace.
4. Remove YouTube links.
5. Parse `published_time` into a UTC timestamp.
6. Drop exact duplicates based on URL, title and content.

### 2.2 Validation (`data_validation.ipynb`)

1. Load the preprocessed data.
2. **URL and domain validation:** every URL must be a proper HTTP(S) URL with a hostname, and the domain must be an expected one.
3. **Timestamp validation:** timestamps must be plausible (for example, not in the future).
4. **Content quality validation:**
   - title length of at least 10 characters
   - content length of at least 300 characters
   - block pages and CAPTCHA responses are detected and flagged

Preprocessing changes the data; validation only checks it and reports problems. Rows that fail validation are removed before the next stage.

## 3. Summarization

Each article is summarized with a **local encoder-decoder model**, `distilbart-cnn-12-6`, so no paid API is needed.

- Input: title + content
- Token limit: 1024
- After the run, all summaries are verified so that no article is left without one.

## 4. Feature engineering

No hand-made features were added. Instead, text is converted to **sentence embeddings** using the title, description and summary of each article. Two versions are saved as separate `.npy` files:

| Version | Description | Shape |
|---|---|---|
| Merged | title + description + summary joined into one text | `(N, dim)` |
| Separate | each column embedded on its own | `(N, 3, dim)` |

In the separate version, axis 1 follows the order of `TEXT_COLUMNS` (title, description, summary). `N` is the number of articles and `dim` is the embedding size of the chosen model.

## 5. Clustering

Clustering was used to check whether the articles naturally fall into groups that match the four categories. Two notebooks exist in the repository for this stage, but **only one of them is the official pipeline**.

> [!IMPORTANT]
> **Use `clustering_pipeline_with_separate_embedding.ipynb`. Its results are the ones reported in this project.**
>
> `clustering_pipeline_with_merged_embeddings.ipynb` was an experiment only. In that notebook **ambiguous points were removed** from the data to see if it would improve the clusters, and it still gave weaker results. It is kept in the repository for reference and its results are **not** used anywhere in this README.

| | `clustering_pipeline_with_separate_embedding.ipynb` | `clustering_pipeline_with_merged_embeddings.ipynb` |
|---|---|---|
| Status | **Official pipeline** | Experiment only |
| Embeddings | Separate (title, description and summary embedded on their own, with assigned weights) | Merged (title + description + summary joined into one text) |
| Ambiguous points | **Not removed.** All articles are clustered | **Removed** for the experiment |
| Result | Better cluster similarity and cluster separation | Weaker clustering result |
| Used in this README | Yes | No |

**What are ambiguous points?** These are articles that do not clearly belong to a single cluster. Removing them makes the clusters look cleaner, but it also hides the hard cases. The official pipeline keeps them in, so its results reflect the full dataset and not a filtered version of it.

**Settings of the official pipeline**

- Algorithm: **K-Means**
- Choosing k: the **elbow method** and the **silhouette score** both pointed to **k = 4**.
- Embeddings: separate embeddings with assigned weights
- Evaluation: cluster similarity (how alike items inside a cluster are) and cluster separation (how far apart clusters are)

## 6. Model training

| Setting | Value |
|---|---|
| Model | `roberta-base` |
| Epochs | 5 |
| Early stopping | monitors `val_loss` |
| Best checkpoint | epoch 2 (validation macro F1 = 0.9719) |

Early stopping watches the validation loss, because training loss keeps falling even when the model starts to overfit. Training stops when validation loss stops improving and the best weights are kept.

### Test set results

| Metric | Score |
|---|---|
| Training accuracy | 0.9849 |
| Test accuracy | 0.9704 |
| Precision (macro) | 0.9705 |
| Recall (macro) | 0.9715 |
| F1 (macro) | 0.9709 |
| F1 (weighted) | 0.9704 |
| AUC (macro, one-vs-rest) | 0.9987 |
| Log loss | 0.1369 |
| Expected calibration error | 0.0550 |

| Class | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| Health | 0.9503 | 0.9864 | 0.9680 | 1395 |
| Politics | 0.9695 | 0.9725 | 0.9710 | 1601 |
| Sport | 0.9842 | 0.9791 | 0.9817 | 1339 |
| Technology | 0.9782 | 0.9480 | 0.9628 | 1653 |

### Confusion matrix (test set)

| True \ Predicted | Health | Politics | Sport | Technology |
|---|---|---|---|---|
| **Health** | 1376 | 9 | 1 | 9 |
| **Politics** | 30 | 1557 | 4 | 10 |
| **Sport** | 1 | 11 | 1311 | 16 |
| **Technology** | 41 | 29 | 16 | 1567 |

Sport is the easiest class. Most mistakes involve Technology articles predicted as Health (41) or Politics (29), and Politics articles predicted as Health (30).

## 7. Prediction on newly scraped data

To check how the model behaves outside its own dataset, we scraped a fresh set of articles (about 2,000 per category, 7,989 in total) and ran the trained model on them.

| Metric | Score |
|---|---|
| Accuracy | 91.33% |
| Macro F1 | 91.34% |
| Weighted F1 | 91.33% |

| Class | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| Health | 0.9283 | 0.9260 | 0.9271 | 1999 |
| Politics | 0.9267 | 0.8164 | 0.8681 | 1999 |
| Sports | 0.9888 | 0.9714 | 0.9800 | 1991 |
| Technology | 0.8248 | 0.9395 | 0.8784 | 2000 |

Most frequent mistakes:

| Original | Predicted | Count |
|---|---|---|
| politics | technology | 220 |
| health | technology | 141 |
| politics | health | 126 |
| technology | politics | 108 |

Accuracy is about 6 points lower than on the test split. This is expected for data from different websites with different writing styles, and it shows the real-world performance better than the test split does. Politics has the lowest recall (0.8164) because many political articles are predicted as Technology, which is likely caused by stories about tech regulation, AI policy and similar overlapping topics.
