# Contributing

Thanks for your interest in contributing! This repository is a collection of
agent **skills** for community management and developer-relations automation
(social monitoring, reply drafting, metrics, and reporting). It is designed to
be reusable across projects — configure it for your own brand, repo, and Slack
workspace via environment variables.

## Getting started

1. Copy `.env.example` to `.env` and fill in your own values. `.env` is
   git-ignored.
2. Skills live under `.agents/skills/<skill-name>/`. Each has a `SKILL.md` and
   optional `scripts/`, `references/`, `fixtures/`, and `evals/`.
3. Most Python scripts use only the standard library; the only third-party
   dependencies are `matplotlib` and `numpy`, used for chart generation (see
   `requirements.txt`). Node scripts (e.g. the Typefully CLI) are zero-dependency.

## Ground rules

- **No secrets or private data.** Never commit API keys, tokens, connection
  strings, customer names, internal Slack channel/user IDs, employee PII,
  internal hostnames, cloud project/environment IDs, or production data exports.
  Read credentials from environment variables and use placeholders in docs.
- **Keep it brand-neutral.** Do not hardcode a specific company, repo, handle,
  or channel. Use configuration (env vars) and generic placeholders like
  `<CHANNEL_ID>` or `your-org/your-repo`.
- **Use synthetic sample data.** Fixtures and example reports must be synthetic.
  Small, illustrative samples are provided under `data/` and `reports/`.

## Submitting changes

1. Fork and create a feature branch.
2. Make your change and update the relevant `SKILL.md` and any `evals`.
3. Run the skill's scripts locally to confirm they work with placeholder config.
4. Open a pull request describing the change and its motivation.

## Reporting security issues

See [SECURITY.md](SECURITY.md). Do not file public issues for vulnerabilities.
