# Article Summarization

Summaries generated for a scraped news dataset with a BART-based encoder-decoder model.

## Output files

- `articles_with_summary.csv`: original columns plus `summary`, `summary_method`, `chunks`
- `summary.json`: the same data as a JSON list of records
- `summary_report.json`: all report numbers in machine-readable form
- `README.md`: this report
- `summaries_checkpoint.csv`: resume file with one row per summarized article

## Method

- Model: `sshleifer/distilbart-cnn-12-6` (encoder-decoder, fine-tuned for news summarization)
- Input: only the `content_clean` column, full content used (no truncation)
- Articles longer than the model limit were split into balanced chunks of up to 850 tokens; each chunk was summarized and the chunk summaries were merged and summarized again (hierarchical summarization)
- Target: 3 to 4 sentences per article; beam search with 2 beam(s) in the last session; GPU with fp16 and batching
- Articles with fewer than 80 words were used as they are
- Quality control: all records were re-checked at the end; missing or invalid summaries were regenerated with stronger settings, and a lead-sentence fallback was the last resort

## Coverage

| Item | Count |
|---|---|
| Total rows | 7,989 |
| Rows with content | 7,989 |
| Rows summarized | 7,989 (100.0%) |
| Rows still missing a summary | 0 |
| Rows with empty content | 0 |

## How each summary was produced

| summary_method | Rows | Share |
|---|---|---|
| model | 7,620 | 95.38% |
| model_retry1 | 232 | 2.9% |
| model_accepted | 79 | 0.99% |
| model_retry2 | 53 | 0.66% |
| fallback_lead | 5 | 0.06% |

## Chunking

| Chunks per article | Articles | Share |
|---|---|---|
| 1 chunk | 4,968 | 62.19% |
| 2 chunks | 2,202 | 27.56% |
| 3 chunks | 472 | 5.91% |
| 4+ chunks | 342 | 4.28% |
| unknown | 5 | 0.06% |

## Length and format

- Summaries with 3 to 4 sentences: 99.01% of all summaries, 99.01% of model-generated ones
- Summary words: mean 57.9, median 57.0, min 25, max 102
- Summary sentences: mean 3.5, median 4.0, min 1, max 4
- Content words: mean 734.8, median 557.0, min 84, max 9494
- Compression (summary words / content words, model rows): mean 0.125, median 0.106
- On average 2.3% of summary sentences appear word for word in the article, so the summaries are partly extractive

## Sample summaries

**Sample 1**

> Article: Lakshya Sen captured his first title of 2026 as he breezed past defending champion Jonatan Christie in the final of Hylo Open on Sunday. This is Sen's first title since 2025 Australian Open. Though the Indian Olympian has been struggling for form sin...

> Summary: Lakshya Sen beats Jonatan Christie 21-17, 21-10 in Hylo Open 2026 final . Sen took only 39 minutes to complete a dominant 21-18, 21/10 win over Christie . This is Sen's first title since 2025 Australian Open . PV Sindhu won the women's singles event, beating Line Kjaersfeldt in the final .

**Sample 2**

> Article: What is an abdominal aortic aneurysm? An abdominal aortic aneurysm is an abnormal swelling in the aorta. Smaller aneurysms rarely cause a problem, but over time they can enlarge, which increases the risk of rupture. This can be fatal. The aorta is th...

> Summary: An abdominal aortic aneurysm is an abnormal swelling in the aorta . It is usually a balloon-like swelling that causes the wall of the the the aorts to bulge out . Most aorticsms are related to atherosclerosis, fatty deposits build up inside walls of blood vessels .

**Sample 3**

> Article: Workers assemble Rivian R1T vehicles at the company's manufacturing facility in Normal, Ill., June 21, 2024. Joel Angel Juarez/Reuters Tariffs levied against Canadian imports in 2025 decreased the flow of goods across the northern border without a co...

> Summary: Tariffs against Canadian imports in 2025 decreased trade between the U.S. and Canada . Domestic manufacturing rose by a measly 0.4 percent . Michigan Republican Senate candidate Mike Rogers has hesitantly embraced the tariffs as a necessary step to create good middle-class jobs . The National Taxpayers Union Foundation estimates that the tariffs levied against .

**Sample 4**

> Article: Anecdotally, some people claim that the GM diet can help with weight loss. However, results may be temporary. There is limited research to support the potential benefits of the GM diet. Read on to learn more about the GM diet, including whether it wo...

> Summary: The General Motors (GM) diet is a 7-day eating plan that focuses on different food groups each day . The main foods that the GM diet allows include fruits, vegetables, chicken, fish, and milk . The GM diet plan has several associated benefits and risks . People following the GM plan may not get enough of certain important food groups .

**Sample 5**

> Article: Tom's Hardware Verdict The iBuyPower Slate is a well-executed mid-range gaming desktop that pairs attractive styling, thoughtful extras, and strong RTX 5070-powered gaming performance. While its Ryzen 7 7700X3D isn't as capable in productivity worklo...

> Summary: iBuyPower Slate has a 360mm liquid cooler and plenty of RGB lighting . The $1,999 Slate gaming desktop features a Ryzen 7 7700X3D processor, 32GB of dual-channel DDR5-5200 RAM, and a 1TB solid-state drive . The Slate is a standup performer for pure gamers .


## Limitations

- The model reads at most 1,024 tokens at once, so long articles were chunked and some detail can be lost when chunk summaries are summarized again
- The model tends to favor the opening sentences of an article (lead bias)
- No reference summaries were available, so ROUGE was not computed; quality was checked with format validation and manual sampling