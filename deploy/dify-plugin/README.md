# Wenwen Culture Verifier

Deterministic Chinese classical poetry, literature, and classics verification plugin for Dify, powered by `https://wenwen.aeyoome.com`.

## Features

- **Comprehensive Cultural Audit (`audit_cultural_text`)**: Audit long text (up to 8,000 chars) across poetry, 125 classics, figure ambiguity, and historical places with explicit coverage scope.
- **Article Quote Audit (`verify_article`)**: Extract and verify multiple classical Chinese quotes and author attributions from long text in a single call.
- **Single Quote Verification (`verify_quote`)**: Check exactness, character-level diffs, and author attribution against 602,882+ public-domain works.
- **Classics Verification (`verify_classic_quote`)**: Verify citations across 125 public-domain Chinese classical texts.
- **Semantic Poetry Search (`search_poetry_by_meaning`)**: Find classical Chinese verses and passages from plain-language descriptions.

## Configuration

1. Obtain an API key (`ww_live_...`) from `https://afdian.com/a/wenwenMCP?tab=shop` or contact `dobguski@gmail.com`.
2. Enter your `ww_live_...` API key in the plugin provider credentials.
3. Add any Wenwen Culture tool to your Dify Agent or Workflow.
