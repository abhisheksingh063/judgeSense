# Instructions for AI agents

To add a benchmark result for someone, follow [CONTRIBUTE_WITH_AI.md](CONTRIBUTE_WITH_AI.md), section "Instructions for the AI assistant".

For code or documentation changes:

- Don't edit `data/`, `src/`, `paper/`, pre-registration documents, `ERRATA.md` or existing results. Running studies and released numbers depend on them. New work goes in new files.
- Tests: `python -m pytest tests/community -q` for the community tool. [CONTRIBUTING.md](CONTRIBUTING.md) has the full command.
- Never invent results, citations or model outputs. Never commit keys or `.env` files.
- Keep each pull request to one change and say how you checked it.
- Keep the text of [.github/pull_request_template.md](.github/pull_request_template.md) in the description, including its two permission lines. Those are for the person to answer: ask them, and don't tick the boxes yourself. We can't merge without their answer.
