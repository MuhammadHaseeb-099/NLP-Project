# Summarization Report

## 1. Method

- Model: `sshleifer/distilbart-cnn-12-6` (BART-based encoder-decoder, fine-tuned for news summarization)
- Input: only the `content_clean` column, full content used (no truncation)
- Long articles split into balanced chunks of up to 850 tokens; each chunk summarized, then the chunk summaries were merged and summarized again (hierarchical summarization)
- Target: 3 to 4 sentences per article; beam search with 2 beams; GPU with fp16 and batching
- Quality control: every record was re-checked at the end; missing or invalid summaries were regenerated with stronger settings, and a lead-sentence fallback was used as a last resort

## 2. Coverage

| Item | Count |
|---|---|
| Total rows | 59,873 |
| Rows with content | 59,873 |
| Rows summarized | 59,873 (100.0%) |
| Rows still missing a summary | 0 |
| Rows with empty content | 0 |

## 3. How each summary was produced

| summary_method | Rows | Share |
|---|---|---|
| model | 56,305 | 94.04% |
| model_retry1 | 2,213 | 3.7% |
| model_accepted | 841 | 1.4% |
| model_retry2 | 469 | 0.78% |
| fallback_lead | 45 | 0.08% |

## 4. Length and format

- Summaries with 3 to 4 sentences: 98.6% of all summaries, 98.59% of model-generated ones
- Summary words: mean 56.8, median 57.0, min 12, max 143
- Summary sentences: mean 3.5, median 4.0, min 1, max 4
- Content words: mean 924.0, median 697.0, min 80, max 39809
- Compression (summary words / content words, model rows): mean 0.126, median 0.079
- On average 3.0% of summary sentences appear word for word in the article, so the summaries are partly extractive

## 5. Articles by length group (approximate chunks)

| Group | Articles | Share |
|---|---|---|
| under 80 words (used as is) | 0 | 0.0% |
| 80-650 words (about 1 chunk) | 27,919 | 46.63% |
| 650-1300 words (about 2 chunks) | 20,216 | 33.76% |
| over 1300 words (3+ chunks) | 11,738 | 19.6% |

## 7. Sample summaries

**Sample 1**

> Article: Just dropped · Trial Balloon · Ep. 196 A new episode of Trial Balloon just dropped for Political Wire members. Log in or become a member October 27, 2026 · 10:51 am ET · Leave a Comment "You know, there are other ways to make a living." — President T...

> Summary: Trial Balloon just dropped for Political Wire members . "There are other ways to make a living," President Trump said to former White House press secretary Katie Zacharia . Political Wire is reader-supported by advertising-free reading, member posts and new features . Taegan Goddard is the founder of Political Wire -- which has been one of the nation's most influential political news sites .

**Sample 2**

> Article: We're just hours away now from Apple unveiling the latest MacBook Pro with OLED and touchscreen. We're expecting the display to replace the notch with a Dynamic Island, and a leaker has now found elements in macOS 27 that appear to confirm this. We'r...

> Summary: Leaker PDFu discovered the assets in a new MenuBarAgent . They shared five examples of visual assets for the Dynamic Island . The Dynamic Island was first reported to be coming to the next-gen MacBook Pro in February . We're also expecting the same droplet-like design for Siri AI .

**Sample 3**

> Article: Taxpayers will pay plenty over the years for Trump's massive ballroom, experts say Costs to maintain and operate structure will likely need congressional appropriations Heavy equipment demolishes a portion of the White House East Wing on Oct. 21 in p...

> Summary: Trump asserts the $300 million project for a 90,000-square-foot structure with "glass walls" will be "entirely privately funded" The National Trust for Historic Preservation says it is "deeply concerned" that the massing and height of the proposed new construction will overwhelm the White House itself . The ballroom project is a "permanent renovation that will enhance the White house for all future presidents" Once the space is erected and fully operational, its upkeep and staffing would become a part of congressional appropriations .

**Sample 4**

> Article: Chris Olave is dealing with a back injury for Week 14. We break down what it means for fantasy football decisions. The 2-10 New Orleans Saints travel to Tampa Bay to take on the 7-5 Buccaneers as 8.5-point underdogs on Sunday. They won't have startin...

> Summary: New Orleans Saints WR1 Chris Olave is questionable with a back injury for Week 14 . Olave caught 47 yards and a touchdown in last week's game against the Buccaneers . The Saints beat the Buccaneers last week, but are 8.5-point underdogs in Tampa Bay . The 2-10 Saints travel to Tampa Bay to face the 7-5 Buccaneers as an 8-5 point underdogs .

**Sample 5**

> Article: Planning on gobbling a few extra treats this holiday season? Soon, your cell phone may be able to help you maintain your exercise routine and keep the pounds off over winter months, without your having to lift a finger to keep track. Researchers at t...

> Summary: University of Washington and Intel develop cell phone applications to automatically track workouts . UbiFit and UbiGreen use an external sensing device to sense movement . The programs display motivational pictures on the phone's background screen that change the more the user works out . The project could be released to the public within the next year or two .


## 8. Limitations

- The model reads at most 1,024 tokens at once, so long articles were chunked and some detail can be lost when chunk summaries are summarized again
- The model tends to favor the opening sentences of an article (lead bias)
- No reference summaries were available, so ROUGE was not computed; quality was checked by format validation and manual sampling