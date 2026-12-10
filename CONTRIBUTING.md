# Contributing to Aethyros

Thank you for helping. Aethyros is young, and bug reports, fixes, and well-argued ideas all move it forward.

## Before you start

- For a bug, open an [issue](https://github.com/mahmoud0x01/Aethyros/issues) with what you did, what you expected, what happened, your platform
  (macOS or Linux, and its version), and the provider and model you used. Logs help: `~/Library/Logs/Aethyros/` on
  macOS, `~/.aethyros/logs/` on Linux. Remove API keys and personal paths before you paste them.
- For a feature or a larger change, open an issue first so we can agree on the approach before you write the code.
- Questions and discussion are welcome on [r/aethyros](https://www.reddit.com/r/aethyros).

## Making a change

1. Fork the repository and create a branch from `main` (a short name, words separated by hyphens).
2. Build and test as described in the [developer guide](docs/aethyros/README.md).
3. Keep the change focused. A change to what a turn does belongs in the service (`packages/aethyros`), with tests; a
   change to how it looks usually belongs in both apps (`packages/desktop-native` and `packages/desktop-linux`).
4. Run the service tests (`uv run pytest -q tests` in `packages/aethyros`), and build the app you touched.
5. Open a pull request with a conventional title (`fix(linux): keep the composer focused after sending`), what it
   changes and why, how you verified it, and screenshots for any visible change.

## Guidelines

- Read [AGENTS.md](AGENTS.md): it describes the project's rules and the engine's code style.
- Write tests for behavior: the turn runtime is tested against a scripted engine, so most changes can be tested
  without a model or a network.
- Never commit secrets, API keys, or personal data, including in test fixtures and screenshots.
- If you used an AI assistant, review and understand every line you submit, and keep the description short and in your
  own words.

By contributing, you agree that your contributions are licensed under the [MIT License](LICENSE).
