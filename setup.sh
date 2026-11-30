#!/usr/bin/env bash
# One-time setup: create the environment and install the locked dependencies.
set -e

cd "$(dirname "$0")"

if ! command -v uv >/dev/null 2>&1; then
    echo "uv is required but was not found." >&2
    echo "Install it, open a new terminal, and run this script again:" >&2
    echo "  https://docs.astral.sh/uv/getting-started/installation/" >&2
    exit 1
fi

echo "Creating the environment and installing dependencies…"
uv sync --locked

echo ""
echo "✓ Setup complete."
echo ""
echo "Before running, make sure Ollama is running and you have pulled:"
echo "  ollama pull nomic-embed-text      # embedding model"
echo "  ollama pull gpt-oss:latest        # or whichever chat model you prefer"
echo ""
echo "To start the app:"
echo "  uv run app.py"
echo ""
echo "To load statutes and regulations (companion app):"
echo "  uv run lexgraph/app.py"
