# Peec AI Exports

## What is Peec AI?

Peec AI tracks how brands appear in AI-generated responses (ChatGPT, Gemini, Perplexity, Copilot). It runs conversational prompts daily against these models and measures whether — and how — your brand is mentioned. Think of it as "search console for AI engines."

Unlike GSC (which tracks Google search rankings), Peec tracks **AI search visibility** — whether AI recommends or mentions your brand when users ask questions in your product's category.

## Export: `prompts_export_<brand>_YYYY-MM-DD.csv`

Prompt-level snapshot of your brand's AI visibility across all tracked prompts. A
synthetic sample is provided: `prompts_export_example_2026-01-28.csv`. **Do not
commit real exports** — they contain confidential competitive intelligence.

### Columns

| Column | Description |
|---|---|
| `status` | `active` / `inactive` / `deleted` — whether the prompt is currently being run daily |
| `id` | Unique prompt identifier |
| `prompt` | The conversational question run against AI models |
| `position` | Average rank when your brand is mentioned (1 = first, lower = better). `-` = your brand not mentioned. [docs](https://docs.peec.ai/metrics/brand-metrics/position) |
| `sentiment` | 0–100 score of how positively AI describes your brand. `-` = not mentioned. [docs](https://docs.peec.ai/metrics/brand-metrics/sentiment) |
| `visibility` | 0.00–1.00 — fraction of AI responses that mention your brand for this prompt. 0.00 = never mentioned, 1.00 = mentioned every time. [docs](https://docs.peec.ai/metrics/brand-metrics/visibility) |
| `volume` | 1–5 relative search demand score (1 = very low, 5 = very high). Based on real-time search trends + AI conversation data. [docs](https://docs.peec.ai/metrics/prompt-metrics/prompt-volume) |
| `top` | Top brands mentioned in AI responses for this prompt (comma-separated, ordered by frequency) |
| `tags` | Prompt categorization: `brand-agnostic`, `comparison`, `brand-narrative`, `how-to` |
| `location` | Geo market the prompt was run from (ISO country code, e.g. `US`) |
| `created` | When the prompt was added to Peec |

### Key interpretation notes

- **Visibility 0.00 = blind spot.** AI engines don't associate your brand with this topic at all.
- **Visibility + high volume = opportunity.** People are asking, AI isn't answering with your brand.
- **Position > 2 = room to improve.** Being mentioned but not first means competitors are cited before your brand.
- **Sentiment < 60 = perception risk.** AI describes your brand negatively or with caveats.
- Data is aggregated across ChatGPT, Gemini, Perplexity, and Copilot. Individual model breakdowns are in the Peec dashboard (not in this export).
