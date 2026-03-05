---
name: earnings-update
description: Automatically generate updated Earnings Update notes by gathering 8-K/6-K filings, earnings call transcripts, and IR data, then synthesizing them into a structured update matching prior format. Activate when user mentions earnings update, quarterly update, or provides a previous earnings note to update.
---

# Earnings Update Skill v2

Generate updated Earnings Update notes from multi-period financial data, strictly matching a prior template's format.

## Dependencies (REQUIRED)

This skill depends on two other skills. They MUST be installed first:

1. **roic-transcript** — Earnings call transcript fetching
   - Location: `skills/roic-transcript/`
   - Install: <https://github.com/everflowinv/roic-transcript> (or copy to skills/)
2. **findata-analyst** — SEC EDGAR financial data (8-K, 6-K, ratios)
   - Location: `skills/findata-analyst/`
   - Install: <https://github.com/everflowinv/findata-analyst> (or copy to skills/)

Verify with: `bash skills/earnings-update/run.sh self-test`

---

## When to Use

- User provides a previous quarter's Earnings Update and asks to update it to a new quarter
- User asks for "earnings update", "业绩更新", "quarterly update" for a company

---

## ABSOLUTE RULES (read before every execution)

### ❌ ZERO HALLUCINATION RULE
- **EVERY number, percentage, and fact** in the output MUST come from the gathered data bundle
- If a data point is NOT in the bundle, you MUST use `[旧数据]` placeholder (copy from old template)
- If the old template has data that is NOT in the bundle and NOT in the old template either, write `[待补充]`
- **NEVER guess, estimate, or infer** numbers that are not explicitly stated in the sources
- **NEVER calculate** growth rates unless BOTH the current and prior period numbers are available from sources

### 📐 STRICT FORMAT RULE
- The output MUST follow the old template's **exact structure**: same sections, same ordering, same topics
- Copy the old template's structure line-by-line. For each line, find the updated data. If found, replace. If not, bracket the old data.
- Do NOT add new sections to the main body (new info goes in the appendix sections at the end)
- Do NOT change the writing style, language, or level of detail
- Do NOT remove any section from the old template even if data is unavailable

### 📝 OUTPUT FORMAT RULE (Markdown)
- Output as **Markdown** (.md file), NOT plain text
- Use `# H1` for the company header (e.g., `# SE 25Q4`)
- Use `## H2` for major sections (e.g., `## Shopee`, `## Monee`, `## Garena`)
- Use `### H3` for subsections (e.g., `### GMV`, `### Take Rate`, `### 调整后EBITDA`)
- Use `- ` bullet lists for data points, NOT paragraph blocks
- Use `**bold**` for key numbers and important terms (e.g., **7.87亿美元**, **同比+38%**)
- Use `---` horizontal rules between major sections
- Use `[方括号]` for placeholder data (old data or unavailable)
- Each data point should be ONE bullet with inline comparisons: `（25Q3 X，24Q4 Y）`
- Save output as `.md` file, not `.txt`

### ⏰ TIME VALIDATION RULE
- Before writing ANY output, check the `validation` section of the bundle
- If `validation.transcript_current.valid` is `false`, **STOP and tell the user** what's wrong
- Always verify: does the transcript title match the expected quarter? (e.g., "Q4 2025")
- If prior quarter or year-ago data is unavailable, note it but proceed (use `[旧数据]` for those comparisons)

---

## Execution Steps (follow exactly in order)

### Step 1: Gather Data

Run this command to collect all raw data for THREE periods (current quarter, prior quarter, year-ago quarter):

```bash
bash skills/earnings-update/run.sh gather \
  -t <TICKER> -y <YEAR> -q <QUARTER> \
  -o temp/bundle_<TICKER>_<YEAR>Q<Q>.json
```

Example:
```bash
bash skills/earnings-update/run.sh gather -t SE -y 2025 -q 4 -o temp/bundle_SE_2025Q4.json
```

This gathers:
| Source | Description | Used for |
|--------|-------------|----------|
| `transcript_current` | Full transcript for target quarter | Primary data source for ALL numbers and commentary |
| `transcript_qa` | Q&A section only | Management commentary, guidance, competitive insights |
| `transcript_prior` | Prior quarter transcript (Q-1) | 环比 comparison numbers |
| `transcript_year_ago` | Year-ago transcript (Q-4) | 同比 comparison numbers |
| `eight_k` / `six_k` | SEC filings | Financial press release data |
| `ratios` | Financial ratios | Margins if available |
| `ir_page` | IR website links | Supplementary press releases |

### Step 2: Read the Bundle and Validate

```
Read temp/bundle_<TICKER>_<YEAR>Q<Q>.json
```

**Immediately check:**
1. Is `validation.transcript_current.valid` = `true`? If NO → tell user, do not proceed.
2. Are there any items in `warnings`? If YES → tell user about each warning.
3. What is `sources_ok` out of `sources_total`? Report this.

### Step 3: Read the Old Template

The user provides the old Earnings Update. Read it carefully and identify:
- The **header** (e.g., "SE 25Q3")
- Each **section** and what data points it contains
- The **comparative format** used (e.g., `数据（上季度数据，去年同期数据）`)
- Any **qualitative commentary** sections

### Step 4: Extract Data from Sources

For EACH data point in the old template, search for its updated value in this priority order:

1. **`transcript_current`** → Search in `full_text` or `sections[].paragraphs[]`
2. **`eight_k` / `six_k`** → Search in `rows[].content_snippet`
3. **`ratios`** → Check `ratios[].gross_margin`, `operating_margin`, etc.

For COMPARATIVE data (环比/同比):
- **Prior quarter (环比)**: Search `transcript_prior.full_text` OR use the OLD TEMPLATE's current-quarter numbers (which become the new prior-quarter numbers)
- **Year-ago quarter (同比)**: Search `transcript_year_ago.full_text` OR use the OLD TEMPLATE's year-ago numbers

**KEY INSIGHT**: The old template's CURRENT quarter numbers automatically become the new template's PRIOR QUARTER numbers. For example, if old template says "Q3 GMV同比+28%", then in the Q4 template, the prior quarter's GMV growth was +28%.

### Step 5: Write the Updated Note

Follow this procedure for EACH line of the old template:

```
FOR each line in old_template:
  1. Identify what data point this line contains
  2. Search bundle sources for the updated value
  3. IF found → write the updated value with new comparisons
  4. IF NOT found → copy the old line but wrap data in [brackets]
  5. Update comparative references:
     - "25Q2" references → now "25Q3" (prior quarter shifts)
     - "24Q3" references → now "24Q4" (year-ago shifts)
```

**Header**: Change quarter label (e.g., "SE 25Q3" → "SE 25Q4")

**Opening paragraph**: Write ONLY factual summary based on available data. If you don't know the stock price reaction, write `[股价反应待补充]`. NEVER speculate about market sentiment.

**Valuation section**: Always keep as `[旧估值数据]` — never update valuation independently.

### Step 6: Append Analysis Sections

After the main body (which strictly mirrors old template), add two clearly labeled sections:

#### 📌 值得加入 Earnings Update 的新信息

List material NEW developments from `transcript_current` that are NOT already covered in the template's structure. Requirements:
- Each item: one sentence with the key fact
- MUST include quantitative data if mentioned in the transcript
- Examples: new products, partnerships, market entries, organizational changes, regulatory developments
- 3-8 items typical

#### 📋 Earnings Call 要点提炼

Summarize key takeaways from the full earnings call. Requirements:
- **MUST preserve ALL quantitative data**: specific numbers, percentages, growth rates, dollar amounts
- **MUST preserve ALL guidance language**: forward-looking statements, targets, ranges, timelines
- **MUST preserve ALL management quotes** that contain important strategic signals
- Group by theme: growth strategy, margins/profitability, competition, new initiatives, risks
- 10-20 bullet points, each dense with facts
- Source: use BOTH prepared remarks AND Q&A section

---

## Example Input/Output

**User provides**: SE 25Q3 Earnings Update (old template)
**User asks**: "更新到25Q4"

**Agent executes**:
```bash
# Step 1
bash skills/earnings-update/run.sh gather -t SE -y 2025 -q 4 -o temp/bundle_SE_2025Q4.json
# Step 2
# Read and validate bundle
# Step 3
# Read old template from user message
# Step 4-5
# Line-by-line update
# Step 6
# Append new insights
```

**Output structure** (Markdown):
```markdown
# SE 25Q4

[股价反应待补充]

## 25Q4业绩

- **GAAP revenue**同比+38%至69亿美元...
- **调整后EBITDA** 7.87亿美元（24Q4 5.9亿美元，25Q3 8.7亿美元）

---

## Shopee

### GMV
- Q4 GMV **367亿美元**，同比+29%（25Q3同比+28%）

### Take Rate
- 广告take rate同比提升超过**80bps**
- [Blended take rate待补充]

...

---

## 📌 值得加入 Earnings Update 的新信息
1. **VIP会员爆发式增长**：从350万翻倍至700万...

## 📋 Earnings Call 要点提炼
### 增长与投入策略
- 2026年Shopee GMV增速目标**~25%**...
```

---

## Troubleshooting

| Problem | Solution |
|---------|----------|
| "Skill not found" | Install `roic-transcript` and `findata-analyst` to `skills/` directory |
| Transcript validation fails | Check if the transcript exists: `bash skills/roic-transcript/run.sh list -t <TICKER>` |
| 8-K returns empty | Company may be a Foreign Private Issuer (use 6-K instead — auto-handled) |
| Numbers not found in transcript | Some metrics only appear in press releases, not earnings calls. Use `[待补充]` |
| Year-ago transcript missing | Older transcripts may not be on roic.ai. Use old template data with `[旧数据]` |

---

## Self-Test

```bash
bash skills/earnings-update/run.sh self-test
```

Checks: Python runtime, dependency imports, sibling skill existence, live transcript fetch + validation.
